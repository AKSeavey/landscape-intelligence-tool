"""Synthetic inputs for unit tests. These are not environmental observations."""

import json

import httpx
import numpy as np
import pytest
from affine import Affine
from rasterio.io import MemoryFile

from lit_core.http import DataClient
from lit_core.profile import LandscapeEngine

SQUARE = {
    "type": "Polygon",
    "coordinates": [
        [[-106.65, 35.15], [-106.60, 35.15], [-106.60, 35.20], [-106.65, 35.20], [-106.65, 35.15]]
    ],
}


def _box(w, s, e, n):
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def geotiff(params, fill=None):
    x0, y0, x1, y1 = map(float, params["bbox"].split(","))
    width, height = int(params["width"]), int(params["height"])
    data = np.full((height, width), 52, np.uint8)
    data[:, : width // 2] = 42
    if fill is not None:
        data[:] = fill
    options = {"driver": "GTiff", "width": width, "height": height, "count": 1, "dtype": "uint8"}
    with MemoryFile() as memory:
        transform = Affine(30, 0, x0, 0, -30, y1)
        with memory.open(**options, crs="EPSG:5070", transform=transform) as dataset:
            dataset.write(data, 1)
        return bytes(memory.getbuffer())


def elevation_tiff(params):
    """A plane rising 1 m for every 10 m east."""
    x0, y0, x1, y1 = map(float, params["bbox"].split(","))
    width, height = map(int, params["size"].split(","))
    x = x0 + (np.arange(width) + 0.5) * (x1 - x0) / width
    data = np.tile(1500 + (x - 350_000) / 10, (height, 1)).astype(np.float32)
    options = {"driver": "GTiff", "width": width, "height": height, "count": 1, "dtype": "float32"}
    with MemoryFile() as memory:
        transform = Affine((x1 - x0) / width, 0, x0, 0, (y0 - y1) / height, y1)
        crs = f"EPSG:{params['imageSR']}"
        with memory.open(**options, crs=crs, transform=transform) as dataset:
            dataset.write(data, 1)
        return bytes(memory.getbuffer())


def _feature(geometry, **properties):
    return {"type": "Feature", "geometry": geometry, "properties": properties}


RESOLVE_REGIONS = [
    _feature(
        _box(-107, 35, -106.625, 36),
        eco_id=1,
        eco_name="West region",
        biome_num=13,
        biome_name="Biome A",
        realm="Nearctic",
    ),
    _feature(
        _box(-106.625, 35, -106, 36),
        eco_id=2,
        eco_name="East region",
        biome_num=5,
        biome_name="Biome B",
        realm="Nearctic",
    ),
]
EPA_REGIONS = [
    _feature(
        _box(-107, 35, -106, 36),
        US_L4CODE="22g",
        US_L4NAME="Test Floodplain",
        US_L3CODE="22",
        US_L3NAME="Test Plateau",
        NA_L2CODE="10.1",
        NA_L2NAME="COLD DESERTS",
        NA_L1CODE="10",
        NA_L1NAME="NORTH AMERICAN DESERTS",
    )
]


def respond(request: httpx.Request) -> httpx.Response:
    host, params = request.url.host, request.url.params
    if host == "www.mrlc.gov":
        if params["request"] == "DescribeCoverage":
            times = "".join(
                f"<gml:timePosition>{y}-01-01T00:00:00.000Z</gml:timePosition>"
                for y in (1985, 2024, 2025)
            )
            return httpx.Response(200, text=times)
        fills = {"Fractional-Impervious": 25, "Impervious-Descriptor": 1}
        fill = next((v for k, v in fills.items() if k in params["coverage"]), None)
        return httpx.Response(200, content=geotiff(params, fill))
    if host == "data-gis.unep-wcmc.org":
        return httpx.Response(200, json={"features": RESOLVE_REGIONS})
    if host == "geodata.epa.gov":
        return httpx.Response(200, json={"features": EPA_REGIONS})
    if host == "elevation.nationalmap.gov":
        if request.url.path.endswith("/query"):
            tile = {"pubdate": 20240416, "StartDate": 19510101, "EndDate": "20190606"}
            return httpx.Response(200, json={"features": [{"attributes": tile}]})
        return httpx.Response(200, content=elevation_tiff(params))
    body = json.loads(request.content)
    scene = {
        "id": "scene-1",
        "collection": body["collections"][0],
        "geometry": _box(-107, 35, -106.625, 36),
        "properties": {
            "datetime": "2026-01-02T17:00:00Z",
            "eo:cloud_cover": 3.5,
            "platform": "test",
        },
        "links": [{"rel": "self", "href": "https://example.org/scene-1"}],
        "assets": {},
    }
    return httpx.Response(200, json={"features": [scene]})


@pytest.fixture
def make_client(tmp_path):
    def make(handler=respond, **options):
        transport = httpx.MockTransport(handler)
        return DataClient(tmp_path / "cache", transport=transport, backoff_seconds=0, **options)

    return make


@pytest.fixture
def engine(make_client):
    return LandscapeEngine(make_client())
