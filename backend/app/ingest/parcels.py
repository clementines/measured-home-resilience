from __future__ import annotations

import time
from typing import Any

from ..config import (
    BROWSER_USER_AGENT,
    OMNI_PARCELS,
    PRODIGY_API,
    TCAD_PARCELS,
    WCAD_PARCELS,
)
from ..geo import area_m2, esri_rings_to_polygon, geom_to_geojson
from ..http_client import get_json, post_json
from ..provenance import quantity, utc_now

_TOKEN_CACHE: dict[str, tuple[float, str]] = {}
_YEAR_CACHE: dict[str, tuple[float, str]] = {}
_FLOOR_ORDER = {"1ST": 1, "2ND": 2, "3RD": 3, "4TH": 4, "5TH": 5}
_OFFICE_BY_FIPS = {
    "48453": "Travis",
    "48491": "Williamson",
    "48209": "Hays",
}


def lookup_parcel(lon: float, lat: float, state: str | None, county_fips: str | None) -> dict[str, Any]:
    parcel = None
    if county_fips == "48453" or (state or "").upper() == "TX":
        parcel = _tcad_parcel(lon, lat)
    if parcel is None and county_fips == "48491":
        parcel = _wcad_parcel(lon, lat)
    if parcel is None:
        parcel = _omni_parcel(lon, lat)
    if parcel:
        return _attach_appraisal(parcel, lon, lat, county_fips)
    return {
        "available": False,
        "parcel_id": None,
        "situs_address": None,
        "geometry": None,
        "fields": {},
        "note": quantity(
            None,
            None,
            "Austin-area appraisal district parcel GIS",
            utc_now()[:10],
            "No public parcel polygon was resolved for this Austin site. Structure footprint is used as the site envelope, with that limitation labeled.",
            "Parcel lookup unavailable",
        ),
    }


def _point_query(url: str, lon: float, lat: float, out_fields: str) -> dict[str, Any] | None:
    try:
        data = get_json(
            url,
            {
                "geometry": f"{lon},{lat}",
                "geometryType": "esriGeometryPoint",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": out_fields,
                "returnGeometry": "true",
                "outSR": "4326",
                "f": "json",
            },
        )
    except Exception:
        return None
    features = data.get("features") or []
    if not features:
        return None
    return features[0]


def _parcel_payload(
    *,
    parcel_id: Any,
    situs: str | None,
    city: str | None,
    zip_code: str | None,
    legal: str | None,
    subdivision: str | None,
    acres: Any,
    poly,
    source: str,
    fields: dict[str, Any],
    prop_id: Any = None,
) -> dict[str, Any]:
    area = area_m2(poly) if poly is not None else None
    if area is None and acres:
        area = float(acres) * 4046.8564224
    return {
        "available": True,
        "parcel_id": None if parcel_id in (None, "") else str(parcel_id),
        "prop_id": None if prop_id in (None, "") else str(int(float(prop_id))) if str(prop_id).replace(".", "", 1).isdigit() else str(prop_id),
        "situs_address": situs,
        "city": city,
        "zip": zip_code,
        "legal": legal,
        "subdivision": subdivision,
        "zoning": None,
        "county_name": None,
        "geometry": geom_to_geojson(poly) if poly is not None else None,
        "area_m2": quantity(
            None if area is None else round(area, 2),
            "m^2",
            source,
            utc_now()[:10],
            "Parcel polygons can follow tax lots that include shared drives or exclude adjacent easements.",
            "Point-in-parcel query",
        ),
        "land_acres": None if acres in (None, "") else float(acres),
        "source": source,
        "assessor": {},
        "fields": fields,
    }


