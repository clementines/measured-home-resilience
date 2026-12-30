from __future__ import annotations

from typing import Any

from shapely.geometry import Point

from ..config import AUSTIN_FOOTPRINTS_2023, AUSTIN_IMPERVIOUS_2023, AUSTIN_SIDEWALKS
from ..geo import (
    as_polygon,
    esri_rings_to_polygon,
    geom_to_geojson,
    meters_between,
)
from ..http_client import get_json
from ..provenance import quantity, utc_now

IMPERVIOUS_KEEP = {
    "Paved Driveway",
    "Unpaved Driveway",
    "Sidewalk",
    "Pavement",
    "Patio",
    "Covered Deck",
    "Uncovered Deck",
}
SIDEWALK_KEEP = {"DRIVEWAY", "EXISTING_SIDEWALK"}
FEET_TO_M = 0.3048


def lookup_austin_footprint(lon: float, lat: float, reference_polygon=None) -> dict[str, Any] | None:
    features = _query_polygons(
        AUSTIN_FOOTPRINTS_2023,
        lon,
        lat,
        distance_m=22,
        out_fields="OBJECTID,MAX_HEIGHT,ELEVATION,BASE_ELEVATION",
    )
    if not features:
        return None
    point = Point(lon, lat)
    ranked = []
    for item in features:
        poly = item["polygon"]
        contains = bool(poly.covers(point) or poly.distance(point) < 1e-7)
        dist = meters_between(lon, lat, poly.centroid.x, poly.centroid.y)
        edge = 0.0 if contains else _edge_distance_m(lon, lat, poly)
        overlap = 0.0
        if reference_polygon is not None and poly.intersects(reference_polygon):
            overlap = float(poly.intersection(reference_polygon).area)
        ranked.append((0 if contains else 1, -overlap, edge, dist, item))
    ranked.sort(key=lambda row: (row[0], row[1], row[2], row[3]))
    chosen = ranked[0][4]
    intersects = ranked[0][0] == 0 or ranked[0][2] <= 3.0 or ranked[0][1] < -1e-10
    if not intersects:
        return None
    height_ft = chosen.get("MAX_HEIGHT")
    height_m = None if height_ft in (None, "") else round(float(height_ft) * FEET_TO_M, 2)
    return {
        "id": str(chosen["id"]),
        "source": "City of Austin Building Footprints 2023",
        "source_date": "2023",
        "polygon": chosen["polygon"],
        "footprint_geojson": geom_to_geojson(chosen["polygon"]),
        "max_height_ft": None if height_ft in (None, "") else float(height_ft),
        "height_m": height_m,
        "elevation_ft": chosen.get("ELEVATION"),
        "base_elevation_ft": chosen.get("BASE_ELEVATION"),
        "intersects_rooftop": ranked[0][0] == 0,
        "rooftop_offset_m": round(float(ranked[0][1]), 2),
        "overlap_with_reference": round(-ranked[0][1], 8) if ranked[0][1] < 0 else 0.0,
        "candidates": len(features),
    }


def ingest_site_layers(lon: float, lat: float, parcel_geojson: dict[str, Any] | None) -> dict[str, Any]:
    radius = 45.0
    if parcel_geojson:
        try:
            parcel = as_polygon(mapping_to_geom(parcel_geojson))
            if parcel is not None:
                minx, miny, maxx, maxy = parcel.bounds
                radius = max(
                    radius,
                    meters_between(minx, miny, maxx, maxy) / 2.0 + 20.0,
                )
        except Exception:
            pass
    omissions: list[str] = []
    impervious, imp_error = _safe_impervious(lon, lat, radius)
    sidewalks, sw_error = _safe_sidewalks(lon, lat, radius)
    if imp_error:
        omissions.append(f"Impervious cover query failed: {imp_error}")
    elif not impervious:
        omissions.append("City of Austin Impervious Cover 2023 returned no published driveway, sidewalk, patio, or deck polygons at this site.")
    if sw_error:
        omissions.append(f"Sidewalk network query failed: {sw_error}")
    elif not sidewalks:
        omissions.append("City of Austin Sidewalk Network returned no EXISTING_SIDEWALK or DRIVEWAY lines at this site.")
    return {
        "impervious": impervious,
        "sidewalk_network": sidewalks,
        "query_radius_m": round(radius, 1),
        "omissions": omissions,
        "sources": {
            "impervious": quantity(
                len(impervious),
                "features",
                "City of Austin Impervious Cover 2023",
                "2023",
                "Planimetric polygons traced from imagery; small patios and decks can be missed or merged.",
                "Spatial query of published FEATURE polygons",
            ),
            "sidewalk_network": quantity(
                len(sidewalks),
                "features",
                "City of Austin Sidewalk Network",
                utc_now()[:10],
                "Network lines mark sidewalk and driveway crossings; width is published when present.",
                "Spatial query of EXISTING_SIDEWALK and DRIVEWAY",
            ),
        },
    }


