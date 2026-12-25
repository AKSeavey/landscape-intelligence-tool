import json

import pytest
from fastapi.testclient import TestClient

from lit_api.main import create_app
from tests.conftest import SQUARE


@pytest.fixture
def api(engine, tmp_path):
    return TestClient(create_app(engine, tmp_path))


def test_profile_round_trip_and_exports(api):
    created = api.post("/api/profiles", json={"geometry": SQUARE, "name": "<b>Test</b>"})
    assert created.status_code == 200
    base = f"/api/profiles/{created.json()['id']}"
    assert api.get(base).json() == created.json()

    image = api.get(f"{base}/land-cover.png")
    corners = json.loads(image.headers["x-corners"])
    assert image.content.startswith(b"\x89PNG")
    assert corners[0][0] <= -106.65 and corners[0][1] >= 35.20

    assert api.get(f"{base}/land-cover-change.png").content.startswith(b"\x89PNG")
    earlier = api.get(f"{base}/land-cover.png", params={"year": 1985})
    assert earlier.content.startswith(b"\x89PNG") and earlier.headers["x-corners"]
    assert api.get(f"{base}/land-cover.png", params={"year": 1900}).status_code == 422
    for layer in ("elevation", "slope", "aspect", "hillshade", "low-slope"):
        assert api.get(f"{base}/terrain/{layer}.png").content.startswith(b"\x89PNG")
    assert api.get(f"{base}/terrain/other.png").status_code == 422
    for layer in ("ndvi", "ndmi", "ndwi", "true-color", "false-color"):
        assert api.get(f"{base}/vegetation/{layer}.png").content.startswith(b"\x89PNG")
    for layer in ("impervious", "built-type"):
        image = api.get(f"{base}/{layer}.png", params={"year": 1985})
        assert image.content.startswith(b"\x89PNG")
    for kind in (
        "json",
        "csv",
        "geojson",
        "html",
        "tif",
        "change-tif",
        "impervious-tif",
        "built-type-tif",
    ):
        response = api.get(f"{base}/export/{kind}")
        assert response.status_code == 200 and response.content
    assert "<b>Test" not in api.get(f"{base}/export/html").text
    assert api.get(f"{base}/export/exe").status_code == 404


def test_profile_without_change_has_no_change_files(api):
    created = api.post("/api/profiles", json={"geometry": SQUARE, "land_cover_year": 1985})
    base = f"/api/profiles/{created.json()['id']}"
    assert api.get(f"{base}/export/tif").status_code == 200
    assert api.get(f"{base}/export/change-tif").status_code == 404
    assert api.get(f"{base}/land-cover-change.png").status_code == 404


def test_upload(api):
    files = {"file": ("site.geojson", json.dumps(SQUARE))}
    response = api.post("/api/aoi/upload", files=files)
    assert response.status_code == 200 and response.json()["name"] == "site"
    assert api.post("/api/aoi/upload", files={"file": ("a.txt", "x")}).status_code == 422


def test_large_bodies_and_unknown_profiles_are_rejected(api):
    assert api.post("/api/aoi", content=b"x" * (2 * 1024 * 1024 + 1)).status_code == 413
    assert api.get("/api/profiles/0000000000000000").status_code == 404
    assert api.get("/api/profiles/..%2Fsecret").status_code == 404


def test_invalid_area_has_a_readable_message(api):
    response = api.post("/api/aoi", json={"geometry": {"type": "Point", "coordinates": [0, 0]}})
    assert response.status_code == 422 and isinstance(response.json()["detail"], str)