def _tcad_parcel(lon: float, lat: float) -> dict[str, Any] | None:
    feat = _point_query(
        TCAD_PARCELS,
        lon,
        lat,
        "PROP_ID,geo_id,situs_num,situs_street,situs_street_suffix,situs_zip,situs_address,situs_city,sub_dec,tcad_acres,legal_desc",
    )
    if not feat:
        return None
    attrs = feat.get("attributes") or {}
    poly = esri_rings_to_polygon((feat.get("geometry") or {}).get("rings") or [])
    situs = " ".join(str(attrs.get("situs_address") or "").split()) or None
    return _parcel_payload(
        parcel_id=attrs.get("geo_id") or attrs.get("PROP_ID"),
        situs=situs,
        city=attrs.get("situs_city") or "AUSTIN",
        zip_code=None if attrs.get("situs_zip") in (None, "") else str(attrs.get("situs_zip")),
        legal=attrs.get("legal_desc"),
        subdivision=attrs.get("sub_dec"),
        acres=attrs.get("tcad_acres"),
        poly=poly,
        source="Travis Central Appraisal District parcels, December 2025 FeatureServer",
        fields={
            "prop_id": attrs.get("PROP_ID"),
            "geo_id": attrs.get("geo_id"),
            "situs_address": situs,
            "legal_desc": attrs.get("legal_desc"),
            "tcad_acres": attrs.get("tcad_acres"),
            "sub_dec": attrs.get("sub_dec"),
        },
        prop_id=attrs.get("PROP_ID"),
    )


def _wcad_parcel(lon: float, lat: float) -> dict[str, Any] | None:
    feat = _point_query(WCAD_PARCELS, lon, lat, "PIN")
    if not feat:
        return None
    attrs = feat.get("attributes") or {}
    poly = esri_rings_to_polygon((feat.get("geometry") or {}).get("rings") or [])
    return _parcel_payload(
        parcel_id=attrs.get("PIN"),
        situs=None,
        city="AUSTIN",
        zip_code=None,
        legal=None,
        subdivision=None,
        acres=None,
        poly=poly,
        source="City of Austin Appraisal Districts MapServer, Williamson County parcels",
        fields={"pin": attrs.get("PIN")},
        prop_id=None,
    )


def _omni_parcel(lon: float, lat: float) -> dict[str, Any] | None:
    feat = _point_query(OMNI_PARCELS, lon, lat, "PARCEL_NUMBER,LEGAL_DESCRIPTION,APPRAISAL_DISTRICT,URL")
    if not feat:
        return None
    attrs = feat.get("attributes") or {}
    poly = esri_rings_to_polygon((feat.get("geometry") or {}).get("rings") or [])
    prop_id = _prop_id_from_url(attrs.get("URL"))
    return _parcel_payload(
        parcel_id=attrs.get("PARCEL_NUMBER") or prop_id,
        situs=None,
        city="AUSTIN",
        zip_code=None,
        legal=attrs.get("LEGAL_DESCRIPTION"),
        subdivision=None,
        acres=None,
        poly=poly,
        source="City of Austin OmniParcel appraisal composite",
        fields={
            "parcel_number": attrs.get("PARCEL_NUMBER"),
            "appraisal_district": attrs.get("APPRAISAL_DISTRICT"),
            "legal": attrs.get("LEGAL_DESCRIPTION"),
        },
        prop_id=prop_id,
    )


def _prop_id_from_url(url: Any) -> str | None:
    text = str(url or "")
    marker = "property-detail/"
    if marker not in text:
        return None
    tail = text.split(marker, 1)[1]
    digits = []
    for ch in tail:
        if ch.isdigit():
            digits.append(ch)
        elif digits:
            break
    return "".join(digits) or None


