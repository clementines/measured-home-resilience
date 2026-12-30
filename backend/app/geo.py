from __future__ import annotations

import math
from typing import Any, Iterable

from pyproj import Transformer
from shapely.geometry import Point, Polygon, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform as shp_transform


def esri_rings_to_polygon(rings: list) -> Polygon | None:
    if not rings:
        return None
    exterior = rings[0]
    holes = rings[1:] if len(rings) > 1 else []
    try:
        poly = Polygon(exterior, holes)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty:
            return None
        if poly.geom_type == "MultiPolygon":
            poly = max(poly.geoms, key=lambda g: g.area)
        return poly
    except Exception:
        return None


def geojson_to_geom(geojson: dict | str) -> BaseGeometry:
    if isinstance(geojson, str):
        import json

        geojson = json.loads(geojson)
    return shape(geojson)


def geom_to_geojson(geom: BaseGeometry) -> dict[str, Any]:
    return mapping(geom)


def local_transformers(lon: float, lat: float) -> tuple[Transformer, Transformer]:
    zone = int((lon + 180) // 6) + 1
    epsg = 32600 + zone if lat >= 0 else 32700 + zone
    to_m = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    to_ll = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    return to_m, to_ll


def project_geom(geom: BaseGeometry, transformer: Transformer) -> BaseGeometry:
    return shp_transform(lambda x, y, z=None: transformer.transform(x, y), geom)


def area_m2(geom: BaseGeometry) -> float:
    centroid = geom.centroid
    to_m, _ = local_transformers(centroid.x, centroid.y)
    return float(project_geom(geom, to_m).area)


def meters_between(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    to_m, _ = local_transformers((lon1 + lon2) / 2, (lat1 + lat2) / 2)
    x1, y1 = to_m.transform(lon1, lat1)
    x2, y2 = to_m.transform(lon2, lat2)
    return math.hypot(x2 - x1, y2 - y1)


def bbox_around(lon: float, lat: float, meters: float) -> tuple[float, float, float, float]:
    dlat = meters / 111_320
    dlon = meters / (111_320 * max(0.2, math.cos(math.radians(lat))))
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def point_in_geom(lon: float, lat: float, geom: BaseGeometry) -> bool:
    return bool(geom.covers(Point(lon, lat)) or geom.distance(Point(lon, lat)) < 1e-8)


def as_polygon(geom: BaseGeometry) -> Polygon | None:
    if geom.is_empty:
        return None
    if geom.geom_type == "Polygon":
        return geom
    if geom.geom_type == "MultiPolygon":
        return max(geom.geoms, key=lambda g: g.area)
    return None


def normalize_token(value: str | None) -> str:
    if not value:
        return ""
    return "".join(ch for ch in value.upper() if ch.isalnum() or ch.isspace()).strip()


def address_number(value: str | None) -> str:
    if not value:
        return ""
    digits = []
    for ch in value.strip():
        if ch.isdigit():
            digits.append(ch)
        elif digits:
            break
    return "".join(digits)


def shared_wall_length_m(a: BaseGeometry, b: BaseGeometry) -> float:
    if a is None or b is None:
        return 0.0
    inter = a.buffer(0.4).intersection(b.buffer(0.4))
    if inter.is_empty:
        return 0.0
    # Approximate shared boundary from the overlap of slightly buffered edges.
    boundary = a.boundary.intersection(b.buffer(0.6))
    try:
        return float(boundary.length)
    except Exception:
        return 0.0


def rings_from_polygon(poly: Polygon) -> list[list[list[float]]]:
    rings = [list(map(list, poly.exterior.coords))]
    for hole in poly.interiors:
        rings.append(list(map(list, hole.coords)))
    return rings
