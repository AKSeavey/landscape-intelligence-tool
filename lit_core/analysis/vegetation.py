"""Greenness, moisture and open water from Sentinel-2 reflectance."""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from lit_core.analysis.land_cover import SMALL_SAMPLE_PIXELS, aoi_mask
from lit_core.contracts import AOI, SceneFiles, Spread, TerrainClass, VegetationResult
from lit_core.errors import CoverageError
from lit_core.providers.base import CategoricalRaster, ClassInfo
from lit_core.providers.sentinel import Reflectance

NODATA = 255


@dataclass(frozen=True)
class Index:
    """Difference of two bands over their sum, from -1 to 1."""

    title: str
    bands: tuple[str, str]
    classes: list[tuple[float, str, str]]  # lower limit, name, color


INDICES = {
    "ndvi": Index(
        "NDVI",
        ("nir", "red"),
        [
            (-1, "Under 0.1: bare, built or water", "#cdb492"),
            (0.1, "0.1 to 0.2: very sparse", "#e6dfa6"),
            (0.2, "0.2 to 0.4: sparse", "#b5d184"),
            (0.4, "0.4 to 0.6: moderate", "#5fae58"),
            (0.6, "Over 0.6: dense", "#17693a"),
        ],
    ),
    "ndmi": Index(
        "NDMI",
        ("nir", "swir16"),
        [
            (-1, "Under -0.2: very dry or bare", "#b5673b"),
            (-0.2, "-0.2 to 0: dry", "#e5bf8a"),
            (0, "0 to 0.2: some moisture", "#cfe3da"),
            (0.2, "0.2 to 0.4: moist", "#74b3c4"),
            (0.4, "Over 0.4: very moist", "#23658c"),
        ],
    ),
    "ndwi": Index(
        "NDWI",
        ("green", "nir"),
        [(-1, "Land", "#ffffff"), (0, "Likely open water", "#1f6fc0")],
    ),
}
COMPOSITES = {"true-color": ("red", "green", "blue"), "false-color": ("nir", "red", "green")}
MAP_LAYERS = (*INDICES, *COMPOSITES)


def bands_for(layer: str) -> tuple[str, ...]:
    return INDICES[layer].bands if layer in INDICES else COMPOSITES[layer]


def index_values(image: Reflectance, layer: str) -> NDArray[np.float32]:
    """Index values, with NaN where cloud, shadow or missing data hide the ground."""
    # Very dark pixels can come out slightly negative, which would push an index past 1.
    first, second = (np.maximum(image.bands[b], 0) for b in INDICES[layer].bands)
    total = first + second
    usable = image.clear & (total > 0)
    values = np.full(total.shape, np.nan, np.float32)
    np.divide(first - second, total, out=values, where=usable)
    return values


def _codes(values: NDArray[np.float32], layer: str) -> NDArray[np.uint8]:
    limits = [low for low, _, _ in INDICES[layer].classes[1:]]
    # Water needs NDWI above 0. The other classes include their lower limit.
    return np.digitize(values, limits, right=layer == "ndwi").astype(np.uint8)


def analyze_vegetation(image: Reflectance, aoi: AOI, scenes: list[SceneFiles]) -> VegetationResult:
    inside = aoi_mask(image, aoi)
    if not inside.any():
        raise CoverageError("This area is too small: it contains no 10 m pixel center.")
    values = {name: index_values(image, name) for name in INDICES}
    shown = inside & np.all([np.isfinite(v) for v in values.values()], axis=0)
    count = int(shown.sum())
    if count == 0:
        raise CoverageError("Clouds or missing data hid the whole area on this date.")
    pixel = image.transform.a
    pixel_ha = pixel**2 / 10_000

    def classes(name: str) -> list[TerrainClass]:
        labels = INDICES[name].classes
        known = values[name][inside & np.isfinite(values[name])]
        counts = np.bincount(_codes(known, name), minlength=len(labels))
        return [
            TerrainClass(
                name=label,
                color=color,
                area_ha=int(n) * pixel_ha,
                percent=int(n) / known.size * 100,
            )
            for (_, label, color), n in zip(labels, counts, strict=True)
        ]

    clear = count / int(inside.sum()) * 100
    observed = scenes[0].acquired_at.date()
    warnings = []
    if clear < 99.95:
        warnings.append(
            f"Cloud, shadow or missing data affects {100 - clear:.1f}% of this area. "
            "Each index's shares describe the pixels that have a value for that index."
        )
    if count < SMALL_SAMPLE_PIXELS:
        warnings.append(
            f"Only {count} pixels fall in this area. Treat percentages as rough estimates."
        )
    if pixel > 10:
        warnings.append(f"This area is large, so LIT averaged the image to {pixel:g} m pixels.")
    season_months = (5, 6, 7, 8, 9) if aoi.centroid[1] >= 0 else (11, 12, 1, 2, 3)
    if observed.month not in season_months and abs(aoi.centroid[1]) > 23.5:
        warnings.append(
            "This image is from outside the main growing season, when many plants are dormant."
        )
    water = classes("ndwi")[1]
    return VegetationResult(
        observed=observed,
        scenes=scenes,
        pixel_size_m=pixel,
        clear_percent=clear,
        ndvi=Spread.of(values["ndvi"][inside & np.isfinite(values["ndvi"])]),
        ndvi_classes=classes("ndvi"),
        ndmi=Spread.of(values["ndmi"][inside & np.isfinite(values["ndmi"])]),
        ndmi_classes=classes("ndmi"),
        water_ha=water.area_ha,
        water_percent=water.percent,
        method=(
            "LIT ranked days by coverage and then by cloud, checked up to three, and used the one "
            "that showed the most of this area. Pixels marked as cloud, cloud shadow, snow or "
            "defective were left out. Greenness is NDVI: (near infrared - red) / (near infrared + "
            "red). Moisture is NDMI: (near infrared - shortwave infrared) / (near infrared + "
            "shortwave infrared), and describes plants best where cover is dense. Likely open "
            "water has NDWI above 0: (green - near infrared) / (green + near infrared). Dark "
            "roofs, pavement and shade can look like water. Class limits are general guides, not "
            "local calibration."
        ),
        warnings=warnings,
    )


def vegetation_map(image: Reflectance, layer: str) -> CategoricalRaster:
    """One index as display classes."""
    values = index_values(image, layer)
    return CategoricalRaster(
        data=np.where(np.isfinite(values), _codes(values, layer), NODATA).astype(np.uint8),
        transform=image.transform,
        crs=image.crs,
        nodata=NODATA,
        legend={i: ClassInfo(n, n, c) for i, (_, n, c) in enumerate(INDICES[layer].classes)},
        classification_system=f"LIT vegetation: {INDICES[layer].title}",
        year=None,
        source=image.source,
    )


def composite(image: Reflectance, aoi: AOI, layer: str) -> NDArray[np.uint8]:
    """Three display bands, each stretched to its own range within the area. 0 is no data."""
    inside = aoi_mask(image, aoi)
    stretched = []
    for name in COMPOSITES[layer]:
        band = image.bands[name]
        known = inside & np.isfinite(band)
        sample = band[known & image.clear]
        low, high = np.percentile(sample if sample.size else [0, 1], [1, 99])
        scaled = np.clip((np.nan_to_num(band) - low) / max(high - low, 1e-4), 0, 1)
        stretched.append(np.where(known, 1 + np.round(scaled**0.8 * 254), 0).astype(np.uint8))
    return np.stack(stretched)
