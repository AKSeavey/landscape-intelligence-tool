"""Run every module for an AOI and assemble the Landscape Intelligence Profile."""

import hashlib
import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TypeVar

from lit_core import __version__
from lit_core.analysis.ecology import analyze_ecology
from lit_core.analysis.imagery import summarize_scenes
from lit_core.analysis.land_cover import analyze_land_cover
from lit_core.contracts import (
    AOI,
    EcologyResult,
    ImageryResult,
    LandCoverResult,
    LandscapeProfile,
    ModuleOutcome,
    ProfileRequest,
    ResolvedParameters,
    SourceRef,
)
from lit_core.errors import CoverageError, LITError
from lit_core.geometry import REPAIR_WARNING, build_aoi
from lit_core.http import DataClient
from lit_core.providers.base import CategoricalRaster, LandCoverProvider
from lit_core.providers.ecoregions import EPAProvider, ResolveProvider
from lit_core.providers.nlcd import AnnualNLCDProvider
from lit_core.providers.stac import STACProvider, landsat_provider, sentinel2_provider

T = TypeVar("T")
log = logging.getLogger("lit.profile")

DEFAULT_IMAGERY_DAYS = 90
MAX_IMAGERY_DAYS = 366 * 2
FALLBACK_YEAR = 2025
DISCLAIMER = (
    "This profile summarizes public datasets. It is not a professional environmental "
    "assessment and does not replace field verification."
)
NOT_ASSESSED = [
    "Land cover change",
    "Terrain",
    "Vegetation indices",
    "Soils",
    "Hydrology",
]


def _run(module: str, work: Callable[[], tuple[T, SourceRef]]) -> ModuleOutcome[T]:
    try:
        result, source = work()
        return ModuleOutcome(status="ok", result=result, sources=[source])
    except CoverageError as exc:
        return ModuleOutcome(status="unavailable", message=str(exc))
    except LITError as exc:
        log.warning("module failed", extra={"lit_module": module, "reason": str(exc)})
        return ModuleOutcome(status="error", message=str(exc))
    except Exception:
        log.exception("module crashed", extra={"lit_module": module})
        return ModuleOutcome(status="error", message="This module failed unexpectedly.")


class LandscapeEngine:
    def __init__(
        self, client: DataClient | None = None, land_cover: LandCoverProvider | None = None
    ):
        self.client = client or DataClient()
        self.land_cover = land_cover or AnnualNLCDProvider(self.client)
        self.resolve = ResolveProvider(self.client)
        self.epa = EPAProvider(self.client)
        self.sentinel2 = sentinel2_provider(self.client)
        self.landsat = landsat_provider(self.client)

    def resolve_parameters(self, request: ProfileRequest) -> ResolvedParameters:
        year = request.land_cover_year
        if year is None:
            try:
                year = self.land_cover.years()[-1]
            except LITError:
                year = FALLBACK_YEAR
        end = request.imagery_end or datetime.now(UTC).date()
        start = request.imagery_start or end - timedelta(days=DEFAULT_IMAGERY_DAYS)
        if start > end:
            raise LITError("The imagery start date is after the end date.")
        if (end - start).days > MAX_IMAGERY_DAYS:
            raise LITError("The imagery date range can be at most two years.")
        return ResolvedParameters(
            land_cover_year=year,
            imagery_start=start,
            imagery_end=end,
            max_cloud_percent=request.max_cloud_percent,
        )

    def land_cover_raster(self, aoi: AOI, year: int) -> CategoricalRaster:
        return self.land_cover.fetch(aoi, year)

    def characterize(self, request: ProfileRequest) -> LandscapeProfile:
        aoi = build_aoi(request.geometry, request.name)
        if request.boundary_repaired and REPAIR_WARNING not in aoi.warnings:
            aoi.warnings.append(REPAIR_WARNING)
        params = self.resolve_parameters(request)

        def land_cover() -> tuple[LandCoverResult, SourceRef]:
            raster = self.land_cover_raster(aoi, params.land_cover_year)
            return analyze_land_cover(raster, aoi), raster.source

        def ecology(provider: ResolveProvider | EPAProvider) -> tuple[EcologyResult, SourceRef]:
            regions = provider.fetch(aoi)
            return analyze_ecology(regions, aoi), regions.source

        def imagery(provider: STACProvider) -> tuple[ImageryResult, SourceRef]:
            window = (params.imagery_start, params.imagery_end, params.max_cloud_percent)
            items, source = provider.search(aoi, *window)
            result = summarize_scenes(
                items,
                aoi,
                collection=provider.collection,
                preview_asset=provider.preview_asset,
                start=window[0],
                end=window[1],
                max_cloud=window[2],
            )
            return result, source

        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs = {
                "land_cover": pool.submit(_run, "land_cover", land_cover),
                "biomes": pool.submit(_run, "biomes", lambda: ecology(self.resolve)),
                "ecoregions": pool.submit(_run, "ecoregions", lambda: ecology(self.epa)),
                "sentinel2": pool.submit(_run, "sentinel2", lambda: imagery(self.sentinel2)),
                "landsat": pool.submit(_run, "landsat", lambda: imagery(self.landsat)),
            }
            outcomes = {name: job.result().model_dump() for name, job in jobs.items()}

        return LandscapeProfile.model_validate(
            {
                "id": profile_id(aoi, params),
                "lit_version": __version__,
                "generated_at": datetime.now(UTC),
                "aoi": aoi,
                "parameters": params,
                "not_assessed": NOT_ASSESSED,
                "disclaimer": DISCLAIMER,
                **outcomes,
            }
        )


def profile_id(aoi: AOI, params: ResolvedParameters) -> str:
    """Same area, parameters and version always give the same ID."""
    inputs = [__version__, aoi.name, aoi.geometry, aoi.warnings, params.model_dump(mode="json")]
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:16]
