"""Runs against the real public services: pytest -m network"""

import pytest

from lit_core.contracts import ProfileRequest
from lit_core.demo import DEMO_AREAS
from lit_core.http import DataClient
from lit_core.profile import LandscapeEngine

pytestmark = pytest.mark.network


def test_middle_rio_grande(tmp_path):
    area = DEMO_AREAS["middle-rio-grande"]
    engine = LandscapeEngine(DataClient(tmp_path))
    request = ProfileRequest(geometry=area["geometry"], land_cover_year=2024)
    profile = engine.characterize(request)
    cover = profile.land_cover.result
    assert cover.coverage_percent == 100
    assert {11, 23, 42, 52, 95} <= {c.code for c in cover.classes}
    assert {r.code for r in profile.ecoregions.result.regions} >= {"22g", "22m"}
    assert len(profile.biomes.result.regions) == 2
    assert profile.sentinel2.status == profile.landsat.status == "ok"
