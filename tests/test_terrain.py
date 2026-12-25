import csv
import io
import math

import httpx
import numpy as np
import pytest
from affine import Affine
from rasterio.io import MemoryFile
from shapely.geometry import box, mapping

from lit_core import export
from lit_core.analysis.terrain import (
    MAP_LAYERS,
    MAX_BANDS,
    NODATA,
    Terrain,
    analyze_terrain,
    terrain_map,
)
from lit_core.catalog import ELEVATION
from lit_core.contracts import ProfileRequest
from lit_core.errors import CoverageError, ProviderError
from lit_core.geometry import build_aoi, project
from lit_core.providers import elevation
from lit_core.providers.elevation import ElevationProvider, ElevationRaster, utm_crs
from tests.conftest import SQUARE, elevation_tiff, respond

CRS = "EPSG:32613"
X, Y = 350_000, 3_890_000


def surface(height, size=60, pixel=10, inset=5):
    """Elevation from height(east, north) in meters, and an AOI inset from its edge."""
    at = (np.arange(size) + 0.5) * pixel
    east, north = np.meshgrid(at, -at)
    data = np.broadcast_to(height(east, north), (size, size)).astype(np.float32)
    raster = ElevationRaster(data, Affine(pixel, 0, X, 0, -pixel, Y), CRS, ELEVATION)
    edge, far = inset * pixel, (size - inset) * pixel
    shape = project(box(X + edge, Y - far, X + far, Y - edge), CRS, "EPSG:4326")
    return raster, build_aoi(mapping(shape))


@pytest.mark.parametrize(
    ("name", "bearing"),
    [("North", 0), ("Northeast", 45), ("East", 90), ("South", 180), ("West", 270)],
)
def test_plane_has_known_slope_and_true_north_aspect(name, bearing):
    # Grid north is about 1 degree away from true north here.
    lon, lat = -106.64, 35.14
    to_grid = np.array(
        [project(box(lon, y, lon + 1e-9, y + 1e-9), "EPSG:4326", CRS).bounds[:2] for y in (lat, 36)]
    )
    dx, dy = to_grid[1] - to_grid[0]
    grid_bearing = math.radians(bearing) + math.atan2(dx, dy)
    fall = 0.12
    raster, aoi = surface(
        lambda e, n: 1500 - fall * (e * math.sin(grid_bearing) + n * math.cos(grid_bearing))
    )
    terrain = Terrain(raster, aoi)
    assert terrain.slope[terrain.inside] == pytest.approx(12, abs=0.02)
    off = (terrain.aspect[terrain.inside] - bearing + 180) % 360 - 180
    assert abs(off).max() < 0.2
    result = analyze_terrain(raster, aoi, 5)
    assert {c.name for c in result.aspect_classes if c.percent} == {name}
    assert {c.name for c in result.slope_classes if c.percent} == {"10 to 15%"}
    assert result.slope_degrees.median == pytest.approx(math.degrees(math.atan(0.12)), abs=0.02)
    assert result.low_slope.area_ha == result.low_slope.patch_count == 0


def test_ruggedness_and_hillshade_by_hand():
    raster, aoi = surface(lambda e, n: 1500 + 0.1 * e)
    terrain = Terrain(raster, aoi)
    assert terrain.ruggedness[terrain.inside] == pytest.approx(math.sqrt(6), abs=0.01)
    # Rising east means facing west: light from the northwest strikes it more directly.
    lit = (1 + 0.1 / math.sqrt(2)) / math.sqrt(2 * 1.01)
    assert terrain.hillshade[terrain.inside] == pytest.approx(lit, abs=0.001)


def test_classes_cover_the_area_and_bands_stay_few():
    raster, aoi = surface(lambda e, n: 1000 + (e / 25) ** 2 + n / 9)
    result = analyze_terrain(raster, aoi, 5)
    assert len(result.elevation_bands) <= MAX_BANDS
    for classes in (result.elevation_bands, result.slope_classes, result.aspect_classes):
        assert sum(c.percent for c in classes) == pytest.approx(100)
        assert sum(c.area_ha for c in classes) == pytest.approx(25, abs=0.6)
    assert result.relief_m == pytest.approx(result.elevation_m.max - result.elevation_m.min)


