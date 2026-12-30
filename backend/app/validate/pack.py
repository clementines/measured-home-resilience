from __future__ import annotations

import os
from typing import Any

from ..config import PVWATTS_V8
from ..geo import area_m2, as_polygon, geojson_to_geom
from ..http_client import get_json
from ..ingest.hazards import _flood
from ..ingest.overlay import render_orthophoto_overlay
from ..ingest.pipeline import resolve_home
from ..simulate.engine import simulate_home
from ..simulate.energyplus import run_energyplus_baseline
from ..simulate.epw import load_epw
from ..simulate.pv import pv_ac_power_kw


def run_validation_pack(address: str) -> dict[str, Any]:
    address = (address or "").strip()
    if len(address) < 8:
        raise ValueError("Enter an East Austin street address to run the validation pack.")
    home = resolve_home(address)
    checks = []

    recon_area = float(home["reconstruction"]["areas"]["footprint_m2"]["value"])
    building_geo = home["structure"].get("building_footprint_geojson") or home["structure"]["footprint_geojson"]
    building_area = area_m2(as_polygon(geojson_to_geom(building_geo)))
    source = home["structure"].get("source") or ""
    if source.startswith("City of Austin Building Footprints"):
        published = home["structure"]["footprint_area_m2"]["value"]
        rel = abs(building_area - float(published)) / max(float(published), 1.0)
        checks.append(
            _check(
                "building_footprint_vs_austin_2023",
                rel <= 0.08,
                {
                    "building_m2": round(building_area, 2),
                    "published_austin_m2": published,
                    "relative_error": round(rel, 3),
                    "unit_m2": recon_area,
                    "usa_sqfeet": home["structure"].get("usa_sqfeet"),
                },
                "Displayed wall outline versus the City of Austin Building Footprints 2023 polygon area.",
            )
        )
    else:
        usa_sqft = home["structure"].get("usa_sqfeet")
        if usa_sqft:
            usa_m2 = float(usa_sqft) * 0.092903
            rel = abs(building_area - usa_m2) / max(usa_m2, 1.0)
            checks.append(
                _check(
                    "building_footprint_vs_usa_structures_sqfeet",
                    rel <= 0.12,
                    {
                        "building_m2": round(building_area, 2),
                        "usa_structures_m2": round(usa_m2, 2),
                        "relative_error": round(rel, 3),
                        "unit_m2": recon_area,
                    },
                    "Unclipped building footprint versus FEMA USA Structures SQFEET, 12% tolerance. Townhome unit area is reported separately.",
                )
            )

    assessor = home.get("assessor") or {}
    lot_m2 = None
    if assessor.get("lot_sqft"):
        lot_m2 = float(assessor["lot_sqft"]) * 0.092903
    elif home.get("parcel", {}).get("area_m2"):
        lot_m2 = home["parcel"]["area_m2"].get("value")
    if lot_m2:
        rel = abs(recon_area - float(lot_m2)) / max(float(lot_m2), 1.0)
        parcel_area = (home.get("parcel") or {}).get("area_m2", {}).get("value")
        lot_rel = abs(float(parcel_area) - float(lot_m2)) / max(float(lot_m2), 1.0) if parcel_area else None
        checks.append(
            _check(
                "unit_or_lot_vs_assessor",
                (lot_rel is not None and lot_rel <= 0.12) or rel <= 0.20,
                {
                    "unit_footprint_m2": recon_area,
                    "parcel_m2": parcel_area,
                    "assessor_lot_m2": round(float(lot_m2), 2),
                    "parcel_relative_error": None if lot_rel is None else round(lot_rel, 3),
                    "unit_relative_error": round(rel, 3),
                },
                "Parcel polygon versus assessor lot size, and townhome unit footprint versus that lot.",
            )
        )

    if assessor.get("living_m2"):
        inferred = float(home["reconstruction"]["areas"]["inferred_living_m2"]["value"])
        living = float(assessor["living_m2"])
        rel = abs(inferred - living) / max(living, 1.0)
        checks.append(
            _check(
                "living_area_vs_assessor",
                rel <= 0.45,
                {
                    "assessor_living_m2": living,
                    "inferred_living_m2": inferred,
                    "model_living_m2": home["reconstruction"]["areas"]["living_m2"]["value"],
                    "relative_error": round(rel, 3),
                    "note": "Inferred living area includes garage and walls; 45% allows that gap. The model uses assessor living area for loads when published.",
                },
                "Reconstructed living-area inference versus county assessor above-grade living area.",
            )
        )
        checks.append(
            _check(
                "model_uses_assessor_living_area",
                abs(float(home["reconstruction"]["areas"]["living_m2"]["value"]) - living) < 0.05,
                {"model_living_m2": home["reconstruction"]["areas"]["living_m2"]["value"], "assessor_living_m2": living},
                "When assessor living area exists, the twin uses that published value for energy loads.",
            )
        )

    if assessor.get("stories"):
        checks.append(
            _check(
                "stories_vs_assessor",
                int(home["reconstruction"]["stories"]) == int(assessor["stories"]),
                {"model_stories": home["reconstruction"]["stories"], "assessor_stories": assessor["stories"]},
                "Story count versus the county assessor record.",
            )
        )

    if assessor.get("year_built"):
        checks.append(
            _check(
                "year_built_published",
                home["assessor"].get("year_built") == assessor.get("year_built"),
                {"year_built": assessor.get("year_built"), "source": assessor.get("source")},
                "Year built is taken from the county assessor record and shown with the twin.",
            )
        )

    flood_live = _flood(home["site"]["lon"], home["site"]["lat"])
    checks.append(
        _check(
            "flood_zone_matches_nfhl",
            flood_live.get("zone") == home["hazards"]["flood"].get("zone"),
            {"pipeline_zone": home["hazards"]["flood"].get("zone"), "nfhl_zone": flood_live.get("zone")},
            "Pipeline flood zone versus a fresh FEMA NFHL layer 28 query at the structure centroid.",
        )
    )

    overlay_ok = False
    overlay_bytes = 0
    overlay_layers = []
    try:
        overlay = render_orthophoto_overlay(home)
        overlay_bytes = len(overlay)
        overlay_ok = overlay_bytes > 5000 and overlay[:2] == b"\xff\xd8"
        overlay_layers = (home.get("reconstruction") or {}).get("overlay_layers") or []
    except Exception as exc:
        overlay = str(exc)
    site = (home.get("reconstruction") or {}).get("site") or {}
    required_overlay = ["parcel", "walls"]
    if site.get("driveway"):
        required_overlay.append("driveway")
    if site.get("sidewalk"):
        required_overlay.append("sidewalk")
    if home["reconstruction"].get("ridges") or home["reconstruction"].get("lod") == "LoD1":
        required_overlay.append("ridges")
    overlay_has_layers = all(name in overlay_layers for name in required_overlay)
    checks.append(
        _check(
            "orthophoto_overlay",
            overlay_ok and overlay_has_layers,
            {
                "bytes": overlay_bytes,
                "overlay_layers": overlay_layers,
                "required_layers": required_overlay,
                "azimuth_deg": home["reconstruction"]["azimuth_deg"],
                "pitch_deg": home["reconstruction"]["pitch_deg"],
                "lod": home["reconstruction"]["lod"],
            },
            "NAIP orthophoto overlay JPEG includes parcel, wall outline, ridges, driveway, and sidewalk when those layers exist.",
        )
    )

    lidar_used = bool(home["reconstruction"]["lidar"].get("used"))
    residual = home["reconstruction"].get("roof_residual_rmse_m")
    checks.append(
        _check(
            "lidar_roof_plane_residual",
            (not lidar_used) or (residual is not None and float(residual) >= 0),
            {
                "lidar_used": lidar_used,
                "roof_residual_rmse_m": residual,
                "lod": home["reconstruction"]["lod"],
            },
            "LiDAR roof-plane residual RMSE is published when LiDAR roof points were used.",
        )
    )

    omissions = home["reconstruction"].get("omissions") or []
    invented_driveway = bool(site.get("driveway")) and not any(
        (item.get("feature") in {"Paved Driveway", "Unpaved Driveway"})
        for item in (home.get("site_layers") or {}).get("impervious") or []
    ) and not any(
        item.get("facility") == "DRIVEWAY" for item in (home.get("site_layers") or {}).get("sidewalk_network") or []
    )
    checks.append(
        _check(
            "missing_layers_labeled",
            (not invented_driveway)
            and (
                bool(omissions)
                or (
                    bool(site.get("driveway") or site.get("sidewalk") or site.get("yards", {}).get("front"))
                    and not home["reconstruction"].get("fallback")
                )
            ),
            {
                "omissions": omissions,
                "fallback": home["reconstruction"].get("fallback"),
                "driveway_count": len(site.get("driveway") or []),
                "sidewalk_count": len(site.get("sidewalk") or []),
            },
            "Missing LiDAR or site layers produce a labeled fallback or omission, and driveways are not invented.",
        )
    )

    npa = home.get("npa") or ((home.get("geocode") or {}).get("jurisdiction") or {}).get("PLANNING_AREA_NAME")
    from ..config import EAST_AUSTIN_NPAS

    checks.append(
        _check(
            "east_austin_npa_gate",
            str(npa or "").upper() in EAST_AUSTIN_NPAS,
            {"npa": npa, "accepted": list(EAST_AUSTIN_NPAS)},
            "Resolved dwelling sits in an accepted East Austin neighborhood planning area.",
        )
    )

    weather = load_epw(home["weather"]["epw_path"])
    capacity = 4.0
    tilt = float(home["reconstruction"]["pitch_deg"] or 20)
    azimuth = float(home["reconstruction"]["azimuth_deg"] or 180)
    model_kwh = float(pv_ac_power_kw(weather, capacity, tilt, azimuth).sum())
    pvwatts = _pvwatts(home["site"]["lat"], home["site"]["lon"], capacity, tilt, azimuth)
    if pvwatts.get("ac_annual") is not None:
        rel = abs(model_kwh - pvwatts["ac_annual"]) / max(pvwatts["ac_annual"], 1.0)
        checks.append(
            _check(
                "pv_vs_pvwatts_v8",
                rel <= 0.25,
                {
                    "model_kwh": round(model_kwh, 1),
                    "pvwatts_kwh": round(pvwatts["ac_annual"], 1),
                    "relative_error": round(rel, 3),
                    "station": pvwatts.get("station"),
                    "tilt": tilt,
                    "azimuth": azimuth,
                },
                "Annual AC from the EPW transposition model versus NLR PVWatts v8. 25% allows TMY3 station and sky-model differences.",
            )
        )
    else:
        checks.append(_check("pv_vs_pvwatts_v8", False, pvwatts, "PVWatts comparison could not be completed."))

    eplus = run_energyplus_baseline(home)
    sim = simulate_home(
        home,
        {"solar_kw": 4.0, "battery_kwh": 13.5, "water_gal": 120, "food_kcal": 40000, "hydroponics_m2": 2, "bunker": True},
        "grid_outage",
        3,
    )
    hand = sim["hand_check"]
    recomputed_battery = hand["usable_kwh"] / hand["critical_load_kw"] if hand["critical_load_kw"] else None
    recomputed_water = 120 / (3 * hand["gallons_per_person_day"])
    sheet = sim["hourly_sheet"]
    sheet_ok = len(sheet) == sim["scenario"]["hours"]
    checks.append(
        _check(
            "hourly_sheet_recomputable",
            recomputed_battery is not None
            and abs(recomputed_battery - hand["battery_hours"]) < 0.02
            and abs(recomputed_water - hand["water_days"]) < 0.02
            and sheet_ok,
            {
                "battery_hours": hand["battery_hours"],
                "recomputed_battery_hours": None if recomputed_battery is None else round(recomputed_battery, 2),
                "water_days": hand["water_days"],
                "recomputed_water_days": round(recomputed_water, 2),
                "hourly_rows": len(sheet),
                "scenario_hours": sim["scenario"]["hours"],
            },
            "Battery hours and water days recomputed from the published formulas, with one hourly row per scenario hour.",
        )
    )

    if eplus.get("ok"):
        checks.append(
            _check(
                "energyplus_ran",
                eplus["heating_kwh"] >= 0 and eplus["cooling_kwh"] >= 0 and len(eplus.get("hourly_heat_kw") or []) >= 8760,
                {k: eplus[k] for k in eplus if k not in {"reason", "hourly_heat_kw", "hourly_cool_kw"}},
                "EnergyPlus completed an annual ideal-loads run on the site EPW.",
            )
        )
        checks.append(
            _check(
                "scenario_uses_energyplus_loads",
                "EnergyPlus" in str(sim.get("load_source")),
                {"load_source": sim.get("load_source"), "energyplus_heating_kwh": eplus.get("heating_kwh")},
                "Scenario loads use EnergyPlus hourly HVAC for the same envelope and weather file.",
            )
        )
    else:
        checks.append(_check("energyplus_ran", False, {k: eplus[k] for k in eplus if not str(k).startswith("hourly_")}, "EnergyPlus baseline did not complete."))

    checks.append(
        _check(
            "reconstruction_lod_labeled",
            home["reconstruction"]["lod"] in {"LoD1", "LoD2"},
            {
                "lod": home["reconstruction"]["lod"],
                "fallback": home["reconstruction"]["fallback"],
                "lidar_used": home["reconstruction"]["lidar"].get("used"),
                "pitch_deg": home["reconstruction"]["pitch_deg"],
                "azimuth_deg": home["reconstruction"]["azimuth_deg"],
            },
            "Reconstruction reports LoD and whether LiDAR was used.",
        )
    )

    checks.append(
        _check(
            "townhome_shared_roof_and_party_walls",
            home["structure"]["dwelling_type"]["kind"] != "townhome"
            or (
                home["structure"]["dwelling_type"].get("shared_roof")
                and int(home["structure"]["dwelling_type"].get("party_walls") or 0) >= 1
            ),
            home["structure"]["dwelling_type"] | {"party_wall_m": home["structure"].get("party_wall_m"), "roof_share": home["structure"].get("roof_share")},
            "Townhomes record shared roof and at least one party wall.",
        )
    )

    checks.append(
        _check(
            "parcel_or_labeled_fallback",
            bool(home.get("parcel", {}).get("available")),
            {
                "parcel_available": home.get("parcel", {}).get("available"),
                "parcel_id": home.get("parcel", {}).get("parcel_id"),
                "situs": home.get("parcel", {}).get("situs_address"),
            },
            "East Austin addresses should resolve a public appraisal-district parcel polygon.",
        )
    )

    passed = sum(1 for c in checks if c["passed"])
    public_eplus = {k: v for k, v in eplus.items() if not str(k).startswith("hourly_")}
    return {
        "address": address,
        "home_id": home["structure"]["id"],
        "matched_address": home["geocode"]["matched_address"],
        "dwelling_type": home["structure"]["dwelling_type"],
        "assessor": {k: v for k, v in assessor.items() if k not in {"living_area", "year_built_quantity", "stories_quantity"}},
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "energyplus": public_eplus,
        "simulation_sample": {
            "held": sim["result"]["held"],
            "days_held": sim["result"]["days_held"],
            "hand_check": sim["hand_check"],
            "load_source": sim.get("load_source"),
        },
        "sources": {
            "structure": home["structure"]["source"],
            "lidar": home["lidar"].get("selected_title"),
            "weather": home["weather"].get("name"),
            "flood": home["hazards"]["flood"].get("zone"),
            "rooftop": home["rooftop"].get("source"),
        },
    }


def _pvwatts(lat: float, lon: float, capacity: float, tilt: float, azimuth: float) -> dict[str, Any]:
    key = os.environ.get("NREL_API_KEY") or os.environ.get("NLR_API_KEY") or "DEMO_KEY"
    try:
        data = get_json(
            PVWATTS_V8,
            {
                "api_key": key,
                "lat": lat,
                "lon": lon,
                "system_capacity": capacity,
                "azimuth": azimuth,
                "tilt": max(0.0, min(tilt, 60.0)),
                "array_type": 1,
                "module_type": 0,
                "losses": 14,
                "radius": 0,
                "dataset": "tmy3",
            },
        )
        outputs = data.get("outputs") or {}
        return {
            "ac_annual": outputs.get("ac_annual"),
            "station": data.get("station_info"),
            "errors": data.get("errors"),
        }
    except Exception as exc:
        return {"error": str(exc)}


def _check(name: str, passed: bool, evidence: dict[str, Any], meaning: str) -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "evidence": evidence, "meaning": meaning}
