"""Overlap between an AOI and mapped ecological regions."""

import json
from collections import defaultdict

import shapely
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

from lit_core.contracts import AOI, EcologyGroup, EcologyResult, EcoregionOverlap
from lit_core.errors import CoverageError
from lit_core.geometry import equal_area_crs, polygonal, project
from lit_core.providers.ecoregions import Region, RegionSet


def analyze_ecology(region_set: RegionSet, aoi: AOI) -> EcologyResult:
    geometry = shape(aoi.geometry)
    crs = equal_area_crs(geometry)
    total = project(geometry, "EPSG:4326", crs).area
    window = box(*aoi.bbox)

    parts: dict[str, list[shapely.Geometry]] = defaultdict(list)
    info: dict[str, Region] = {}
    for region in region_set.regions:
        local = shapely.intersection(shapely.make_valid(region.geometry), window)
        overlap = polygonal(shapely.intersection(local, geometry))
        if not overlap.is_empty:
            parts[region.code].append(overlap)
            info[region.code] = region

    overlaps = []
    for code, pieces in parts.items():
        merged = unary_union(pieces)
        area = project(merged, "EPSG:4326", crs).area
        overlaps.append(
            EcoregionOverlap(
                system=region_set.system,
                code=code,
                name=info[code].name,
                hierarchy=info[code].hierarchy,
                area_ha=area / 10_000,
                percent=area / total * 100,
                geometry=json.loads(json.dumps(mapping(merged))),
            )
        )
    if not overlaps:
        raise CoverageError(f"No {region_set.system} region overlaps this area.")
    overlaps.sort(key=lambda o: (-o.area_ha, o.code))

    level = region_set.group_level
    totals: dict[str, float] = defaultdict(float)
    for overlap in overlaps:
        totals[overlap.hierarchy[level]] += overlap.area_ha
    groups = [
        EcologyGroup(level=level, name=name, area_ha=area, percent=area * 10_000 / total * 100)
        for name, area in sorted(totals.items(), key=lambda t: (-t[1], t[0]))
    ]

    unmapped = max(0.0, 100 - sum(o.percent for o in overlaps))
    warnings = []
    if unmapped > 0.05:
        warnings.append(f"{unmapped:.1f}% of this area has no mapped region.")
    return EcologyResult(
        system=region_set.system,
        groups=groups,
        regions=overlaps,
        unmapped_percent=unmapped,
        method=(
            "Region polygons were intersected with the area. Areas were measured in a Lambert "
            "azimuthal equal-area projection centered on the area."
        ),
        warnings=warnings,
    )
