import csv
import io

import numpy as np
import pytest
from affine import Affine
from rasterio.io import MemoryFile
from shapely.geometry import box, mapping

from lit_core import export
from lit_core.analysis.change import analyze_change, change_codes, changed_to
from lit_core.catalog import ANNUAL_NLCD
from lit_core.contracts import ProfileRequest
from lit_core.errors import LITError
from lit_core.geometry import build_aoi, project
from lit_core.providers.base import CategoricalRaster
from lit_core.providers.nlcd import CRS, LEGEND, NODATA
from tests.conftest import SQUARE

X, Y = -900_000, 1_400_000


def raster(rows, year):
    data = np.array(rows, np.uint8)
    system = "Annual NLCD"
    transform = Affine(30, 0, X, 0, -30, Y)
    return CategoricalRaster(data, transform, CRS, NODATA, LEGEND, system, year, ANNUAL_NLCD)


def aoi_for(rows, cols):
    outline = box(X - 5, Y - rows * 30 - 5, X + cols * 30 + 5, Y + 5)
    return build_aoi(mapping(project(outline, CRS, "EPSG:4326")))


BEFORE = [[52, 52, 52, 21], [82, 82, 71, NODATA], [11, 52, 71, 42]]
AFTER = [[22, 23, 52, 22], [82, 24, 52, 42], [11, 71, 71, NODATA]]
AREA = aoi_for(3, 4)


def test_change_is_counted_by_hand():
    result = analyze_change(raster(BEFORE, 1985), raster(AFTER, 2025), AREA)
    assert result.compared_pixels == 10
    assert result.classes.changed_pixels == 6
    assert result.groups.changed_pixels == 5  # 21 to 22 stays within Developed
    assert result.groups.changed_percent == pytest.approx(50)

    developed = next(i for i in result.groups.items if i.name == "Developed")
    pixel = 0.09
    assert developed.start_ha == pytest.approx(1 * pixel)
    assert developed.end_ha == pytest.approx(4 * pixel)
    assert developed.gain_ha == pytest.approx(3 * pixel)
    assert developed.loss_ha == 0
    top = result.groups.transitions[0]
    assert (top.from_name, top.to_name, top.pixels) == ("Shrubland", "Developed", 2)


@pytest.mark.parametrize("name", ["groups", "classes"])
def test_change_totals_balance(name):
    result = analyze_change(raster(BEFORE, 1985), raster(AFTER, 2025), AREA)
    level = getattr(result, name)
    assert sum(i.start_ha for i in level.items) == pytest.approx(result.compared_area_ha)
    assert sum(i.end_ha for i in level.items) == pytest.approx(result.compared_area_ha)
    assert sum(i.net_ha for i in level.items) == pytest.approx(0)
    for i in level.items:
        assert i.net_ha == pytest.approx(i.gain_ha - i.loss_ha)
    assert sum(t.area_ha for t in level.transitions) == pytest.approx(level.changed_area_ha)


def test_warnings_cover_short_spans_and_shrub_grass_swaps():
    text = " ".join(analyze_change(raster(BEFORE, 2023), raster(AFTER, 2025), AREA).warnings)
    assert "only 2 apart" in text
    assert "33% of the changed area switched between shrub and grass" in text
    assert "lacks data for one or both years" in text
    steady = analyze_change(raster(BEFORE, 1985), raster(BEFORE, 2025), AREA)
    assert not steady.classes.transitions
    assert "shrub and grass" not in " ".join(steady.warnings)


def test_change_rasters_use_usgs_coding_and_clip():
    before, after = raster(BEFORE, 1985), raster(AFTER, 2025)
    assert change_codes(before, after, AREA).tolist() == [
        [5222, 5223, 52, 2122],
        [82, 8224, 7152, 0],
        [11, 5271, 71, 0],
    ]
    shown = changed_to(before, after, AREA).data
    assert shown.tolist()[0] == [22, 23, NODATA, 22]
    assert not change_codes(before, after, aoi_for(3, 2))[:, 2:].any()
    with MemoryFile(export.to_change_geotiff(before, after, AREA)) as file, file.open() as src:
        assert (src.dtypes[0], src.nodata, src.crs.to_epsg()) == ("uint16", 0, 5070)
        assert src.tags()["start_year"] == "1985"
        assert src.read(1).max() == 8224


def test_different_grids_are_never_compared():
    with pytest.raises(ValueError):
        analyze_change(raster(BEFORE, 1985), raster([[52]], 2025), AREA)


def test_comparison_years(engine):
    def years(**options):
        p = engine.resolve_parameters(ProfileRequest(geometry=SQUARE, **options), build_aoi(SQUARE))
        return p.compare_year, p.land_cover_year

    assert years() == (1985, 2025)
    assert years(compare_year=2024) == (2024, 2025)
    assert years(land_cover_year=1985) == (None, 1985)
    for compare in (2025, 2026):
        with pytest.raises(LITError, match="before"):
            years(compare_year=compare)


def test_profile_reports_change_with_both_years(engine):
    profile = engine.characterize(ProfileRequest(geometry=SQUARE))
    source = profile.land_cover_change.sources[0]
    assert source.vintage == "1985 and 2025"
    assert len(source.request_urls) == 2
    html = export.to_html(profile)
    assert html.index("not as proof of change") < html.index("moved to a different broad group")
    rows = list(csv.DictReader(io.StringIO(export.to_csv(profile))))
    change = [r for r in rows if r["module"] == "land_cover_change"]
    assert {"group_start", "group_net", "class_end"} <= {r["category"] for r in change}
    assert {r["source_vintage"] for r in change} == {"1985 and 2025"}

    first = engine.characterize(ProfileRequest(geometry=SQUARE, land_cover_year=1985))
    assert first.land_cover.status == "ok"
    assert first.land_cover_change.status == "unavailable"
