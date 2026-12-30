from __future__ import annotations

from typing import Any

from ..config import CENSUS_GEOCODE, CENSUS_GEOGRAPHIES
from ..http_client import get_json
from ..provenance import quantity, utc_now


def geocode_address(address: str) -> dict[str, Any]:
    data = get_json(
        CENSUS_GEOCODE,
        {
            "address": address,
            "benchmark": "Public_AR_Current",
            "format": "json",
        },
    )
    matches = data.get("result", {}).get("addressMatches") or []
    if not matches:
        raise ValueError(
            "Census Geocoder found no match. Enter an East Austin street address for a single-family home or townhome."
        )
    best = matches[0]
    lon = float(best["coordinates"]["x"])
    lat = float(best["coordinates"]["y"])
    comps = best.get("addressComponents") or {}
    geographies = lookup_geographies(lon, lat)
    return {
        "input": address,
        "matched_address": best.get("matchedAddress"),
        "lon": lon,
        "lat": lat,
        "zip": comps.get("zip"),
        "city": comps.get("city"),
        "state": comps.get("state"),
        "street": " ".join(
            part
            for part in [
                comps.get("preDirection"),
                comps.get("streetName"),
                comps.get("suffixType"),
                comps.get("suffixDirection"),
            ]
            if part
        ),
        "match_count": len(matches),
        "geographies": geographies,
        "point": quantity(
            {"lon": lon, "lat": lat},
            "degrees",
            "US Census Geocoder, Public_AR_Current, MAF/TIGER address ranges",
            utc_now()[:10],
            "Interpolated along the street range; often offset from the rooftop by tens of meters.",
            "Range interpolation",
        ),
    }


def lookup_geographies(lon: float, lat: float) -> dict[str, Any]:
    data = get_json(
        CENSUS_GEOGRAPHIES,
        {
            "x": lon,
            "y": lat,
            "benchmark": "Public_AR_Current",
            "vintage": "Current_Current",
            "format": "json",
        },
    )
    geos = data.get("result", {}).get("geographies") or {}
    counties = geos.get("Counties") or []
    tracts = geos.get("Census Tracts") or []
    states = geos.get("States") or []
    county = counties[0] if counties else {}
    tract = tracts[0] if tracts else {}
    state = states[0] if states else {}
    return {
        "state_fips": state.get("STATE") or county.get("STATE"),
        "state_name": state.get("NAME"),
        "county_fips": county.get("GEOID"),
        "county_name": county.get("NAME"),
        "tract_fips": tract.get("GEOID"),
        "tract_name": tract.get("NAME"),
        "source": "US Census Geocoder geographies, Current_Current",
    }
