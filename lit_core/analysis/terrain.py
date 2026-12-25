"""Slope, aspect, ruggedness and low-slope areas from an elevation raster."""

import math
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from numpy.typing import NDArray
from pyproj import Transformer
from rasterio.features import rasterize, shapes
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from lit_core.analysis.land_cover import SMALL_SAMPLE_PIXELS, aoi_mask
from lit_core.contracts import AOI, LowSlope, Patch, Spread, TerrainClass, TerrainResult
from lit_core.errors import CoverageError
from lit_core.geometry import ACRES_PER_HECTARE
from lit_core.providers.base import CategoricalRaster, ClassInfo
from lit_core.providers.elevation import ElevationRaster

NODATA = 255
LEVEL_PERCENT = 2
SLOPE_CLASSES = [
    (0, "Under 2%", "#1a7f5a"),
    (2, "2 to 5%", "#8cc97b"),
    (5, "5 to 10%", "#e9e38a"),
    (10, "10 to 15%", "#f2b45c"),
    (15, "15 to 25%", "#de6b3c"),
    (25, "Over 25%", "#8f2331"),
]
ASPECTS = [
    ("North", "#4a6fb3"),
    ("Northeast", "#5aa7b8"),
    ("East", "#7dbb6d"),
    ("Southeast", "#d6cf4e"),
    ("South", "#e8963c"),
    ("Southwest", "#d4553f"),
    ("West", "#b0508f"),
    ("Northwest", "#7659a8"),
    (f"Nearly level (under {LEVEL_PERCENT}%)", "#d5d8d4"),
]
ELEVATION_RAMP = ["#3f7f5f", "#a9bf7f", "#e6d9a2", "#c69a63", "#94664a", "#f1ece6"]
MAX_BANDS = 12
SHADES = 20
MIN_PATCH_HA = 1
LISTED_PATCHES = 5
MAP_LAYERS = ("elevation", "slope", "aspect", "hillshade", "low-slope")


@dataclass(frozen=True)
class Terrain:
    """Per-pixel terrain. Each surface uses the pixel and its eight neighbors."""

    raster: ElevationRaster
    aoi: AOI

    @property
    def pixel(self) -> float:
        return self.raster.transform.a

    def _neighbor(self, down: int, right: int) -> NDArray[np.float32]:
        padded = np.pad(self.raster.data, 1, constant_values=np.nan)
        rows, cols = self.raster.data.shape
        return padded[1 + down : 1 + down + rows, 1 + right : 1 + right + cols]

    @cached_property
    def known(self) -> NDArray[np.bool_]:
        """Pixels in the AOI with an elevation."""
        return aoi_mask(self.raster, self.aoi) & np.isfinite(self.raster.data)

    @cached_property
    def inside(self) -> NDArray[np.bool_]:
        """Pixels in the AOI with a slope, which also needs all eight neighbors."""
        return self.known & np.isfinite(self.slope)

    @cached_property
    def gradient(self) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
        """Rise per meter toward grid east and grid north (Horn 1981)."""
        n = self._neighbor
        east = (n(-1, 1) + 2 * n(0, 1) + n(1, 1)) - (n(-1, -1) + 2 * n(0, -1) + n(1, -1))
        north = (n(-1, -1) + 2 * n(-1, 0) + n(-1, 1)) - (n(1, -1) + 2 * n(1, 0) + n(1, 1))
        # The center pixel does not enter the formula, but a missing one has no slope.
        gap = 0 * self.raster.data
        return east / (8 * self.pixel) + gap, north / (8 * self.pixel) + gap

    @cached_property
    def slope(self) -> NDArray[np.float32]:
        """Percent."""
        return np.hypot(*self.gradient) * 100

    @cached_property
    def aspect(self) -> NDArray[np.float32]:
        """Downhill direction in degrees clockwise from true north."""
        east, north = self.gradient
        lon, lat = self.aoi.centroid
        to_grid = Transformer.from_crs("EPSG:4326", self.raster.crs, always_xy=True).transform
        (x0, y0), (x1, y1) = to_grid(lon, lat), to_grid(lon, lat + 0.001)
        true_north = math.degrees(math.atan2(x1 - x0, y1 - y0))
        return (np.degrees(np.arctan2(-east, -north)) - true_north) % 360

    @cached_property
    def ruggedness(self) -> NDArray[np.float32]:
        """Terrain ruggedness index in meters (Riley et al. 1999)."""
        total = np.zeros_like(self.raster.data)
        for down in (-1, 0, 1):
            for right in (-1, 0, 1):
                total += (self._neighbor(down, right) - self.raster.data) ** 2
        return np.sqrt(total)

    @cached_property
    def hillshade(self) -> NDArray[np.float32]:
        """Light from the northwest, 45 degrees above the horizon, from 0 to 1."""
        east, north = self.gradient
        shade = (1 + (east - north) / math.sqrt(2)) / np.sqrt(2 * (1 + east**2 + north**2))
        return np.clip(shade, 0, 1)

    @cached_property
    def slope_codes(self) -> NDArray[np.uint8]:
        starts = [low for low, _, _ in SLOPE_CLASSES]
        return np.digitize(self.slope, starts[1:]).astype(np.uint8)

    @cached_property
    def aspect_codes(self) -> NDArray[np.uint8]:
        sectors = np.floor((np.nan_to_num(self.aspect) + 22.5) / 45).astype(int) % 8
        return np.where(self.slope < LEVEL_PERCENT, 8, sectors).astype(np.uint8)

    @cached_property
    def bands(self) -> tuple[float, int, int]:
        """Band height in meters, first band number and band count for the AOI."""
        values = self.raster.data[self.known]
        low, high = float(values.min()), float(values.max())
        sizes = (n * 10**p for p in range(4) for n in (1, 2, 5))
        for size in sizes:
            first = math.floor(low / size)
            count = math.floor(high / size) - first + 1
            if count <= MAX_BANDS:
                return size, first, count
        raise ValueError("The elevation range is too large.")

    @cached_property
    def band_codes(self) -> NDArray[np.int64]:
        size, first, count = self.bands
        codes = np.floor(np.nan_to_num(self.raster.data) / size).astype(int) - first
        return np.clip(codes, 0, count - 1)

    def low(self, max_percent: float) -> tuple[NDArray[np.bool_], list[BaseGeometry]]:
        """Low-slope pixels, and the contiguous areas of at least MIN_PATCH_HA, largest first."""
        low = self.inside & (self.slope <= max_percent)
        outlines = shapes(
            low.astype(np.uint8), mask=low, connectivity=4, transform=self.raster.transform
        )
        areas = [shape(outline) for outline, _ in outlines]
        areas = [a for a in areas if a.area >= MIN_PATCH_HA * 10_000]
        return low, sorted(areas, key=lambda a: -a.area)


