from __future__ import annotations

from typing import Any

from ..config import AUSTIN_ADDRESSES, OVERTURE_ADDRESSES
from ..geo import address_number, bbox_around, meters_between, normalize_token
from ..http_client import get_json, read_json_cache, write_json_cache
from ..provenance import quantity, utc_now


def rooftop_point(
    address: str,
    lon: float,
    lat: float,
    county_fips: str | None,
    street: str | None,
) -> dict[str, Any]:
    number = address_number(address)
    street_token = normalize_token(street or address)

    austin_hit = austin_address_point(number, street_token)
    if austin_hit:
        return austin_hit

    overture_hit = _overture_address_point(number, street_token, lon, lat)
    if overture_hit:
        return overture_hit

    return {
        "lon": lon,
        "lat": lat,
        "source": "census_interpolated",
        "point": quantity(
            {"lon": lon, "lat": lat},
            "degrees",
            "US Census Geocoder",
            utc_now()[:10],
            "No rooftop address point was available; structure matching uses a search radius around the interpolated point.",
            "Fallback to interpolated geocode",
        ),
    }


def austin_address_from_text(address: str) -> dict[str, Any] | None:
    return austin_address_point(address_number(address), normalize_token(address))


def austin_address_point(number: str, street_token: str) -> dict[str, Any] | None:
    if not number:
        return None
    street_name = _street_name(street_token)
    where = f"ADDRESS = {int(number)}"
    if street_name:
        safe = street_name.replace("'", "''")
        where += f" AND UPPER(STREET_NAME) LIKE '%{safe}%'"
    try:
        data = get_json(
            AUSTIN_ADDRESSES,
            {
                "where": where,
                "outFields": "ADDRESS,STREET_NAME,STREET_TYPE,PREFIX_DIRECTION,SUFFIX_DIRECTION,FULL_STREET_NAME,ADDRESS_TYPE",
                "returnGeometry": "true",
                "outSR": "4326",
                "resultRecordCount": 12,
                "f": "json",
            },
        )
    except Exception:
        return None
    features = data.get("features") or []
    if not features:
        return None
    ranked = []
    for feat in features:
        attrs = feat.get("attributes") or {}
        full = normalize_token(attrs.get("FULL_STREET_NAME"))
        score = 0
        if street_name and street_name in full:
            score -= 20
        if street_token and street_token in full:
            score -= 10
        ranked.append((score, feat))
    ranked.sort(key=lambda row: row[0])
    feat = ranked[0][1]
    geom = feat.get("geometry") or {}
    attrs = feat.get("attributes") or {}
    if geom.get("x") is None or geom.get("y") is None:
        return None
    matched = attrs.get("FULL_STREET_NAME") or f"{attrs.get('ADDRESS')} {attrs.get('STREET_NAME')}"
    return {
        "lon": float(geom["x"]),
        "lat": float(geom["y"]),
        "matched_address": matched,
        "source": "city_of_austin_address_points",
        "point": quantity(
            {"lon": float(geom["x"]), "lat": float(geom["y"])},
            "degrees",
            "City of Austin Property MapServer address points",
            utc_now()[:10],
            "City address points are typically rooftop or site points, still subject to local maintenance lag.",
            "Attribute match on address number and street name",
            notes=matched,
        ),
    }


def _cached_overture_address_point(number: str, street_token: str, lon: float, lat: float) -> dict[str, Any] | None:
    xmin, ymin, xmax, ymax = bbox_around(lon, lat, 180)
    cache_key = f"addr:{lon:.3f}:{lat:.3f}"
    rows = read_json_cache("overture", cache_key)
    if rows is None:
        return None
    return _rank_overture_addresses(rows, number, street_token, lon, lat)


def _overture_address_point(number: str, street_token: str, lon: float, lat: float) -> dict[str, Any] | None:
    xmin, ymin, xmax, ymax = bbox_around(lon, lat, 180)
    cache_key = f"addr:{lon:.3f}:{lat:.3f}"
    rows = read_json_cache("overture", cache_key)
    if rows is None:
        rows = _query_overture_addresses(xmin, ymin, xmax, ymax)
        write_json_cache("overture", cache_key, rows)
    return _rank_overture_addresses(rows, number, street_token, lon, lat)


def _rank_overture_addresses(rows, number, street_token, lon, lat) -> dict[str, Any] | None:
    if not rows:
        return None
    street_name = _street_name(street_token)
    ranked = []
    for row in rows:
        dist = meters_between(lon, lat, row["lon"], row["lat"])
        num_ok = (row.get("number") or "") == number if number else False
        street_ok = street_name and street_name in normalize_token(row.get("street"))
        score = dist
        if num_ok:
            score -= 1000
        if street_ok:
            score -= 200
        ranked.append((score, dist, row, num_ok and street_ok))
    ranked.sort(key=lambda item: item[0])
    best = ranked[0]
    if not best[3] and best[1] > 80:
        return None
    row = best[2]
    return {
        "lon": row["lon"],
        "lat": row["lat"],
        "matched_address": f"{row.get('number') or ''} {row.get('street') or ''}".strip(),
        "source": "overture_addresses",
        "point": quantity(
            {"lon": row["lon"], "lat": row["lat"]},
            "degrees",
            f"Overture Maps addresses theme, release in config",
            utc_now()[:10],
            "Overture address points may represent centroids, entrances, or road points depending on the source.",
            "Nearest address with number and street preference",
        ),
    }


def _query_overture_addresses(xmin: float, ymin: float, xmax: float, ymax: float) -> list[dict[str, Any]]:
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    sql = f"""
        SELECT number, street, postcode, ST_X(geometry) AS lon, ST_Y(geometry) AS lat
        FROM read_parquet('{OVERTURE_ADDRESSES}', hive_partitioning=1)
        WHERE bbox.xmin BETWEEN {xmin} AND {xmax}
          AND bbox.ymin BETWEEN {ymin} AND {ymax}
        LIMIT 400
    """
    try:
        rows = con.execute(sql).fetchall()
    except Exception:
        return []
    finally:
        con.close()
    out = []
    for number, street, postcode, lon, lat in rows:
        if lon is None or lat is None:
            continue
        out.append(
            {
                "number": str(number) if number is not None else "",
                "street": street,
                "postcode": postcode,
                "lon": float(lon),
                "lat": float(lat),
            }
        )
    return out


def _street_name(street_token: str) -> str:
    skip = {
        "N", "S", "E", "W", "NE", "NW", "SE", "SW",
        "ST", "STREET", "AVE", "AVENUE", "RD", "ROAD", "DR", "DRIVE",
        "LN", "LANE", "CT", "COURT", "BLVD", "WAY", "PL", "PLACE", "TER", "CIR",
        "AUSTIN", "TX", "TEXAS",
    }
    parts = [p for p in normalize_token(street_token).split() if p not in skip and not p.isdigit()]
    return " ".join(parts[:3]) if parts else ""