def test_contiguous_low_slope_areas():
    def shelves(e, n):
        # Two level shelves of different widths, and one too small, between steep ramps.
        steep = np.where((e < 200) | ((e > 260) & (e < 300)) | ((e > 340) & (e < 350)), 0, 1)
        return 1500 + np.cumsum(steep, axis=1) * 5.0

    raster, aoi = surface(shelves)
    low = analyze_terrain(raster, aoi, 5).low_slope
    assert low.patch_count == len(low.largest) == 2
    assert low.largest[0].area_ha > low.largest[1].area_ha >= 1
    assert low.patch_area_ha == pytest.approx(sum(p.area_ha for p in low.largest))
    w, s, e, n = aoi.bbox
    lon, lat = low.largest[0].location
    assert w < lon < e and s < lat < n
    everything = analyze_terrain(raster, aoi, 100).low_slope
    assert everything.percent == 100 and everything.patch_count == 1


def test_small_patches_are_counted_but_not_contiguous():
    raster, aoi = surface(lambda e, n: 1500 + 5 * np.abs((e // 10) % 8 - 4))
    low = analyze_terrain(raster, aoi, 5).low_slope
    assert low.area_ha >= low.patch_area_ha
    raster, aoi = surface(lambda e, n: 1500 + 0.5 * e)
    codes = terrain_map(raster, aoi, "low-slope", 5).data
    assert set(np.unique(codes)) == {0, NODATA}


def test_missing_elevation_is_reported():
    raster, aoi = surface(lambda e, n: 1500 + 0.1 * e)
    raster.data.setflags(write=True)
    raster.data[:, :30] = np.nan
    result = analyze_terrain(raster, aoi, 5)
    assert 40 < result.coverage_percent < 60
    assert "has no elevation data" in " ".join(result.warnings)
    raster.data[:] = np.nan
    with pytest.raises(CoverageError):
        analyze_terrain(raster, aoi, 5)


def test_every_map_layer_has_a_color_for_each_code():
    raster, aoi = surface(lambda e, n: 1000 + (e / 25) ** 2)
    for layer in MAP_LAYERS:
        made = terrain_map(raster, aoi, layer, 5)
        assert set(np.unique(made.data)) - {NODATA} <= made.legend.keys()


def test_tiles_join_without_seams(make_client, monkeypatch):
    aoi = build_aoi(SQUARE)
    whole = ElevationProvider(make_client()).fetch(aoi)
    monkeypatch.setattr(elevation, "TILE", 100)
    tiled = ElevationProvider(make_client()).fetch(aoi)
    assert len(tiled.source.request_urls) > len(whole.source.request_urls)
    assert np.array_equal(whole.data, tiled.data) and whole.transform == tiled.transform
    assert whole.source.vintage == "Published 2024, from surveys dated 1951 to 2019"


def test_large_areas_use_coarser_pixels(make_client, monkeypatch):
    monkeypatch.setattr(elevation, "MAX_FINE_PIXELS", 1000)
    raster = ElevationProvider(make_client()).fetch(build_aoi(SQUARE))
    assert raster.transform.a == 30 and "30 m" in raster.source.resolution
    assert "30 m elevation" in " ".join(analyze_terrain(raster, build_aoi(SQUARE), 5).warnings)


@pytest.mark.parametrize("content", [b"<html>Error exporting image</html>", None])
def test_bad_rasters_are_rejected(make_client, content):
    def handler(request):
        if not request.url.path.endswith("/exportImage"):
            return respond(request)
        params = dict(request.url.params) | {"size": "20,20"}
        return httpx.Response(200, content=content or elevation_tiff(params))

    with pytest.raises(ProviderError):
        ElevationProvider(make_client(handler)).fetch(build_aoi(SQUARE))


def test_missing_dates_do_not_block_terrain(make_client):
    def handler(request):
        if request.url.path.endswith("/query"):
            return httpx.Response(200, json={"error": {"code": 400}})
        return respond(request)

    raster = ElevationProvider(make_client(handler)).fetch(build_aoi(SQUARE))
    assert "not available" in raster.source.vintage


def test_utm_zone():
    assert utm_crs(-106.6, 35) == "EPSG:32613"
    assert utm_crs(-170.7, -14.3) == "EPSG:32702"


def test_terrain_reaches_the_exports(engine):
    profile = engine.characterize(ProfileRequest(geometry=SQUARE, low_slope_percent=12))
    result = profile.terrain.result
    assert result.low_slope.percent == 100 and result.slope_percent.median == pytest.approx(10)
    assert "Terrain" not in profile.not_assessed
    assert "slopes 12% or less" in export.to_html(profile)
    rows = [
        r for r in csv.DictReader(io.StringIO(export.to_csv(profile))) if r["module"] == "terrain"
    ]
    assert {r["source_id"] for r in rows} == {"usgs-3dep-seamless"}
    assert {"slope_class", "aspect", "elevation_band", "median"} <= {r["category"] for r in rows}
    dem = engine.elevation.fetch(profile.aoi)
    with MemoryFile(export.to_terrain_geotiff(dem, profile.aoi, "slope")) as memory:
        with memory.open() as dataset:
            values = dataset.read(1, masked=True)
    assert values.mask.any() and values.mean() == pytest.approx(10, abs=0.01)


def test_areas_outside_the_united_states_send_no_request(make_client):
    def handler(request):
        raise AssertionError("no request expected")

    germany = build_aoi(mapping(box(10, 50, 10.05, 50.05)))
    with pytest.raises(CoverageError, match="United States"):
        ElevationProvider(make_client(handler)).fetch(germany)


def test_stretched_areas_are_refused_before_any_request(make_client):
    def handler(request):
        raise AssertionError("no request expected")

    strip = build_aoi(mapping(box(-125, 40, -70, 40.004)))
    with pytest.raises(CoverageError, match="spread out"):
        ElevationProvider(make_client(handler)).fetch(strip)


def test_parcels_smaller_than_a_qualifying_patch():
    raster, aoi = surface(lambda e, n: 1500 + 0.01 * e, size=9, inset=2)
    low = analyze_terrain(raster, aoi, 5).low_slope
    assert low.percent == 100 and low.patch_count == 0


def test_small_flat_patch_inside_a_steep_ring_does_not_qualify():
    def ring(e, n):
        away = np.maximum(abs(e - 300), abs(n + 300))
        return 1500 + np.clip(away - 25, 0, 20)

    raster, aoi = surface(ring)
    codes = terrain_map(raster, aoi, "low-slope", 5).data
    assert codes[30, 30] == 1 and codes[10, 10] == 2 and codes[30, 26] == 0
    low = analyze_terrain(raster, aoi, 5).low_slope
    assert low.patch_count == 1
    assert (codes == 2).sum() / 100 == pytest.approx(low.patch_area_ha)


def test_elevation_beside_a_gap_is_kept():
    raster, aoi = surface(lambda e, n: 1500 + 0.1 * e)
    raster.data.setflags(write=True)
    raster.data[30, 30] = np.nan
    raster.data[30, 31] = 1800
    result = analyze_terrain(raster, aoi, 5)
    assert result.elevation_m.max == 1800
    assert sum(c.percent for c in result.elevation_bands) == pytest.approx(100)
    assert result.coverage_percent == pytest.approx(100 - 100 / 2500, abs=0.01)
    assert terrain_map(raster, aoi, "elevation", 5).data[30, 31] != NODATA
    assert terrain_map(raster, aoi, "slope", 5).data[30, 31] == NODATA
    with MemoryFile(export.to_terrain_geotiff(raster, aoi, "elevation")) as memory:
        with memory.open() as dataset:
            assert dataset.read(1).max() == 1800


def test_a_gap_outside_the_area_is_reported_for_slope():
    raster, aoi = surface(lambda e, n: 1500 + 0.1 * e, inset=5)
    raster.data.setflags(write=True)
    raster.data[:, :5] = np.nan
    result = analyze_terrain(raster, aoi, 5)
    assert result.coverage_percent == 100
    assert "2.0% of this area has an elevation but no slope" in " ".join(result.warnings)
