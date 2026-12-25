"""Run every module for an AOI and assemble the Landscape Intelligence Profile."""

import hashlib
import json
import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, date, datetime, timedelta
from typing import TypeVar

from lit_core import __version__
from lit_core.analysis.change import analyze_change
from lit_core.analysis.ecology import analyze_ecology
from lit_core.analysis.imagery import summarize_scenes
from lit_core.analysis.impervious import analyze_built_type, analyze_impervious
from lit_core.analysis.land_cover import analyze_land_cover
from lit_core.analysis.series import analyze_series
from lit_core.analysis.terrain import analyze_terrain, terrain_map
from lit_core.analysis.vegetation import INDICES, analyze_vegetation, bands_for
from lit_core.catalog import CHANGE_LIMITATIONS
from lit_core.contracts import (
    AOI,
    BuiltTypeResult,
    EcologyResult,
    ImageryResult,
    ImperviousResult,
    LandCoverChangeResult,
    LandCoverResult,
    LandCoverSeriesResult,
    LandscapeProfile,
    ModuleOutcome,
    ProfileRequest,
    ResolvedParameters,
    SceneFiles,
    SourceRef,
    TerrainResult,
    VegetationResult,
)
from lit_core.errors import CoverageError, LITError, ProviderError
from lit_core.geometry import REPAIR_WARNING, build_aoi
from lit_core.http import DataClient
from lit_core.providers.base import CategoricalRaster, LandCoverProvider
from lit_core.providers.ecoregions import EPAProvider, ResolveProvider
from lit_core.providers.elevation import ElevationProvider
from lit_core.providers.nlcd import AnnualNLCDProvider, BuiltTypeProvider, ImperviousProvider
from lit_core.providers.sentinel import Reflectance, SentinelPixelProvider
from lit_core.providers.stac import STACProvider, landsat_provider, sentinel2_provider

T = TypeVar("T")
S = TypeVar("S", LandCoverSeriesResult, ImperviousResult, BuiltTypeResult)
R = TypeVar("R", bound=tuple[CategoricalRaster, ...])
log = logging.getLogger("lit.profile")

DEFAULT_IMAGERY_DAYS = 90
MAX_IMAGERY_DAYS = 366 * 2
SERIES_WORKERS = 4
MAX_MISSING_YEARS = 3
FALLBACK_YEARS = [1985, 2025]
DISCLAIMER = (
    "This profile summarizes public datasets. It is not a professional environmental "
    "assessment and does not replace field verification."
)
NOT_ASSESSED = [
    "Soils",
    "Hydrology",
]


def _run(module: str, work: Callable[[], tuple[T, *tuple[SourceRef, ...]]]) -> ModuleOutcome[T]:
    try:
        result, *sources = work()
        return ModuleOutcome(status="ok", result=result, sources=sources)
    except CoverageError as exc:
        return ModuleOutcome(status="unavailable", message=str(exc))
    except LITError as exc:
        log.warning("module failed", extra={"lit_module": module, "reason": str(exc)})
        return ModuleOutcome(status="error", message=str(exc))
    except Exception:
        log.exception("module crashed", extra={"lit_module": module})
        return ModuleOutcome(status="error", message="This module failed unexpectedly.")


def latest_summer(today: date, latitude: float) -> tuple[date, date]:
    """The latest summer with at least a month of images."""
    if latitude < 0:
        return date(today.year - 1, 12, 1), min(today, date(today.year, 2, 28))
    year = today.year if today >= date(today.year, 7, 1) else today.year - 1
    return date(year, 6, 1), min(today, date(year, 8, 31))


