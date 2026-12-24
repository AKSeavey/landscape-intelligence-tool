"""Land cover composition for every available year of one classified product."""

from collections.abc import Callable, Iterable

import numpy as np

from lit_core.analysis.land_cover import SMALL_SAMPLE_PIXELS, aoi_mask
from lit_core.contracts import AOI, LandCoverSeriesResult, SeriesItem
from lit_core.errors import CoverageError
from lit_core.providers.base import CategoricalRaster

SERIES_WARNING = "Read the long-term trend. Small year-to-year steps can be mapping error."


def analyze_series(rasters: Iterable[CategoricalRaster], aoi: AOI) -> LandCoverSeriesResult:
    """Count one raster at a time, so memory use does not grow with the number of years."""
    counts: dict[int, np.ndarray] = {}
    latest: CategoricalRaster | None = None
    for raster in rasters:
        if latest and raster.classification_system != latest.classification_system:
            raise ValueError("Every year must use one classification system.")
        values = raster.data[aoi_mask(raster, aoi)]
        counts[raster.year] = np.bincount(values[values != raster.nodata], minlength=256)
        if latest is None or raster.year > latest.year:
            latest = raster
    years = sorted(year for year, found in counts.items() if found.sum())
    if latest is None or not years:
        raise CoverageError("Annual NLCD has no land cover data in this area.")

    table = np.stack([counts[year] for year in years])
    totals = table.sum(axis=1)
    pixel_ha = abs(latest.transform.a * latest.transform.e) / 10_000
    legend = latest.legend
    codes = [code for code in legend if table[:, code].any()]

    def items(name: Callable[[int], str]) -> list[SeriesItem]:
        members: dict[str, list[int]] = {}
        for code in codes:
            members.setdefault(name(code), []).append(code)
        found = []
        for label, group in members.items():
            pixels = table[:, group].sum(axis=1)
            main = max(group, key=lambda code: int(table[:, code].sum()))
            found.append(
                SeriesItem(
                    name=label,
                    color=legend[main].color,
                    area_ha=[float(n) * pixel_ha for n in pixels],
                    percent=[float(p) for p in pixels / totals * 100],
                )
            )
        return sorted(found, key=lambda i: (-sum(i.area_ha), i.name))

    warnings = [SERIES_WARNING]
    if totals.max() != totals.min():
        warnings.append("The mapped area differs between years because some pixels lack data.")
    if totals.min() < SMALL_SAMPLE_PIXELS:
        warnings.append(
            f"Only {totals.min()} pixels fall in this area. Treat percentages as rough estimates."
        )
    return LandCoverSeriesResult(
        classification_system=latest.classification_system,
        years=years,
        groups=items(lambda code: legend[code].group),
        classes=items(lambda code: legend[code].name),
        method=(
            "Each annual map was counted separately, the same way as current land cover. "
            "Percentages are shares of the pixels with data in that year. Broad groups use the "
            "color of their largest class."
        ),
        warnings=warnings,
    )
