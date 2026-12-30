from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import ROOT
from .ingest.hazards import export_naip
from .ingest.overlay import render_orthophoto_overlay
from .ingest.pipeline import resolve_home
from .simulate.engine import SCENARIOS, simulate_home
from .simulate.energyplus import run_energyplus_baseline
from .validate.pack import run_validation_pack

app = FastAPI(title="Measured Home Resilience Twin", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

HOMES: dict[str, dict[str, Any]] = {}


class AddressIn(BaseModel):
    address: str = Field(min_length=8)


class SimulateIn(BaseModel):
    home_id: str
    scenario_id: str = "grid_outage"
    occupants: int = 3
    upgrades: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/scenarios")
def scenarios():
    return SCENARIOS


@app.post("/api/homes")
def create_home(payload: AddressIn):
    try:
        home = resolve_home(payload.address)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Home resolution failed: {exc}") from exc
    home_id = home["structure"]["id"]
    HOMES[home_id] = home
    return _public_home(home_id, home)


@app.get("/api/homes/{home_id}")
def get_home(home_id: str):
    home = HOMES.get(home_id)
    if not home:
        raise HTTPException(status_code=404, detail="Home is not loaded")
    return _public_home(home_id, home)


@app.get("/api/homes/{home_id}/orthophoto")
def orthophoto(home_id: str):
    home = HOMES.get(home_id)
    if not home:
        raise HTTPException(status_code=404, detail="Home is not loaded")
    try:
        image = export_naip(home["site"]["lon"], home["site"]["lat"])
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return Response(content=image, media_type="image/jpeg")


@app.get("/api/homes/{home_id}/orthophoto-overlay")
def orthophoto_overlay(home_id: str):
    home = HOMES.get(home_id)
    if not home:
        raise HTTPException(status_code=404, detail="Home is not loaded")
    try:
        image = render_orthophoto_overlay(home)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return Response(content=image, media_type="image/jpeg")


@app.post("/api/simulate")
def simulate(payload: SimulateIn):
    home = HOMES.get(payload.home_id)
    if not home:
        raise HTTPException(status_code=404, detail="Home is not loaded")
    try:
        return simulate_home(home, payload.upgrades, payload.scenario_id, payload.occupants)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/homes/{home_id}/energyplus")
def energyplus(home_id: str):
    home = HOMES.get(home_id)
    if not home:
        raise HTTPException(status_code=404, detail="Home is not loaded")
    return run_energyplus_baseline(home)


@app.post("/api/validate")
def validate(payload: AddressIn):
    try:
        return run_validation_pack(payload.address)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/homes/{home_id}/hourly.csv")
def hourly_csv(home_id: str, scenario_id: str = "grid_outage"):
    home = HOMES.get(home_id)
    if not home:
        raise HTTPException(status_code=404, detail="Home is not loaded")
    result = simulate_home(home, {}, scenario_id, 3)
    lines = ["hour,month,day,hour_of_day,outdoor_c,indoor_c,pv_kw,load_kw,battery_kwh,water_gal,food_kcal,deficit_kw"]
    for row in result["hourly_sheet"]:
        lines.append(",".join(str(row[k]) for k in row))
    return Response("\n".join(lines), media_type="text/csv")


def _public_home(home_id: str, home: dict[str, Any]) -> dict[str, Any]:
    public = dict(home)
    public["id"] = home_id
    weather = dict(public.get("weather") or {})
    weather.pop("epw_path", None)
    public["weather"] = weather
    lidar = dict(public.get("lidar") or {})
    lidar.pop("local_path", None)
    public["lidar"] = lidar
    public.pop("_energyplus", None)
    eplus = home.get("_energyplus")
    if eplus:
        public["energyplus"] = {k: v for k, v in eplus.items() if not str(k).startswith("hourly_")}
    return public


FRONTEND_DIST = ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")


@app.get("/")
def index():
    index_path = FRONTEND_DIST / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    return {"message": "API is running. Start the frontend dev server or build frontend/dist."}
