import json
from datetime import date

import httpx
import numpy as np
import pytest
from rasterio.io import MemoryFile

from lit_core import export
from lit_core.cli import main
from lit_core.contracts import ProfileRequest
from lit_core.errors import LITError, PolicyError, ProviderError
from lit_core.geometry import build_aoi
from lit_core.http import ATTEMPTS
from lit_core.profile import LandscapeEngine
from lit_core.providers.nlcd import AnnualNLCDProvider, snapped_window
from tests.conftest import SQUARE, _box, geotiff, respond

REQUEST = ProfileRequest(geometry=SQUARE, name="Test", imagery_end=date(2026, 1, 31))


def test_paid_and_unknown_hosts_are_blocked(make_client):
    client = make_client()
    for url in (
        "https://usgs-landcover.s3.us-west-2.amazonaws.com/x.tif",
        "http://www.mrlc.gov/geoserver",
        "https://example.org/",
    ):
        with pytest.raises(PolicyError):
            client.get(url, {})


def test_retries_are_bounded(make_client):
    calls = []

    def fail(request):
        calls.append(request)
        return httpx.Response(503)

    with pytest.raises(ProviderError):
        make_client(fail).get("https://www.mrlc.gov/x", {})
    assert len(calls) == ATTEMPTS


def test_responses_are_cached(make_client):
    calls = []

    def once(request):
        calls.append(request)
        return httpx.Response(200, content=b"x")

    client = make_client(once)
    first, second = (client.get("https://www.mrlc.gov/x", {"a": 1}) for _ in range(2))
    assert first == second and len(calls) == 1


def test_window_stays_on_the_native_grid():
    x0, y0, x1, y1 = snapped_window((-973700, 1400001, -973600, 1400100))
    assert x0 <= -973700 and y0 <= 1400001 and x1 >= -973600 and y1 >= 1400100
    assert all((x + 2415585) % 30 == 0 for x in (x0, x1))
    assert all((3314805 - y) % 30 == 0 for y in (y0, y1))


@pytest.mark.parametrize("fill", [99, 7])
def test_unknown_class_codes_fail_validation(make_client, fill):
    def odd(request):
        if request.url.params["request"] == "GetCoverage":
            return httpx.Response(200, content=geotiff(request.url.params, fill))
        return respond(request)

    with pytest.raises(ProviderError):
        AnnualNLCDProvider(make_client(odd)).fetch(build_aoi(SQUARE), 2025)


def test_profile_statistics(engine):
    profile = engine.characterize(REQUEST)
    cover = profile.land_cover.result
    assert profile.parameters.land_cover_year == cover.year == 2025
    assert {c.code for c in cover.classes} == {42, 52}
    assert sum(c.percent for c in cover.classes) == pytest.approx(100)
    assert cover.mapped_area_ha == pytest.approx(profile.aoi.area_ha, rel=0.005)
    assert cover.classes[0].area_ha == pytest.approx(cover.classes[0].pixels * 0.09)

    halves = [r.percent for r in profile.biomes.result.regions]
    assert halves == pytest.approx([50, 50], abs=0.01)
    epa = profile.ecoregions.result.regions[0]
    assert epa.percent == pytest.approx(100)
    assert epa.hierarchy["Level IV"] == "22g Test Floodplain"
    scene = profile.sentinel2.result.scenes[0]
    assert scene.aoi_coverage_percent == pytest.approx(50, abs=0.01)
    assert all(o.sources for _, _, o in export.outcomes(profile))
    assert engine.characterize(REQUEST).id == profile.id


def test_nodata_is_excluded_and_reported(make_client):
    def half_empty(request):
        if request.url.params.get("request") != "GetCoverage":
            return respond(request)
        with MemoryFile(geotiff(request.url.params)) as memory, memory.open() as source:
            data, profile = source.read(1), source.profile
        data[data == 42] = 250
        with MemoryFile() as memory:
            with memory.open(**profile) as target:
                target.write(data, 1)
            return httpx.Response(200, content=bytes(memory.getbuffer()))

    cover = LandscapeEngine(make_client(half_empty)).characterize(REQUEST).land_cover.result
    assert [(c.code, c.percent) for c in cover.classes] == [(52, 100)]
    assert 40 < cover.coverage_percent < 60 and cover.warnings


