"""Sentinel-2 pixels from free cloud-optimized files, reading only the area of interest."""

import io
from collections import defaultdict
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from typing import Any
from uuid import uuid4

import numpy as np
import rasterio
import shapely
from affine import Affine
from numpy.typing import NDArray
from pydantic import ValidationError
from rasterio.enums import Resampling
from rasterio.env import Env
from rasterio.errors import RasterioError
from rasterio.vrt import WarpedVRT
from shapely.geometry import shape

from lit_core.analysis.land_cover import aoi_mask
from lit_core.catalog import SENTINEL2_PIXELS
from lit_core.contracts import AOI, BandFile, SceneFiles, SourceRef
from lit_core.errors import CoverageError, PolicyError, ProviderError
from lit_core.geometry import project
from lit_core.http import DataClient
from lit_core.providers.base import cite
from lit_core.providers.elevation import utm_crs

SEARCH_URL = "https://earth-search.aws.element84.com/v1/search"
COLLECTION = "sentinel-2-c1-l2a"
BANDS = {"blue": "B02", "green": "B03", "red": "B04", "nir": "B08", "swir16": "B11"}
MASK = "scl"
# Scene classification values kept: dark or shaded ground, vegetation, bare, water, unclassified.
CLEAR_CLASSES = (2, 4, 5, 6, 7)
PIXEL_SIZES = (10, 20, 40, 80)
MASK_PIXEL = 20
MAX_PIXELS = 8_000_000
PAGE_SIZE = 100
MAX_PAGES = 15
MAX_DATES_CHECKED = 3
CLEAR_ENOUGH = 98
WORKERS = 5
BLOCK = 64 * 1024


