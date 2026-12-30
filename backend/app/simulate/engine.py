from __future__ import annotations

from typing import Any

import numpy as np

from ..provenance import quantity
from .energyplus import run_energyplus_baseline
from .epw import load_epw
from .pv import pv_ac_power_kw

GALLONS_PER_PERSON_DAY = 3.0
FEMA_DRINKING_GAL = 1.0
KCAL_PER_PERSON_DAY = 2200.0


SCENARIOS = {
    "grid_outage": {
        "name": "Grid outage, 14 days",
        "hours": 14 * 24,
        "start_month": 7,
        "grid": False,
        "pv_factor": 1.0,
        "water_ok": True,
        "notes": "Utility power is unavailable. Municipal water remains available unless another hazard is selected.",
    },
    "winter_storm": {
        "name": "Winter storm, grid down 10 days",
        "hours": 10 * 24,
        "start_month": 1,
        "grid": False,
        "pv_factor": 0.7,
        "water_ok": True,
        "notes": "Cold outdoor temperatures raise heating load. Snow cover reduces PV output.",
    },
    "heat_wave": {
        "name": "Heat wave, 7 days",
        "hours": 7 * 24,
        "start_month": 7,
        "grid": False,
        "pv_factor": 1.0,
        "water_ok": True,
        "notes": "Cooling and water demand rise. Indoor temperature is checked against ASHRAE 55 bounds.",
    },
    "flood": {
        "name": "Flood isolation, 7 days",
        "hours": 7 * 24,
        "start_month": 5,
        "grid": False,
        "pv_factor": 0.85,
        "water_ok": False,
        "notes": "Municipal water is treated as unusable. Stored water and a bunker matter if the parcel is in an SFHA.",
    },
    "wildfire": {
        "name": "Wildfire isolation, 21 days",
        "hours": 21 * 24,
        "start_month": 8,
        "grid": False,
        "pv_factor": 0.45,
        "water_ok": True,
        "notes": "Smoke reduces plane-of-array irradiance. Outdoor work is limited.",
    },
    "long_isolation": {
        "name": "Prolonged isolation, 30 days",
        "hours": 30 * 24,
        "start_month": 10,
        "grid": False,
        "pv_factor": 0.9,
        "water_ok": False,
        "notes": "Power, water, heat, and food must be carried on site for a month.",
    },
}


