from __future__ import annotations

from typing import Any

from shapely.geometry import Point

from ..config import OVERTURE_BUILDINGS, USA_STRUCTURES
from .site import lookup_austin_footprint
from ..geo import (
    address_number,
    area_m2,
    as_polygon,
    bbox_around,
    esri_rings_to_polygon,
    geojson_to_geom,
    geom_to_geojson,
    meters_between,
    normalize_token,
    point_in_geom,
    shared_wall_length_m,
)
from ..http_client import get_json, read_json_cache, write_json_cache
from ..provenance import quantity, utc_now


RESIDENTIAL_HINTS = (
    "SINGLE FAMILY",
    "TOWNHOME",
    "TOWNHOUSE",
    "MULTI FAMILY",
    "DUPLEX",
    "RESIDENTIAL",
)


def match_structure(
    address: str,
    lon: float,
    lat: float,
    matched_address: str | None,
) -> dict[str, Any]:
    usa = _usa_structures_near(lon, lat)
    overture = _overture_buildings_near(lon, lat)
    chosen = _choose_structure(address, lon, lat, matched_address, usa, overture)
    coa = lookup_austin_footprint(lon, lat, None if not chosen else chosen.get("polygon"))
    fallback_note = None
    if coa is not None:
        chosen = {
            "id": coa["id"],
            "source": coa["source"],
            "source_date": coa["source_date"],
            "address": (chosen or {}).get("address") or matched_address,
            "occupancy_class": (chosen or {}).get("occupancy_class") or "Residential",
            "primary_occupancy": (chosen or {}).get("primary_occupancy"),
            "secondary_occupancy": (chosen or {}).get("secondary_occupancy"),
            "sqfeet": (chosen or {}).get("sqfeet"),
            "height_m": coa.get("height_m"),
            "outbuilding": False,
            "lon": coa["polygon"].centroid.x,
            "lat": coa["polygon"].centroid.y,
            "polygon": coa["polygon"],
            "coa": coa,
        }
    elif chosen:
        fallback_note = (
            "City of Austin Building Footprints 2023 did not intersect the rooftop point; "
            f"using {chosen['source']} as a labeled fallback outline."
        )
        chosen = dict(chosen)
        chosen["fallback_note"] = fallback_note
    if not chosen:
        raise ValueError(
            "No residential building footprint was found near that address. The application accepts single-family homes and townhomes."
        )
    neighbors = [s for s in usa if s["id"] != chosen["id"]]
    touching = []
    chosen_poly = chosen["polygon"]
    for other in neighbors:
        length = shared_wall_length_m(chosen_poly, other["polygon"])
        if length >= 2.0:
            touching.append(
                {
                    "id": other["id"],
                    "address": other.get("address"),
                    "shared_wall_m": round(length, 2),
                    "occupancy": other.get("primary_occupancy"),
                }
            )
    dwelling = _dwelling_type(chosen, touching)
    overture_match = _best_overture(chosen_poly, lon, lat, overture)
    footprint_m2 = area_m2(chosen_poly)
    height = None
    height_source = None
    if chosen.get("source") == "City of Austin Building Footprints 2023" and chosen.get("height_m"):
        height = float(chosen["height_m"])
        height_source = "City of Austin Building Footprints 2023 MAX_HEIGHT"
    elif overture_match and overture_match.get("height"):
        height = float(overture_match["height"])
        height_source = "Overture Maps buildings height"
    elif chosen.get("height_m"):
        height = float(chosen["height_m"])
        height_source = "FEMA USA Structures HEIGHT"
    stories = None
    if overture_match and overture_match.get("num_floors"):
        stories = int(overture_match["num_floors"])
    elif height:
        stories = max(1, round(height / 3.0))
    return {
        "id": chosen["id"],
        "source": chosen["source"],
        "address": chosen.get("address"),
        "occupancy_class": chosen.get("occupancy_class"),
        "primary_occupancy": chosen.get("primary_occupancy"),
        "secondary_occupancy": chosen.get("secondary_occupancy"),
        "dwelling_type": dwelling,
        "footprint_geojson": geom_to_geojson(chosen_poly),
        "centroid": {"lon": chosen_poly.centroid.x, "lat": chosen_poly.centroid.y},
        "footprint_area_m2": quantity(
            round(footprint_m2, 2),
            "m^2",
            chosen["source"],
            chosen.get("source_date"),
            "Footprint polygons are traced from imagery; area error of several percent is common.",
            "Projected polygon area",
        ),
        "usa_sqfeet": chosen.get("sqfeet"),
        "height_m": quantity(
            None if height is None else round(height, 2),
            "m",
            height_source or "unavailable",
            chosen.get("source_date"),
            "Height may be roof peak, mean roof, or a modeled estimate depending on source.",
            "Attribute lookup",
        )
        if height
        else quantity(
            None,
            "m",
            "unavailable",
            None,
            "No published height; reconstruction estimates height from LiDAR or a one-story default.",
            "Missing attribute",
        ),
        "stories": quantity(
            stories,
            "stories",
            "Overture num_floors or height/3 m heuristic",
            chosen.get("source_date"),
            "Story counts from height are approximate for split-levels and raised ranches.",
            "Attribute or heuristic",
        ),
        "overture": overture_match,
        "neighbors_touching": touching,
        "candidates_considered": len(usa) + (1 if coa else 0),
        "austin_footprint": None
        if coa is None
        else {
            "id": coa["id"],
            "max_height_ft": coa.get("max_height_ft"),
            "intersects_rooftop": coa.get("intersects_rooftop"),
            "rooftop_offset_m": coa.get("rooftop_offset_m"),
        },
        "fallback_note": fallback_note,
    }


