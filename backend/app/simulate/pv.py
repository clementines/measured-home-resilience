from __future__ import annotations

import math

import numpy as np


def solar_position(lat: float, lon: float, tz: float, month: np.ndarray, day: np.ndarray, hour: np.ndarray):
    n = month.shape[0]
    # Day of year from month/day, TMY non-leap.
    month_days = np.array([0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334])
    doy = month_days[month - 1] + day
    gamma = 2 * math.pi / 365.0 * (doy - 1 + (hour - 12) / 24)
    decl = (
        0.006918
        - 0.399912 * np.cos(gamma)
        + 0.070257 * np.sin(gamma)
        - 0.006758 * np.cos(2 * gamma)
        + 0.000907 * np.sin(2 * gamma)
        - 0.002697 * np.cos(3 * gamma)
        + 0.00148 * np.sin(3 * gamma)
    )
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * np.cos(gamma)
        - 0.032077 * np.sin(gamma)
        - 0.014615 * np.cos(2 * gamma)
        - 0.040849 * np.sin(2 * gamma)
    )
    tst = hour * 60 + eqtime + 4 * lon - 60 * tz
    ha = np.radians(tst / 4.0 - 180.0)
    latr = math.radians(lat)
    cos_zen = np.sin(latr) * np.sin(decl) + np.cos(latr) * np.cos(decl) * np.cos(ha)
    zen = np.degrees(np.arccos(np.clip(cos_zen, -1, 1)))
    return zen, decl, ha


def poa_irradiance(weather: dict, tilt_deg: float, azimuth_deg: float) -> np.ndarray:
    header = weather["header"]
    zen, decl, ha = solar_position(
        header["lat"], header["lon"], header["tz"], weather["month"], weather["day"], weather["hour"]
    )
    tilt = math.radians(tilt_deg)
    az = math.radians(azimuth_deg)
    zen_r = np.radians(zen)
    # Surface azimuth in this formula: 0 south, positive west. Convert from PVWatts 0 north clockwise.
    surf_az = math.radians((azimuth_deg - 180.0) % 360.0)
    # Solar azimuth from hour angle.
    latr = math.radians(header["lat"])
    sin_az = np.sin(ha) * np.cos(decl) / np.clip(np.sin(zen_r), 1e-6, None)
    cos_az = (np.cos(zen_r) * math.sin(latr) - np.sin(decl)) / np.clip(np.sin(zen_r) * math.cos(latr), 1e-6, None)
    # Incidence
    cos_inc = np.clip(
        np.cos(zen_r) * math.cos(tilt)
        + np.sin(zen_r) * math.sin(tilt) * np.cos(np.arctan2(sin_az, cos_az) - surf_az),
        0,
        None,
    )
    dni = weather["dni"]
    dhi = weather["dhi"]
    ghi = weather["ghi"]
    beam = dni * cos_inc
    sky = dhi * (1 + math.cos(tilt)) / 2
    ground = ghi * 0.2 * (1 - math.cos(tilt)) / 2
    poa = beam + sky + ground
    poa = np.where(zen < 90, poa, 0.0)
    return poa


def pv_ac_power_kw(
    weather: dict,
    capacity_kw: float,
    tilt_deg: float,
    azimuth_deg: float,
    losses_pct: float = 14.0,
    gamma: float = -0.0035,
    smoke_factor: np.ndarray | None = None,
) -> np.ndarray:
    if capacity_kw <= 0:
        return np.zeros(weather["n"])
    poa = poa_irradiance(weather, tilt_deg, azimuth_deg)
    if smoke_factor is not None:
        poa = poa * smoke_factor
    t_cell = weather["drybulb_c"] + poa * 0.03
    dc = capacity_kw * (poa / 1000.0) * (1 + gamma * (t_cell - 25.0))
    dc = np.clip(dc, 0, None)
    ac = dc * (1 - losses_pct / 100.0)
    # Simple inverter clip at DC/AC 1.2
    ac = np.minimum(ac, capacity_kw / 1.2 * 1.0 + capacity_kw * 0.0 + capacity_kw)
    ac = np.minimum(ac, capacity_kw)
    return ac
