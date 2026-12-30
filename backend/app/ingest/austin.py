from __future__ import annotations

from typing import Any

from ..config import AUSTIN_JURISDICTIONS, AUSTIN_NPA, EAST_AUSTIN_NPAS
from ..http_client import get_json


EAST_AUSTIN_SCOPE_ERROR = (
    "Enter a single-family or townhome street address in East Austin. "
    "Accepted neighborhood planning areas: "
    + ", ".join(EAST_AUSTIN_NPAS)
    + "."
)
AUSTIN_SCOPE_ERROR = EAST_AUSTIN_SCOPE_ERROR


def lookup_jurisdiction(lon: float, lat: float) -> dict[str, Any] | None:
    try:
        data = get_json(
            AUSTIN_JURISDICTIONS,
            {
                "geometry": f"{lon},{lat}",
                "geometryType": "esriGeometryPoint",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": "CITY_NAME,JURISDICTION_LABEL,JURISDICTION_TYPE",
                "returnGeometry": "false",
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
        ranked.append((0 if in_austin_city_limits(attrs) else 1, attrs))
    ranked.sort(key=lambda row: row[0])
    return ranked[0][1]


def lookup_npa(lon: float, lat: float) -> dict[str, Any] | None:
    try:
        data = get_json(
            AUSTIN_NPA,
            {
                "geometry": f"{lon},{lat}",
                "geometryType": "esriGeometryPoint",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": "PLANNING_AREA_NAME,NEIGHBORHOOD_SUB_DISTRICT,COMBINED_NPA",
                "returnGeometry": "false",
                "f": "json",
            },
        )
    except Exception:
        return None
    features = data.get("features") or []
    if not features:
        return None
    return features[0].get("attributes") or {}


def in_austin_city_limits(attrs: dict[str, Any] | None) -> bool:
    if not attrs:
        return False
    city = str(attrs.get("CITY_NAME") or "").upper()
    label = str(attrs.get("JURISDICTION_LABEL") or "").upper()
    if "ETJ" in label:
        return False
    return city == "CITY OF AUSTIN"


def in_east_austin_npa(attrs: dict[str, Any] | None) -> bool:
    if not attrs:
        return False
    name = str(attrs.get("PLANNING_AREA_NAME") or "").strip().upper()
    return name in EAST_AUSTIN_NPAS


def require_austin_city_limits(lon: float, lat: float, census_city: str | None, census_state: str | None) -> dict[str, Any]:
    return require_east_austin(lon, lat, census_city, census_state)


def require_east_austin(lon: float, lat: float, census_city: str | None, census_state: str | None) -> dict[str, Any]:
    jurisdiction = lookup_jurisdiction(lon, lat)
    city_ok = in_austin_city_limits(jurisdiction)
    if not city_ok and jurisdiction is None and (census_state or "").upper() == "TX" and (census_city or "").upper() == "AUSTIN":
        jurisdiction = {
            "CITY_NAME": "CITY OF AUSTIN",
            "JURISDICTION_LABEL": "Census city match; Austin jurisdiction layer unavailable",
            "JURISDICTION_TYPE": None,
        }
        city_ok = True
    if not city_ok:
        raise ValueError(EAST_AUSTIN_SCOPE_ERROR)
    npa = lookup_npa(lon, lat)
    if not in_east_austin_npa(npa):
        raise ValueError(EAST_AUSTIN_SCOPE_ERROR)
    out = dict(jurisdiction or {})
    out["PLANNING_AREA_NAME"] = (npa or {}).get("PLANNING_AREA_NAME")
    out["NEIGHBORHOOD_SUB_DISTRICT"] = (npa or {}).get("NEIGHBORHOOD_SUB_DISTRICT")
    out["COMBINED_NPA"] = (npa or {}).get("COMBINED_NPA")
    return out
