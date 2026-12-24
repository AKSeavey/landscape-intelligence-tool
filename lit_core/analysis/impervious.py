"""Impervious surface for every available year."""

from collections.abc import Iterable

import numpy as np

from lit_core.analysis.land_cover import SMALL_SAMPLE_PIXELS, aoi_mask
from lit_core.contracts import AOI, BuiltTypeResult, ImperviousResult, SeriesItem
from lit_core.errors import CoverageError
from lit_core.providers.base import CategoricalRaster


def _warnings(totals: np.ndarray) -> list[str]:
    warnings = ["Read the long-term trend. Small year-to-year steps can be mapping error."]
    if totals.max() != totals.min():
        warnings.append("The mapped area differs between years because some pixels lack data.")
    if totals.min() < SMALL_SAMPLE_PIXELS:
        warnings.append(
            f"Only {totals.min()} pixels fall in this area. Treat percentages as rough estimates."
        )
    return warnings


def analyze_impervious(rasters: Iterable[CategoricalRaster], aoi: AOI) -> ImperviousResult:
    """Count one raster at a time. Pixel values are percentages, grouped by the legend."""
    counts: dict[int, np.ndarray] = {}
    raster: CategoricalRaster | None = None
    for raster in rasters:
        values = raster.data[aoi_mask(raster, aoi)]
        found = np.bincount(values[values != raster.nodata], minlength=101)
        if found.sum():
            counts[raster.year] = found
    if raster is None or not counts:
        raise CoverageError("Annual NLCD has no impervious surface data in this area.")

    years = sorted(counts)
    table = np.stack([counts[year] for year in years])
    totals = table.sum(axis=1)
    average = table @ np.arange(101) / totals
    pixel_ha = abs(raster.transform.a * raster.transform.e) / 10_000

    bands: dict[str, list[int]] = {}
    for value, info in raster.legend.items():
        bands.setdefault(info.group, []).append(value)
    items = []
    for name, members in bands.items():
        pixels = table[:, members].sum(axis=1)
        items.append(
            SeriesItem(
                name=name,
                color=raster.legend[members[0]].color,
                area_ha=[float(n) * pixel_ha for n in pixels],
                percent=[float(p) for p in pixels / totals * 100],
            )
        )

    return ImperviousResult(
        years=years,
        average_percent=[float(a) for a in average],
        surface_ha=[float(h) for h in average / 100 * totals * pixel_ha],
        bands=items,
        method=(
            "Each 30 m pixel holds the percentage of its surface that is impervious. Pixels whose "
            "centers fall inside the area were read on the native grid without resampling. The "
            "average is taken over pixels with data in that year. Impervious area is that average "
            "times the mapped area."
        ),
        warnings=_warnings(totals),
    )


def analyze_built_type(
    pairs: Iterable[tuple[CategoricalRaster, CategoricalRaster]], aoi: AOI
) -> BuiltTypeResult:
    """Split impervious area by type. Each pair holds the type and percentage for one year."""
    sums: dict[int, np.ndarray] = {}
    pixels: dict[int, int] = {}
    kind: CategoricalRaster | None = None
    for kind, percent in pairs:
        if kind.year != percent.year or kind.transform != percent.transform:
            raise ValueError("The type and percentage must share one year and grid.")
        valid = aoi_mask(kind, aoi) & (kind.data != kind.nodata) & (percent.data != percent.nodata)
        if valid.any():
            sums[kind.year] = np.bincount(kind.data[valid], percent.data[valid], minlength=256)
            pixels[kind.year] = int(valid.sum())
    if kind is None or not sums:
        raise CoverageError("Annual NLCD has no road data in this area.")

    years = sorted(sums)
    totals = np.array([pixels[year] for year in years])
    pixel_ha = abs(kind.transform.a * kind.transform.e) / 10_000
    return BuiltTypeResult(
        years=years,
        types=[
            SeriesItem(
                name=info.name,
                color=info.color,
                area_ha=[float(sums[y][code] / 100 * pixel_ha) for y in years],
                percent=[float(sums[y][code] / pixels[y]) for y in years],
            )
            for code, info in kind.legend.items()
            if code
        ],
        method=(
            "USGS labels each developed pixel as road or other built surface. LIT adds up the "
            "impervious part of the pixels with each label, so the two areas together equal the "
            "impervious area. Shares are of the mapped area, meaning pixels with data in that year."
        ),
        warnings=_warnings(totals),
    )
