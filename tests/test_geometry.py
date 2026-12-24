import math

import pytest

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
