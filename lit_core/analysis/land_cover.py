"""Land cover composition from a classified raster."""

import numpy as np
from numpy.typing import NDArray
from rasterio.features import geometry_mask
from shapely.geometry import mapping, shape

from lit_core.contracts import AOI, LandCoverClass, LandCoverResult
from lit_core.errors import CoverageError
from lit_core.geometry import ACRES_PER_HECTARE, project
from lit_core.providers.base import CategoricalRaster

SMALL_SAMPLE_PIXELS = 100


def aoi_mask(raster: CategoricalRaster, aoi: AOI) -> NDArray[np.bool_]:
    """True where a pixel center lies inside the AOI."""
    footprint = project(shape(aoi.geometry), "EPSG:4326", raster.crs)
    return geometry_mask(
        [mapping(footprint)], out_shape=raster.data.shape, transform=raster.transform, invert=True
    )


def analyze_land_cover(raster: CategoricalRaster, aoi: AOI) -> LandCoverResult:
    values = raster.data[aoi_mask(raster, aoi)]
    valid = values[values != raster.nodata]
    if values.size == 0:
        raise CoverageError("This area is too small: it contains no 30 m pixel center.")
    if valid.size == 0:
        raise CoverageError("Annual NLCD has no land cover data in this area.")

    pixel_ha = abs(raster.transform.a * raster.transform.e) / 10_000
    codes, counts = np.unique(valid, return_counts=True)
    classes = [
        LandCoverClass(
            code=int(code),
            name=raster.legend[int(code)].name,
            group=raster.legend[int(code)].group,
            color=raster.legend[int(code)].color,
            pixels=int(count),
            area_ha=int(count) * pixel_ha,
            area_acres=int(count) * pixel_ha * ACRES_PER_HECTARE,
            percent=int(count) / valid.size * 100,
        )
        for code, count in zip(codes, counts, strict=True)
    ]
    classes.sort(key=lambda c: (-c.pixels, c.code))

    warnings = []
    if valid.size < SMALL_SAMPLE_PIXELS:
        warnings.append(
            f"Only {valid.size} pixels fall in this area. Treat percentages as rough estimates."
        )
    coverage = valid.size / values.size * 100
    if coverage < 99.95:
        warnings.append(f"{100 - coverage:.1f}% of this area has no land cover data.")
    return LandCoverResult(
        classification_system=raster.classification_system,
        year=raster.year,
        classes=classes,
        pixel_size_m=abs(raster.transform.a),
        valid_pixels=int(valid.size),
        nodata_pixels=int(values.size - valid.size),
        mapped_area_ha=valid.size * pixel_ha,
        coverage_percent=coverage,
        method=(
            f"Pixels whose centers fall inside the area were counted on the native grid "
            f"({raster.crs}, equal-area) without resampling. Area is the pixel count times "
            f"{pixel_ha:g} ha. Percentages exclude nodata pixels."
        ),
        warnings=warnings,
    )
