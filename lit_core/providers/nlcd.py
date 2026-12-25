"""Annual NLCD through the free MRLC web coverage service.

The USGS bucket holding the same product is requester-pays, so LIT never uses it.
The WCS 2.0.1 endpoint fails on time subsets for this mosaic; WCS 1.0.0 works.
"""

import math
import re

import numpy as np
from affine import Affine
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from shapely.geometry import box, shape

from lit_core.catalog import ANNUAL_NLCD, BUILT_TYPE, IMPERVIOUS
from lit_core.contracts import AOI
from lit_core.errors import CoverageError, ProviderError
from lit_core.geometry import project
from lit_core.http import DataClient
from lit_core.providers.base import CategoricalRaster, ClassInfo, cite

CRS = "EPSG:5070"
PIXEL = 30
NODATA = 250
ORIGIN_X, ORIGIN_Y = -2415585, 3314805
EXTENT = (-2415585, 164805, 2384415, 3314805)

# Colors match the color table embedded in the distributed rasters.
LEGEND = {
    11: ClassInfo("Open Water", "Water", "#466b9f"),
    12: ClassInfo("Perennial Ice/Snow", "Water", "#d1def8"),
    21: ClassInfo("Developed, Open Space", "Developed", "#dec5c5"),
    22: ClassInfo("Developed, Low Intensity", "Developed", "#d99282"),
    23: ClassInfo("Developed, Medium Intensity", "Developed", "#eb0000"),
    24: ClassInfo("Developed, High Intensity", "Developed", "#ab0000"),
    31: ClassInfo("Barren Land", "Barren", "#b3ac9f"),
    41: ClassInfo("Deciduous Forest", "Forest", "#68ab5f"),
    42: ClassInfo("Evergreen Forest", "Forest", "#1c5f2c"),
    43: ClassInfo("Mixed Forest", "Forest", "#b5c58f"),
    52: ClassInfo("Shrub/Scrub", "Shrubland", "#ccb879"),
    71: ClassInfo("Grassland/Herbaceous", "Herbaceous", "#dfdfc2"),
    81: ClassInfo("Pasture/Hay", "Planted/Cultivated", "#dcd939"),
    82: ClassInfo("Cultivated Crops", "Planted/Cultivated", "#ab6c28"),
    90: ClassInfo("Woody Wetlands", "Wetlands", "#b8d9eb"),
    95: ClassInfo("Emergent Herbaceous Wetlands", "Wetlands", "#6c9fb8"),
}

# Highest percentage in each band, and its color.
IMPERVIOUS_BANDS = {
    0: "#eef0ec",
    20: "#dcc6ea",
    40: "#c495e0",
    60: "#a765d0",
    80: "#8336b8",
    100: "#561184",
}


def _impervious_legend() -> dict[int, ClassInfo]:
    legend, low = {}, 0
    for high, color in IMPERVIOUS_BANDS.items():
        band = f"{low}-{high}% impervious" if high else "No impervious surface"
        legend |= {v: ClassInfo(f"{v}%", band, color) for v in range(low, high + 1)}
        low = high + 1
    return legend


IMPERVIOUS_LEGEND = _impervious_legend()


