from __future__ import annotations

from typing import Any

from ..config import NAIP_EXPORT, NFHL_ZONES, NRI_TRACTS, USGS_SEISMIC
from ..http_client import get_bytes, get_json
from ..provenance import quantity, utc_now


NRI_FIELDS = [
    "TRACTFIPS",
    "RISK_RATNG",
    "RISK_SCORE",
    "WFIR_RISKR",
    "WFIR_RISKS",
    "ERQK_RISKR",
    "ERQK_RISKS",
    "IFLD_RISKR",
    "IFLD_RISKS",
    "CFLD_RISKR",
    "HWAV_RISKR",
    "CWAV_RISKR",
    "HRCN_RISKR",
    "TRND_RISKR",
    "SWND_RISKR",
    "WNTW_RISKR",
    "DRGT_RISKR",
]


def lookup_hazards(lon: float, lat: float) -> dict[str, Any]:
    flood = _flood(lon, lat)
    nri = _nri(lon, lat)
    seismic = _seismic(lon, lat)
    return {"flood": flood, "nri": nri, "seismic": seismic}


def naip_bbox(lon: float, lat: float, pad_deg: float = 0.0007) -> tuple[float, float, float, float]:
    return lon - pad_deg, lat - pad_deg, lon + pad_deg, lat + pad_deg


def export_naip(lon: float, lat: float, pad_deg: float = 0.0007, size: int = 900) -> bytes:
    from ..config import CACHE_DIR
    from ..http_client import client

    xmin, ymin, xmax, ymax = naip_bbox(lon, lat, pad_deg)
    cache = CACHE_DIR / "naip" / f"{lon:.5f}_{lat:.5f}_{size}.jpg"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.exists() and cache.stat().st_size > 2000 and cache.read_bytes()[:2] == b"\xff\xd8":
        return cache.read_bytes()
    bbox = f"{xmin},{ymin},{xmax},{ymax}"
    last_error = None
    for attempt_size in (size, 600, 400):
        try:
            response = client().get(
                NAIP_EXPORT,
                params={
                    "bbox": bbox,
                    "bboxSR": "4326",
                    "imageSR": "4326",
                    "size": f"{attempt_size},{attempt_size}",
                    "format": "jpg",
                    "f": "image",
                },
                timeout=45.0,
            )
            response.raise_for_status()
            payload = response.content
            if payload[:2] == b"\xff\xd8":
                cache.write_bytes(payload)
                return payload
            last_error = RuntimeError("NAIP export did not return a JPEG")
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"NAIP orthophoto export failed: {last_error}")


def _flood(lon: float, lat: float) -> dict[str, Any]:
    try:
        data = None
        feats = []
        last_error = None
        for _ in range(3):
            try:
                data = get_json(
                    NFHL_ZONES,
                    {
                        "geometry": f"{lon},{lat}",
                        "geometryType": "esriGeometryPoint",
                        "inSR": "4326",
                        "spatialRel": "esriSpatialRelIntersects",
                        "outFields": "FLD_ZONE,ZONE_SUBTY,SFHA_TF,STATIC_BFE,FLD_AR_ID",
                        "returnGeometry": "false",
                        "f": "json",
                    },
                )
                feats = data.get("features") or []
                if feats:
                    break
            except Exception as exc:
                last_error = exc
        if not feats and last_error:
            raise last_error
        attrs = feats[0]["attributes"] if feats else {}
        zone = attrs.get("FLD_ZONE")
        return {
            "zone": zone,
            "subtype": attrs.get("ZONE_SUBTY"),
            "sfha": attrs.get("SFHA_TF"),
            "static_bfe": None if attrs.get("STATIC_BFE") in (None, -9999) else attrs.get("STATIC_BFE"),
            "area_id": attrs.get("FLD_AR_ID"),
            "quantity": quantity(
                zone or "unmapped",
                None,
                "FEMA National Flood Hazard Layer, Flood Hazard Zones layer 28",
                utc_now()[:10],
                "NFHL is a map determination at the query point, not a surveyed elevation certificate.",
                "Point intersect",
            ),
        }
    except Exception as exc:
        return {
            "zone": None,
            "error": str(exc),
            "quantity": quantity(
                None,
                None,
                "FEMA NFHL",
                utc_now()[:10],
                "Flood query failed; scenario uses unknown flood status.",
                "Request error",
            ),
        }


def _nri(lon: float, lat: float) -> dict[str, Any]:
    try:
        data = get_json(
            NRI_TRACTS,
            {
                "geometry": f"{lon},{lat}",
                "geometryType": "esriGeometryPoint",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": ",".join(NRI_FIELDS),
                "returnGeometry": "false",
                "f": "json",
            },
        )
        feats = data.get("features") or []
        attrs = feats[0]["attributes"] if feats else {}
        return {
            "tract": attrs.get("TRACTFIPS"),
            "rating": attrs.get("RISK_RATNG"),
            "score": attrs.get("RISK_SCORE"),
            "hazards": {
                "wildfire": attrs.get("WFIR_RISKR"),
                "earthquake": attrs.get("ERQK_RISKR"),
                "inland_flood": attrs.get("IFLD_RISKR"),
                "coastal_flood": attrs.get("CFLD_RISKR"),
                "heat_wave": attrs.get("HWAV_RISKR"),
                "cold_wave": attrs.get("CWAV_RISKR"),
                "hurricane": attrs.get("HRCN_RISKR"),
                "tornado": attrs.get("TRND_RISKR"),
                "strong_wind": attrs.get("SWND_RISKR"),
                "winter_weather": attrs.get("WNTW_RISKR"),
                "drought": attrs.get("DRGT_RISKR"),
            },
            "quantity": quantity(
                attrs.get("RISK_RATNG"),
                None,
                "FEMA National Risk Index census tract FeatureServer",
                "2025-12",
                "NRI is a census-tract composite, not a parcel-level engineering study.",
                "Point intersect",
            ),
        }
    except Exception as exc:
        return {"error": str(exc), "hazards": {}}


def _seismic(lon: float, lat: float) -> dict[str, Any]:
    try:
        data = get_json(
            USGS_SEISMIC,
            {
                "latitude": lat,
                "longitude": lon,
                "riskCategory": "II",
                "siteClass": "D",
                "title": "home",
            },
        )
        ss = (
            data.get("response", {})
            .get("data", {})
            .get("ss")
        )
        s1 = data.get("response", {}).get("data", {}).get("s1")
        return {
            "ss": ss,
            "s1": s1,
            "quantity": quantity(
                ss,
                "g",
                "USGS ASCE 7-22 design maps, site class D, risk category II",
                utc_now()[:10],
                "Site class D is a default assumption until a geotechnical report is available.",
                "USGS design maps web service",
            ),
        }
    except Exception as exc:
        return {"error": str(exc)}