class RangeFile(io.RawIOBase):
    """Read-only file that downloads the parts it is asked for.

    GDAL aborts the process if a callback raises, so failures go in `errors` and look like
    an empty file. Check `errors` after every use.
    """

    def __init__(self, client: DataClient, url: str, errors: list[Exception]):
        self.client = client
        self.url = url
        self.errors = errors
        self.position = 0
        self.blocks: dict[int, bytes] = {}

    @cached_property
    def size(self) -> int:
        try:
            return self.client.size(self.url)
        except Exception as exc:
            self.errors.append(exc)
            return 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        start = {io.SEEK_SET: 0, io.SEEK_CUR: self.position}.get(whence)
        self.position = offset + (self.size if start is None else start)
        return self.position

    def read(self, count: int = -1) -> bytes:
        end = self.size if count < 0 else min(self.size, self.position + count)
        if end <= self.position:
            return b""
        try:
            data = self._read(self.position, end)
        except Exception as exc:
            self.errors.append(exc)
            return b""
        self.position = end
        return data

    def _read(self, start: int, end: int) -> bytes:
        if end - start >= BLOCK:
            return self.client.get_range(self.url, start, end)
        parts = []
        for number in range(start // BLOCK, (end - 1) // BLOCK + 1):
            if number not in self.blocks:
                low = number * BLOCK
                high = min(self.size, low + BLOCK)
                self.blocks[number] = self.client.get_range(self.url, low, high)
            parts.append(self.blocks[number])
        skip = start - start // BLOCK * BLOCK
        return b"".join(parts)[skip : skip + end - start]


@dataclass(frozen=True)
class Grid:
    """Pixels aligned with the Sentinel-2 grid of the area's UTM zone."""

    data: NDArray[np.float32]  # a template: only its shape is used
    transform: Affine
    crs: str


@dataclass(frozen=True)
class Reflectance:
    """Surface reflectance from 0 to 1. NaN marks missing data."""

    bands: Mapping[str, NDArray[np.float32]]
    clear: NDArray[np.bool_]
    transform: Affine
    crs: str
    source: SourceRef
    classification_system: str = "Sentinel-2 surface reflectance"

    @property
    def data(self) -> NDArray[np.bool_]:
        return self.clear


def analysis_grid(aoi: AOI) -> Grid:
    crs = utm_crs(*aoi.centroid)
    x0, y0, x1, y1 = project(shape(aoi.geometry), "EPSG:4326", crs).bounds
    for pixel in PIXEL_SIZES:
        left, bottom = int(x0 // pixel) * pixel, int(y0 // pixel) * pixel
        right, top = (int(x1 // pixel) + 1) * pixel, (int(y1 // pixel) + 1) * pixel
        width, height = (right - left) // pixel, (top - bottom) // pixel
        if width * height <= MAX_PIXELS:
            template = np.broadcast_to(np.float32(0), (height, width))
            return Grid(template, Affine(pixel, 0, left, 0, -pixel, top), crs)
    raise CoverageError("This area is too spread out for vegetation analysis. Analyze its parts.")


def scene_files(item: dict[str, Any]) -> SceneFiles:
    """Keep what is needed to read the scene again without another search."""
    try:
        properties, assets = item["properties"], item["assets"]
        if properties.get("storage:requester_pays") is not False:
            raise PolicyError("This Sentinel-2 file is not marked as free to download.")
        bands = {}
        for name in (*BANDS, MASK):
            info = assets[name]["raster:bands"][0]
            bands[name] = BandFile(
                url=assets[name]["href"],
                scale=info["scale"] if name != MASK else 1,
                offset=info["offset"] if name != MASK else 0,
            )
        return SceneFiles(
            id=item["id"],
            platform=properties["platform"],
            acquired_at=properties["datetime"],
            cloud_cover_percent=properties["eo:cloud_cover"],
            bands=bands,
        )
    except (KeyError, IndexError, TypeError, ValidationError) as exc:
        raise ProviderError("The Sentinel-2 catalog returned an incomplete scene.") from exc


class SentinelPixelProvider:
    def __init__(self, client: DataClient):
        self.client = client

    def choose(self, aoi: AOI, start: date, end: date, max_cloud: float) -> list[SceneFiles]:
        """The scenes from the one day that shows the most of the area without cloud."""
        items = self._search(aoi, start, end, max_cloud)
        days = self._rank(items, aoi)
        if not days:
            raise CoverageError(
                f"No Sentinel-2 scene from {start} to {end} has at most {max_cloud:g}% cloud. "
                "Allow more cloud or choose other dates."
            )
        grid = analysis_grid(aoi)
        inside = aoi_mask(grid, aoi)
        if not inside.any():
            raise CoverageError("This area is too small: it contains no 10 m pixel center.")
        best: tuple[list[SceneFiles], float] = ([], 0)
        for day in days[:MAX_DATES_CHECKED]:
            scenes = [scene_files(item) for item in day]
            clear = self._clear(scenes, grid)
            share = float(clear[inside].mean() * 100)
            if share > best[1]:
                best = scenes, share
            if share >= CLEAR_ENOUGH:
                break
        if not best[0]:
            raise CoverageError("Clouds hid the whole area in the scenes that were checked.")
        return best[0]

    def _search(self, aoi: AOI, start: date, end: date, max_cloud: float) -> list[dict[str, Any]]:
        """Every scene in the window, newest first, up to MAX_PAGES pages."""
        body = {
            "collections": [COLLECTION],
            "intersects": aoi.geometry,
            "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
            "query": {"eo:cloud_cover": {"lte": max_cloud}},
            "sortby": [
                {"field": "properties.datetime", "direction": "desc"},
                {"field": "id", "direction": "asc"},
            ],
            "limit": PAGE_SIZE,
        }
        items: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            page = self.client.post(SEARCH_URL, body, ttl_seconds=3_600).json()
            found = page.get("features")
            if not isinstance(found, list):
                raise ProviderError("The Sentinel-2 catalog returned an unusable response.")
            items += found
            link = next((k for k in page.get("links", []) if k.get("rel") == "next"), None)
            # The last page can still link to an empty one.
            if not found or link is None or len(items) == page.get("numberMatched"):
                return items
            body = {**body, "next": link["body"]["next"]}
        # The oldest day may be cut in half.
        oldest = items[-1]["properties"]["datetime"][:10]
        return [i for i in items if i["properties"]["datetime"][:10] != oldest]

    @staticmethod
    def _rank(items: list[dict[str, Any]], aoi: AOI) -> list[list[dict[str, Any]]]:
        """Group scenes by day and satellite: widest coverage first, then least cloud."""
        area = shape(aoi.geometry)
        days = defaultdict(list)
        for item in items:
            properties = item["properties"]
            days[properties["datetime"][:10], properties["platform"]].append(item)

        def order(day: list[dict[str, Any]]) -> tuple[float, float]:
            footprint = shapely.union_all([shapely.make_valid(shape(i["geometry"])) for i in day])
            covered = footprint.intersection(area).area / area.area
            cloud = sum(i["properties"]["eo:cloud_cover"] for i in day) / len(day)
            return -round(covered * 20), cloud

        ranked = [sorted(day, key=lambda i: i["id"]) for day in days.values()]
        return sorted(ranked, key=order)

    def fetch(self, aoi: AOI, scenes: list[SceneFiles], names: tuple[str, ...]) -> Reflectance:
        grid = analysis_grid(aoi)
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            clear = pool.submit(self._clear, scenes, grid)
            jobs = {name: pool.submit(self._band, scenes, name, grid) for name in names}
            bands = {name: job.result() for name, job in jobs.items()}
        days = sorted({s.acquired_at.date() for s in scenes})
        source = cite(
            SENTINEL2_PIXELS,
            vintage=", ".join(str(d) for d in days),
            attribution=f"Contains modified Copernicus Sentinel data {days[0].year}",
        )
        source.request_urls = [s.bands[n].url for s in scenes for n in (*names, MASK)]
        return Reflectance(bands, clear.result(), grid.transform, grid.crs, source)

    def _clear(self, scenes: list[SceneFiles], grid: Grid) -> NDArray[np.bool_]:
        """Pixels without any cloud, so averaging bands never mixes cloud in."""
        height, width = grid.data.shape
        split = max(1, int(grid.transform.a) // MASK_PIXEL)
        fine = Grid(
            np.broadcast_to(np.float32(0), (height * split, width * split)),
            grid.transform * Affine.scale(1 / split),
            grid.crs,
        )
        classes = np.zeros(fine.data.shape, np.uint8)
        for scene in scenes:
            raw = self._read(scene.bands[MASK].url, fine, Resampling.nearest)
            np.copyto(classes, raw, where=classes == 0)
        clear = np.isin(classes, CLEAR_CLASSES)
        return clear.reshape(height, split, width, split).all(axis=(1, 3))

    def _band(self, scenes: list[SceneFiles], name: str, grid: Grid) -> NDArray[np.float32]:
        how = Resampling.nearest if grid.transform.a == PIXEL_SIZES[0] else Resampling.average
        return self._mosaic(scenes, name, grid, how)

    def _mosaic(
        self, scenes: list[SceneFiles], name: str, grid: Grid, how: Resampling
    ) -> NDArray[np.float32]:
        """Join tiles, keeping the first valid value where they overlap."""
        joined = np.full(grid.data.shape, np.nan, np.float32)
        for scene in scenes:
            band = scene.bands[name]
            raw = self._read(band.url, grid, how)
            use = np.isnan(joined) & (raw != 0)
            joined[use] = raw[use] * band.scale + band.offset
        return joined

    def _read(self, url: str, grid: Grid, how: Resampling) -> NDArray[Any]:
        """Stored values on the grid. 0 is no data."""
        height, width = grid.data.shape
        errors: list[Exception] = []
        filename = f"{uuid4().hex}.tif"  # rasterio looks openers up by name

        def opener(path: str, mode: str = "rb") -> RangeFile:
            if path != filename:
                raise FileNotFoundError(path)
            return RangeFile(self.client, url, errors)

        try:
            with (
                Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_PAM_ENABLED="NO"),
                rasterio.open(filename, opener=opener) as dataset,
                WarpedVRT(
                    dataset,
                    crs=grid.crs,
                    transform=grid.transform,
                    width=width,
                    height=height,
                    src_nodata=0,
                    nodata=0,
                    resampling=how,
                ) as view,
            ):
                values = view.read(1)
        except (RasterioError, OSError) as exc:
            if errors:
                raise errors[0] from exc
            raise ProviderError("A Sentinel-2 file could not be read.") from exc
        if errors:
            raise errors[0]
        return values
