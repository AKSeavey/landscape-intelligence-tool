"""HTTP API. Handles requests, storage and errors; all analysis lives in lit_core."""

import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from lit_core import __version__, export
from lit_core.analysis.change import changed_to
from lit_core.analysis.terrain import MAP_LAYERS
from lit_core.analysis.vegetation import INDICES, vegetation_map
from lit_core.analysis.vegetation import MAP_LAYERS as VEGETATION_LAYERS
from lit_core.catalog import CATALOG
from lit_core.contracts import AOI, LandscapeProfile, ProfileRequest, SourceRef
from lit_core.demo import DEMO_AREAS
from lit_core.errors import LITError, PolicyError, ProviderError
from lit_core.geometry import build_aoi, parse_upload
from lit_core.http import DataClient
from lit_core.profile import LandscapeEngine

MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_CONCURRENT_PROFILES = 2
MAX_STORED_PROFILES = 500


class JsonFormatter(logging.Formatter):
    KEYS = ("lit_module", "reason", "method", "path", "status", "ms", "profile_id")

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **{k: getattr(record, k) for k in self.KEYS if hasattr(record, k)},
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
log = logging.getLogger("lit")
log.handlers = [handler]
log.setLevel(os.environ.get("LIT_LOG_LEVEL", "INFO"))
log.propagate = False


class AOIRequest(BaseModel):
    geometry: dict[str, Any]
    name: str = Field("Untitled area", min_length=1, max_length=120)


