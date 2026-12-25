"""USGS 3DEP elevation through the free National Map image service."""

import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
from affine import Affine
from numpy.typing import NDArray
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from shapely.geometry import shape

from lit_core.catalog import ELEVATION
from lit_core.contracts import AOI, SourceRef
from lit_core.errors import CoverageError, ProviderError
from lit_core.geometry import project
from lit_core.http import DataClient, Fetched
from lit_core.providers.base import cite

URL = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer"
NODATA = -999999
FINE, COARSE = 10, 30
MAX_FINE_PIXELS = 8_000_000
MAX_PIXELS = 20_000_000
TILE = 2000  # the service fails on images much larger than 3000 pixels a side
WORKERS = 3
MARGIN = 3  # extra pixels so slope is defined at the boundary
# Filtering by title keeps one seamless product, instead of a mix of surveys.
PRODUCT = {FINE: "%1/3 arc%", COARSE: "usgs 1 arc%"}

# West, south, east and north limits of each part of the United States.
COVERAGE = [
    (-126, 24, -66, 50),
    (-180, 51, -129, 72),
    (172, 51, 180, 54),
    (-179, 18, -154, 29),
    (-68, 17, -64, 19),
    (144, 13, 147, 21),
    (-172, -15, -168, -11),
]


@dataclass(frozen=True)
class ElevationRaster:
    """Elevation in meters. NaN marks missing data."""

    data: NDArray[np.float32]
    transform: Affine
    crs: str
    source: SourceRef
    classification_system: str = field(default="Elevation in meters, NAVD 88")


def utm_crs(lon: float, lat: float) -> str:
    """UTM keeps local angles, so slope and aspect are not distorted."""
    zone = min(60, int((lon + 180) // 6) + 1)
    return f"EPSG:{(32600 if lat >= 0 else 32700) + zone}"


class ElevationProvider:
    def __init__(self, client: DataClient):
        self.client = client

    def fetch(self, aoi: AOI) -> ElevationRaster:
        w, s, e, n = aoi.bbox
        if not any(w < b[2] and e > b[0] and s < b[3] and n > b[1] for b in COVERAGE):
            raise CoverageError("USGS 3DEP covers the United States only.")
        crs = utm_crs(*aoi.centroid)
        x0, y0, x1, y1 = project(shape(aoi.geometry), "EPSG:4326", crs).bounds
        fine = (x1 - x0) * (y1 - y0) / FINE**2 <= MAX_FINE_PIXELS
        pixel = FINE if fine else COARSE
        left = (math.floor(x0 / pixel) - MARGIN) * pixel
        top = (math.ceil(y1 / pixel) + MARGIN) * pixel
        width = math.ceil(x1 / pixel) + MARGIN - left // pixel
        height = top // pixel - math.floor(y0 / pixel) + MARGIN
        if width * height > MAX_PIXELS:
            raise CoverageError("This area is too spread out for terrain. Analyze its parts.")

        data = np.empty((height, width), np.float32)
        tiles = [(r, c) for r in range(0, height, TILE) for c in range(0, width, TILE)]

        def load(tile: tuple[int, int]) -> Fetched:
            row, col = tile
            window = data[row : row + TILE, col : col + TILE]
            origin = left + col * pixel, top - row * pixel
            fetched, values = self._tile(origin, window.shape, pixel, crs)
            window[:] = values
            return fetched

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            fetched = list(pool.map(load, tiles))
        if np.isnan(data).all():
            raise CoverageError("USGS 3DEP has no elevation data in this area.")
        source = cite(
            ELEVATION,
            *fetched,
            vintage=self._vintage(aoi, pixel),
            resolution=(
                "1/3 arc-second (about 10 m)" if pixel == FINE else "1 arc-second (about 30 m)"
            ),
        )
        return ElevationRaster(data, Affine(pixel, 0, left, 0, -pixel, top), crs, source)

    def _tile(
        self, origin: tuple[int, int], size: tuple[int, ...], pixel: int, crs: str
    ) -> tuple[Fetched, NDArray[np.float32]]:
        (x, y), (height, width) = origin, size
        epsg = crs.split(":")[1]
        fetched = self.client.get(
            f"{URL}/exportImage",
            {
                "bbox": f"{x},{y - height * pixel},{x + width * pixel},{y}",
                "bboxSR": epsg,
                "imageSR": epsg,
                "size": f"{width},{height}",
                "format": "tiff",
                "pixelType": "F32",
                "noData": NODATA,
                "interpolation": "RSP_BilinearInterpolation",
                "compression": "LZ77",
                "mosaicRule": json.dumps(
                    {
                        "mosaicMethod": "esriMosaicAttribute",
                        "sortField": "Best",
                        "where": f"LOWER(title) LIKE '{PRODUCT[pixel]}'",
                    }
                ),
                "f": "image",
            },
        )
        try:
            with MemoryFile(fetched.content) as memory, memory.open() as dataset:
                data = dataset.read(1)
                shift = max(abs(dataset.transform.c - x), abs(dataset.transform.f - y))
        except RasterioError as exc:
            self.client.forget(fetched)
            raise ProviderError("The USGS elevation service returned an error.") from exc
        data = np.where(data == NODATA, np.nan, data)
        outside = (data < -500) | (data > 9000)
        if data.shape != size or data.dtype != np.float32 or shift > 1 or outside.any():
            self.client.forget(fetched)
            raise ProviderError("The USGS elevation service returned an invalid raster.")
        return fetched, data

    def _vintage(self, aoi: AOI, pixel: int) -> str:
        """Publication and survey dates of the tiles used. Results do not depend on them."""
        unknown = "Current edition (dates were not available)"
        try:
            fetched = self.client.get(
                f"{URL}/query",
                {
                    "where": f"LOWER(title) LIKE '{PRODUCT[pixel]}'",
                    "geometry": ",".join(map(str, aoi.bbox)),
                    "geometryType": "esriGeometryEnvelope",
                    "inSR": 4326,
                    "spatialRel": "esriSpatialRelIntersects",
                    "outFields": "pubdate,StartDate,EndDate",
                    "returnGeometry": "false",
                    "f": "json",
                },
                ttl_seconds=86_400,
            )
            tiles = [f["attributes"] for f in fetched.json()["features"]]
            published = sorted(str(t["pubdate"])[:4] for t in tiles if t["pubdate"])
            starts = [str(t["StartDate"])[:4] for t in tiles if t["StartDate"]]
            ends = [str(t["EndDate"])[:4] for t in tiles if t["EndDate"]]
        except (ProviderError, KeyError, TypeError):
            return unknown
        if not published:
            return unknown
        years = " to ".join(dict.fromkeys((published[0], published[-1])))
        surveys = f", from surveys dated {min(starts)} to {max(ends)}" if starts and ends else ""
        return f"Published {years}{surveys}"
