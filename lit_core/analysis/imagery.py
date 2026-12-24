"""Turn STAC items into scene records ranked by date."""

from datetime import date
from typing import Any

import shapely
from shapely.geometry import shape

from lit_core.contracts import AOI, ImageryResult, SceneRef
from lit_core.geometry import equal_area_crs, project
from lit_core.providers.stac import MAX_SCENES


def summarize_scenes(
    items: list[dict[str, Any]],
    aoi: AOI,
    *,
    collection: str,
    preview_asset: str,
    start: date,
    end: date,
    max_cloud: float,
) -> ImageryResult:
    geometry = shape(aoi.geometry)
    crs = equal_area_crs(geometry)
    total = project(geometry, "EPSG:4326", crs).area
    scenes = []
    for item in items:
        properties = item["properties"]
        overlap = shapely.intersection(shapely.make_valid(shape(item["geometry"])), geometry)
        area = 0.0 if overlap.is_empty else project(overlap, "EPSG:4326", crs).area
        self_link = next((x["href"] for x in item["links"] if x["rel"] == "self"), "")
        scenes.append(
            SceneRef(
                id=item["id"],
                collection=item["collection"],
                platform=properties.get("platform", "unknown"),
                acquired_at=properties["datetime"],
                cloud_cover_percent=properties.get("eo:cloud_cover"),
                aoi_coverage_percent=min(100.0, area / total * 100),
                preview_url=item["assets"].get(preview_asset, {}).get("href"),
                stac_url=self_link,
                footprint=item["geometry"],
            )
        )
    scenes.sort(key=lambda s: (s.acquired_at, s.id), reverse=True)
    return ImageryResult(
        collection=collection,
        start=start,
        end=end,
        max_cloud_percent=max_cloud,
        scenes=scenes,
        truncated=len(items) >= MAX_SCENES,
        method=(
            "Scenes intersecting the area were found by STAC search. Cloud cover is the "
            "provider's whole-scene value. Area coverage uses the scene footprint."
        ),
    )