def mapping_to_geom(geojson: dict[str, Any]):
    from ..geo import geojson_to_geom

    return geojson_to_geom(geojson)


def _safe_impervious(lon: float, lat: float, radius: float) -> tuple[list[dict[str, Any]], str | None]:
    try:
        rows = _query_polygons(
            AUSTIN_IMPERVIOUS_2023,
            lon,
            lat,
            distance_m=radius,
            out_fields="OBJECTID,FEATURE,MAX_HEIGHT,ELEVATION,BASE_ELEVATION",
        )
    except Exception as exc:
        return [], str(exc)
    out = []
    for row in rows:
        feature = str(row.get("FEATURE") or "").strip()
        if feature not in IMPERVIOUS_KEEP:
            continue
        out.append(
            {
                "id": str(row["id"]),
                "feature": feature,
                "geometry": geom_to_geojson(row["polygon"]),
                "max_height_ft": row.get("MAX_HEIGHT"),
                "source": "City of Austin Impervious Cover 2023",
                "source_date": "2023",
            }
        )
    return out, None


def _safe_sidewalks(lon: float, lat: float, radius: float) -> tuple[list[dict[str, Any]], str | None]:
    try:
        data = get_json(
            AUSTIN_SIDEWALKS,
            {
                "geometry": f"{lon},{lat}",
                "geometryType": "esriGeometryPoint",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "distance": str(radius),
                "units": "esriSRUnit_Meter",
                "outFields": "OBJECTID,PEDESTRIAN_FACILITY_TYPE,WIDTH_SIDEWALK",
                "returnGeometry": "true",
                "outSR": "4326",
                "f": "json",
            },
        )
    except Exception as exc:
        return [], str(exc)
    if data.get("error"):
        return [], str(data["error"])
    out = []
    for feat in data.get("features") or []:
        attrs = feat.get("attributes") or {}
        kind = str(attrs.get("PEDESTRIAN_FACILITY_TYPE") or "").strip().upper()
        if kind not in SIDEWALK_KEEP:
            continue
        geom = _esri_paths_to_geojson((feat.get("geometry") or {}).get("paths") or [])
        if geom is None:
            continue
        out.append(
            {
                "id": str(attrs.get("OBJECTID")),
                "facility": kind,
                "width_ft": attrs.get("WIDTH_SIDEWALK"),
                "street": None,
                "geometry": geom,
                "source": "City of Austin Sidewalk Network",
            }
        )
    return out, None


def _query_polygons(url: str, lon: float, lat: float, distance_m: float, out_fields: str) -> list[dict[str, Any]]:
    data = get_json(
        url,
        {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "distance": str(distance_m),
            "units": "esriSRUnit_Meter",
            "outFields": out_fields,
            "returnGeometry": "true",
            "outSR": "4326",
            "f": "json",
        },
    )
    if data.get("error"):
        raise RuntimeError(str(data["error"]))
    out = []
    for feat in data.get("features") or []:
        attrs = feat.get("attributes") or {}
        poly = esri_rings_to_polygon((feat.get("geometry") or {}).get("rings") or [])
        if poly is None:
            continue
        item = dict(attrs)
        item["id"] = attrs.get("OBJECTID")
        item["polygon"] = poly
        out.append(item)
    return out


def _esri_paths_to_geojson(paths: list) -> dict[str, Any] | None:
    if not paths:
        return None
    if len(paths) == 1:
        return {"type": "LineString", "coordinates": paths[0]}
    return {"type": "MultiLineString", "coordinates": paths}


def _edge_distance_m(lon: float, lat: float, poly) -> float:
    nearest = poly.exterior.interpolate(poly.exterior.project(Point(lon, lat)))
    return meters_between(lon, lat, nearest.x, nearest.y)
