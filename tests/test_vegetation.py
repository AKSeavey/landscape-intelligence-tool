import csv
import io
import json
from dataclasses import replace
from datetime import date

import httpx
import numpy as np
import pytest
from affine import Affine
from rasterio.io import MemoryFile

from lit_core import export
from lit_core.analysis import vegetation
from lit_core.analysis.land_cover import aoi_mask
from lit_core.analysis.vegetation import (
    COMPOSITES,
    INDICES,
    analyze_vegetation,
    composite,
    index_values,
)
from lit_core.contracts import ProfileRequest
from lit_core.errors import CoverageError, PolicyError, ProviderError
from lit_core.geometry import build_aoi
from lit_core.profile import latest_summer
from lit_core.providers import sentinel
from lit_core.providers.sentinel import BANDS, SentinelPixelProvider
from tests.conftest import SENTINEL_HOST, SQUARE, ranged, respond, sentinel_item, sentinel_tiff

AREA = build_aoi(SQUARE)
WINDOW = date(2026, 6, 1), date(2026, 8, 31), 20


def catalog(*items, half=()):
    """Serve these scenes. Scenes named in half are cloudy on their west side."""

    def handler(request):
        if request.url.host == SENTINEL_HOST:
            url = str(request.url)
            return ranged(request, sentinel_tiff(url, half=any(name in url for name in half)))
        if request.url.host == "earth-search.aws.element84.com":
            return httpx.Response(200, json={"features": list(items)})
        return respond(request)

    return handler


def load(client):
    provider = SentinelPixelProvider(client)
    scenes = provider.choose(AREA, *WINDOW)
    return provider.fetch(AREA, scenes, tuple(BANDS)), scenes


def test_indices_by_hand(make_client):
    image, scenes = load(make_client(catalog(sentinel_item())))
    # Stored 4000, 2000, 1700 and 3000 are reflectance 0.3, 0.1, 0.07 and 0.2.
    for name, expected in (("ndvi", 0.5), ("ndmi", 0.2), ("ndwi", -0.23 / 0.37)):
        assert np.nanmean(index_values(image, name)) == pytest.approx(expected, abs=1e-4)
    result = analyze_vegetation(image, AREA, scenes)
    assert result.observed == date(2026, 7, 4) and not result.warnings
    assert result.clear_percent == 100 and result.water_ha == 0
    assert {c.name for c in result.ndvi_classes if c.percent} == {"0.4 to 0.6: moderate"}
    assert sum(c.area_ha for c in result.ndvi_classes) == pytest.approx(AREA.area_ha, rel=0.01)


def test_clouds_are_left_out_and_reported(make_client):
    image, scenes = load(make_client(catalog(sentinel_item("CLOUDY"), half=["CLOUDY"])))
    result = analyze_vegetation(image, AREA, scenes)
    assert 20 < result.clear_percent < 80
    assert "pixels that have a value for that index" in " ".join(result.warnings)
    assert result.ndvi.median == pytest.approx(0.5, abs=1e-4)


def test_the_clearest_day_over_the_area_wins(make_client):
    items = [sentinel_item("CLOUDY", cloud=0), sentinel_item("CLEAR", "2026-06-20", cloud=9)]
    _, scenes = load(make_client(catalog(*items, half=["CLOUDY"])))
    assert [s.id for s in scenes] == ["CLEAR"]


def test_no_scene_and_no_clear_pixel(make_client):
    provider = SentinelPixelProvider(make_client(catalog()))
    with pytest.raises(CoverageError, match="at most 20% cloud"):
        provider.choose(AREA, *WINDOW)


def paid(item):
    item["properties"]["storage:requester_pays"] = True


def foreign(item):
    item["assets"]["scl"]["href"] = "https://sentinel-s2-l2a.s3.amazonaws.com/SCL.tif"


def incomplete(item):
    del item["assets"]["nir"]


@pytest.mark.parametrize(
    ("change", "error"),
    [(paid, PolicyError), (foreign, PolicyError), (incomplete, ProviderError)],
)
def test_paid_foreign_and_incomplete_scenes_are_refused(make_client, change, error):
    item = sentinel_item()
    change(item)
    with pytest.raises(error):
        load(make_client(catalog(item)))


def test_unavailable_files_are_an_error(make_client):
    def handler(request):
        if request.url.host == SENTINEL_HOST:
            return httpx.Response(404)
        return catalog(sentinel_item())(request)

    with pytest.raises(ProviderError, match="404"):
        load(make_client(handler))


def test_a_file_that_fails_partway_is_an_error(make_client):
    sent = []

    def handler(request):
        if request.url.host == SENTINEL_HOST and "B08" in str(request.url):
            sent.append(request)
            if len(sent) > 1:
                return httpx.Response(404)
        return catalog(sentinel_item())(request)

    with pytest.raises(ProviderError, match="404"):
        load(make_client(handler))


def test_only_the_area_is_downloaded(make_client):
    sent = []

    def handler(request):
        response = catalog(sentinel_item())(request)
        if request.url.host == SENTINEL_HOST:
            assert response.status_code == 206
            sent.append(request.headers["Range"])
        return response

    client = make_client(handler)
    load(client)
    first = len(sent)
    load(client)
    assert first and len(sent) == first  # the second run reads the cache


