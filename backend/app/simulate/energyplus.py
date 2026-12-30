from __future__ import annotations

import csv
import subprocess
from pathlib import Path
from typing import Any

from ..config import CACHE_DIR, VENDOR_DIR


def find_energyplus() -> Path | None:
    roots = list(VENDOR_DIR.glob("**/energyplus.exe")) + list(VENDOR_DIR.glob("**/energyplus"))
    return roots[0] if roots else None


def run_energyplus_baseline(home: dict[str, Any]) -> dict[str, Any]:
    cached = home.get("_energyplus")
    if cached:
        return cached
    exe = find_energyplus()
    if exe is None:
        return {"available": False, "reason": "EnergyPlus executable was not found under vendor/."}
    recon = home["reconstruction"]
    living = float(recon["areas"]["living_m2"]["value"])
    footprint = float(recon["areas"]["footprint_m2"]["value"])
    wall_h = float(recon["wall_height_m"])
    stories = int(recon["stories"])
    side = max(4.0, footprint ** 0.5)
    epw = Path(home["weather"]["epw_path"])
    header = home["weather"].get("epw_header") or {}
    party_walls = int((home.get("structure") or {}).get("dwelling_type", {}).get("party_walls") or 0)
    work = CACHE_DIR / "energyplus" / str(home["structure"]["id"])
    work.mkdir(parents=True, exist_ok=True)
    idf_path = work / "home.idf"
    idf_path.write_text(
        _idf(
            side,
            max(2.4, wall_h),
            living,
            stories,
            party_walls,
            header.get("lat") or home["site"]["lat"],
            header.get("lon") or home["site"]["lon"],
            header.get("tz") if header.get("tz") is not None else -7,
            header.get("elevation_m") or 1600,
            header.get("city") or "Site",
        ),
        encoding="utf-8",
    )
    out_dir = work / "out"
    out_dir.mkdir(exist_ok=True)
    proc = subprocess.run(
        [str(exe), "-w", str(epw), "-d", str(out_dir), "-r", str(idf_path)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    csv_path = out_dir / "eplusout.csv"
    if proc.returncode != 0 or not csv_path.exists():
        err_path = out_dir / "eplusout.err"
        err = err_path.read_text(encoding="utf-8", errors="replace") if err_path.exists() else proc.stderr
        result = {"available": True, "ok": False, "reason": err[-2500:], "returncode": proc.returncode}
        home["_energyplus"] = result
        return result
    parsed = _parse_csv(csv_path)
    result = {
        "available": True,
        "ok": True,
        "heating_kwh": round(parsed["heating_j"] / 3.6e6, 1),
        "cooling_kwh": round(parsed["cooling_j"] / 3.6e6, 1),
        "peak_heating_kw": round(parsed["peak_heat_w"] / 1000.0, 2),
        "peak_cooling_kw": round(parsed["peak_cool_w"] / 1000.0, 2),
        "hourly_heat_kw": parsed["hourly_heat_kw"],
        "hourly_cool_kw": parsed["hourly_cool_kw"],
        "idf": str(idf_path),
        "csv": str(csv_path),
        "engine": "EnergyPlus 26.2 ideal-loads model scaled to reconstructed living area, site EPW, townhome party walls adiabatic",
        "party_walls": party_walls,
        "weather_file": epw.name,
    }
    home["_energyplus"] = result
    return result


def _parse_csv(path: Path) -> dict[str, Any]:
    heating = cooling = 0.0
    peak_h = peak_c = 0.0
    hourly_heat: list[float] = []
    hourly_cool: list[float] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        heat_idx = cool_idx = None
        for i, name in enumerate(header):
            lower = name.lower()
            if "heating" in lower and "energy" in lower:
                heat_idx = i
            if "cooling" in lower and "energy" in lower:
                cool_idx = i
        for row in reader:
            heat_j = float(row[heat_idx] or 0) if heat_idx is not None else 0.0
            cool_j = float(row[cool_idx] or 0) if cool_idx is not None else 0.0
            heating += heat_j
            cooling += cool_j
            peak_h = max(peak_h, heat_j)
            peak_c = max(peak_c, cool_j)
            hourly_heat.append(heat_j / 3.6e6)
            hourly_cool.append(cool_j / 3.6e6)
    return {
        "heating_j": heating,
        "cooling_j": cooling,
        "peak_heat_w": peak_h / 3600.0,
        "peak_cool_w": peak_c / 3600.0,
        "hourly_heat_kw": hourly_heat,
        "hourly_cool_kw": hourly_cool,
    }


def _idf(
    side: float,
    wall_height: float,
    living_m2: float,
    stories: int,
    party_walls: int,
    lat: float,
    lon: float,
    tz: float,
    elevation: float,
    city: str,
) -> str:
    scale = (living_m2 ** 0.5) / side
    sx = side * scale
    sy = side * scale
    height = wall_height * max(1, stories) if wall_height < 4.5 and stories > 1 else wall_height
    # Keep volume consistent with living area and story count.
    height = max(height, 2.6 * max(1, stories) * 0.85)
    east_bc = "Adiabatic" if party_walls >= 1 else "Outdoors"
    west_bc = "Adiabatic" if party_walls >= 2 else "Outdoors"
    east_sun = "NoSun" if east_bc == "Adiabatic" else "SunExposed"
    west_sun = "NoSun" if west_bc == "Adiabatic" else "SunExposed"
    east_wind = "NoWind" if east_bc == "Adiabatic" else "WindExposed"
    west_wind = "NoWind" if west_bc == "Adiabatic" else "WindExposed"
    return f"""Version,26.2;
Timestep,4;
Building,MeasuredHome,0.0,Suburbs,0.04,0.4,FullExterior,25,6;
SimulationControl,No,No,No,No,Yes;
RunPeriod,Annual,1,1,,12,31,,Sunday,No,No,No,Yes,Yes;
Site:Location,{city},{lat:.4f},{lon:.4f},{tz:.2f},{elevation:.1f};
Site:GroundTemperature:BuildingSurface,16.0,16.0,16.5,17.0,18.0,19.0,20.0,20.0,19.5,18.5,17.5,16.5;
WindowMaterial:SimpleGlazingSystem,SimpleGlazing,2.6,0.55;
Construction,Window,SimpleGlazing;
ScheduleTypeLimits,ActivityLevel,0,1000,Continuous;
Schedule:Compact,Activity,ActivityLevel,Through: 12/31,For: AllDays,Until: 24:00,120;
People,Occupants,Living,On,People,3,,,0.3,,Activity;
Lights,Lights,Living,On,Watts/Area,,6.0,,0,0.42,0.18,1,General;
ElectricEquipment,Plugs,Living,On,Watts/Area,,4.0,,0,0.3,0;
GlobalGeometryRules,UpperLeftCorner,Counterclockwise,World;
ScheduleTypeLimits,Fraction,0,1,Continuous;
ScheduleTypeLimits,Temperature,-60,200,Continuous;
ScheduleTypeLimits,Control Type,0,4,Discrete;
Schedule:Compact,On,Fraction,Through: 12/31,For: AllDays,Until: 24:00,1.0;
Schedule:Compact,HeatSet,Temperature,Through: 12/31,For: AllDays,Until: 24:00,20.0;
Schedule:Compact,CoolSet,Temperature,Through: 12/31,For: AllDays,Until: 24:00,24.5;
Schedule:Compact,ControlType,Control Type,Through: 12/31,For: AllDays,Until: 24:00,4;
Material,Concrete,MediumRough,0.15,1.7,2200,900;
Material,Insulation,Rough,0.12,0.04,90,840;
Material,Gypsum,Smooth,0.013,0.16,800,1090;
Construction,Floor,Concrete;
Construction,Roof,Insulation,Gypsum;
Construction,Wall,Gypsum,Insulation,Gypsum;
Zone,Living,0,0,0,0,1,1,autocalculate,autocalculate;
BuildingSurface:Detailed,Floor,Floor,Floor,Living,,Ground,,NoSun,NoWind,0.0,4,
  {sx:.3f},0,0,  0,0,0,  0,{sy:.3f},0,  {sx:.3f},{sy:.3f},0;
BuildingSurface:Detailed,Roof,Roof,Roof,Living,,Outdoors,,SunExposed,WindExposed,0.0,4,
  0,{sy:.3f},{height:.3f},  0,0,{height:.3f},  {sx:.3f},0,{height:.3f},  {sx:.3f},{sy:.3f},{height:.3f};
BuildingSurface:Detailed,WallN,Wall,Wall,Living,,Outdoors,,SunExposed,WindExposed,0.5,4,
  0,{sy:.3f},{height:.3f},  {sx:.3f},{sy:.3f},{height:.3f},  {sx:.3f},{sy:.3f},0,  0,{sy:.3f},0;
BuildingSurface:Detailed,WallE,Wall,Wall,Living,,{east_bc},,{east_sun},{east_wind},0.5,4,
  {sx:.3f},{sy:.3f},{height:.3f},  {sx:.3f},0,{height:.3f},  {sx:.3f},0,0,  {sx:.3f},{sy:.3f},0;
BuildingSurface:Detailed,WallS,Wall,Wall,Living,,Outdoors,,SunExposed,WindExposed,0.5,4,
  {sx:.3f},0,{height:.3f},  0,0,{height:.3f},  0,0,0,  {sx:.3f},0,0;
BuildingSurface:Detailed,WallW,Wall,Wall,Living,,{west_bc},,{west_sun},{west_wind},0.5,4,
  0,0,{height:.3f},  0,{sy:.3f},{height:.3f},  0,{sy:.3f},0,  0,0,0;
FenestrationSurface:Detailed,WinS,Window,Window,WallS,,0.5,,1,4,
  0.6,0,{min(height-0.4, 2.4):.3f},  0.6,0,0.6,  {sx-0.6:.3f},0,0.6,  {sx-0.6:.3f},0,{min(height-0.4, 2.4):.3f};
FenestrationSurface:Detailed,WinN,Window,Window,WallN,,0.5,,1,4,
  {sx-0.6:.3f},{sy:.3f},{min(height-0.4, 2.4):.3f},  {sx-0.6:.3f},{sy:.3f},0.6,  0.6,{sy:.3f},0.6,  0.6,{sy:.3f},{min(height-0.4, 2.4):.3f};
ZoneControl:Thermostat,Tstat,Living,ControlType,ThermostatSetpoint:DualSetpoint,DualSP;
ThermostatSetpoint:DualSetpoint,DualSP,HeatSet,CoolSet;
ZoneHVAC:IdealLoadsAirSystem,Ideal,,Living Supply Node,,,50,13,0.015,0.009,NoLimit,autosize,,NoLimit,autosize,,,,ConstantSupplyHumidityRatio,,ConstantSupplyHumidityRatio,,,,,,;
ZoneHVAC:EquipmentList,List,SequentialLoad,ZoneHVAC:IdealLoadsAirSystem,Ideal,1,1,,;
ZoneHVAC:EquipmentConnections,Living,List,Living Supply,,Living Air Node,Living Return;
NodeList,Living Supply,Living Supply Node;
Output:Variable,*,Zone Ideal Loads Supply Air Total Heating Energy,Hourly;
Output:Variable,*,Zone Ideal Loads Supply Air Total Cooling Energy,Hourly;
OutputControl:Table:Style,HTML;
Output:Table:SummaryReports,AllSummary;
"""