def snapped_window(bounds: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    """Expand bounds outward to whole pixels on the native NLCD grid."""
    x0, y0, x1, y1 = bounds
    return (
        ORIGIN_X + math.floor((x0 - ORIGIN_X) / PIXEL) * PIXEL,
        ORIGIN_Y - math.ceil((ORIGIN_Y - y0) / PIXEL) * PIXEL,
        ORIGIN_X + math.ceil((x1 - ORIGIN_X) / PIXEL) * PIXEL,
        ORIGIN_Y - math.floor((ORIGIN_Y - y1) / PIXEL) * PIXEL,
    )


BUILT_TYPE_LEGEND = {
    0: ClassInfo("Not built", "Not built", "#eef0ec"),
    1: ClassInfo("Roads", "Roads", "#2171b5"),
    2: ClassInfo("Other built surfaces", "Other built surfaces", "#e8a33d"),
}


class AnnualNLCDProvider:
    classification_system = "Annual NLCD (modified Anderson Level II)"
    layer = "Land-Cover-Native_conus_year_data"
    legend = LEGEND
    dataset = ANNUAL_NLCD
    empty = (0, NODATA)

    def __init__(self, client: DataClient):
        self.client = client
        self.workspace = f"mrlc_{self.layer}"
        self.url = f"https://www.mrlc.gov/geoserver/{self.workspace}/wcs"

    def years(self) -> list[int]:
        fetched = self.client.get(
            self.url,
            {
                "service": "WCS",
                "version": "2.0.1",
                "request": "DescribeCoverage",
                "coverageId": f"{self.workspace}__{self.layer}",
            },
            ttl_seconds=86_400,
        )
        pattern = rb"<gml:timePosition>(\d{4})-01-01T"
        found = sorted({int(y) for y in re.findall(pattern, fetched.content)})
        if not found:
            self.client.forget(fetched)
            raise ProviderError("MRLC did not list any Annual NLCD years.")
        return found

    def fetch(self, aoi: AOI, year: int) -> CategoricalRaster:
        available = self.years()
        if year not in available:
            raise CoverageError(
                f"Annual NLCD covers {available[0]}-{available[-1]}. {year} is not available."
            )
        w, s, e, n = aoi.bbox
        if e < -130 or w > -63 or n < 21 or s > 53:
            raise CoverageError("Annual NLCD covers the conterminous United States only.")
        footprint = project(shape(aoi.geometry), "EPSG:4326", CRS)
        if not footprint.intersects(box(*EXTENT)):
            raise CoverageError("Annual NLCD covers the conterminous United States only.")

        x0, y0, x1, y1 = snapped_window(footprint.bounds)
        width, height = (x1 - x0) // PIXEL, (y1 - y0) // PIXEL
        fetched = self.client.get(
            self.url,
            {
                "service": "WCS",
                "version": "1.0.0",
                "request": "GetCoverage",
                "coverage": f"{self.workspace}:{self.layer}",
                "crs": CRS,
                "bbox": f"{x0},{y0},{x1},{y1}",
                "width": width,
                "height": height,
                "time": f"{year}-01-01T00:00:00.000Z",
                "format": "GeoTIFF",
            },
        )
        try:
            with MemoryFile(fetched.content) as memory, memory.open() as dataset:
                data = dataset.read(1)
                origin = (dataset.transform.c, dataset.transform.f)
        except RasterioError as exc:
            self.client.forget(fetched)
            raise ProviderError("MRLC returned an error instead of a raster.") from exc
        misaligned = max(abs(origin[0] - x0), abs(origin[1] - y1)) > 1
        unknown = set(np.unique(data).tolist()) - self.legend.keys() - set(self.empty)
        if data.shape != (height, width) or data.dtype != np.uint8 or misaligned or unknown:
            self.client.forget(fetched)
            raise ProviderError("MRLC returned a raster that failed validation.")

        data = np.where(np.isin(data, self.empty), NODATA, data).astype(np.uint8)
        return CategoricalRaster(
            data=data,
            transform=Affine(PIXEL, 0, x0, 0, -PIXEL, y1),
            crs=CRS,
            nodata=NODATA,
            legend=self.legend,
            classification_system=self.classification_system,
            year=year,
            source=cite(self.dataset, fetched, vintage=str(year)),
        )


class ImperviousProvider(AnnualNLCDProvider):
    """Percent of each pixel covered by pavement, rooftops and other built surfaces."""

    classification_system = "Annual NLCD fractional impervious surface (percent)"
    layer = "Fractional-Impervious-Surface-Native_conus_year_data"
    legend = IMPERVIOUS_LEGEND
    dataset = IMPERVIOUS
    empty = (NODATA,)


class BuiltTypeProvider(AnnualNLCDProvider):
    """Whether each developed pixel is a road or another built surface."""

    classification_system = "Annual NLCD impervious descriptor"
    layer = "Impervious-Descriptor-Native_conus_year_data"
    legend = BUILT_TYPE_LEGEND
    dataset = BUILT_TYPE
    empty = (NODATA,)
