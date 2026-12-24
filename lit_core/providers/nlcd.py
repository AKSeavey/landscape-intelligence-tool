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

from lit_core.catalog import ANNUAL_NLCD
from lit_core.contracts import AOI
from lit_core.errors import CoverageError, ProviderError
from lit_core.geometry import project
from lit_core.http import DataClient
from lit_core.providers.base import CategoricalRaster, ClassInfo, cite

_WORKSPACE = "mrlc_Land-Cover-Native_conus_year_data"
_LAYER = "Land-Cover-Native_conus_year_data"
_URL = f"https://www.mrlc.gov/geoserver/{_WORKSPACE}/wcs"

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


def snapped_window(bounds: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    """Expand bounds outward to whole pixels on the native NLCD grid."""
    x0, y0, x1, y1 = bounds
    return (
        ORIGIN_X + math.floor((x0 - ORIGIN_X) / PIXEL) * PIXEL,
        ORIGIN_Y - math.ceil((ORIGIN_Y - y0) / PIXEL) * PIXEL,
        ORIGIN_X + math.ceil((x1 - ORIGIN_X) / PIXEL) * PIXEL,
        ORIGIN_Y - math.floor((ORIGIN_Y - y1) / PIXEL) * PIXEL,
    )


class AnnualNLCDProvider:
    classification_system = "Annual NLCD (modified Anderson Level II)"

    def __init__(self, client: DataClient):
        self.client = client

    def years(self) -> list[int]:
        fetched = self.client.get(
            _URL,
            {
                "service": "WCS",
                "version": "2.0.1",
                "request": "DescribeCoverage",
                "coverageId": f"{_WORKSPACE}__{_LAYER}",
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
            _URL,
            {
                "service": "WCS",
                "version": "1.0.0",
                "request": "GetCoverage",
                "coverage": f"{_WORKSPACE}:{_LAYER}",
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
            raise ProviderError("MRLC returned an error instead of a land cover raster.") from exc
        misaligned = max(abs(origin[0] - x0), abs(origin[1] - y1)) > 1
        unknown = set(np.unique(data).tolist()) - LEGEND.keys() - {0, NODATA}
        if data.shape != (height, width) or data.dtype != np.uint8 or misaligned or unknown:
            self.client.forget(fetched)
            raise ProviderError("MRLC returned a land cover raster that failed validation.")

        data = np.where(data == 0, NODATA, data).astype(np.uint8)
        return CategoricalRaster(
            data=data,
            transform=Affine(PIXEL, 0, x0, 0, -PIXEL, y1),
            crs=CRS,
            nodata=NODATA,
            legend=LEGEND,
            classification_system=self.classification_system,
            year=year,
            source=cite(ANNUAL_NLCD, fetched, vintage=str(year)),
        )