class ProfileStore:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def save(self, profile: LandscapeProfile) -> None:
        with tempfile.NamedTemporaryFile("w", dir=self.root, delete=False, encoding="utf-8") as tmp:
            tmp.write(profile.model_dump_json())
        os.replace(tmp.name, self.root / f"{profile.id}.json")
        stored = sorted(self.root.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for path in stored[:-MAX_STORED_PROFILES]:
            path.unlink(missing_ok=True)

    def load(self, profile_id: str) -> LandscapeProfile:
        if re.fullmatch(r"[0-9a-f]{16}", profile_id):
            try:
                text = (self.root / f"{profile_id}.json").read_text(encoding="utf-8")
                return LandscapeProfile.model_validate_json(text)
            except (OSError, ValidationError):
                pass
        raise HTTPException(404, "This profile was not found. Run the analysis again.")


def create_app(engine: LandscapeEngine | None = None, data_dir: Path | None = None) -> FastAPI:
    root = data_dir or Path(os.environ.get("LIT_CACHE_DIR") or ".lit-cache")
    engine = engine or LandscapeEngine(DataClient(root))
    store = ProfileStore(root / "profiles")
    slots = threading.BoundedSemaphore(MAX_CONCURRENT_PROFILES)
    app = FastAPI(title="Landscape Intelligence Tool", version=__version__)

    @app.middleware("http")
    async def limit_and_log(request: Request, call_next: Any) -> Response:
        started = time.perf_counter()
        length = request.headers.get("content-length")
        if request.method == "POST" and length is None:
            response: Response = JSONResponse({"detail": "Content-Length is required."}, 411)
        elif length and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
            response = JSONResponse({"detail": "The upload limit is 2 MB."}, 413)
        else:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        details = {"method": request.method, "path": request.url.path}
        details |= {
            "status": response.status_code,
            "ms": round((time.perf_counter() - started) * 1e3),
        }
        log.info("request", extra=details)
        return response

    @app.exception_handler(LITError)
    async def lit_error(_: Request, exc: LITError) -> JSONResponse:
        status = 502 if isinstance(exc, ProviderError | PolicyError) else 422
        return JSONResponse({"detail": str(exc)}, status)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/catalog")
    def catalog() -> list[SourceRef]:
        return CATALOG

    @app.get("/api/demo-areas")
    def demo_areas() -> list[dict[str, Any]]:
        return [{"id": key, **area} for key, area in DEMO_AREAS.items()]

    @app.get("/api/land-cover/years")
    def years() -> list[int]:
        return engine.land_cover.years()

    @app.post("/api/aoi")
    def validate_aoi(body: AOIRequest) -> AOI:
        return build_aoi(body.geometry, body.name)

    @app.post("/api/aoi/upload")
    async def upload_aoi(file: Annotated[UploadFile, File()]) -> AOI:
        filename = file.filename or ""
        content = await file.read()

        def parse() -> AOI:
            return build_aoi(parse_upload(filename, content), Path(filename).stem[:120])

        return await run_in_threadpool(parse)

    @app.post("/api/profiles")
    def create_profile(body: ProfileRequest) -> LandscapeProfile:
        if not slots.acquire(timeout=60):
            raise HTTPException(503, "Too many analyses are running. Try again in a minute.")
        try:
            profile = engine.characterize(body)
        finally:
            slots.release()
        store.save(profile)
        log.info("profile created", extra={"profile_id": profile.id})
        return profile

    @app.get("/api/profiles/{profile_id}")
    def get_profile(profile_id: str) -> LandscapeProfile:
        return store.load(profile_id)

    def raster_for(profile: LandscapeProfile) -> Any:
        if profile.land_cover.result is None:
            raise HTTPException(404, "This profile has no land cover raster.")
        return engine.land_cover_raster(profile.aoi, profile.parameters.land_cover_year)

    @app.get("/api/profiles/{profile_id}/land-cover.png")
    def land_cover_png(profile_id: str, year: int | None = None) -> Response:
        profile = store.load(profile_id)
        raster = engine.land_cover_raster(profile.aoi, year) if year else raster_for(profile)
        png, corners = export.to_map_png(raster, profile.aoi)
        return Response(png, media_type="image/png", headers={"X-Corners": json.dumps(corners)})

    def built_raster(profile: LandscapeProfile, layer: str, year: int | None = None) -> Any:
        if getattr(profile, layer).result is None:
            raise HTTPException(404, "This profile has no data for that layer.")
        load = {"impervious": engine.impervious_raster, "built_type": engine.built_type_raster}
        return load[layer](profile.aoi, year or profile.parameters.land_cover_year)

    def built_png(profile_id: str, layer: str, year: int | None) -> Response:
        profile = store.load(profile_id)
        raster = built_raster(profile, layer, year)
        png, corners = export.to_map_png(raster, profile.aoi, clear=(0,))
        return Response(png, media_type="image/png", headers={"X-Corners": json.dumps(corners)})

    @app.get("/api/profiles/{profile_id}/impervious.png")
    def impervious_png(profile_id: str, year: int | None = None) -> Response:
        return built_png(profile_id, "impervious", year)

    @app.get("/api/profiles/{profile_id}/built-type.png")
    def built_type_png(profile_id: str, year: int | None = None) -> Response:
        return built_png(profile_id, "built_type", year)

    def change_rasters(profile: LandscapeProfile) -> Any:
        year = profile.parameters.compare_year
        if profile.land_cover_change.result is None or year is None:
            raise HTTPException(404, "This profile has no land cover change.")
        return engine.land_cover_raster(profile.aoi, year), raster_for(profile)

    @app.get("/api/profiles/{profile_id}/land-cover-change.png")
    def land_cover_change_png(profile_id: str) -> Response:
        profile = store.load(profile_id)
        changed = changed_to(*change_rasters(profile), profile.aoi)
        png, corners = export.to_map_png(changed, profile.aoi)
        return Response(png, media_type="image/png", headers={"X-Corners": json.dumps(corners)})

    def check_terrain(profile: LandscapeProfile) -> None:
        if profile.terrain.result is None:
            raise HTTPException(404, "This profile has no terrain data.")

    @app.get("/api/profiles/{profile_id}/terrain/{layer}.png")
    def terrain_png(profile_id: str, layer: Literal[MAP_LAYERS]) -> Response:
        profile = store.load(profile_id)
        check_terrain(profile)
        limit = profile.parameters.low_slope_percent
        raster = engine.terrain_raster(profile.aoi, layer, limit)
        clear = (0,) if layer == "low-slope" else ()
        png, corners = export.to_map_png(raster, profile.aoi, clear)
        return Response(png, media_type="image/png", headers={"X-Corners": json.dumps(corners)})

    def vegetation_image(profile: LandscapeProfile, layer: str) -> Any:
        if profile.vegetation.result is None:
            raise HTTPException(404, "This profile has no vegetation data.")
        return engine.vegetation_image(profile.aoi, profile.vegetation.result.scenes, layer)

    @app.get("/api/profiles/{profile_id}/vegetation/{layer}.png")
    def vegetation_png(profile_id: str, layer: Literal[VEGETATION_LAYERS]) -> Response:
        profile = store.load(profile_id)
        image = vegetation_image(profile, layer)
        if layer in INDICES:
            clear = (0,) if layer == "ndwi" else ()
            made = export.to_map_png(vegetation_map(image, layer), profile.aoi, clear)
        else:
            made = export.to_photo_png(image, profile.aoi, layer)
        png, corners = made
        return Response(png, media_type="image/png", headers={"X-Corners": json.dumps(corners)})

    @app.get("/api/profiles/{profile_id}/export/{kind}")
    def export_profile(profile_id: str, kind: str) -> Response:
        profile = store.load(profile_id)
        text = {
            "json": (export.to_json, "application/json"),
            "csv": (export.to_csv, "text/csv; charset=utf-8"),
            "geojson": (export.to_geojson, "application/geo+json"),
            "html": (export.to_html, "text/html; charset=utf-8"),
        }
        content: str | bytes
        if kind in text:
            render, media = text[kind]
            content = render(profile)
        elif kind == "tif":
            content, media = export.to_geotiff(raster_for(profile), profile.aoi), "image/tiff"
        elif kind == "change-tif":
            content = export.to_change_geotiff(*change_rasters(profile), profile.aoi)
            media = "image/tiff"
        elif kind in ("impervious-tif", "built-type-tif"):
            layer = kind.removesuffix("-tif").replace("-", "_")
            content = export.to_geotiff(built_raster(profile, layer), profile.aoi)
            media = "image/tiff"
        elif kind in ("elevation-tif", "slope-tif"):
            check_terrain(profile)
            raster = engine.elevation.fetch(profile.aoi)
            content = export.to_terrain_geotiff(raster, profile.aoi, kind.removesuffix("-tif"))
            media = "image/tiff"
        elif kind.removesuffix("-tif") in INDICES:
            index = kind.removesuffix("-tif")
            image = vegetation_image(profile, index)
            content = export.to_vegetation_geotiff(image, profile.aoi, index)
            media = "image/tiff"
        else:
            choices = "json, csv, geojson, html, tif, change-tif, impervious-tif, built-type-tif"
            more = "elevation-tif, slope-tif, ndvi-tif, ndmi-tif or ndwi-tif"
            raise HTTPException(404, f"Choose {choices}, {more}.")
        slug = re.sub(r"[^a-z0-9]+", "-", profile.aoi.name.lower()).strip("-") or "area"
        suffix = f"-{kind[:-4]}.tif" if kind.endswith("-tif") else f".{kind}"
        disposition = "inline" if kind == "html" else "attachment"
        headers = {"Content-Disposition": f'{disposition}; filename="lit-{slug}{suffix}"'}
        return Response(content, media_type=media, headers=headers)

    dist = Path(os.environ.get("LIT_FRONTEND_DIR") or "frontend/dist")
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return app
