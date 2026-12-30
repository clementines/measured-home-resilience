from __future__ import annotations

import csv
import io
import json
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..config import CACHE_DIR, STATIONS_PATH, ZIP_WEATHER_PATH
from ..http_client import get_bytes
from ..provenance import quantity


@lru_cache(maxsize=1)
def _zip_index() -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    with ZIP_WEATHER_PATH.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            index[row["zipcode"].zfill(5)] = row
    return index


@lru_cache(maxsize=1)
def _stations() -> list[dict[str, Any]]:
    return json.loads(STATIONS_PATH.read_text(encoding="utf-8"))


def weather_for_site(zip_code: str | None, lon: float, lat: float) -> dict[str, Any]:
    row = None
    if zip_code:
        row = _zip_index().get(str(zip_code).zfill(5))
    if row:
        filename = row["station_filename"]
        station = {
            "wmo": row["station_wmo"],
            "name": row["station_name"],
            "lat": float(row["station_latitude"]),
            "lon": float(row["station_longitude"]),
            "filename": filename,
            "distance_km": float(row["station_distance"]),
            "iecc": row["zipcode_iecc_zone"],
            "source": "OpenStudio-HPXML zipcode_weather_stations.csv",
        }
    else:
        station = _nearest_station(lon, lat)
        station["source"] = "Nearest TMY3 station from climate.onebuilding index"
        station["iecc"] = None
        station["filename"] = None
    epw_path = download_epw(station)
    header = epw_path.read_text(encoding="latin-1").splitlines()[0].split(",")
    station["epw_path"] = str(epw_path)
    station["epw_header"] = {
        "city": header[1] if len(header) > 1 else None,
        "state": header[2] if len(header) > 2 else None,
        "lat": float(header[6]) if len(header) > 6 else station.get("lat"),
        "lon": float(header[7]) if len(header) > 7 else station.get("lon"),
        "tz": float(header[8]) if len(header) > 8 else None,
        "elevation_m": float(header[9]) if len(header) > 9 else None,
    }
    station["quantity"] = quantity(
        station.get("name"),
        None,
        station["source"],
        "TMY3",
        "TMY3 is a typical year, not a design extreme year. Survival scenarios re-weight loads rather than claiming a specific future storm.",
        "ZIP lookup or nearest station, then EPW download",
    )
    return station


def download_epw(station: dict[str, Any]) -> Path:
    folder = CACHE_DIR / "weather"
    folder.mkdir(parents=True, exist_ok=True)
    filename = station.get("filename")
    if filename:
        dest = folder / filename
        if dest.exists() and dest.stat().st_size > 10000:
            return dest
        url = _url_for_filename(filename)
    else:
        match = _station_by_wmo(station.get("wmo"))
        if not match:
            raise ValueError("No TMY3 weather file is available for this location.")
        url = match["url"]
        dest = folder / (Path(url).stem + ".epw")
        if dest.exists() and dest.stat().st_size > 10000:
            return dest
    payload = get_bytes(url)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        epw_name = next(name for name in archive.namelist() if name.lower().endswith(".epw"))
        dest.write_bytes(archive.read(epw_name))
    return dest


def _nearest_station(lon: float, lat: float) -> dict[str, Any]:
    best = None
    best_d = 1e18
    for station in _stations():
        d = (station["lat"] - lat) ** 2 + (station["lon"] - lon) ** 2
        if d < best_d:
            best_d = d
            best = station
    if not best:
        raise ValueError("TMY3 station index is empty")
    return dict(best)


def _station_by_wmo(wmo: str | None) -> dict[str, Any] | None:
    if not wmo:
        return None
    for station in _stations():
        if str(station["wmo"]) == str(wmo):
            return station
    return None


def _url_for_filename(filename: str) -> str:
    stem = filename.replace(".epw", "")
    match = None
    for station in _stations():
        if Path(station["url"]).stem == stem:
            match = station
            break
    if match:
        return match["url"]
    # Reconstruct a onebuilding URL from the HPXML filename.
    parts = stem.split("_")
    state = parts[1] if len(parts) > 1 else ""
    folder = _STATE_FOLDERS.get(state)
    if not folder:
        raise ValueError(f"No weather download URL for {filename}")
    return (
        "https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/"
        f"USA_United_States_of_America/{folder}/{stem}.zip"
    )


_STATE_FOLDERS = {
    "AK": "AK_Alaska",
    "AL": "AL_Alabama",
    "AR": "AR_Arkansas",
    "AZ": "AZ_Arizona",
    "CA": "CA_California",
    "CO": "CO_Colorado",
    "CT": "CT_Connecticut",
    "DC": "DC_District_of_Columbia",
    "DE": "DE_Delaware",
    "FL": "FL_Florida",
    "GA": "GA_Georgia",
    "HI": "HI_Hawaii",
    "IA": "IA_Iowa",
    "ID": "ID_Idaho",
    "IL": "IL_Illinois",
    "IN": "IN_Indiana",
    "KS": "KS_Kansas",
    "KY": "KY_Kentucky",
    "LA": "LA_Louisiana",
    "MA": "MA_Massachusetts",
    "MD": "MD_Maryland",
    "ME": "ME_Maine",
    "MI": "MI_Michigan",
    "MN": "MN_Minnesota",
    "MO": "MO_Missouri",
    "MS": "MS_Mississippi",
    "MT": "MT_Montana",
    "NC": "NC_North_Carolina",
    "ND": "ND_North_Dakota",
    "NE": "NE_Nebraska",
    "NH": "NH_New_Hampshire",
    "NJ": "NJ_New_Jersey",
    "NM": "NM_New_Mexico",
    "NV": "NV_Nevada",
    "NY": "NY_New_York",
    "OH": "OH_Ohio",
    "OK": "OK_Oklahoma",
    "OR": "OR_Oregon",
    "PA": "PA_Pennsylvania",
    "RI": "RI_Rhode_Island",
    "SC": "SC_South_Carolina",
    "SD": "SD_South_Dakota",
    "TN": "TN_Tennessee",
    "TX": "TX_Texas",
    "UT": "UT_Utah",
    "VA": "VA_Virginia",
    "VT": "VT_Vermont",
    "WA": "WA_Washington",
    "WI": "WI_Wisconsin",
    "WV": "WV_West_Virginia",
    "WY": "WY_Wyoming",
}