def band_names(terrain: Terrain) -> list[tuple[str, str]]:
    size, first, count = terrain.bands
    ramp = np.array([[int(c[i : i + 2], 16) for i in (1, 3, 5)] for c in ELEVATION_RAMP])
    names = []
    for band in range(count):
        at = band / max(1, count - 1) * (len(ramp) - 1)
        color = [round(np.interp(at, range(len(ramp)), ramp[:, i])) for i in range(3)]
        low = (first + band) * size
        name = f"{low:,} to {low + size:,} m"
        names.append((name, "#{:02x}{:02x}{:02x}".format(*color)))
    return names


def _spread(values: NDArray[np.float32]) -> Spread:
    values = values.astype(np.float64)
    median, p90 = np.percentile(values, [50, 90])
    return Spread(
        min=float(values.min()),
        median=float(median),
        mean=float(values.mean()),
        p90=float(p90),
        max=float(values.max()),
    )


def analyze_terrain(raster: ElevationRaster, aoi: AOI, max_percent: float) -> TerrainResult:
    terrain = Terrain(raster, aoi)
    known, inside = terrain.known, terrain.inside
    total, wanted = int(inside.sum()), int(aoi_mask(raster, aoi).sum())
    covered = int(known.sum()) / wanted if wanted else 0
    if wanted == 0:
        raise CoverageError(
            f"This area is too small: it contains no {terrain.pixel:g} m pixel center."
        )
    if total == 0:
        raise CoverageError("USGS 3DEP has no elevation data in this area.")
    pixel_ha = terrain.pixel**2 / 10_000

    def classes(
        codes: NDArray, labels: list[tuple[str, str]], where: NDArray[np.bool_] = inside
    ) -> list[TerrainClass]:
        counts = np.bincount(codes[where], minlength=len(labels))
        return [
            TerrainClass(
                name=name,
                color=color,
                area_ha=int(count) * pixel_ha,
                percent=int(count) / int(counts.sum()) * 100,
            )
            for (name, color), count in zip(labels, counts, strict=True)
        ]

    low, areas = terrain.low(max_percent)
    to_lonlat = Transformer.from_crs(raster.crs, "EPSG:4326", always_xy=True).transform
    points = [a.representative_point() for a in areas[:LISTED_PATCHES]]
    slope = terrain.slope[inside]
    elevation = _spread(raster.data[known])

    warnings = []
    if total < SMALL_SAMPLE_PIXELS:
        warnings.append(
            f"Only {total} elevation pixels fall in this area. Treat percentages as rough "
            "estimates, and use a site survey for design."
        )
    if covered < 0.9995:
        warnings.append(f"{100 - covered * 100:.1f}% of this area has no elevation data.")
    sloped = total / wanted
    if covered - sloped > 0.0005:
        warnings.append(
            f"{(covered - sloped) * 100:.1f}% of this area has an elevation but no slope, because "
            "it lies beside missing data. Slope results leave it out."
        )
    if terrain.pixel > 10:
        warnings.append(
            "This area is large, so LIT used 30 m elevation. It smooths steep slopes more than "
            "the 10 m data used for smaller areas."
        )
    return TerrainResult(
        pixel_size_m=terrain.pixel,
        coverage_percent=covered * 100,
        elevation_m=elevation,
        relief_m=elevation.max - elevation.min,
        elevation_bands=classes(terrain.band_codes, band_names(terrain), known),
        slope_percent=_spread(slope),
        slope_degrees=_spread(np.degrees(np.arctan(slope / 100))),
        slope_classes=classes(terrain.slope_codes, [(n, c) for _, n, c in SLOPE_CLASSES]),
        aspect_classes=classes(terrain.aspect_codes, ASPECTS),
        ruggedness_m=_spread(terrain.ruggedness[inside]),
        low_slope=LowSlope(
            max_percent=max_percent,
            area_ha=int(low.sum()) * pixel_ha,
            percent=int(low.sum()) / total * 100,
            min_patch_ha=MIN_PATCH_HA,
            patch_count=len(areas),
            patch_area_ha=sum(a.area for a in areas) / 10_000,
            largest=[
                Patch(area_ha=a.area / 10_000, location=to_lonlat(p.x, p.y))
                for a, p in zip(areas, points, strict=False)
            ],
        ),
        method=(
            f"Bare-earth elevation was read as {terrain.pixel:g} m pixels in UTM "
            f"({raster.crs}) with bilinear resampling. Slope and aspect use each pixel and its "
            "eight neighbors (Horn 1981), with aspect measured from true north. Ruggedness is the "
            "terrain ruggedness index of Riley et al. (1999), which depends on pixel size. "
            "Contiguous low-slope areas join pixels that share an edge and are at least "
            f"{MIN_PATCH_HA} ha ({MIN_PATCH_HA * ACRES_PER_HECTARE:.1f} acres). Pixels count when "
            "their centers fall inside the area."
        ),
        warnings=warnings,
    )


