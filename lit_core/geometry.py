"""AOI parsing, validation and area-preserving projection helpers."""

import json
import math
from typing import Any

import numpy as np
import shapely
from defusedxml import ElementTree
from pyproj import CRS, Geod, Transformer
from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from lit_core.contracts import AOI
from lit_core.errors import InvalidAOIError

ACRES_PER_HECTARE = 2.4710538146716534
MAX_AREA_HA = 250_000
MIN_AREA_HA = 0.1
MAX_BBOX_AREA_HA = 1_000_000
MAX_VERTICES = 10_000
MAX_CROSSINGS = 20_000
REPAIR_WARNING = "The polygon crossed itself and was repaired. Check the outline."

_GEOD = Geod(ellps="WGS84")


def geodesic_area_ha(geometry: BaseGeometry) -> float:
    return abs(_GEOD.geometry_area_perimeter(shapely.orient_polygons(geometry))[0]) / 10_000


def equal_area_crs(geometry: BaseGeometry) -> CRS:
    """Lambert azimuthal equal-area CRS centred on the geometry."""
    c = geometry.centroid
    return CRS.from_proj4(f"+proj=laea +lat_0={c.y:.6f} +lon_0={c.x:.6f} +datum=WGS84 +units=m")


def project(geometry: BaseGeometry, source: Any, target: Any) -> BaseGeometry:
    transformer = Transformer.from_crs(source, target, always_xy=True)
    return shapely.transform(geometry, transformer.transform, interleaved=False)


def polygonal(geometry: BaseGeometry) -> BaseGeometry:
    """Keep only the polygon parts, which overlay and repair can mix with lines and points."""
    if geometry.geom_type in ("Polygon", "MultiPolygon"):
        return geometry
    parts = [g for g in getattr(geometry, "geoms", []) if g.geom_type.endswith("Polygon")]
    return unary_union(parts) if parts else shapely.Polygon()


def _is_area(feature: Any) -> bool:
    geometry = feature.get("geometry") if isinstance(feature, dict) else None
    return isinstance(geometry, dict) and geometry.get("type") in ("Polygon", "MultiPolygon")


def _collect_polygons(data: Any) -> list[BaseGeometry]:
    if not isinstance(data, dict):
        raise InvalidAOIError("GeoJSON must be an object.")
    kind = data.get("type")
    if kind == "FeatureCollection":
        return [g for f in data.get("features") or [] if _is_area(f) for g in _collect_polygons(f)]
    if kind == "Feature":
        return _collect_polygons(data.get("geometry") or {})
    if kind not in ("Polygon", "MultiPolygon"):
        raise InvalidAOIError(f"The area must be a Polygon or MultiPolygon, not {kind!r}.")
    try:
        return [shapely.force_2d(shape(data))]
    except Exception as exc:
        raise InvalidAOIError("The polygon coordinates could not be read.") from exc


def _check_crossings(polygons: list[BaseGeometry]) -> None:
    """Reject outlines whose repair could need far more memory than their size suggests."""
    segments = []
    for ring in shapely.get_rings(polygons):
        points = shapely.get_coordinates(ring)
        segments.append(shapely.linestrings(np.stack([points[:-1], points[1:]], axis=1)))
    if not segments:
        return
    lines = np.concatenate(segments)
    tree = shapely.STRtree(lines)
    # Neighboring segments and shared borders touch, so allow a few contacts per segment.
    remaining = 10 * len(lines) + MAX_CROSSINGS
    for start in range(0, len(lines), 100):
        remaining -= tree.query(lines[start : start + 100], predicate="intersects").shape[1]
        if remaining < 0:
            raise InvalidAOIError("The outline crosses itself too many times. Simplify it.")


