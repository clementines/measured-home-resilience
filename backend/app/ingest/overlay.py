from __future__ import annotations

import io
import math
from typing import Any

from PIL import Image, ImageDraw

from ..geo import as_polygon, geojson_to_geom, local_transformers
from .hazards import export_naip, naip_bbox


def render_orthophoto_overlay(home: dict[str, Any], size: int = 900) -> bytes:
    lon = home["site"]["lon"]
    lat = home["site"]["lat"]
    bbox = naip_bbox(lon, lat)
    image_bytes = export_naip(lon, lat, size=size)
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    draw = ImageDraw.Draw(image, "RGBA")
    width, height = image.size
    drawn = []

    def to_px(x: float, y: float) -> tuple[float, float]:
        px = (x - bbox[0]) / (bbox[2] - bbox[0]) * width
        py = (bbox[3] - y) / (bbox[3] - bbox[1]) * height
        return px, py

    unit = home["structure"]["footprint_geojson"]
    parcel = (home.get("parcel") or {}).get("geometry")
    site = (home.get("reconstruction") or {}).get("site") or {}
    if _draw_poly(draw, parcel, to_px, (40, 90, 180, 70), (40, 90, 180, 220), 2):
        drawn.append("parcel")
    for geom in site.get("driveway") or []:
        if _draw_poly(draw, geom, to_px, (90, 90, 90, 80), (40, 40, 40, 230), 2):
            drawn.append("driveway")
    for geom in site.get("sidewalk") or []:
        if _draw_poly(draw, geom, to_px, (210, 210, 200, 90), (230, 230, 220, 240), 2):
            drawn.append("sidewalk")
    if _draw_poly(draw, unit, to_px, (180, 40, 30, 70), (180, 40, 30, 240), 3):
        drawn.append("walls")

    recon = home["reconstruction"]
    origin = recon.get("origin") or {}
    to_m, to_ll = local_transformers(lon, lat)
    ridges = recon.get("ridges") or (recon.get("mesh") or {}).get("ridges") or []
    ridge_drawn = False
    for ridge in ridges:
        pts = []
        for x, y in ridge:
            lon_r, lat_r = to_ll.transform(float(x) + float(origin.get("utm_x") or 0.0), float(y) + float(origin.get("utm_y") or 0.0))
            pts.append(to_px(lon_r, lat_r))
        if len(pts) >= 2:
            draw.line(pts, fill=(255, 255, 255, 240), width=3)
            ridge_drawn = True
    if ridge_drawn:
        drawn.append("ridges")
    elif recon.get("lod") == "LoD1":
        unit_poly = as_polygon(geojson_to_geom(unit))
        if unit_poly is not None:
            cx, cy = unit_poly.centroid.x, unit_poly.centroid.y
            azimuth = float(recon.get("azimuth_deg") or 180.0)
            length_deg = 0.00018
            rx = math.sin(math.radians(azimuth + 90.0)) * length_deg / max(0.2, math.cos(math.radians(lat)))
            ry = math.cos(math.radians(azimuth + 90.0)) * length_deg
            draw.line([to_px(cx - rx, cy - ry), to_px(cx + rx, cy + ry)], fill=(255, 255, 255, 230), width=2)
            drawn.append("ridges")

    unit_poly = as_polygon(geojson_to_geom(unit))
    if unit_poly is not None:
        cx, cy = unit_poly.centroid.x, unit_poly.centroid.y
        azimuth = float(recon.get("azimuth_deg") or 180.0)
        length_deg = 0.00018
        dx = math.sin(math.radians(azimuth)) * length_deg / max(0.2, math.cos(math.radians(lat)))
        dy = math.cos(math.radians(azimuth)) * length_deg
        x0, y0 = to_px(cx, cy)
        x1, y1 = to_px(cx + dx, cy + dy)
        draw.line([(x0, y0), (x1, y1)], fill=(255, 240, 80, 255), width=3)
    labels = ", ".join(drawn) if drawn else "site layers"
    draw.text((12, 12), f"Overlay: {labels}", fill=(255, 255, 255, 255))
    draw.text((12, 30), f"{recon.get('lod')}  pitch {recon.get('pitch_deg')} deg", fill=(255, 255, 255, 255))
    home.setdefault("reconstruction", {})["overlay_layers"] = drawn
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=88)
    return out.getvalue()


def _draw_poly(draw, geojson, to_px, fill, outline, width: int) -> bool:
    if not geojson:
        return False
    try:
        geom = geojson_to_geom(geojson)
    except Exception:
        return False
    polys = []
    if geom.geom_type == "Polygon":
        polys = [geom]
    elif geom.geom_type == "MultiPolygon":
        polys = list(geom.geoms)
    else:
        poly = as_polygon(geom)
        if poly is not None:
            polys = [poly]
    drew = False
    for poly in polys:
        pts = [to_px(x, y) for x, y in poly.exterior.coords]
        if len(pts) >= 3:
            draw.polygon(pts, fill=fill, outline=outline)
            draw.line(pts + [pts[0]], fill=outline, width=width)
            drew = True
    return drew
