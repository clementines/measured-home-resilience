from __future__ import annotations

from typing import Any

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union
from shapely.validation import make_valid

from ..geo import as_polygon, geojson_to_geom, project_geom

DRIVEWAY_FEATURES = {"Paved Driveway", "Unpaved Driveway"}
SIDEWALK_FEATURES = {"Sidewalk"}
DECK_FEATURES = {"Covered Deck", "Uncovered Deck"}
PATIO_FEATURES = {"Patio"}
PAVEMENT_FEATURES = {"Pavement"}


def polygons_from_geojson(geojson: dict[str, Any] | None) -> list[Polygon]:
    if not geojson:
        return []
    try:
        geom = geojson_to_geom(geojson)
    except Exception:
        return []
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if geom.geom_type == "MultiPolygon":
        return [g for g in geom.geoms if not g.is_empty]
    if geom.geom_type == "GeometryCollection":
        out = []
        for part in geom.geoms:
            out.extend(polygons_from_geojson(part.__geo_interface__))
        return out
    return []


def lines_from_geojson(geojson: dict[str, Any] | None) -> list[LineString]:
    if not geojson:
        return []
    try:
        geom = geojson_to_geom(geojson)
    except Exception:
        return []
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if geom.geom_type == "MultiLineString":
        return [g for g in geom.geoms if not g.is_empty]
    return []


def clip_features_to_site(features: list[dict[str, Any]], parcel_m, frontage_m, to_m, kind_key: str) -> list[dict[str, Any]]:
    site = parcel_m
    if parcel_m is not None and frontage_m is not None:
        site = unary_union([parcel_m, frontage_m])
    elif parcel_m is None:
        site = frontage_m
    kept = []
    for item in features:
        geoms = polygons_from_geojson(item.get("geometry"))
        for geom in geoms:
            local = project_geom(geom, to_m)
            poly = as_polygon(local)
            if poly is None:
                continue
            if site is not None:
                clipped = as_polygon(poly.intersection(site.buffer(0.4)))
                if clipped is None or clipped.area < 0.8:
                    continue
                poly = clipped
            kept.append({**item, "polygon_m": poly, "kind": item.get(kind_key)})
    return kept


def street_edge_geometry(parcel_m, sidewalk_polys, sidewalk_lines_m, pavement_polys):
    candidates = []
    for poly in sidewalk_polys + pavement_polys:
        candidates.append(poly)
    for line in sidewalk_lines_m:
        candidates.append(line)
    if not candidates or parcel_m is None:
        return None
    union = unary_union(candidates)
    return union


def split_yards(parcel_m: Polygon, occupied_m, street_geom) -> dict[str, Any]:
    remainder = parcel_m
    if occupied_m is not None and not occupied_m.is_empty:
        remainder = parcel_m.difference(occupied_m)
    remainder = _clean_poly(remainder)
    if remainder is None or remainder.is_empty:
        return {"front": None, "side": None, "back": None, "remainder": None, "omission": "Parcel remainder after building and hardscape is empty."}
    if street_geom is None:
        return {
            "front": None,
            "side": None,
            "back": None,
            "remainder": remainder,
            "omission": "No sidewalk or street edge was published, so yards were not split into front, side, and back.",
        }
    edges = _parcel_edges(parcel_m)
    if not edges:
        return {"front": remainder, "side": None, "back": None, "remainder": remainder, "omission": None}
    ranked = sorted(edges, key=lambda edge: edge.distance(street_geom))
    front_edge = ranked[0]
    back_edge = max(edges, key=lambda edge: edge.distance(street_geom))
    classified = []
    front_vec = _edge_vector(front_edge)
    for edge in edges:
        parallel = abs(_dot(_edge_vector(edge), front_vec))
        if edge.equals(front_edge) or (edge.distance(street_geom) <= front_edge.distance(street_geom) + 1.2 and parallel > 0.75):
            label = "front"
        elif edge.equals(back_edge) or (parallel > 0.75 and edge.distance(front_edge) > 4.0):
            label = "back"
        else:
            label = "side"
        classified.append((label, edge))
    buckets = {"front": [], "side": [], "back": []}
    pieces = []
    geoms = [remainder] if remainder.geom_type == "Polygon" else list(getattr(remainder, "geoms", [remainder]))
    from shapely.ops import triangulate

    for geom in geoms:
        if geom.geom_type != "Polygon":
            continue
        tris = [tri for tri in triangulate(geom) if geom.contains(tri.centroid) or geom.buffer(0.05).contains(tri.centroid)]
        pieces.extend(tris or [geom])
    for piece in pieces:
        label, _edge = min(classified, key=lambda item: piece.centroid.distance(item[1]))
        buckets[label].append(piece)
    if not any(buckets.values()):
        for label, edge in classified:
            piece = _clean_poly(remainder.intersection(edge.buffer(parcel_m.length)))
            if piece is not None:
                buckets[label].append(piece)
    return {
        "front": _union_or_none(buckets["front"]),
        "side": _union_or_none(buckets["side"]),
        "back": _union_or_none(buckets["back"]),
        "remainder": remainder,
        "omission": None,
        "front_edge": front_edge,
    }


