"""Serialize profiles and rasters. No analysis happens here."""

import csv
import io
import json
import warnings
from typing import Any

import numpy as np
from affine import Affine
from jinja2 import Environment, PackageLoader, select_autoescape
from rasterio.crs import CRS
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile
from rasterio.shutil import copy as raster_copy
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds

from lit_core.analysis.change import CHANGE_NODATA, change_codes
from lit_core.analysis.land_cover import aoi_mask
from lit_core.analysis.terrain import Terrain
from lit_core.analysis.vegetation import INDICES, composite, index_values
from lit_core.contracts import AOI, LandscapeProfile, ModuleOutcome, SeriesItem
from lit_core.providers.base import CategoricalRaster
from lit_core.providers.elevation import NODATA as NO_ELEVATION
from lit_core.providers.elevation import ElevationRaster
from lit_core.providers.sentinel import Reflectance

NO_INDEX = -9999
MODULES = {
    "land_cover": "Land cover",
    "land_cover_series": "Land cover over time",
    "land_cover_change": "Land cover change",
    "impervious": "Impervious surface",
    "built_type": "Roads and other built surfaces",
    "terrain": "Terrain",
    "vegetation": "Vegetation",
    "biomes": "Biomes and ecoregions",
    "ecoregions": "EPA ecoregions",
    "sentinel2": "Sentinel-2 scenes",
    "landsat": "Landsat scenes",
}


def outcomes(profile: LandscapeProfile) -> list[tuple[str, str, ModuleOutcome[Any]]]:
    return [(key, title, getattr(profile, key)) for key, title in MODULES.items()]


def to_json(profile: LandscapeProfile) -> str:
    return profile.model_dump_json(indent=2)