def test_large_areas_use_coarser_pixels(make_client, monkeypatch):
    monkeypatch.setattr(sentinel, "MAX_PIXELS", 20_000)
    image, scenes = load(make_client(catalog(sentinel_item())))
    assert image.transform.a == 40
    result = analyze_vegetation(image, AREA, scenes)
    assert result.ndvi.median == pytest.approx(0.5, abs=1e-3)
    assert "40 m pixels" in " ".join(result.warnings)


def test_composites_hide_nothing_but_gaps(make_client):
    image, _ = load(make_client(catalog(sentinel_item("CLOUDY"), half=["CLOUDY"])))
    for layer in COMPOSITES:
        made = composite(image, AREA, layer)
        assert made.shape[0] == 3 and (made > 0).any()
        assert ((made > 0).all(axis=0) == (made > 0).any(axis=0)).all()


@pytest.mark.parametrize(
    ("today", "latitude", "start", "end"),
    [
        (date(2026, 12, 25), 35, date(2026, 6, 1), date(2026, 8, 31)),
        (date(2026, 7, 10), 35, date(2026, 6, 1), date(2026, 7, 10)),
        (date(2026, 6, 10), 35, date(2025, 6, 1), date(2025, 8, 31)),
        (date(2026, 5, 1), -35, date(2025, 12, 1), date(2026, 2, 28)),
    ],
)
def test_latest_summer(today, latitude, start, end):
    assert latest_summer(today, latitude) == (start, end)


def test_vegetation_reaches_the_exports(engine):
    request = ProfileRequest(
        geometry=SQUARE,
        vegetation_dates="imagery",
        imagery_start=date(2026, 7, 1),
        imagery_end=date(2026, 7, 31),
    )
    profile = engine.characterize(request)
    assert profile.parameters.vegetation_start == date(2026, 7, 1)
    assert profile.vegetation.status == "ok"
    assert "Seen by Sentinel-2 on 2026-07-04" in export.to_html(profile)
    rows = [
        r
        for r in csv.DictReader(io.StringIO(export.to_csv(profile)))
        if r["module"] == "vegetation"
    ]
    assert {r["source_id"] for r in rows} == {"sentinel-2-c1-l2a"}
    for name in INDICES:
        image = engine.vegetation_image(profile.aoi, profile.vegetation.result.scenes, name)
        with MemoryFile(export.to_vegetation_geotiff(image, profile.aoi, name)) as memory:
            with memory.open() as dataset:
                values = dataset.read(1, masked=True)
                assert dataset.tags()["observed"] == "2026-07-04"
        assert values.mask.any() and -1 <= values.min() <= values.max() <= 1


def test_coarse_pixels_with_any_cloud_are_left_out(make_client, monkeypatch):
    fine = np.full((4, 4), 4, np.uint8)
    fine[0, 1] = 9  # one cloudy 20 m cell inside the first 40 m pixel
    provider = SentinelPixelProvider(make_client())
    monkeypatch.setattr(provider, "_read", lambda url, grid, how: fine)
    grid = sentinel.Grid(np.zeros((2, 2), np.float32), Affine(40, 0, 0, 0, -40, 0), "EPSG:32613")
    clear = provider._clear([sentinel.scene_files(sentinel_item())], grid)
    assert clear.tolist() == [[False, True], [True, True]]


def test_zero_ndwi_is_land():
    values = np.array([-0.1, 0, 0.1], np.float32)
    assert vegetation._codes(values, "ndwi").tolist() == [0, 0, 1]
    assert vegetation._codes(values, "ndmi").tolist() == [1, 2, 2]


def test_totals_match_the_map_when_one_index_is_undefined(make_client):
    image, scenes = load(make_client(catalog(sentinel_item())))
    dark = np.zeros(image.clear.shape, bool)
    dark[:, ::2] = True
    # No red or near infrared: NDVI is undefined, but NDWI says water.
    bands = {n: np.where(dark & (n in ("red", "nir")), 0, b) for n, b in image.bands.items()}
    image = replace(image, bands=bands)
    result = analyze_vegetation(image, AREA, scenes)
    mapped = (vegetation.vegetation_map(image, "ndwi").data == 1) & aoi_mask(image, AREA)
    assert result.water_ha == pytest.approx(mapped.sum() * image.transform.a**2 / 10_000)
    assert result.water_ha > 0


def test_every_catalog_page_is_read(make_client, monkeypatch):
    matched = 5
    pages = {
        None: [sentinel_item("WEST"), sentinel_item("EAST")],
        "2": [sentinel_item("SOUTH"), sentinel_item("OLD", "2026-06-20")],
        "3": [sentinel_item("OLDER", "2026-06-20")],
    }

    def handler(request):
        token = json.loads(request.content).get("next")
        following = {None: "2", "2": "3"}.get(token)
        links = [{"rel": "next", "body": {"next": following}}] if following else []
        body = {"features": pages[token], "links": links, "numberMatched": matched}
        return httpx.Response(200, json=body)

    provider = SentinelPixelProvider(make_client(handler))
    found = [i["id"] for i in provider._search(AREA, *WINDOW)]
    assert found == ["WEST", "EAST", "SOUTH", "OLD", "OLDER"]
    # A search that is cut short drops the day that may be incomplete.
    monkeypatch.setattr(sentinel, "MAX_PAGES", 2)
    assert [i["id"] for i in provider._search(AREA, *WINDOW)] == ["WEST", "EAST", "SOUTH"]
    # Reaching the limit with every scene in hand keeps them all.
    matched = 4
    provider = SentinelPixelProvider(make_client(handler))
    assert len(provider._search(AREA, WINDOW[0], WINDOW[1], 50)) == 4