def _attach_appraisal(parcel: dict[str, Any], lon: float, lat: float, county_fips: str | None) -> dict[str, Any]:
    office = _OFFICE_BY_FIPS.get(county_fips or "", "Travis")
    district = str((parcel.get("fields") or {}).get("appraisal_district") or "").upper()
    if district == "WILLIAMSON":
        office = "Williamson"
    elif district == "HAYS":
        office = "Hays"
    elif district == "TRAVIS":
        office = "Travis"
    record = _appraisal_record(office, parcel.get("prop_id"), parcel.get("situs_address"))
    if not record:
        return parcel
    parcel = dict(parcel)
    living_sqft = record.get("living_sqft")
    year_built = record.get("year_built")
    stories = record.get("stories")
    lot_sqft = record.get("lot_sqft")
    parcel["situs_address"] = record.get("situs_address") or parcel.get("situs_address")
    parcel["zoning"] = record.get("zoning") or parcel.get("zoning")
    parcel["county_name"] = office
    if record.get("acres") and not parcel.get("land_acres"):
        parcel["land_acres"] = record.get("acres")
    source = f"{office} Central Appraisal District public property record"
    parcel["assessor"] = {
        "pin": record.get("prop_id") or parcel.get("parcel_id"),
        "situs_address": record.get("situs_address"),
        "occupancy": record.get("occupancy"),
        "stories": stories,
        "stories_label": record.get("stories_label"),
        "year_built": year_built,
        "living_sqft": living_sqft,
        "living_m2": None if not living_sqft else round(float(living_sqft) * 0.092903, 2),
        "basement_sqft": None,
        "lot_sqft": lot_sqft,
        "lot_m2": None if not lot_sqft else round(float(lot_sqft) * 0.092903, 2),
        "garage": record.get("garage"),
        "construction": record.get("foundation"),
        "source": source,
        "source_date": utc_now()[:10],
        "living_area": quantity(
            None if not living_sqft else float(living_sqft),
            "sqft",
            f"{source} livingArea",
            utc_now()[:10],
            "Appraisal living area excludes unfinished porch and may differ from footprint times stories because of garages and wall thickness.",
            "Property ID join",
        ),
        "year_built_quantity": quantity(
            year_built,
            "year",
            f"{source} actualYearBuilt",
            utc_now()[:10],
            "Year built is the appraisal year for the main floor, not necessarily the construction start year.",
            "Improvement detail parse",
        ),
        "stories_quantity": quantity(
            stories,
            "stories",
            f"{source} floor details",
            utc_now()[:10],
            "Story count is the highest finished floor recorded on the improvement.",
            "Improvement detail parse",
        ),
    }
    return parcel


def _appraisal_record(office: str, prop_id: str | None, situs: str | None) -> dict[str, Any] | None:
    try:
        headers = _prodigy_headers(office)
        year = _prodigy_year(office, headers)
        row = None
        if prop_id:
            row = _prodigy_search(headers, year, {"pid": {"operator": "=", "value": str(prop_id)}})
        if row is None and situs:
            street = _search_street(situs)
            if street:
                row = _prodigy_search(headers, year, {"streetPrimary": {"operator": "mlike", "value": street}})
        if not row:
            return None
        account_id = row.get("pAccountID")
        if not account_id:
            return None
        improvement = _prodigy_get(f"/public/propertyaccount/{account_id}/improvement", headers)
        land = _prodigy_get(f"/public/propertyaccount/{account_id}/land", headers)
    except Exception:
        return None
    improvements = improvement.get("results") or []
    dwelling = _choose_dwelling(improvements)
    details = (dwelling or {}).get("details") or []
    living_sqft = _positive_float((dwelling or {}).get("livingArea"))
    stories, stories_label = _stories_from_details(details)
    year_built = _year_built_from_details(details)
    land_rows = land.get("results") or []
    lot_sqft = _positive_float((land_rows[0] or {}).get("sizeSqft")) if land_rows else None
    acres = _positive_float((land_rows[0] or {}).get("sizeAcres")) if land_rows else _positive_float(row.get("legalAcreage"))
    garage = None
    for detail in details:
        desc = str(detail.get("detailTypeDescription") or "").upper()
        if "GARAGE" in desc:
            garage = detail.get("detailTypeDescription")
            break
    foundation = None
    improvement_id = (dwelling or {}).get("pImprovementID")
    if improvement_id:
        foundation = _foundation(improvement_id, headers)
    return {
        "prop_id": str(row.get("pid") or prop_id or ""),
        "situs_address": row.get("streetPrimary") or row.get("fullSitus"),
        "zoning": row.get("zoning"),
        "occupancy": (dwelling or {}).get("imprvDescription"),
        "living_sqft": living_sqft,
        "stories": stories,
        "stories_label": stories_label,
        "year_built": year_built,
        "lot_sqft": lot_sqft,
        "acres": acres,
        "garage": garage,
        "foundation": foundation,
    }


