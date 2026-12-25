"""Runs against the real public services: pytest -m network"""

from datetime import date

import pytest
from rasterio.io import MemoryFile
from rasterio.transform import array_bounds

from lit_core.analysis.change import change_codes
from lit_core.analysis.terrain import analyze_terrain
from lit_core.analysis.vegetation import analyze_vegetation
from lit_core.contracts import ProfileRequest
from lit_core.demo import DEMO_AREAS
from lit_core.geometry import build_aoi
from lit_core.http import DataClient
from lit_core.profile import LandscapeEngine
from lit_core.providers.elevation import ElevationProvider
from lit_core.providers.nlcd import AnnualNLCDProvider, ImperviousProvider
from lit_core.providers.sentinel import BANDS, SentinelPixelProvider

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


@pytest.mark.network
def test_change_matches_the_official_usgs_product():
    client = DataClient()
    provider = AnnualNLCDProvider(client)
    aoi = build_aoi(DEMO_AREAS["corrales-bosque"]["geometry"])
    before, after = provider.fetch(aoi, 2024), provider.fetch(aoi, 2025)
    workspace = "mrlc_Land-Cover-Change-Native_conus_year_data"
    height, width = after.data.shape
    left, bottom, right, top = array_bounds(height, width, after.transform)
    fetched = client.get(
        f"https://www.mrlc.gov/geoserver/{workspace}/wcs",
        {
            "service": "WCS",
            "version": "1.0.0",
            "request": "GetCoverage",
            "coverage": f"{workspace}:Land-Cover-Change-Native_conus_year_data",
            "crs": after.crs,
            "bbox": f"{left},{bottom},{right},{top}",
            "width": width,
            "height": height,
            "time": "2025-01-01T00:00:00.000Z",
            "format": "GeoTIFF",
        },
    )
    with MemoryFile(fetched.content) as memory, memory.open() as dataset:
        official = dataset.read(1)
    ours = change_codes(before, after, aoi)
    inside = ours != 0
    assert (ours[inside] > 99).any()
    assert (ours[inside] == official[inside]).all()


@pytest.mark.parametrize("year", [1985, 2025])
def test_impervious_values_agree_with_developed_classes(year):
    """USGS defines each developed class by a range of impervious cover."""
    client = DataClient()
    aoi = build_aoi(DEMO_AREAS["corrales-bosque"]["geometry"])
    cover = AnnualNLCDProvider(client).fetch(aoi, year).data
    percent = ImperviousProvider(client).fetch(aoi, year).data
    ranges = {21: (1, 19), 22: (20, 49), 23: (50, 79), 24: (80, 100)}
    for code, (low, high) in ranges.items():
        assert ((cover == code) == ((percent >= low) & (percent <= high))).all()


def test_live_vegetation():
    aoi = build_aoi(DEMO_AREAS["corrales-bosque"]["geometry"])
    provider = SentinelPixelProvider(DataClient())
    scenes = provider.choose(aoi, date(2026, 6, 1), date(2026, 8, 31), 20)
    image = provider.fetch(aoi, scenes, tuple(BANDS))
    result = analyze_vegetation(image, aoi, scenes)
    assert result.clear_percent > 90
    assert 0.1 < result.ndvi.median < 0.4 < result.ndvi.p90 < 0.9


def test_live_terrain():
    aoi = build_aoi(DEMO_AREAS["corrales-bosque"]["geometry"])
    raster = ElevationProvider(DataClient()).fetch(aoi)
    result = analyze_terrain(raster, aoi, 5)
    assert result.pixel_size_m == 10 and result.coverage_percent == 100
    assert 1500 < result.elevation_m.min < result.elevation_m.max < 1700
    assert result.low_slope.percent > 80