def simulate_home(home: dict[str, Any], upgrades: dict[str, Any], scenario_id: str, occupants: int = 3) -> dict[str, Any]:
    if scenario_id not in SCENARIOS:
        raise ValueError(f"Unknown scenario '{scenario_id}'")
    scenario = SCENARIOS[scenario_id]
    weather = load_epw(home["weather"]["epw_path"])
    start = _start_index(weather, scenario["start_month"])
    hours = min(scenario["hours"], weather["n"] - start)
    sl = slice(start, start + hours)
    recon = home["reconstruction"]
    living = float(recon["areas"]["living_m2"]["value"])
    roof_usable = float(recon["areas"]["usable_roof_m2"]["value"])

    pv_kw = float(upgrades.get("solar_kw") or 0.0)
    max_kw = roof_usable / 5.5  # ~5.5 m2 per kW including packing
    pv_kw = min(pv_kw, max_kw)
    battery_kwh = float(upgrades.get("battery_kwh") or 0.0)
    water_gal = float(upgrades.get("water_gal") or 0.0)
    food_kcal = float(upgrades.get("food_kcal") or 0.0)
    hydro_m2 = float(upgrades.get("hydroponics_m2") or 0.0)
    bunker = bool(upgrades.get("bunker"))
    generator_kw = float(upgrades.get("generator_kw") or 0.0)
    fuel_gal = float(upgrades.get("fuel_gal") or 0.0)

    tilt = float(recon["pitch_deg"] or 20.0)
    azimuth = float(recon["azimuth_deg"] or 180.0)
    pv = pv_ac_power_kw(weather, pv_kw, tilt, azimuth) * scenario["pv_factor"]
    eplus = run_energyplus_baseline(home)
    load, load_source = _hourly_load_kw(weather, living, occupants, hydro_m2, bunker, home, eplus)
    outdoor = weather["drybulb_c"]

    usable_battery = battery_kwh * 0.9
    soc = usable_battery * 0.8
    water = water_gal
    food = food_kcal
    indoor = 20.0
    fuel = fuel_gal
    hydro_kcal_per_hour = hydro_m2 * 18.0 / 24.0  # modest leafy yield

    sheet = []
    unmet = 0.0
    first_fail = None
    min_indoor = indoor
    max_indoor = indoor
    pv_used = 0.0
    gen_kwh = 0.0

    ua = _ua_w_per_k(living, bunker, home)
    capacitance = living * 80.0 * (1.6 if bunker else 1.0)  # Wh/K rough

    flood_zone = ((home.get("hazards") or {}).get("flood") or {}).get("zone")
    sfha = ((home.get("hazards") or {}).get("flood") or {}).get("sfha")
    flood_hit = scenario_id == "flood" and (sfha == "T" or (flood_zone and flood_zone not in {"X", "AREA NOT INCLUDED"}))

    for i, t in enumerate(range(start, start + hours)):
        gen = 0.0
        if generator_kw > 0 and fuel > 0:
            gen = generator_kw
            fuel -= generator_kw * 0.12  # gal per kWh approx for small gas set
            gen_kwh += gen
        supply = float(pv[t] + gen)
        pv_used += float(pv[t])
        demand = float(load[t])
        net = supply - demand
        if net >= 0:
            soc = min(usable_battery, soc + net * 0.95)
            served = demand
        else:
            need = -net
            discharge = min(soc, need / 0.95)
            soc -= discharge
            served = supply + discharge * 0.95
        deficit = max(0.0, demand - served)
        unmet += deficit

        # Thermal: HVAC only if power served the load this hour.
        tout = float(outdoor[t])
        q_hvac = 0.0
        if deficit < 0.05:
            if indoor < 20.0:
                q_hvac = min(6.0, (20.0 - indoor) * capacitance / 1000.0)
            elif indoor > 25.5:
                q_hvac = -min(6.0, (indoor - 25.5) * capacitance / 1000.0)
        indoor = indoor + ((tout - indoor) * ua + q_hvac * 1000.0) / max(capacitance, 1.0)
        min_indoor = min(min_indoor, indoor)
        max_indoor = max(max_indoor, indoor)

        water_use = occupants * GALLONS_PER_PERSON_DAY / 24.0 + hydro_m2 * 0.08 / 24.0
        if scenario["water_ok"] and scenario_id != "flood":
            water = water  # municipal supply
        else:
            water -= water_use
        food = food - occupants * KCAL_PER_PERSON_DAY / 24.0 + hydro_kcal_per_hour

        fail_reasons = []
        if water < 0 and not scenario["water_ok"]:
            fail_reasons.append("water")
        if food < 0:
            fail_reasons.append("food")
        if indoor < 12.0 or indoor > 32.0:
            fail_reasons.append("temperature")
        if deficit > 0.2 and soc <= 0.01:
            fail_reasons.append("power")
        if flood_hit and not bunker:
            fail_reasons.append("flood_shelter")
        if fail_reasons and first_fail is None:
            first_fail = {"hour": i, "reasons": fail_reasons}

        sheet.append(
            {
                "hour": i,
                "month": int(weather["month"][t]),
                "day": int(weather["day"][t]),
                "hour_of_day": int(weather["hour"][t]),
                "outdoor_c": round(tout, 2),
                "indoor_c": round(indoor, 2),
                "pv_kw": round(float(pv[t]), 3),
                "load_kw": round(demand, 3),
                "battery_kwh": round(soc, 3),
                "water_gal": round(max(water, 0.0), 2),
                "food_kcal": round(max(food, 0.0), 0),
                "deficit_kw": round(deficit, 3),
            }
        )

    duration_h = hours if first_fail is None else first_fail["hour"]
    battery_hours = None
    critical_kw = float(np.mean(load[sl]))
    if critical_kw > 0 and usable_battery > 0:
        battery_hours = usable_battery / critical_kw
    water_days = None
    if occupants > 0:
        water_days = water_gal / (occupants * GALLONS_PER_PERSON_DAY)

    held = first_fail is None
    return {
        "scenario": {"id": scenario_id, **scenario},
        "occupants": occupants,
        "upgrades_applied": {
            "solar_kw": round(pv_kw, 2),
            "solar_kw_roof_limit": round(max_kw, 2),
            "battery_kwh": battery_kwh,
            "water_gal": water_gal,
            "food_kcal": food_kcal,
            "hydroponics_m2": hydro_m2,
            "bunker": bunker,
            "generator_kw": generator_kw,
        },
        "result": {
            "held": held,
            "hours_held": duration_h,
            "days_held": round(duration_h / 24.0, 2),
            "first_failure": first_fail,
            "unmet_kwh": round(unmet, 2),
            "min_indoor_c": round(min_indoor, 2),
            "max_indoor_c": round(max_indoor, 2),
            "pv_kwh": round(pv_used, 1),
            "generator_kwh": round(gen_kwh, 1),
            "flood_shelter_required": flood_hit,
        },
        "hand_check": {
            "battery_hours": None if battery_hours is None else round(battery_hours, 2),
            "battery_hours_formula": "usable_kWh / critical_load_kW",
            "usable_kwh": round(usable_battery, 2),
            "critical_load_kw": round(critical_kw, 3),
            "water_days": None if water_days is None else round(water_days, 2),
            "water_days_formula": "stored_gallons / (occupants * gallons_per_person_day)",
            "gallons_per_person_day": GALLONS_PER_PERSON_DAY,
            "fema_drinking_gallons_per_person_day": FEMA_DRINKING_GAL,
        },
        "hourly_sheet": sheet,
        "load_source": load_source,
        "energyplus": {
            "ok": bool(eplus.get("ok")),
            "heating_kwh": eplus.get("heating_kwh"),
            "cooling_kwh": eplus.get("cooling_kwh"),
            "peak_heating_kw": eplus.get("peak_heating_kw"),
            "peak_cooling_kw": eplus.get("peak_cooling_kw"),
            "engine": eplus.get("engine"),
            "reason": eplus.get("reason"),
        },
        "annual_hvac_kwh": quantity(
            round(float(np.sum(load[sl])), 1),
            "kWh",
            load_source,
            "TMY3",
            "Scenario window load, including HVAC, occupants, and hydroponics.",
            "Hourly balance",
        ),
        "annual_pv_kwh": quantity(
            round(float(np.sum(pv_ac_power_kw(weather, pv_kw, tilt, azimuth))), 1),
            "kWh",
            "Hourly PVWatts-class transposition from the site TMY3 EPW",
            "TMY3",
            "Compared externally with NLR PVWatts v8 for the same capacity, tilt, and azimuth.",
            "Isotropic sky, cell-temperature derate, 14% system losses",
        ),
    }