def _usa_structures_near(lon: float, lat: float) -> list[dict[str, Any]]:
    data = get_json(
        USA_STRUCTURES,
        {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "distance": "90",
            "units": "esriSRUnit_Meter",
            "outFields": "*",
            "returnGeometry": "true",
            "outSR": "4326",
            "resultRecordCount": 50,
            "f": "json",
        },
    )
    out = []
    for feat in data.get("features") or []:
        attrs = feat.get("attributes") or {}
        poly = esri_rings_to_polygon((feat.get("geometry") or {}).get("rings") or [])
        if poly is None:
            continue
        out.append(
            {
                "id": str(attrs.get("BUILD_ID") or attrs.get("OBJECTID")),
                "source": "FEMA USA Structures",
                "source_date": _epoch_date(attrs.get("IMAGE_DATE") or attrs.get("PROD_DATE")),
                "address": _usa_address(attrs),
                "occupancy_class": attrs.get("OCC_CLS"),
                "primary_occupancy": attrs.get("PRIM_OCC"),
                "secondary_occupancy": attrs.get("SEC_OCC"),
                "sqfeet": attrs.get("SQFEET"),
                "height_m": attrs.get("HEIGHT"),
                "outbuilding": attrs.get("OUTBLDG"),
                "lon": attrs.get("LONGITUDE") or poly.centroid.x,
                "lat": attrs.get("LATITUDE") or poly.centroid.y,
                "polygon": poly,
            }
        )
    return out


def _cached_overture_buildings_near(lon: float, lat: float) -> list[dict[str, Any]]:
    xmin, ymin, xmax, ymax = bbox_around(lon, lat, 120)
    cache_key = f"bldg:{lon:.3f}:{lat:.3f}"
    cached = read_json_cache("overture", cache_key)
    rows = cached if cached is not None else []
    return _hydrate_overture_buildings(rows)


def _overture_buildings_near(lon: float, lat: float) -> list[dict[str, Any]]:
    xmin, ymin, xmax, ymax = bbox_around(lon, lat, 120)
    cache_key = f"bldg:{lon:.3f}:{lat:.3f}"
    cached = read_json_cache("overture", cache_key)
    if cached is not None:
        rows = cached
    else:
        rows = _query_overture_buildings(xmin, ymin, xmax, ymax)
        write_json_cache("overture", cache_key, rows)
    return _hydrate_overture_buildings(rows)


