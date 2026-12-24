"""Land cover change between two years of one classified product."""

from collections.abc import Callable
from dataclasses import replace

import numpy as np
from numpy.typing import NDArray

from lit_core.analysis.land_cover import SMALL_SAMPLE_PIXELS, aoi_mask
from lit_core.contracts import AOI, ChangeItem, ChangeLevel, LandCoverChangeResult, Transition
from lit_core.errors import CoverageError
from lit_core.providers.base import CategoricalRaster

SHORT_INTERVAL_YEARS = 5
SHRUB, GRASS = 52, 71
CHANGE_NODATA = 0
SCREENING_WARNING = (
    "Use this to decide where to look, not as proof of change. A published assessment rated "
    "Annual NLCD's accuracy at detecting change as low. Confirm changes with imagery or a site "
    "visit."
)


def _comparable(before: CategoricalRaster, after: CategoricalRaster, aoi: AOI) -> NDArray[np.bool_]:
    """True where both years have data inside the AOI."""
    if (
        before.classification_system != after.classification_system
        or before.crs != after.crs
        or before.transform != after.transform
        or before.data.shape != after.data.shape
    ):
        raise ValueError("Rasters must share one classification system and grid.")
    has_data = (before.data != before.nodata) & (after.data != after.nodata)
    return aoi_mask(after, aoi) & has_data


def changed_to(before: CategoricalRaster, after: CategoricalRaster, aoi: AOI) -> CategoricalRaster:
    """The later class where a pixel changed, and nodata everywhere else."""
    changed = _comparable(before, after, aoi) & (before.data != after.data)
    return replace(after, data=np.where(changed, after.data, after.nodata).astype(np.uint8))


def change_codes(
    before: CategoricalRaster, after: CategoricalRaster, aoi: AOI
) -> NDArray[np.uint16]:
    """USGS change coding: 7122 is class 71 to class 22. Unchanged pixels keep their class."""
    old, new = before.data.astype(np.uint16), after.data.astype(np.uint16)
    codes = np.where(old == new, new, old * 100 + new)
    return np.where(_comparable(before, after, aoi), codes, CHANGE_NODATA).astype(np.uint16)


def _level(
    pairs: dict[tuple[int, int], int],
    describe: Callable[[int], tuple[int | None, str, str | None]],
    pixel_ha: float,
) -> ChangeLevel:
    total = sum(pairs.values())
    merged: dict[tuple[str, str], int] = {}
    details = {}
    for (old, new), count in pairs.items():
        for code in (old, new):
            details[describe(code)[1]] = describe(code)
        key = (describe(old)[1], describe(new)[1])
        merged[key] = merged.get(key, 0) + count

    def item(name: str) -> ChangeItem:
        code, _, color = details[name]
        start = sum(n for (old, _), n in merged.items() if old == name)
        end = sum(n for (_, new), n in merged.items() if new == name)
        kept = merged.get((name, name), 0)
        return ChangeItem(
            code=code,
            name=name,
            color=color,
            start_ha=start * pixel_ha,
            end_ha=end * pixel_ha,
            gain_ha=(end - kept) * pixel_ha,
            loss_ha=(start - kept) * pixel_ha,
            net_ha=(end - start) * pixel_ha,
        )

    transitions = [
        Transition(
            from_code=details[old][0],
            from_name=old,
            to_code=details[new][0],
            to_name=new,
            pixels=count,
            area_ha=count * pixel_ha,
            percent=count / total * 100,
        )
        for (old, new), count in merged.items()
        if old != new
    ]
    changed = sum(t.pixels for t in transitions)
    return ChangeLevel(
        items=sorted(map(item, details), key=lambda i: (-max(i.start_ha, i.end_ha), i.name)),
        transitions=sorted(transitions, key=lambda t: (-t.pixels, t.from_name, t.to_name)),
        changed_pixels=changed,
        changed_area_ha=changed * pixel_ha,
        changed_percent=changed / total * 100,
    )


def analyze_change(
    before: CategoricalRaster, after: CategoricalRaster, aoi: AOI
) -> LandCoverChangeResult:
    inside = int(np.count_nonzero(aoi_mask(after, aoi)))
    mask = _comparable(before, after, aoi)
    compared = int(np.count_nonzero(mask))
    if inside == 0:
        raise CoverageError("This area is too small: it contains no 30 m pixel center.")
    if compared == 0:
        raise CoverageError("Annual NLCD has no land cover data in this area for both years.")

    codes = np.stack([before.data[mask], after.data[mask]], axis=1)
    found, counts = np.unique(codes, axis=0, return_counts=True)
    pairs = {(int(a), int(b)): int(n) for (a, b), n in zip(found, counts, strict=True)}
    legend = after.legend
    pixel_ha = abs(after.transform.a * after.transform.e) / 10_000
    classes = _level(pairs, lambda c: (c, legend[c].name, legend[c].color), pixel_ha)
    groups = _level(pairs, lambda c: (None, legend[c].group, None), pixel_ha)

    warnings = [SCREENING_WARNING]
    span = after.year - before.year
    if span < SHORT_INTERVAL_YEARS:
        warnings.append(
            f"These years are only {span} apart. Classification error can outweigh real change "
            "over short periods."
        )
    swapped = pairs.get((SHRUB, GRASS), 0) + pairs.get((GRASS, SHRUB), 0)
    if classes.changed_pixels and swapped / classes.changed_pixels >= 0.1:
        warnings.append(
            f"{swapped / classes.changed_pixels * 100:.0f}% of the changed area switched between "
            "shrub and grass. USGS notes that these classes are hard to tell apart in the desert "
            "Southwest."
        )
    if compared < SMALL_SAMPLE_PIXELS:
        warnings.append(
            f"Only {compared} pixels fall in this area. Treat percentages as rough estimates."
        )
    coverage = compared / inside * 100
    if coverage < 99.95:
        warnings.append(f"{100 - coverage:.1f}% of this area lacks data for one or both years.")
    return LandCoverChangeResult(
        classification_system=after.classification_system,
        start_year=before.year,
        end_year=after.year,
        groups=groups,
        classes=classes,
        compared_pixels=compared,
        compared_area_ha=compared * pixel_ha,
        coverage_percent=coverage,
        method=(
            f"The {before.year} and {after.year} maps were compared pixel by pixel on their shared "
            f"native grid ({after.crs}, equal-area) without resampling. Only pixels with data in "
            "both years count, and percentages are shares of that compared area. "
            "A pixel that changed and changed back between these years counts "
            "as unchanged. Broad groups combine related classes, such as the four Developed "
            "classes."
        ),
        warnings=warnings,
    )