class LandscapeEngine:
    def __init__(
        self, client: DataClient | None = None, land_cover: LandCoverProvider | None = None
    ):
        self.client = client or DataClient()
        self.land_cover = land_cover or AnnualNLCDProvider(self.client)
        self.impervious = ImperviousProvider(self.client)
        self.built_type = BuiltTypeProvider(self.client)
        self.elevation = ElevationProvider(self.client)
        self.pixels = SentinelPixelProvider(self.client)
        self.resolve = ResolveProvider(self.client)
        self.epa = EPAProvider(self.client)
        self.sentinel2 = sentinel2_provider(self.client)
        self.landsat = landsat_provider(self.client)

    def resolve_parameters(self, request: ProfileRequest, aoi: AOI) -> ResolvedParameters:
        try:
            years = self.land_cover.years()
        except LITError:
            years = FALLBACK_YEARS
        year = request.land_cover_year if request.land_cover_year is not None else years[-1]
        compare = request.compare_year
        if compare is None:
            compare = years[0] if years[0] < year else None
        elif compare >= year:
            raise LITError("The comparison year must be before the land cover year.")
        end = request.imagery_end or datetime.now(UTC).date()
        start = request.imagery_start or end - timedelta(days=DEFAULT_IMAGERY_DAYS)
        if start > end:
            raise LITError("The imagery start date is after the end date.")
        if (end - start).days > MAX_IMAGERY_DAYS:
            raise LITError("The imagery date range can be at most two years.")
        summer = request.vegetation_dates == "summer"
        today = datetime.now(UTC).date()
        window = latest_summer(today, aoi.centroid[1]) if summer else (start, end)
        return ResolvedParameters(
            land_cover_year=year,
            compare_year=compare,
            imagery_start=start,
            imagery_end=end,
            max_cloud_percent=request.max_cloud_percent,
            low_slope_percent=request.low_slope_percent,
            vegetation_start=window[0],
            vegetation_end=window[1],
        )

    def land_cover_raster(self, aoi: AOI, year: int) -> CategoricalRaster:
        return self.land_cover.fetch(aoi, year)

    def impervious_raster(self, aoi: AOI, year: int) -> CategoricalRaster:
        return self.impervious.fetch(aoi, year)

    def built_type_raster(self, aoi: AOI, year: int) -> CategoricalRaster:
        return self.built_type.fetch(aoi, year)

    def terrain_raster(self, aoi: AOI, layer: str, low_slope_percent: float) -> CategoricalRaster:
        return terrain_map(self.elevation.fetch(aoi), aoi, layer, low_slope_percent)

    def vegetation_image(self, aoi: AOI, scenes: list[SceneFiles], layer: str) -> Reflectance:
        return self.pixels.fetch(aoi, scenes, bands_for(layer))

    def _every_year(
        self, years: list[int], load: Callable[[int], R], analyze: Callable[[Iterator[R]], S]
    ) -> tuple[S, *tuple[SourceRef, ...]]:
        """Load every year, a few at a time, and stop early if the service is failing."""
        missing: list[int] = []
        loaded: list[SourceRef] = []

        def rasters() -> Iterator[R]:
            with ThreadPoolExecutor(max_workers=SERIES_WORKERS) as pool:
                for start in range(0, len(years), SERIES_WORKERS):
                    batch = years[start : start + SERIES_WORKERS]
                    jobs = {y: pool.submit(load, y) for y in batch}
                    for year, job in jobs.items():
                        try:
                            found = job.result()
                        except ProviderError:
                            missing.append(year)
                            continue
                        loaded.extend(raster.source for raster in found)
                        yield found
                    if len(missing) > MAX_MISSING_YEARS:
                        raise ProviderError("Too many years of data could not be loaded.")

        result = analyze(rasters())
        if missing:
            result.warnings.append(f"No data could be loaded for {', '.join(map(str, missing))}.")
        sources = [
            source.model_copy(
                update={
                    "vintage": f"{result.years[0]} to {result.years[-1]}, annual",
                    "request_urls": [
                        u for s in loaded if s.id == source.id for u in s.request_urls
                    ],
                }
            )
            for source in {s.id: s for s in loaded}.values()
        ]
        return result, *sources

    def land_cover_series(self, aoi: AOI) -> tuple[LandCoverSeriesResult, SourceRef]:
        result, source = self._every_year(
            self.land_cover.years(),
            lambda year: (self.land_cover_raster(aoi, year),),
            lambda found: analyze_series((raster for (raster,) in found), aoi),
        )
        source.limitations = CHANGE_LIMITATIONS + source.limitations
        return result, source

    def impervious_series(self, aoi: AOI) -> tuple[ImperviousResult, SourceRef]:
        return self._every_year(
            self.impervious.years(),
            lambda year: (self.impervious_raster(aoi, year),),
            lambda found: analyze_impervious((raster for (raster,) in found), aoi),
        )

    def built_type_series(self, aoi: AOI) -> tuple[BuiltTypeResult, SourceRef, SourceRef]:
        return self._every_year(
            self.built_type.years(),
            lambda year: (self.impervious_raster(aoi, year), self.built_type_raster(aoi, year)),
            lambda found: analyze_built_type(((kind, percent) for percent, kind in found), aoi),
        )

    def characterize(self, request: ProfileRequest) -> LandscapeProfile:
        aoi = build_aoi(request.geometry, request.name)
        if request.boundary_repaired and REPAIR_WARNING not in aoi.warnings:
            aoi.warnings.append(REPAIR_WARNING)
        params = self.resolve_parameters(request, aoi)

        def land_cover() -> tuple[LandCoverResult, SourceRef]:
            raster = current.result()
            return analyze_land_cover(raster, aoi), raster.source

        def change() -> tuple[LandCoverChangeResult, SourceRef]:
            if params.compare_year is None:
                raise CoverageError("Choose a later land cover year to see change.")
            before = self.land_cover_raster(aoi, params.compare_year)
            after = current.result()
            source = after.source.model_copy(
                update={
                    "vintage": f"{before.year} and {after.year}",
                    "request_urls": before.source.request_urls + after.source.request_urls,
                    "limitations": CHANGE_LIMITATIONS + after.source.limitations,
                }
            )
            return analyze_change(before, after, aoi), source

        def impervious() -> tuple[ImperviousResult, SourceRef]:
            # Every series uses the same free service, so take turns.
            wait([jobs["land_cover_series"]])
            return self.impervious_series(aoi)

        def built_type() -> tuple[BuiltTypeResult, SourceRef, SourceRef]:
            percent = jobs["impervious"].result()
            if percent.status == "error":
                raise ProviderError(percent.message or "Impervious surface could not be loaded.")
            return self.built_type_series(aoi)

        def terrain() -> tuple[TerrainResult, SourceRef]:
            raster = self.elevation.fetch(aoi)
            return analyze_terrain(raster, aoi, params.low_slope_percent), raster.source

        def vegetation() -> tuple[VegetationResult, SourceRef]:
            window = (params.vegetation_start, params.vegetation_end, params.max_cloud_percent)
            scenes = self.pixels.choose(aoi, *window)
            names = tuple(dict.fromkeys(b for i in INDICES for b in bands_for(i)))
            image = self.pixels.fetch(aoi, scenes, names)
            return analyze_vegetation(image, aoi, scenes), image.source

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

        with ThreadPoolExecutor(max_workers=12) as pool:
            current = pool.submit(self.land_cover_raster, aoi, params.land_cover_year)
            jobs = {
                "land_cover": pool.submit(_run, "land_cover", land_cover),
                "land_cover_change": pool.submit(_run, "land_cover_change", change),
                "land_cover_series": pool.submit(
                    _run, "land_cover_series", lambda: self.land_cover_series(aoi)
                ),
                "biomes": pool.submit(_run, "biomes", lambda: ecology(self.resolve)),
                "ecoregions": pool.submit(_run, "ecoregions", lambda: ecology(self.epa)),
                "sentinel2": pool.submit(_run, "sentinel2", lambda: imagery(self.sentinel2)),
                "landsat": pool.submit(_run, "landsat", lambda: imagery(self.landsat)),
            }
            jobs["impervious"] = pool.submit(_run, "impervious", impervious)
            jobs["terrain"] = pool.submit(_run, "terrain", terrain)
            jobs["vegetation"] = pool.submit(_run, "vegetation", vegetation)
            jobs["built_type"] = pool.submit(_run, "built_type", built_type)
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