def extract_fences(parcel_m: Polygon, mx, my, zs, classes, ground_z: float) -> list[LineString]:
    if parcel_m is None or mx is None or len(mx) == 0:
        return []
    fences = []
    coords = list(parcel_m.exterior.coords)
    for i in range(len(coords) - 1):
        edge = LineString([coords[i], coords[i + 1]])
        if edge.length < 3.0:
            continue
        samples = max(6, int(edge.length / 0.7))
        hits = []
        for k in range(samples + 1):
            pt = edge.interpolate(k / samples, normalized=True)
            dist = np.hypot(mx - pt.x, my - pt.y)
            near = dist <= 1.15
            if classes is not None and len(classes) == len(mx):
                near = near & (classes != 6) & (classes != 2)
            height = zs - ground_z
            support = near & (height >= 0.8) & (height <= 2.2)
            hits.append(bool(support.sum() >= 2))
        run_start = None
        for idx, hit in enumerate(hits + [False]):
            if hit and run_start is None:
                run_start = idx
            elif not hit and run_start is not None:
                if idx - run_start >= 4:
                    a = edge.interpolate(run_start / samples, normalized=True)
                    b = edge.interpolate(min(idx, samples) / samples, normalized=True)
                    if a.distance(b) >= 2.4:
                        fences.append(LineString([(a.x, a.y), (b.x, b.y)]))
                run_start = None
    return fences


def supported_decks(deck_items: list[dict[str, Any]], mx, my, zs, ground_z: float) -> tuple[list[dict[str, Any]], list[str]]:
    kept = []
    omissions = []
    if mx is None or len(mx) == 0:
        if deck_items:
            omissions.append("Deck polygons were published, but LiDAR height was unavailable, so decks were omitted.")
        return kept, omissions
    from shapely import contains_xy

    for item in deck_items:
        poly = item["polygon_m"]
        inside = contains_xy(poly.buffer(0.3), mx, my)
        if inside.sum() < 6:
            omissions.append(f"{item.get('feature') or 'Deck'} polygon omitted because LiDAR height inside it was too sparse.")
            continue
        rise = float(np.median(zs[inside]) - ground_z)
        if rise < 0.28 or rise > 1.8:
            omissions.append(
                f"{item.get('feature') or 'Deck'} polygon omitted because LiDAR height ({rise:.2f} m) does not support a deck above grade."
            )
            continue
        kept.append({**item, "height_m": round(rise, 2)})
    return kept, omissions


def local_lines(lines_ll, to_m, origin_x, origin_y):
    out = []
    for line in lines_ll:
        projected = project_geom(line, to_m)
        coords = [(float(x - origin_x), float(y - origin_y)) for x, y in projected.coords]
        if len(coords) >= 2:
            out.append(coords)
    return out


def _edge_vector(edge: LineString) -> tuple[float, float]:
    x1, y1 = edge.coords[0]
    x2, y2 = edge.coords[-1]
    length = max(edge.length, 1e-6)
    return ((x2 - x1) / length, (y2 - y1) / length)


def _dot(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _parcel_edges(parcel_m: Polygon) -> list[LineString]:
    coords = list(parcel_m.exterior.coords)
    edges = []
    for i in range(len(coords) - 1):
        edge = LineString([coords[i], coords[i + 1]])
        if edge.length >= 1.5:
            edges.append(edge)
    return edges


def _clean_poly(geom):
    if geom is None or geom.is_empty:
        return None
    try:
        geom = make_valid(geom)
    except Exception:
        pass
    if geom.geom_type == "Polygon":
        return geom if geom.area > 0 else None
    if geom.geom_type == "MultiPolygon":
        parts = [g for g in geom.geoms if g.area >= 0.4]
        if not parts:
            return None
        return unary_union(parts)
    if geom.geom_type == "GeometryCollection":
        parts = [g for g in geom.geoms if g.geom_type in {"Polygon", "MultiPolygon"}]
        return _clean_poly(unary_union(parts)) if parts else None
    return None


def _union_or_none(parts):
    if not parts:
        return None
    merged = _clean_poly(unary_union(parts))
    return merged
