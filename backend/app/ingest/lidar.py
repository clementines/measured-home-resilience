from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import hashlib

import laspy
import numpy as np
from pyproj import Transformer

from ..config import CACHE_DIR, HTTP_TIMEOUT, TNM_PRODUCTS, USER_AGENT
from ..geo import bbox_around
from ..http_client import get_json
import httpx
from ..provenance import quantity, utc_now

PC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
PC_SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"


def fetch_site_lidar(lon: float, lat: float, radius_m: float = 70.0) -> tuple[Path | None, dict[str, Any]]:
    folder = CACHE_DIR / "lidar"
    folder.mkdir(parents=True, exist_ok=True)
    radius_m = max(40.0, float(radius_m))
    key = hashlib.sha1(f"{lon:.5f}:{lat:.5f}:{radius_m:.0f}".encode()).hexdigest()[:12]
    clip_path = folder / f"clip_{key}.laz"
    if clip_path.exists() and clip_path.stat().st_size > 1000:
        return clip_path, {
            "title": f"cached COPC clip {clip_path.name}",
            "publicationDate": None,
            "downloadURL": None,
            "source": "Microsoft Planetary Computer USGS 3DEP COPC",
            "clip_radius_m": radius_m,
        }
    try:
        meta = _clip_planetary_copc(lon, lat, clip_path, radius_m)
        if meta:
            return clip_path, meta
    except Exception as exc:
        pc_error = str(exc)
    else:
        pc_error = "No Planetary Computer COPC item covered the site."

    tiles = find_lidar_tiles(lon, lat)
    last_error = pc_error
    for tile in tiles:
        try:
            path = download_lidar(tile)
            return path, tile | {"source": "USGS 3DEP TNM LPC"}
        except Exception as exc:
            last_error = str(exc)
    return None, {"error": last_error, "source": "USGS 3DEP"}


def find_lidar_tiles(lon: float, lat: float) -> list[dict[str, Any]]:
    xmin, ymin, xmax, ymax = bbox_around(lon, lat, 80)
    data = get_json(
        TNM_PRODUCTS,
        {
            "bbox": f"{xmin},{ymin},{xmax},{ymax}",
            "datasets": "Lidar Point Cloud (LPC)",
            "prodFormats": "LAZ",
            "max": 20,
            "outputFormat": "JSON",
        },
    )
    items = data.get("items") or []
    ranked = []
    for item in items:
        bbox = item.get("boundingBox") or {}
        if not bbox:
            continue
        if not (bbox["minX"] <= lon <= bbox["maxX"] and bbox["minY"] <= lat <= bbox["maxY"]):
            continue
        year = _year_hint(item.get("title") or "")
        ranked.append((year, item.get("publicationDate") or "", item))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [row[2] for row in ranked]


def download_lidar(item: dict[str, Any]) -> Path:
    url = item.get("downloadLazURL") or item.get("downloadURL")
    if not url:
        raise ValueError("LiDAR tile has no download URL")
    folder = CACHE_DIR / "lidar"
    folder.mkdir(parents=True, exist_ok=True)
    name = url.rstrip("/").split("/")[-1]
    path = folder / name
    if path.exists() and path.stat().st_size > 1000 and path.read_bytes()[:4] == b"LASF":
        return path
    if path.exists() and path.read_bytes()[:4] != b"LASF":
        path.unlink()
    last_error = None
    with httpx.Client(
        timeout=httpx.Timeout(HTTP_TIMEOUT, read=300.0),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    ) as session:
        for attempt in range(4):
            try:
                response = session.get(url)
                content_type = response.headers.get("content-type", "")
                if response.status_code == 429:
                    last_error = RuntimeError("USGS LiDAR download was rate-limited")
                    time.sleep(3)
                    continue
                response.raise_for_status()
                payload = response.content
                if payload[:15].lstrip().startswith(b"<!DOCTYPE") or "text/html" in content_type:
                    # rockyweb can return a cookie challenge page before the LAZ.
                    time.sleep(2)
                    last_error = RuntimeError("USGS returned an HTML challenge instead of LAZ")
                    continue
                if len(payload) < 1000:
                    raise RuntimeError("LiDAR download was too small to be a point cloud")
                if payload[:4] != b"LASF":
                    last_error = RuntimeError("USGS download was not a LAS/LAZ point cloud")
                    continue
                tmp = path.with_suffix(path.suffix + ".part")
                tmp.write_bytes(payload)
                tmp.replace(path)
                return path
            except Exception as exc:
                last_error = exc
                time.sleep(1.0)
    raise RuntimeError(f"LiDAR download failed for {url}: {last_error}")