def _cell(value: Any) -> Any:
    """Stop spreadsheet programs from running text as a formula."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


def to_csv(profile: LandscapeProfile) -> str:
    """One row per statistic, each with its sources."""
    out = io.StringIO()
    writer = csv.writer(out)
    header = ["module", "category", "code", "name", "value", "unit", "source_id", "source_vintage"]
    header.append("year")
    writer.writerow(header)

    def row(
        module: str, category: str, code: Any, name: str, value: Any, unit: str, year: Any = ""
    ) -> None:
        outcome = getattr(profile, module) if module in MODULES else None
        sources = outcome.sources if outcome else []
        cells = [module, category, code, name, value, unit]
        cells.append("; ".join(s.id for s in sources))
        cells.append("; ".join(dict.fromkeys(s.vintage for s in sources)))
        writer.writerow([_cell(c) for c in [*cells, year]])

    row("aoi", "area", "", profile.aoi.name, round(profile.aoi.area_ha, 2), "ha")
    row("aoi", "area", "", profile.aoi.name, round(profile.aoi.area_acres, 2), "acres")
    if cover := profile.land_cover.result:
        for c in cover.classes:
            row("land_cover", "class", c.code, c.name, round(c.area_ha, 2), "ha")
            row("land_cover", "class", c.code, c.name, round(c.area_acres, 2), "acres")
            row("land_cover", "class", c.code, c.name, round(c.percent, 2), "percent")
    if change := profile.land_cover_change.result:
        for prefix, level in (("group", change.groups), ("class", change.classes)):
            for i in level.items:
                for measure in ("start", "end", "gain", "loss", "net"):
                    value = round(getattr(i, f"{measure}_ha"), 2)
                    row("land_cover_change", f"{prefix}_{measure}", i.code, i.name, value, "ha")
            for t in level.transitions:
                code = f"{t.from_code}>{t.to_code}" if t.from_code is not None else ""
                name = f"{t.from_name} to {t.to_name}"
                category = f"{prefix}_transition"
                row("land_cover_change", category, code, name, round(t.area_ha, 2), "ha")
                row("land_cover_change", category, code, name, round(t.percent, 2), "percent")
    if series := profile.land_cover_series.result:
        for prefix, items in (("group", series.groups), ("class", series.classes)):
            for s in items:
                for year, hectares, share in zip(series.years, s.area_ha, s.percent, strict=True):
                    row("land_cover_series", prefix, "", s.name, round(hectares, 2), "ha", year)
                    row("land_cover_series", prefix, "", s.name, round(share, 2), "percent", year)
    if hard := profile.impervious.result:
        for i, year in enumerate(hard.years):
            for name, value, unit in (
                ("Average impervious cover", hard.average_percent[i], "percent"),
                ("Impervious area", hard.surface_ha[i], "ha"),
            ):
                row("impervious", "total", "", name, round(value, 2), unit, year)
            for s in hard.bands:
                row("impervious", "band", "", s.name, round(s.area_ha[i], 2), "ha", year)
                row("impervious", "band", "", s.name, round(s.percent[i], 2), "percent", year)
    if built := profile.built_type.result:
        for t in built.types:
            for year, hectares, share in zip(built.years, t.area_ha, t.percent, strict=True):
                row("built_type", "impervious", "", t.name, round(hectares, 2), "ha", year)
                row("built_type", "impervious", "", t.name, round(share, 2), "percent", year)
    if terrain := profile.terrain.result:
        for name, spread, unit in (
            ("Elevation", terrain.elevation_m, "m"),
            ("Slope", terrain.slope_percent, "percent slope"),
            ("Slope", terrain.slope_degrees, "degrees"),
            ("Ruggedness", terrain.ruggedness_m, "m"),
        ):
            for measure, value in spread:
                row("terrain", measure, "", name, round(value, 2), unit)
        low = terrain.low_slope
        label = f"Slope of {low.max_percent:g}% or less"
        row("terrain", "low_slope", "", label, round(low.area_ha, 2), "ha")
        row("terrain", "low_slope", "", label, round(low.percent, 2), "percent")
        row("terrain", "low_slope_contiguous", "", label, round(low.patch_area_ha, 2), "ha")
        row("terrain", "low_slope_contiguous", "", label, low.patch_count, "areas")
        for category, classes in (
            ("elevation_band", terrain.elevation_bands),
            ("slope_class", terrain.slope_classes),
            ("aspect", terrain.aspect_classes),
        ):
            for c in classes:
                row("terrain", category, "", c.name, round(c.area_ha, 2), "ha")
                row("terrain", category, "", c.name, round(c.percent, 2), "percent")
    if plants := profile.vegetation.result:
        row("vegetation", "coverage", "", "Clear view", round(plants.clear_percent, 2), "percent")
        for name, spread, classes in (
            ("Greenness (NDVI)", plants.ndvi, plants.ndvi_classes),
            ("Moisture (NDMI)", plants.ndmi, plants.ndmi_classes),
        ):
            for measure, value in spread:
                row("vegetation", measure, "", name, round(value, 3), "index")
            for c in classes:
                label = f"{name}: {c.name}"
                row("vegetation", "class", "", label, round(c.area_ha, 2), "ha")
                row("vegetation", "class", "", label, round(c.percent, 2), "percent")
        row("vegetation", "water", "", "Likely open water", round(plants.water_ha, 2), "ha")
    for module in ("biomes", "ecoregions"):
        if ecology := getattr(profile, module).result:
            for g in ecology.groups:
                row(module, g.level, "", g.name, round(g.area_ha, 2), "ha")
                row(module, g.level, "", g.name, round(g.percent, 2), "percent")
            for r in ecology.regions:
                row(module, r.system, r.code, r.name, round(r.area_ha, 2), "ha")
                row(module, r.system, r.code, r.name, round(r.percent, 2), "percent")
    for module in ("sentinel2", "landsat"):
        if imagery := getattr(profile, module).result:
            for s in imagery.scenes:
                when = s.acquired_at.isoformat()
                row(module, "scene_cloud_cover", when, s.id, s.cloud_cover_percent, "percent")
    return out.getvalue()


def to_geojson(profile: LandscapeProfile) -> str:
    aoi = profile.aoi
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "geometry": aoi.geometry,
            "properties": {"layer": "aoi", "name": aoi.name, "area_ha": round(aoi.area_ha, 2)},
        }
    ]
    for module in ("biomes", "ecoregions"):
        outcome = getattr(profile, module)
        for r in outcome.result.regions if outcome.result else []:
            properties = {
                "layer": module,
                "system": r.system,
                "code": r.code,
                "name": r.name,
                **{k.lower().replace(" ", "_"): v for k, v in r.hierarchy.items()},
                "area_ha": round(r.area_ha, 2),
                "percent": round(r.percent, 2),
                "attribution": outcome.sources[0].attribution,
            }
            features.append({"type": "Feature", "geometry": r.geometry, "properties": properties})
    return json.dumps({"type": "FeatureCollection", "features": features})


CHART_WIDTH, CHART_HEIGHT = 800, 280


def _chart(years: list[int], items: list[SeriesItem], fit: bool = False) -> dict[str, Any]:
    """Stacked area shapes for the report, first item at the bottom.

    The axis ends at 100%, or just above the data when fit is set.
    """
    first, last = years[0], years[-1]
    peak = float(np.sum([i.percent for i in items], axis=0).max())
    limit = next(n for n in (1, 2, 5, 10, 20, 40, 60, 80, 100) if n >= min(peak, 100))
    limit = limit if fit else 100
    span = max(1, last - first)

    def x(year: int) -> float:
        return round((year - first) / span * CHART_WIDTH, 1)

    base = np.zeros(len(years))
    shapes = []
    for item in items:
        top = base + np.array(item.percent)
        edge = [*zip(years, top, strict=True)]
        edge += reversed([*zip(years, base, strict=True)])
        points = " ".join(f"{x(y)},{CHART_HEIGHT * (1 - p / limit):.1f}" for y, p in edge)
        shapes.append({"points": points, "color": item.color, "name": item.name})
        base = top
    ticks = sorted({first, last, *(y for y in years if y % 10 == 0)})
    ticks = [y for y in ticks if y in (first, last) or (y - first > 3 and last - y > 3)]
    return {
        "width": CHART_WIDTH,
        "height": CHART_HEIGHT,
        "limit": limit,
        "shapes": shapes,
        "ticks": [(year, x(year), years.index(year)) for year in ticks],
    }


def to_html(profile: LandscapeProfile) -> str:
    env = Environment(
        loader=PackageLoader("lit_core"), autoescape=select_autoescape(), trim_blocks=True
    )
    series, hard = profile.land_cover_series.result, profile.impervious.result
    built = profile.built_type.result
    return env.get_template("report.html").render(
        p=profile,
        modules=outcomes(profile),
        charts={
            "land_cover_series": _chart(series.years, series.groups) if series else None,
            "impervious": _chart(hard.years, hard.bands[1:], fit=True) if hard else None,
            "built_type": _chart(built.years, built.types, fit=True) if built else None,
        },
    )


def _clip(raster: CategoricalRaster, aoi: AOI) -> np.ndarray:
    return np.where(aoi_mask(raster, aoi), raster.data, raster.nodata).astype(np.uint8)


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _cog(
    data: np.ndarray,
    raster: CategoricalRaster | ElevationRaster | Reflectance,
    nodata: int,
    tags: dict[str, str],
    colors: dict[int, tuple[int, int, int, int]] | None = None,
) -> bytes:
    height, width = data.shape
    profile = {
        "driver": "GTiff",
        "height": height,
        "width": width,
        "count": 1,
        "dtype": data.dtype.name,
        "crs": raster.crs,
        "transform": raster.transform,
        "nodata": nodata,
    }
    with MemoryFile() as plain, MemoryFile() as cog:
        with plain.open(**profile) as dst:
            dst.write(data, 1)
            if colors:
                dst.write_colormap(1, colors)
            dst.update_tags(
                classification=raster.classification_system,
                attribution=raster.source.attribution,
                **tags,
            )
        with plain.open() as src:
            raster_copy(src, cog.name, driver="COG", compress="DEFLATE", resampling="NEAREST")
        return bytes(cog.getbuffer())


def to_geotiff(raster: CategoricalRaster, aoi: AOI) -> bytes:
    """Clipped raster as a Cloud Optimized GeoTIFF with its color table."""
    colors = {k: (*_rgb(v.color), 255) for k, v in raster.legend.items()}
    return _cog(_clip(raster, aoi), raster, raster.nodata, {"year": str(raster.year)}, colors)


def to_change_geotiff(before: CategoricalRaster, after: CategoricalRaster, aoi: AOI) -> bytes:
    tags = {
        "start_year": str(before.year),
        "end_year": str(after.year),
        "coding": "Unchanged pixels hold their class code. Changed pixels hold the earlier code "
        "times 100 plus the later code.",
    }
    return _cog(change_codes(before, after, aoi), after, CHANGE_NODATA, tags)


def to_terrain_geotiff(raster: ElevationRaster, aoi: AOI, surface: str) -> bytes:
    """Clipped elevation in meters or slope in percent."""
    terrain = Terrain(raster, aoi)
    values, known = raster.data, terrain.known
    if surface == "slope":
        values, known = terrain.slope, terrain.inside
    data = np.where(known, values, NO_ELEVATION).astype(np.float32)
    unit = "percent slope" if surface == "slope" else "meters, NAVD 88"
    return _cog(data, raster, NO_ELEVATION, {"surface": surface, "unit": unit})


def to_vegetation_geotiff(image: Reflectance, aoi: AOI, layer: str) -> bytes:
    """Clipped index values. Cloud and gaps are nodata."""
    values = index_values(image, layer)
    keep = aoi_mask(image, aoi) & np.isfinite(values)
    data = np.where(keep, values, NO_INDEX).astype(np.float32)
    tags = {"index": INDICES[layer].title, "observed": image.source.vintage}
    return _cog(data, image, NO_INDEX, tags)


def _to_mercator(
    data: np.ndarray, raster: Any, nodata: int
) -> tuple[np.ndarray, list[list[float]]]:
    """Web Mercator copy of one band or several, and its corners clockwise from top left.

    Nearest-neighbor resampling keeps class codes intact. For display only.
    """
    height, width = data.shape[-2:]
    left, top = raster.transform.c, raster.transform.f
    right = left + width * raster.transform.a
    bottom = top + height * raster.transform.e
    transform, w, h = calculate_default_transform(
        raster.crs, "EPSG:3857", width, height, left, bottom, right, top
    )
    scale = max(1.0, max(w, h) / 4096)
    out_w, out_h = max(1, int(w / scale)), max(1, int(h / scale))
    transform = Affine(
        transform.a * w / out_w, 0, transform.c, 0, transform.e * h / out_h, transform.f
    )
    warped = np.full((*data.shape[:-2], out_h, out_w), nodata, np.uint8)
    reproject(
        data,
        warped,
        src_transform=raster.transform,
        src_crs=raster.crs,
        dst_transform=transform,
        dst_crs=CRS.from_epsg(3857),
        src_nodata=nodata,
        dst_nodata=nodata,
        resampling=Resampling.nearest,
    )
    x0, y1 = transform.c, transform.f
    x1, y0 = x0 + out_w * transform.a, y1 + out_h * transform.e
    west, south, east, north = transform_bounds("EPSG:3857", "EPSG:4326", x0, y0, x1, y1)
    return warped, [[west, north], [east, north], [east, south], [west, south]]


def _png(rgba: np.ndarray) -> bytes:
    _, height, width = rgba.shape
    with warnings.catch_warnings(), MemoryFile() as memory:
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with memory.open(driver="PNG", height=height, width=width, count=4, dtype="uint8") as dst:
            dst.write(rgba)
        return bytes(memory.getbuffer())


def to_map_png(
    raster: CategoricalRaster, aoi: AOI, clear: tuple[int, ...] = ()
) -> tuple[bytes, list[list[float]]]:
    """Map overlay and its corners. Values in clear are transparent."""
    warped, corners = _to_mercator(_clip(raster, aoi), raster, raster.nodata)
    table = np.zeros((256, 4), np.uint8)
    for code, info in raster.legend.items():
        table[code] = (*_rgb(info.color), 0 if code in clear else 255)
    return _png(np.moveaxis(table[warped], -1, 0)), corners


def to_photo_png(image: Reflectance, aoi: AOI, layer: str) -> tuple[bytes, list[list[float]]]:
    """True-color or false-color overlay and its corners."""
    warped, corners = _to_mercator(composite(image, aoi, layer), image, 0)
    alpha = np.where((warped > 0).all(axis=0), 255, 0).astype(np.uint8)
    return _png(np.concatenate([warped, alpha[None]])), corners