def _hydrate_overture_buildings(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        try:
            geom = as_polygon(geojson_to_geom(row["geojson"]))
        except Exception:
            continue
        if geom is None:
            continue
        item = dict(row)
        item["polygon"] = geom
        out.append(item)
    return out


def _query_overture_buildings(xmin: float, ymin: float, xmax: float, ymax: float) -> list[dict[str, Any]]:
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    sql = f"""
        SELECT id, height, num_floors, subtype, class, roof_shape, roof_direction, roof_orientation,
               ST_AsGeoJSON(geometry) AS geojson
        FROM read_parquet('{OVERTURE_BUILDINGS}', hive_partitioning=1)
        WHERE bbox.xmin < {xmax} AND bbox.xmax > {xmin}
          AND bbox.ymin < {ymax} AND bbox.ymax > {ymin}
        LIMIT 250
    """
    try:
        rows = con.execute(sql).fetchall()
    except Exception:
        return []
    finally:
        con.close()
    out = []
    for row in rows:
        out.append(
            {
                "id": row[0],
                "height": row[1],
                "num_floors": row[2],
                "subtype": row[3],
                "class": row[4],
                "roof_shape": row[5],
                "roof_direction": row[6],
                "roof_orientation": row[7],
                "geojson": row[8],
            }
        )
    return out


def _choose_structure(address, lon, lat, matched_address, usa, overture):
    number = address_number(address) or address_number(matched_address or "")
    street = normalize_token(matched_address or address)
    residential = [
        s
        for s in usa
        if (s.get("occupancy_class") or "").lower() == "residential" and not _truthy(s.get("outbuilding"))
    ]
    pool = residential or usa
    ranked = []
    point = Point(lon, lat)
    for item in pool:
        poly = item["polygon"]
        contains = poly.covers(point) or poly.distance(point) < 1e-7
        dist = meters_between(lon, lat, item["lon"], item["lat"])
        addr = normalize_token(item.get("address"))
        score = dist
        if contains:
            score -= 500
        if number and addr.startswith(number):
            score -= 200
        if number and number in addr:
            score -= 80
        ranked.append((score, item))
    ranked.sort(key=lambda pair: pair[0])
    if ranked:
        return ranked[0][1]
    # Last resort: Overture building containing or nearest the point.
    if not overture:
        return None
    overture_ranked = []
    for item in overture:
        poly = item["polygon"]
        contains = poly.covers(point)
        dist = meters_between(lon, lat, poly.centroid.x, poly.centroid.y)
        overture_ranked.append(((0 if contains else dist), item))
    overture_ranked.sort(key=lambda pair: pair[0])
    chosen = overture_ranked[0][1]
    return {
        "id": chosen["id"],
        "source": "Overture Maps buildings",
        "source_date": None,
        "address": matched_address,
        "occupancy_class": chosen.get("class") or chosen.get("subtype"),
        "primary_occupancy": chosen.get("subtype"),
        "polygon": chosen["polygon"],
        "height_m": chosen.get("height"),
        "lon": chosen["polygon"].centroid.x,
        "lat": chosen["polygon"].centroid.y,
    }


def _best_overture(poly, lon, lat, overture):
    if not overture:
        return None
    ranked = []
    for item in overture:
        other = item["polygon"]
        overlap = poly.intersection(other).area if poly.intersects(other) else 0.0
        dist = meters_between(lon, lat, other.centroid.x, other.centroid.y)
        ranked.append((-(overlap), dist, item))
    ranked.sort(key=lambda row: (row[0], row[1]))
    best = ranked[0][2]
    return {
        "id": best["id"],
        "height": best.get("height"),
        "num_floors": best.get("num_floors"),
        "subtype": best.get("subtype"),
        "class": best.get("class"),
        "roof_shape": best.get("roof_shape"),
        "roof_direction": best.get("roof_direction"),
        "roof_orientation": best.get("roof_orientation"),
        "source": "Overture Maps buildings",
    }


def _dwelling_type(chosen, touching) -> dict[str, Any]:
    primary = (chosen.get("primary_occupancy") or "").upper()
    secondary = (chosen.get("secondary_occupancy") or "").upper()
    townhome = False
    reasons = []
    if touching:
        townhome = True
        reasons.append("Footprint shares a wall with a neighboring structure.")
    if "TOWN" in primary or "TOWN" in secondary:
        townhome = True
        reasons.append("Occupancy attributes indicate a townhome.")
    if "MULTI" in primary:
        reasons.append("USA Structures classifies the occupancy as multi-family; treated as an attached dwelling if walls are shared.")
        if touching:
            townhome = True
    kind = "townhome" if townhome else "single_family"
    if chosen.get("occupancy_class") and str(chosen.get("occupancy_class")).lower() not in {"residential", "none"}:
        if not any(hint in primary for hint in RESIDENTIAL_HINTS):
            kind = "non_residential"
    return {
        "kind": kind,
        "shared_roof": townhome,
        "party_walls": len(touching),
        "reasons": reasons or ["Detached residential footprint."],
    }


def _usa_address(attrs: dict[str, Any]) -> str | None:
    parts = [attrs.get("PROP_ADDR"), attrs.get("PROP_CITY"), attrs.get("PROP_ST"), attrs.get("PROP_ZIP")]
    text = " ".join(str(p) for p in parts if p)
    return text or None


def _epoch_date(value: Any) -> str | None:
    if value in (None, "", 0):
        return None
    try:
        iv = int(value)
        if iv > 10_000_000_000:
            from datetime import datetime, timezone

            return datetime.fromtimestamp(iv / 1000, tz=timezone.utc).date().isoformat()
        if iv > 10_000_000:
            from datetime import datetime, timezone

            return datetime.fromtimestamp(iv, tz=timezone.utc).date().isoformat()
    except Exception:
        return str(value)
    return str(value)


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "y", "yes"}
