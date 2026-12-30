from __future__ import annotations

from pathlib import Path

import numpy as np


def load_epw(path: str | Path) -> dict[str, np.ndarray | dict]:
    lines = Path(path).read_text(encoding="latin-1").splitlines()
    header = lines[0].split(",")
    rows = []
    for line in lines[8:]:
        parts = line.split(",")
        if len(parts) < 22:
            continue
        rows.append(parts)
    n = len(rows)
    month = np.array([int(r[1]) for r in rows])
    day = np.array([int(r[2]) for r in rows])
    hour = np.array([int(r[3]) for r in rows])
    drybulb = np.array([float(r[6]) for r in rows])
    rh = np.array([float(r[8]) for r in rows])
    ghi = np.array([float(r[13]) for r in rows])
    dni = np.array([float(r[14]) for r in rows])
    dhi = np.array([float(r[15]) for r in rows])
    wind = np.array([float(r[21]) for r in rows])
    return {
        "n": n,
        "month": month,
        "day": day,
        "hour": hour,
        "drybulb_c": drybulb,
        "rh": rh,
        "ghi": ghi,
        "dni": dni,
        "dhi": dhi,
        "wind_ms": wind,
        "header": {
            "city": header[1] if len(header) > 1 else None,
            "lat": float(header[6]),
            "lon": float(header[7]),
            "tz": float(header[8]),
        },
    }