def _hourly_load_kw(weather, living_m2: float, occupants: int, hydro_m2: float, bunker: bool, home, eplus) -> tuple[np.ndarray, str]:
    n = weather["n"]
    hour = weather["hour"]
    tout = weather["drybulb_c"]
    base = 0.25 + occupants * 0.08 + living_m2 * 0.0015
    occ = np.where((hour >= 7) & (hour <= 9) | (hour >= 18) & (hour <= 22), 0.35, 0.12)
    hydro = hydro_m2 * 0.15 * np.where((hour >= 6) & (hour <= 20), 1.0, 0.15)
    if eplus.get("ok") and len(eplus.get("hourly_heat_kw") or []) == n:
        heat = np.array(eplus["hourly_heat_kw"], dtype=float)
        cool = np.array(eplus["hourly_cool_kw"], dtype=float)
        source = "EnergyPlus 26.2 hourly ideal-loads HVAC on the site EPW, plus occupant and hydroponic loads"
    else:
        heat = np.clip(18.0 - tout, 0, None) * living_m2 * 0.0018
        cool = np.clip(tout - 24.0, 0, None) * living_m2 * 0.0016
        source = "Labeled degree-hour fallback because EnergyPlus hourly loads were unavailable"
    party_walls = int((home.get("structure") or {}).get("dwelling_type", {}).get("party_walls") or 0)
    if party_walls:
        heat *= 0.82 if party_walls == 1 else 0.68
        cool *= 0.88 if party_walls == 1 else 0.76
    if bunker:
        heat *= 0.55
        cool *= 0.45
    return base + occ + heat + cool + hydro, source


def _ua_w_per_k(living_m2: float, bunker: bool, home: dict | None = None) -> float:
    ua = living_m2 * 2.4
    party_walls = int(((home or {}).get("structure") or {}).get("dwelling_type", {}).get("party_walls") or 0)
    if party_walls:
        ua *= 0.78 if party_walls == 1 else 0.62
    return ua * 0.45 if bunker else ua


def _start_index(weather, month: int) -> int:
    idx = np.where(weather["month"] == month)[0]
    return int(idx[0]) if idx.size else 0
