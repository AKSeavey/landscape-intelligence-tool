import csv
import io

import httpx
import numpy as np
import pytest

from lit_core import export
from lit_core.analysis.series import analyze_series
from lit_core.contracts import ProfileRequest
from lit_core.errors import CoverageError
from lit_core.profile import LandscapeEngine
from lit_core.providers.nlcd import NODATA
from tests.conftest import SQUARE, geotiff, respond
from tests.test_change import AFTER, AREA, BEFORE, raster


def test_each_year_is_counted_by_hand():
    result = analyze_series(iter([raster(AFTER, 2025), raster(BEFORE, 1985)]), AREA)
    assert result.years == [1985, 2025]
    groups = {g.name: g for g in result.groups}
    assert groups["Developed"].area_ha == pytest.approx([0.09, 0.36])
    assert groups["Developed"].percent == pytest.approx([100 / 11, 400 / 11])
    assert groups["Forest"].area_ha == pytest.approx([0.09, 0.09])
    for level in (result.groups, result.classes):
        assert np.sum([i.percent for i in level], axis=0) == pytest.approx([100, 100])


def test_years_without_data_are_left_out():
    empty = raster(np.full((3, 4), NODATA), 2000)
    assert analyze_series([raster(BEFORE, 1985), empty], AREA).years == [1985]
    with pytest.raises(CoverageError):
        analyze_series([empty], AREA)


def test_series_reaches_the_report_and_csv(engine):
    profile = engine.characterize(ProfileRequest(geometry=SQUARE))
    assert profile.land_cover_series.result.years == [1985, 2024, 2025]
    assert "<polygon" in export.to_html(profile)
    rows = list(csv.DictReader(io.StringIO(export.to_csv(profile))))
    years = {r["year"] for r in rows if r["module"] == "land_cover_series"}
    assert years == {"1985", "2024", "2025"}


def service(years, broken):
    def handler(request):
        params = request.url.params
        if request.url.host != "www.mrlc.gov":
            return respond(request)
        if params["request"] == "DescribeCoverage":
            text = "".join(f"<gml:timePosition>{y}-01-01T</gml:timePosition>" for y in years)
            return httpx.Response(200, text=text)
        if int(params["time"][:4]) in broken:
            return httpx.Response(404)
        return (
            respond(request)
            if "Impervious" in params["coverage"]
            else httpx.Response(200, content=geotiff(params))
        )

    return handler


def test_a_missing_year_is_reported(make_client):
    years = range(1985, 2026)
    partial = LandscapeEngine(make_client(service(years, {2001})))
    result = partial.characterize(ProfileRequest(geometry=SQUARE)).land_cover_series.result
    assert len(result.years) == 40 and "2001" in " ".join(result.warnings)


def test_an_outage_stops_the_series_early(make_client):
    years = range(1985, 2026)
    requested = []
    handler = service(years, set(range(1986, 2025)))

    def counting(request):
        requested.append(request)
        return handler(request)

    profile = LandscapeEngine(make_client(counting)).characterize(ProfileRequest(geometry=SQUARE))
    assert profile.land_cover_series.status == "error"
    assert profile.land_cover.status == "ok"
    assert profile.impervious.status == profile.built_type.status == "error"
    for layer in ("Land-Cover", "Fractional", "Descriptor"):
        assert len([r for r in requested if layer in r.url.params.get("coverage", "")]) < 15
