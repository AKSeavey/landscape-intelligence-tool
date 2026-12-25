"""Input and output contracts shared by providers, analyses, the API and exports."""

from datetime import date, datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.3"
T = TypeVar("T")


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AOI(Contract):
    """A validated area of interest in EPSG:4326."""

    name: str
    geometry: dict[str, Any]
    bbox: tuple[float, float, float, float]
    centroid: tuple[float, float]
    area_ha: float = Field(description="Geodesic area on the WGS 84 ellipsoid")
    area_acres: float
    warnings: list[str] = []


class SourceRef(Contract):
    """Where a result came from. Every module result carries at least one."""

    id: str
    title: str
    publisher: str
    version: str
    vintage: str
    resolution: str
    landing_page: str
    license: str
    attribution: str
    limitations: list[str]
    request_urls: list[str] = []
    accessed_at: datetime | None = None


class LandCoverClass(Contract):
    code: int
    name: str
    group: str
    color: str
    pixels: int
    area_ha: float
    area_acres: float
    percent: float


class LandCoverResult(Contract):
    classification_system: str
    year: int
    classes: list[LandCoverClass]
    pixel_size_m: float
    valid_pixels: int
    nodata_pixels: int
    mapped_area_ha: float
    coverage_percent: float
    method: str
    warnings: list[str] = []


class ChangeItem(Contract):
    """Area of one class or broad group in both years."""

    code: int | None
    name: str
    color: str | None
    start_ha: float
    end_ha: float
    gain_ha: float
    loss_ha: float
    net_ha: float


class Transition(Contract):
    from_code: int | None
    from_name: str
    to_code: int | None
    to_name: str
    pixels: int
    area_ha: float
    percent: float = Field(description="Share of the compared area")


class ChangeLevel(Contract):
    items: list[ChangeItem]
    transitions: list[Transition]
    changed_pixels: int
    changed_area_ha: float
    changed_percent: float


class LandCoverChangeResult(Contract):
    classification_system: str
    start_year: int
    end_year: int
    groups: ChangeLevel
    classes: ChangeLevel
    compared_pixels: int
    compared_area_ha: float
    coverage_percent: float
    method: str
    warnings: list[str] = []


class SeriesItem(Contract):
    """One class or broad group. Lists line up with the years of the series."""

    name: str
    color: str
    area_ha: list[float]
    percent: list[float]


class LandCoverSeriesResult(Contract):
    classification_system: str
    years: list[int]
    groups: list[SeriesItem]
    classes: list[SeriesItem]
    method: str
    warnings: list[str] = []


class ImperviousResult(Contract):
    """Lists line up with years."""

    years: list[int]
    average_percent: list[float] = Field(description="Average impervious cover of the mapped area")
    surface_ha: list[float] = Field(description="Area of the impervious surface itself")
    bands: list[SeriesItem] = Field(description="Land grouped by how impervious it is")
    method: str
    warnings: list[str] = []


class BuiltTypeResult(Contract):
    """Impervious surface split into roads and everything else. Lists line up with years."""

    years: list[int]
    types: list[SeriesItem] = Field(
        description="Impervious area, with its share of the mapped area"
    )
    method: str
    warnings: list[str] = []


class Spread(Contract):
    min: float
    median: float
    mean: float
    p90: float = Field(description="90th percentile: a tenth of the area is above this")
    max: float


class TerrainClass(Contract):
    name: str
    color: str
    area_ha: float
    percent: float


class Patch(Contract):
    area_ha: float
    location: tuple[float, float] | None = Field(description="Longitude and latitude inside it")


class LowSlope(Contract):
    max_percent: float
    area_ha: float
    percent: float
    min_patch_ha: float
    patch_count: int = Field(description="Contiguous areas of at least min_patch_ha")
    patch_area_ha: float
    largest: list[Patch]


class TerrainResult(Contract):
    pixel_size_m: float
    coverage_percent: float
    elevation_m: Spread
    relief_m: float = Field(description="Highest minus lowest elevation")
    elevation_bands: list[TerrainClass]
    slope_percent: Spread
    slope_degrees: Spread
    slope_classes: list[TerrainClass]
    aspect_classes: list[TerrainClass]
    ruggedness_m: Spread
    low_slope: LowSlope
    method: str
    warnings: list[str] = []


class EcoregionOverlap(Contract):
    system: Literal["RESOLVE 2017", "EPA Level IV"]
    code: str
    name: str
    hierarchy: dict[str, str]
    area_ha: float
    percent: float
    geometry: dict[str, Any]


class EcologyGroup(Contract):
    """Total for a parent level, such as a biome holding several ecoregions."""

    level: str
    name: str
    area_ha: float
    percent: float


class EcologyResult(Contract):
    system: Literal["RESOLVE 2017", "EPA Level IV"]
    groups: list[EcologyGroup]
    regions: list[EcoregionOverlap]
    unmapped_percent: float
    method: str
    warnings: list[str] = []


class SceneRef(Contract):
    id: str
    collection: str
    platform: str
    acquired_at: datetime
    cloud_cover_percent: float | None
    aoi_coverage_percent: float
    preview_url: str | None
    stac_url: str
    footprint: dict[str, Any]


class ImageryResult(Contract):
    collection: str
    start: date
    end: date
    max_cloud_percent: float
    scenes: list[SceneRef]
    truncated: bool
    method: str


class ModuleOutcome(Contract, Generic[T]):
    """Result of one module. A failed module never blocks the others."""

    status: Literal["ok", "unavailable", "error"]
    message: str | None = None
    result: T | None = None
    sources: list[SourceRef] = []


class ProfileRequest(Contract):
    geometry: dict[str, Any]
    name: str = Field("Untitled area", min_length=1, max_length=120)
    boundary_repaired: bool = Field(
        False, description="Set when the geometry was already repaired by LIT"
    )
    land_cover_year: int | None = Field(None, description="Defaults to the latest year")
    compare_year: int | None = Field(
        None, description="Earlier year for land cover change. Defaults to the first year"
    )
    imagery_start: date | None = None
    imagery_end: date | None = None
    max_cloud_percent: float = Field(20, ge=0, le=100)
    low_slope_percent: float = Field(
        5, gt=0, le=100, description="Steepest slope that counts as low slope"
    )


class ResolvedParameters(Contract):
    land_cover_year: int
    compare_year: int | None
    imagery_start: date
    imagery_end: date
    max_cloud_percent: float
    low_slope_percent: float


class LandscapeProfile(Contract):
    schema_version: str = SCHEMA_VERSION
    id: str
    lit_version: str
    generated_at: datetime
    aoi: AOI
    parameters: ResolvedParameters
    land_cover: ModuleOutcome[LandCoverResult]
    land_cover_change: ModuleOutcome[LandCoverChangeResult]
    land_cover_series: ModuleOutcome[LandCoverSeriesResult]
    impervious: ModuleOutcome[ImperviousResult]
    built_type: ModuleOutcome[BuiltTypeResult]
    terrain: ModuleOutcome[TerrainResult]
    biomes: ModuleOutcome[EcologyResult]
    ecoregions: ModuleOutcome[EcologyResult]
    sentinel2: ModuleOutcome[ImageryResult]
    landsat: ModuleOutcome[ImageryResult]
    not_assessed: list[str]
    disclaimer: str
