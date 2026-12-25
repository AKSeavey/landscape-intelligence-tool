import csv
import io
import json
from dataclasses import replace

import numpy as np
import pytest
from rasterio.io import MemoryFile

from lit_core import cli, export
from lit_core.analysis.impervious import analyze_built_type, analyze_impervious
from lit_core.analysis.land_cover import aoi_mask
from lit_core.contracts import ProfileRequest
from lit_core.errors import CoverageError
from lit_core.providers.nlcd import BUILT_TYPE_LEGEND, IMPERVIOUS_LEGEND, NODATA
from tests.conftest import SQUARE
from tests.test_change import AREA, raster


def percent_raster(rows, year, legend=IMPERVIOUS_LEGEND):
    return replace(raster(np.array(rows, np.uint8), year), legend=legend)


EARLY = [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 20, 21]]
LATE = [[100, 100, 0, 0], [0, 50, 0, 0], [0, 0, 0, NODATA]]


def test_averages_and_bands_by_hand():
    late, early = percent_raster(LATE, 2025), percent_raster(EARLY, 1985)
    result = analyze_impervious(iter([late, early]), AREA)
    assert result.years == [1985, 2025]
    for i, made in enumerate((early, late)):
        values = made.data[aoi_mask(made, AREA)]
        values = [int(v) for v in values if v != NODATA]
        assert result.average_percent[i] == pytest.approx(sum(values) / len(values))
        assert result.surface_ha[i] == pytest.approx(sum(values) / 100 * 0.09)
        for band, low, high in zip(
            result.bands, (0, 1, 21, 41, 61, 81), (0, 20, 40, 60, 80, 100), strict=True
        ):
            expected = sum(low <= v <= high for v in values)
            assert band.area_ha[i] == pytest.approx(expected * 0.09)
    assert np.sum([b.percent for b in result.bands], axis=0) == pytest.approx([100, 100])


def test_zero_is_data_and_nodata_is_not():
    bare = percent_raster(np.zeros((3, 4)), 2000)
    assert analyze_impervious([bare], AREA).average_percent == [0]
    with pytest.raises(CoverageError):
        analyze_impervious([percent_raster(np.full((3, 4), NODATA), 2000)], AREA)


def test_zero_is_transparent_on_the_map():
    made = percent_raster(LATE, 2025)
    png, _ = export.to_map_png(made, AREA, clear=(0,))
    with MemoryFile(png) as memory, memory.open() as dataset:
        rgba = dataset.read()
    assert set(np.unique(rgba[3])) == {0, 255}
    assert not (rgba[:, rgba[3] > 0] == np.array([[0xEE], [0xF0], [0xEC], [255]])).all(axis=0).any()


def test_impervious_reaches_the_report_and_csv(engine):
    profile = engine.characterize(ProfileRequest(geometry=SQUARE))
    result = profile.impervious.result
    assert result.years == [1985, 2024, 2025]
    assert result.average_percent == pytest.approx([25, 25, 25])
    assert export.to_html(profile).count("<svg") == 3
    rows = list(csv.DictReader(io.StringIO(export.to_csv(profile))))
    totals = [r for r in rows if r["module"] == "impervious" and r["category"] == "total"]
    assert {r["year"] for r in totals} == {"1985", "2024", "2025"}
    assert {r["source_id"] for r in totals} == {"annual-nlcd-impervious"}
    roads = [r for r in rows if r["module"] == "built_type"]
    both = {"annual-nlcd-impervious", "annual-nlcd-impervious-descriptor"}
    assert {frozenset(r["source_id"].split("; ")) for r in roads} == {frozenset(both)}
    assert {s.id for s in profile.built_type.sources} == both
    assert all(len(s.request_urls) == 3 for s in profile.built_type.sources)


def test_roads_and_other_surfaces_add_up_to_the_impervious_area():
    percent = percent_raster(LATE, 2025)
    kinds = [[1, 2, 0, 0], [0, 1, 0, 0], [0, 0, 0, NODATA]]
    result = analyze_built_type([(percent_raster(kinds, 2025, BUILT_TYPE_LEGEND), percent)], AREA)
    total = analyze_impervious([percent], AREA)
    assert [t.name for t in result.types] == ["Roads", "Other built surfaces"]
    inside = aoi_mask(percent, AREA)
    roads = sum(LATE[r][c] for r in range(3) for c in range(4) if inside[r, c] and kinds[r][c] == 1)
    assert result.types[0].area_ha == pytest.approx([roads / 100 * 0.09])
    assert sum(t.area_ha[0] for t in result.types) == pytest.approx(total.surface_ha[0])
    assert sum(t.percent[0] for t in result.types) == pytest.approx(total.average_percent[0])


def test_type_and_percentage_must_be_the_same_year():
    with pytest.raises(ValueError):
        pair = percent_raster(LATE, 2024, BUILT_TYPE_LEGEND), percent_raster(LATE, 2025)
        analyze_built_type([pair], AREA)


def test_cli_finishes_when_the_requested_year_has_no_map(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "LandscapeEngine", lambda: engine)
    boundary = tmp_path / "area.geojson"
    boundary.write_text(json.dumps(SQUARE))
    out = tmp_path / "out"
    args = ["lit", "--aoi", str(boundary), "--year", "1950", "--out", str(out)]
    monkeypatch.setattr("sys.argv", args)
    assert cli.main() == 0
    assert (out / "profile.json").exists()
    assert not (out / "impervious.tif").exists()
