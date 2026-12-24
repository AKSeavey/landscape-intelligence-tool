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
from lit_core.contracts import AOI, LandscapeProfile, ModuleOutcome
from lit_core.providers.base import CategoricalRaster

MODULES = {
    "land_cover": "Land cover",
    "land_cover_change": "Land cover change",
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
    """One row per statistic, each with its source."""
    out = io.StringIO()
    writer = csv.writer(out)
    header = ["module", "category", "code", "name", "value", "unit", "source_id", "source_vintage"]
    writer.writerow(header)

    def row(module: str, category: str, code: Any, name: str, value: Any, unit: str) -> None:
        outcome = getattr(profile, module) if module in MODULES else None
        source = outcome.sources[0] if outcome and outcome.sources else None
        cells = [module, category, code, name, value, unit]
        cells += [source.id, source.vintage] if source else ["", ""]
        writer.writerow([_cell(c) for c in cells])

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


def to_html(profile: LandscapeProfile) -> str:
    env = Environment(
        loader=PackageLoader("lit_core"), autoescape=select_autoescape(), trim_blocks=True
    )
    return env.get_template("report.html").render(p=profile, modules=outcomes(profile))


def _clip(raster: CategoricalRaster, aoi: AOI) -> np.ndarray:
    return np.where(aoi_mask(raster, aoi), raster.data, raster.nodata).astype(np.uint8)


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _cog(
    data: np.ndarray,
    raster: CategoricalRaster,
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
    """Clipped land cover as a Cloud Optimized GeoTIFF with the official color table."""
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


def to_map_png(raster: CategoricalRaster, aoi: AOI) -> tuple[bytes, list[list[float]]]:
    """Web Mercator overlay plus its corner coordinates, clockwise from top left.

    Nearest-neighbor resampling keeps class codes intact. For display only.
    """
    height, width = raster.data.shape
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
    warped = np.full((out_h, out_w), raster.nodata, np.uint8)
    reproject(
        _clip(raster, aoi),
        warped,
        src_transform=raster.transform,
        src_crs=raster.crs,
        dst_transform=transform,
        dst_crs=CRS.from_epsg(3857),
        src_nodata=raster.nodata,
        dst_nodata=raster.nodata,
        resampling=Resampling.nearest,
    )
    table = np.zeros((256, 4), np.uint8)
    for code, info in raster.legend.items():
        table[code] = (*_rgb(info.color), 255)
    rgba = np.moveaxis(table[warped], -1, 0)
    with warnings.catch_warnings(), MemoryFile() as memory:
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with memory.open(driver="PNG", height=out_h, width=out_w, count=4, dtype="uint8") as dst:
            dst.write(rgba)
        png = bytes(memory.getbuffer())
    x0, y1 = transform.c, transform.f
    x1, y0 = x0 + out_w * transform.a, y1 + out_h * transform.e
    west, south, east, north = transform_bounds("EPSG:3857", "EPSG:4326", x0, y0, x1, y1)
    return png, [[west, north], [east, north], [east, south], [west, south]]