def _choose_dwelling(improvements: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not improvements:
        return None
    ranked = []
    for item in improvements:
        desc = str(item.get("imprvDescription") or "").upper()
        score = 0
        if "DWELLING" in desc or "TOWN" in desc or "RES" in desc:
            score -= 10
        living = _positive_float(item.get("livingArea")) or 0
        ranked.append((score, -living, item))
    ranked.sort(key=lambda row: (row[0], row[1]))
    return ranked[0][2]


def _stories_from_details(details: list[dict[str, Any]]) -> tuple[int | None, str | None]:
    floors = []
    for detail in details:
        code = str(detail.get("imprvDetailType") or "").upper()
        if code in _FLOOR_ORDER:
            floors.append(_FLOOR_ORDER[code])
    if not floors:
        return None, None
    stories = max(floors)
    return stories, f"{stories} story" if stories == 1 else f"{stories} stories"


def _year_built_from_details(details: list[dict[str, Any]]) -> int | None:
    years = []
    floor_years = []
    for detail in details:
        year = _positive_int(detail.get("actualYearBuilt"))
        if not year:
            continue
        years.append(year)
        if str(detail.get("imprvDetailType") or "").upper() in _FLOOR_ORDER:
            floor_years.append(year)
    chosen = floor_years or years
    return min(chosen) if chosen else None


def _foundation(improvement_id: Any, headers: dict[str, str]) -> str | None:
    try:
        payload = _prodigy_get(f"/public/propertyaccount/improvement/{improvement_id}/features", headers)
    except Exception:
        return None
    for row in payload.get("results") or []:
        for feature in row.get("features") or []:
            text = str(feature)
            if text.upper().startswith("FOUNDATION:"):
                return text.split(":", 1)[1].strip()
    return None


def _prodigy_headers(office: str) -> dict[str, str]:
    token = _prodigy_token(office)
    return {
        "User-Agent": BROWSER_USER_AGENT,
        "Authorization": token,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": "https://travis.prodigycad.com",
        "Referer": "https://travis.prodigycad.com/",
    }


def _prodigy_token(office: str) -> str:
    cached = _TOKEN_CACHE.get(office)
    now = time.time()
    if cached and now - cached[0] < 240:
        return cached[1]
    payload = post_json(
        f"{PRODIGY_API}/trueprodigy/cadpublic/auth/token",
        {"office": office},
        headers={"User-Agent": BROWSER_USER_AGENT, "Accept": "application/json", "Content-Type": "application/json"},
    )
    token = ((payload.get("user") or {}).get("token")) or ""
    if not token:
        raise ValueError("Appraisal token missing")
    _TOKEN_CACHE[office] = (now, token)
    return token


def _prodigy_year(office: str, headers: dict[str, str]) -> str:
    cached = _YEAR_CACHE.get(office)
    now = time.time()
    if cached and now - cached[0] < 86400:
        return cached[1]
    payload = get_json(f"{PRODIGY_API}/public/config/defaultyear", headers=headers)
    year = str(((payload.get("results") or {}).get("year")) or "")
    if not year:
        year = str(utc_now()[:4])
    _YEAR_CACHE[office] = (now, year)
    return year


def _prodigy_search(headers: dict[str, str], year: str, extra: dict[str, Any]) -> dict[str, Any] | None:
    body = {"pYear": {"operator": "=", "value": year}, **extra}
    payload = post_json(
        f"{PRODIGY_API}/public/property/search?page=1&pageSize=5",
        body,
        headers=headers,
    )
    results = payload.get("results") or []
    return results[0] if results else None


def _prodigy_get(path: str, headers: dict[str, str]) -> dict[str, Any]:
    return get_json(f"{PRODIGY_API}{path}", headers=headers)


def _search_street(situs: str) -> str:
    parts = [p for p in str(situs).upper().replace(",", " ").split() if p]
    keep = []
    for part in parts:
        if part.isdigit() and len(part) == 5:
            continue
        if part in {"TX", "TEXAS", "AUSTIN"}:
            continue
        keep.append(part)
    return " ".join(keep[:4])


def _positive_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _positive_int(value: Any) -> int | None:
    number = _positive_float(value)
    if number is None:
        return None
    return int(number)