def _shaded(color: str, light: float) -> str:
    channels = [round(int(color[i : i + 2], 16) * light) for i in (1, 3, 5)]
    return "#{:02x}{:02x}{:02x}".format(*channels)


def terrain_map(
    raster: ElevationRaster, aoi: AOI, layer: str, max_percent: float
) -> CategoricalRaster:
    """One terrain layer as display classes."""
    terrain = Terrain(raster, aoi)
    known = terrain.inside
    if layer == "slope":
        codes, labels = terrain.slope_codes, [(n, c) for _, n, c in SLOPE_CLASSES]
    elif layer == "aspect":
        codes, labels = terrain.aspect_codes, ASPECTS
    elif layer == "low-slope":
        low, areas = terrain.low(max_percent)
        codes = low.astype(np.uint8)
        if areas:
            rasterize(areas, out=codes, transform=raster.transform, default_value=2)
        labels = [("Steeper", "#ffffff"), ("Smaller patches", "#a8d5a2"), ("Contiguous", "#1a7f5a")]
    elif layer == "hillshade":
        codes = np.round(np.nan_to_num(terrain.hillshade) * 250)
        labels = [(f"{n}", _shaded("#ffffff", n / 250)) for n in range(251)]
    else:
        known = terrain.known
        level = math.sqrt(0.5)
        shade = np.round(np.nan_to_num(terrain.hillshade, nan=level) * (SHADES - 1)).astype(int)
        codes = terrain.band_codes * SHADES + shade
        # Level ground has a light of 0.71 and keeps the legend color.
        light = [min(1.0, 0.35 + 0.92 * n / (SHADES - 1)) for n in range(SHADES)]
        labels = [(n, _shaded(c, v)) for n, c in band_names(terrain) for v in light]
    return CategoricalRaster(
        data=np.where(known, codes, NODATA).astype(np.uint8),
        transform=raster.transform,
        crs=raster.crs,
        nodata=NODATA,
        legend={i: ClassInfo(name, name, color) for i, (name, color) in enumerate(labels)},
        classification_system=f"LIT terrain: {layer}",
        year=None,
        source=raster.source,
    )
