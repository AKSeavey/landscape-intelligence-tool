import math

import pytest
import shapely
from shapely.geometry import mapping

from lit_core.errors import InvalidAOIError
from lit_core.geometry import build_aoi, parse_kml, parse_upload
from tests.conftest import SQUARE, _box

KML = b"""<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Placemark><Polygon>
<outerBoundaryIs><LinearRing><coordinates>-106.65,35.15,0 -106.60,35.15,0 -106.60,35.20,0
-106.65,35.20,0 -106.65,35.15,0</coordinates></LinearRing></outerBoundaryIs>
<innerBoundaryIs><LinearRing><coordinates>-106.63,35.17 -106.62,35.17 -106.62,35.18
-106.63,35.18 -106.63,35.17</coordinates></LinearRing></innerBoundaryIs>
</Polygon></Placemark></kml>"""


def test_area_matches_closed_form_on_authalic_scale():
    def q(degrees):
        e2 = 0.00669437999014
        e, s = math.sqrt(e2), math.sin(math.radians(degrees))
        return (1 - e2) * (s / (1 - e2 * s * s) + math.atanh(e * s) / e)

    exact = 6378137.0**2 / 2 * math.radians(0.05) * (q(35.20) - q(35.15)) / 10_000
    # The polygon's edges are geodesics rather than parallels, hence the small tolerance.
    assert build_aoi(SQUARE).area_ha == pytest.approx(exact, rel=1e-4)


def test_ring_direction_does_not_change_the_result():
    flipped = {"type": "Polygon", "coordinates": [SQUARE["coordinates"][0][::-1]]}
    assert build_aoi(flipped) == build_aoi(SQUARE)


def test_self_intersection_is_repaired_with_a_warning():
    bowtie = [[-106.65, 35.15], [-106.60, 35.20], [-106.60, 35.15], [-106.65, 35.20]]
    aoi = build_aoi({"type": "Polygon", "coordinates": [[*bowtie, bowtie[0]]]})
    assert aoi.warnings
    assert aoi.area_ha == pytest.approx(build_aoi(SQUARE).area_ha / 2, rel=1e-3)


@pytest.mark.parametrize(
    "geometry",
    [
        {"type": "Point", "coordinates": [-106, 35]},
        {"type": "Polygon", "coordinates": []},
        {"type": "Polygon", "coordinates": [[["a", "b"]]]},
        {"nonsense": True},
        _box(-200, 35, -199, 36),
        _box(-110, 30, -100, 40),
        _box(-106.65, 35.15, -106.65001, 35.15001),
    ],
)
def test_bad_areas_are_rejected(geometry):
    with pytest.raises(InvalidAOIError):
        build_aoi(geometry)


def test_kml_keeps_holes():
    aoi = build_aoi(parse_kml(KML))
    hole = build_aoi(_box(-106.63, 35.17, -106.62, 35.18))
    assert aoi.area_ha == pytest.approx(build_aoi(SQUARE).area_ha - hole.area_ha, rel=1e-6)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("a.kml", b"<kml/>"),
        ("a.kml", b"not xml"),
        ("a.kml", b'<!DOCTYPE k [<!ENTITY a "b">]><kml>&a;</kml>'),
        ("a.geojson", b"{"),
        ("a.shp", b""),
    ],
)
def test_bad_uploads_are_rejected(name, content):
    with pytest.raises(InvalidAOIError):
        parse_upload(name, content)


def test_markers_beside_a_boundary_are_ignored():
    marker = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-106.6, 35.1]}}
    boundary = {"type": "Feature", "geometry": SQUARE}
    mixed = {"type": "FeatureCollection", "features": [marker, boundary]}
    assert build_aoi(mixed) == build_aoi(SQUARE)
    with pytest.raises(InvalidAOIError):
        build_aoi({"type": "FeatureCollection", "features": [marker]})


def test_outlines_with_extreme_crossings_are_rejected_before_repair():
    n = 9_001
    turns = [2 * math.pi * (n // 2) * i / n for i in range(n)]
    ring = [[-106 + 0.1 * math.cos(t), 35 + 0.1 * math.sin(t)] for t in turns]
    with pytest.raises(InvalidAOIError, match="too many times"):
        build_aoi({"type": "Polygon", "coordinates": [[*ring, ring[0]]]})


def test_detailed_simple_outline_is_accepted():
    turns = [2 * math.pi * i / 9_000 for i in range(9_000)]
    ring = [[-106 + 0.1 * math.cos(t), 35 + 0.1 * math.sin(t)] for t in turns]
    assert not build_aoi({"type": "Polygon", "coordinates": [[*ring, ring[0]]]}).warnings


def test_polygons_inside_collections_are_kept():
    def box(w):
        return mapping(shapely.box(w, 35, w + 0.01, 35.01))

    point = {"type": "Point", "coordinates": [-106.6, 35.1]}
    group = {"type": "GeometryCollection", "geometries": [point, box(-106.5)]}
    features = [{"type": "Feature", "geometry": g} for g in (box(-106.6), group)]
    aoi = build_aoi({"type": "FeatureCollection", "features": features})
    assert len(aoi.geometry["coordinates"]) == 2
    assert build_aoi(group).area_ha == pytest.approx(aoi.area_ha / 2, rel=1e-6)


@pytest.mark.parametrize("triangles", [False, True])
def test_adjacent_parcels_are_merged(triangles):
    n = 34 if triangles else 44
    x, y = [-106.6 + i * 0.001 for i in range(n + 1)], [35 + i * 0.001 for i in range(n + 1)]
    parcels = []
    for i in range(n):
        for j in range(n):
            a, b = (x[i], y[j]), (x[i + 1], y[j])
            c, d = (x[i + 1], y[j + 1]), (x[i], y[j + 1])
            rings = [[a, b, c, a], [a, c, d, a]] if triangles else [[a, b, c, d, a]]
            parcels += [[r] for r in rings]
    as_features = [
        {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": p}} for p in parcels
    ]
    whole = build_aoi(mapping(shapely.box(x[0], y[0], x[-1], y[-1])))
    for data in (
        {"type": "MultiPolygon", "coordinates": parcels},
        {"type": "FeatureCollection", "features": as_features},
    ):
        aoi = build_aoi(data)
        assert aoi.area_ha == pytest.approx(whole.area_ha, rel=1e-5)
        assert not aoi.warnings


@pytest.mark.parametrize(
    "data",
    [
        {"type": ["Polygon"], "coordinates": []},
        {"type": {"a": 1}},
        {"coordinates": []},
        {"type": "GeometryCollection", "geometries": 5},
        {"type": "FeatureCollection", "features": {"type": "Feature"}},
        {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None}, 3]},
        {"type": "Feature", "geometry": None},
        {"type": "Polygon", "coordinates": 7},
        {"type": "Polygon", "coordinates": []},
        {"type": "Polygon"},
        {"type": "Polygon", "coordinates": [[[0, 0], [1, math.nan], [1, 1], [0, 0]]]},
    ],
)
def test_malformed_geojson_is_a_validation_error(data):
    with pytest.raises(InvalidAOIError):
        build_aoi(data)


def test_vertex_limit_also_applies_after_merging():
    n, step = 52, 0.001
    size = n * step
    bars = []
    for i in range(n):
        a = i * step
        bars.append(mapping(shapely.box(-106.6 + a, 35, -106.6 + a + step / 2, 35 + size)))
        bars.append(mapping(shapely.box(-106.6, 35 + a, -106.6 + size, 35 + a + step / 2)))
    with pytest.raises(InvalidAOIError, match="vertices"):
        build_aoi({"type": "GeometryCollection", "geometries": bars})