def build_aoi(geojson: dict[str, Any], name: str = "Untitled area") -> AOI:
    """Validate any GeoJSON polygon input and return a normalized AOI."""
    crs = geojson.get("crs") if isinstance(geojson, dict) else None
    if crs and not any(k in json.dumps(crs) for k in ("CRS84", "4326")):
        raise InvalidAOIError("GeoJSON must use longitude/latitude (WGS 84) coordinates.")
    polygons = _collect_polygons(geojson)
    if not polygons:
        raise InvalidAOIError("No polygon was found.")
    if sum(shapely.get_num_coordinates(p) for p in polygons) > MAX_VERTICES:
        raise InvalidAOIError(f"The area has more than {MAX_VERTICES:,} vertices. Simplify it.")
    for p in polygons:
        if p.is_empty or not all(math.isfinite(v) for v in p.bounds):
            raise InvalidAOIError("The polygon is empty or has invalid coordinates.")
        w, s, e, n = p.bounds
        if w < -180 or e > 180 or s < -90 or n > 90:
            raise InvalidAOIError("Coordinates must be longitude/latitude in degrees.")

    _check_crossings(polygons)
    warnings = []
    if not all(p.is_valid for p in polygons):
        warnings.append(REPAIR_WARNING)
    geometry = polygonal(unary_union([polygonal(shapely.make_valid(p)) for p in polygons]))
    if geometry.is_empty:
        raise InvalidAOIError("The polygon has no area.")
    geometry = shapely.orient_polygons(shapely.normalize(geometry))

    w, s, e, n = geometry.bounds
    if e - w > 180:
        raise InvalidAOIError("Areas that cross the antimeridian are not supported.")
    area = geodesic_area_ha(geometry)
    if area < MIN_AREA_HA:
        raise InvalidAOIError(f"The area is {area:.3f} ha. The minimum is {MIN_AREA_HA} ha.")
    if area > MAX_AREA_HA:
        raise InvalidAOIError(f"The area is {area:,.0f} ha. The maximum is {MAX_AREA_HA:,} ha.")
    if geodesic_area_ha(shapely.box(w, s, e, n)) > MAX_BBOX_AREA_HA:
        raise InvalidAOIError("The parts of this area are too far apart. Analyze them separately.")

    c = geometry.centroid
    return AOI(
        name=name.strip() or "Untitled area",
        geometry=json.loads(json.dumps(mapping(geometry))),
        bbox=(w, s, e, n),
        centroid=(c.x, c.y),
        area_ha=area,
        area_acres=area * ACRES_PER_HECTARE,
        warnings=warnings,
    )


def parse_kml(content: bytes) -> dict[str, Any]:
    """Extract every polygon from a KML document as GeoJSON."""
    try:
        root = ElementTree.fromstring(content)
    except Exception as exc:
        raise InvalidAOIError("The KML file could not be read.") from exc

    def ring(element: Any) -> list[tuple[float, float]]:
        text = next((n.text for n in element.iter() if n.tag.endswith("coordinates")), None)
        try:
            return [
                (float(lon), float(lat))
                for lon, lat, *_ in (t.split(",") for t in (text or "").split())
            ]
        except ValueError as exc:
            raise InvalidAOIError("The KML file has invalid coordinates.") from exc

    features = []
    for polygon in (n for n in root.iter() if n.tag.rpartition("}")[2] == "Polygon"):
        outer, inner = [], []
        for child in polygon:
            tag = child.tag.rpartition("}")[2]
            if tag == "outerBoundaryIs":
                outer = ring(child)
            elif tag == "innerBoundaryIs":
                inner.append(ring(child))
        if outer:
            geometry = {"type": "Polygon", "coordinates": [outer, *inner]}
            features.append({"type": "Feature", "properties": {}, "geometry": geometry})
    if not features:
        raise InvalidAOIError("No polygon was found in the KML file.")
    return {"type": "FeatureCollection", "features": features}


def parse_upload(filename: str, content: bytes) -> dict[str, Any]:
    if filename.lower().endswith(".kml"):
        return parse_kml(content)
    if filename.lower().endswith((".geojson", ".json")):
        try:
            return json.loads(content)
        except ValueError as exc:
            raise InvalidAOIError("The GeoJSON file could not be read.") from exc
    raise InvalidAOIError("Upload a .geojson, .json or .kml file.")