def lidar_status(tiles: list[dict[str, Any]], chosen: dict[str, Any] | None, path: Path | None) -> dict[str, Any]:
    if path is None:
        return {
            "available": False,
            "quantity": quantity(
                None,
                None,
                "USGS 3DEP",
                utc_now()[:10],
                "No LPC tile intersects this site. Reconstruction falls back to a labeled lower-detail model.",
                "Catalog search",
            ),
        }
    return {
        "available": True,
        "tile_count": len(tiles) if tiles else 1,
        "selected_title": None if not chosen else chosen.get("title") or chosen.get("id"),
        "download_url": None if not chosen else chosen.get("downloadURL") or chosen.get("href"),
        "local_path": None if path is None else str(path),
        "publication_date": None if not chosen else chosen.get("publicationDate") or chosen.get("datetime"),
        "source": None if not chosen else chosen.get("source"),
        "quantity": quantity(
            None if not chosen else chosen.get("title") or chosen.get("id"),
            None,
            None if not chosen else chosen.get("source") or "USGS 3DEP Lidar Point Cloud",
            None if not chosen else chosen.get("publicationDate") or chosen.get("datetime"),
            "Aerial LiDAR captures roofs well and facades poorly; vegetation can occlude edges.",
            "Site clip from 3DEP COPC or LPC tile",
        ),
    }


def _clip_planetary_copc(lon: float, lat: float, dest: Path, radius_m: float = 70.0) -> dict[str, Any] | None:
    xmin, ymin, xmax, ymax = bbox_around(lon, lat, radius_m + 10.0)
    search = httpx.post(
        PC_SEARCH,
        json={"collections": ["3dep-lidar-copc"], "bbox": [xmin, ymin, xmax, ymax], "limit": 8},
        timeout=40,
        headers={"User-Agent": USER_AGENT},
    )
    search.raise_for_status()
    features = search.json().get("features") or []
    if not features:
        return None
    features.sort(key=lambda f: (_tile_covers_point(f, lon, lat), _year_hint(f.get("id") or "")), reverse=True)
    last_error = None
    for item in features:
        try:
            clipped = _clip_copc_item(item, lon, lat, dest, radius_m)
        except Exception as exc:
            last_error = exc
            continue
        if clipped:
            return clipped
    if last_error:
        raise last_error
    return None


def _tile_covers_point(item: dict[str, Any], lon: float, lat: float) -> int:
    bbox = item.get("bbox") or []
    if len(bbox) < 4:
        return 0
    return 1 if bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3] else 0


def _clip_copc_item(item: dict[str, Any], lon: float, lat: float, dest: Path, radius_m: float) -> dict[str, Any] | None:
    href = item["assets"]["data"]["href"]
    signed = httpx.get(PC_SIGN, params={"href": href}, timeout=30, headers={"User-Agent": USER_AGENT})
    signed.raise_for_status()
    url = signed.json().get("href") or href
    with laspy.CopcReader.open(url) as reader:
        crs = reader.header.parse_crs()
        to_src = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        x, y = to_src.transform(lon, lat)
        half = float(radius_m)
        bounds = laspy.Bounds(
            mins=np.array([x - half, y - half, float(reader.header.mins[2]) - 5]),
            maxs=np.array([x + half, y + half, float(reader.header.maxs[2]) + 5]),
        )
        points = reader.query(bounds)
        if len(points) < 30:
            return None
        header = laspy.LasHeader(point_format=reader.header.point_format, version=reader.header.version)
        header.offsets = reader.header.offsets
        header.scales = reader.header.scales
        header.parse_crs = reader.header.parse_crs  # type: ignore[method-assign]
        las = laspy.LasData(header)
        las.points = points
        try:
            las.header.add_crs(crs)
        except Exception:
            pass
        las.write(str(dest))
    return {
        "id": item.get("id"),
        "title": item.get("id"),
        "href": href,
        "datetime": (item.get("properties") or {}).get("datetime"),
        "source": "Microsoft Planetary Computer USGS 3DEP COPC",
        "point_count": int(len(points)),
        "clip_radius_m": radius_m,
    }


def _year_hint(title: str) -> int:
    digits = [int(tok) for tok in title.replace("_", " ").split() if tok.isdigit() and len(tok) == 4]
    years = [y for y in digits if 1990 <= y <= 2030]
    return max(years) if years else 0
