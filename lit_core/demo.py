"""Predefined demonstration areas."""

from typing import Any


def _polygon(*ring: tuple[float, float]) -> dict[str, Any]:
    return {"type": "Polygon", "coordinates": [[*map(list, ring), list(ring[0])]]}


DEMO_AREAS: dict[str, dict[str, Any]] = {
    "middle-rio-grande": {
        "name": "Middle Rio Grande transect",
        "description": "West Mesa desert, Corrales farmland, bosque, north Albuquerque and "
        "the Sandia foothills.",
        "geometry": _polygon(
            (-106.80, 35.14), (-106.46, 35.14), (-106.46, 35.25), (-106.80, 35.25)
        ),
    },
    "corrales-bosque": {
        "name": "Corrales bosque",
        "description": "River, riparian woodland and irrigated fields along the Rio Grande.",
        "geometry": _polygon(
            (-106.655, 35.195), (-106.605, 35.215), (-106.585, 35.262), (-106.625, 35.262)
        ),
    },
    "los-lunas": {
        "name": "Los Lunas valley",
        "description": "Farmland, bosque, growing towns and desert south of Albuquerque.",
        "geometry": _polygon(
            (-106.80, 34.76), (-106.66, 34.76), (-106.66, 34.86), (-106.80, 34.86)
        ),
    },
}