def test_one_failing_service_does_not_block_the_rest(make_client):
    def no_epa(request):
        return httpx.Response(500) if request.url.host == "geodata.epa.gov" else respond(request)

    profile = LandscapeEngine(make_client(no_epa)).characterize(REQUEST)
    assert profile.ecoregions.status == "error" and profile.ecoregions.message
    assert profile.land_cover.status == profile.biomes.status == "ok"
    assert "Not available" in export.to_html(profile)


def test_outside_nlcd_coverage_is_unavailable(engine):
    profile = engine.characterize(ProfileRequest(geometry=_box(10, 50, 10.05, 50.05)))
    assert profile.land_cover.status == "unavailable"


def test_missing_year_is_unavailable(engine):
    request = REQUEST.model_copy(update={"land_cover_year": 1950})
    assert engine.characterize(request).land_cover.status == "unavailable"


@pytest.mark.parametrize("start", [date(2026, 2, 1), date(2020, 1, 1)])
def test_bad_date_ranges_are_rejected(engine, start):
    with pytest.raises(LITError):
        engine.characterize(REQUEST.model_copy(update={"imagery_start": start}))


def test_geotiff_export_matches_statistics(engine):
    profile = engine.characterize(REQUEST)
    raster = engine.land_cover_raster(profile.aoi, 2025)
    with MemoryFile(export.to_geotiff(raster, profile.aoi)) as memory, memory.open() as dataset:
        data = dataset.read(1)
        assert dataset.crs.to_epsg() == 5070 and dataset.nodata == 250
        assert dataset.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
    for c in profile.land_cover.result.classes:
        assert np.count_nonzero(data == c.code) == c.pixels


def test_csv_escapes_formulas(engine):
    request = REQUEST.model_copy(update={"name": "=HYPERLINK(1)"})
    assert ",'=HYPERLINK(1)," in export.to_csv(engine.characterize(request))


def test_parent_levels_are_totalled(make_client):
    def one_biome(request):
        response = respond(request)
        if request.url.host != "data-gis.unep-wcmc.org":
            return response
        features = response.json()["features"]
        for feature in features:
            feature["properties"]["biome_name"] = "Shared biome"
        return httpx.Response(200, json={"features": features})

    profile = LandscapeEngine(make_client(one_biome)).characterize(REQUEST)
    biomes = profile.biomes.result
    assert len(biomes.regions) == 2
    assert [(g.level, g.name) for g in biomes.groups] == [("Biome", "Shared biome")]
    assert biomes.groups[0].percent == pytest.approx(100)
    assert profile.ecoregions.result.groups[0].name == "22 Test Plateau"


def test_earlier_repair_is_recorded_in_the_profile(engine):
    profile = engine.characterize(REQUEST.model_copy(update={"boundary_repaired": True}))
    assert profile.aoi.warnings and profile.aoi.warnings[0] in export.to_html(profile)
    assert profile.id != engine.characterize(REQUEST).id


def test_cli_removes_a_stale_raster(engine, tmp_path, monkeypatch):
    aoi, out = tmp_path / "far.geojson", tmp_path / "out"
    aoi.write_text(json.dumps(_box(10, 50, 10.05, 50.05)))
    out.mkdir()
    (out / "land_cover.tif").write_bytes(b"old")
    monkeypatch.setattr("lit_core.cli.LandscapeEngine", lambda: engine)
    monkeypatch.setattr("sys.argv", ["lit", "--aoi", str(aoi), "--out", str(out)])
    assert main() == 0
    assert (out / "profile.json").exists() and not (out / "land_cover.tif").exists()
