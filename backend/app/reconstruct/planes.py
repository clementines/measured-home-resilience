from __future__ import annotations

import math
from typing import Any

import numpy as np


def fit_roof_planes(points: np.ndarray, max_planes: int = 8) -> list[dict[str, Any]]:
    if points.shape[0] < 25:
        return []
    remaining = points.copy()
    planes: list[dict[str, Any]] = []
    rng = np.random.default_rng(7)
    for _ in range(max_planes):
        if remaining.shape[0] < 20:
            break
        plane = _ransac_plane(remaining, rng)
        if plane is None:
            break
        normal, d, inliers = plane
        inlier_pts = remaining[inliers]
        if inlier_pts.shape[0] < 18:
            break
        pitch, azimuth = _pitch_azimuth(normal)
        remaining = remaining[~inliers]
        if pitch > 50.0:
            continue
        residual = inlier_pts @ normal + d
        rmse = float(np.sqrt(np.mean(residual ** 2)))
        if len(planes) >= 4:
            break
        planes.append(
            {
                "normal": normal.tolist(),
                "d": float(d),
                "inliers": int(inlier_pts.shape[0]),
                "pitch_deg": round(pitch, 2),
                "azimuth_deg": round(azimuth, 1),
                "z_mean": float(inlier_pts[:, 2].mean()),
                "z_min": float(inlier_pts[:, 2].min()),
                "z_max": float(inlier_pts[:, 2].max()),
                "rmse_m": round(rmse, 3),
                "points": inlier_pts,
            }
        )
    planes.sort(key=lambda p: p["inliers"], reverse=True)
    return planes


def _ransac_plane(points: np.ndarray, rng: np.random.Generator, iters: int = 180, thresh: float = 0.18):
    n = points.shape[0]
    best_inliers = None
    best_count = 0
    best_model = None
    for _ in range(iters):
        idx = rng.choice(n, size=3, replace=False)
        p0, p1, p2 = points[idx]
        normal = np.cross(p1 - p0, p2 - p0)
        norm = np.linalg.norm(normal)
        if norm < 1e-8:
            continue
        normal = normal / norm
        if normal[2] < 0:
            normal = -normal
        # Roofs are not vertical walls.
        if normal[2] < 0.35:
            continue
        d = -float(np.dot(normal, p0))
        dist = np.abs(points @ normal + d)
        inliers = dist < thresh
        count = int(inliers.sum())
        if count > best_count:
            best_count = count
            best_inliers = inliers
            best_model = (normal, d)
    if best_model is None or best_inliers is None or best_count < 18:
        return None
    pts = points[best_inliers]
    centroid = pts.mean(axis=0)
    _, _, vh = np.linalg.svd(pts - centroid, full_matrices=False)
    normal = vh[-1]
    if normal[2] < 0:
        normal = -normal
    d = -float(np.dot(normal, centroid))
    dist = np.abs(points @ normal + d)
    inliers = dist < thresh
    return normal, d, inliers


def _pitch_azimuth(normal: np.ndarray) -> tuple[float, float]:
    nz = float(np.clip(normal[2], -1.0, 1.0))
    pitch = math.degrees(math.acos(abs(nz)))
    # Downslope azimuth: direction of steepest descent, 0 = north, clockwise, PVWatts convention.
    dx = float(normal[0])
    dy = float(normal[1])
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return 0.0, 180.0
    # Horizontal component of the outward/upward normal points upslope; PV azimuth is downslope facing.
    azimuth = (math.degrees(math.atan2(-dx, -dy)) + 360.0) % 360.0
    return pitch, azimuth
