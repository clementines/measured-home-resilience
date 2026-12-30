from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import laspy
import numpy as np
from pyproj import CRS, Transformer
from shapely import contains_xy, distance, points
from shapely.geometry import Polygon

from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.ops import triangulate, unary_union

from ..geo import as_polygon, geojson_to_geom, geom_to_geojson, local_transformers, project_geom
from ..provenance import quantity
from .planes import fit_roof_planes
from .site import (
    DECK_FEATURES,
    DRIVEWAY_FEATURES,
    PATIO_FEATURES,
    PAVEMENT_FEATURES,
    SIDEWALK_FEATURES,
    clip_features_to_site,
    extract_fences,
    lines_from_geojson,
    polygons_from_geojson,
    split_yards,
    street_edge_geometry,
    supported_decks,
)


def reconstruct_dwelling(home: dict[str, Any], lidar_path: Path | None) -> dict[str, Any]:
    footprint = as_polygon(geojson_to_geom(home["structure"]["footprint_geojson"]))
    if footprint is None:
        raise ValueError("Structure footprint is empty")
    building = home["structure"].get("building_footprint_geojson")
    lidar_footprint = as_polygon(geojson_to_geom(building)) if building else footprint
    lon = home["site"]["lon"]
    lat = home["site"]["lat"]
    to_m, to_ll = local_transformers(lon, lat)
    footprint_m = project_geom(footprint, to_m)
    origin_x, origin_y = footprint_m.centroid.x, footprint_m.centroid.y
    parcel_ll = as_polygon(geojson_to_geom(home["parcel"]["geometry"])) if (home.get("parcel") or {}).get("geometry") else None
    parcel_m = project_geom(parcel_ll, to_m) if parcel_ll is not None else None

    lidar_info = {
        "used": False,
        "point_count": 0,
        "crs": None,
        "fallback_reason": None,
    }
    roof_points_local = np.zeros((0, 3))
    ground_z = 0.0
    cloud = None
    if lidar_path and lidar_path.exists():
        try:
            roof_points_local, ground_z, lidar_info, cloud = _roof_points_from_lidar(
                lidar_path, footprint, lidar_footprint or footprint, lon, lat, origin_x, origin_y, parcel_m
            )
        except Exception as exc:
            lidar_info["fallback_reason"] = f"LiDAR processing failed: {exc}"

    planes = fit_roof_planes(roof_points_local) if roof_points_local.shape[0] else []
    published_height = home["structure"]["height_m"]["value"]
    assessor = (home.get("parcel") or {}).get("assessor") or {}
    assessor_stories = assessor.get("stories")
    default_stories = int(assessor_stories or home["structure"]["stories"]["value"] or 1)
    roof_residual = None
    overhang_m = 0.0
    if roof_points_local.shape[0] >= 25 and planes:
        eave_z = float(np.percentile(roof_points_local[:, 2], 20))
        ridge_z = float(np.percentile(roof_points_local[:, 2], 95))
        wall_height = max(2.4, eave_z - ground_z)
        roof_rise = max(0.15, ridge_z - eave_z)
        total_height = ridge_z - ground_z
        if default_stories >= 2 and total_height < 4.8:
            wall_height = max(wall_height, 2.7 * default_stories)
            roof_rise = max(roof_rise, 0.8)
        lod = "LoD2"
        method = "USGS 3DEP LiDAR roof points clipped to the unit footprint, multi-plane RANSAC roof"
        uncertainty = "Roof planes from aerial LiDAR; overhangs and dormers may be simplified."
        residuals = [p.get("rmse_m") for p in planes if p.get("rmse_m") is not None]
        roof_residual = round(float(np.mean(residuals)), 3) if residuals else None
        overhang_m = _overhang_m(roof_points_local, footprint_m, origin_x, origin_y)
    else:
        wall_height = float(published_height) * 0.82 if published_height else 3.0 * default_stories
        roof_rise = 1.4
        lod = "LoD1"
        method = "Labeled fallback extrusion from footprint and published or default height"
        uncertainty = "LiDAR roof reconstruction was unavailable or too sparse; this is a lower-detail massing model."
        lidar_info["fallback_reason"] = lidar_info.get("fallback_reason") or "Insufficient LiDAR roof points inside the footprint."
        planes = [
            {
                "pitch_deg": 20.0,
                "azimuth_deg": 180.0,
                "inliers": 0,
                "z_mean": wall_height + roof_rise / 2,
                "z_min": wall_height,
                "z_max": wall_height + roof_rise,
                "rmse_m": None,
            }
        ]

    pitched = [p for p in planes if p["pitch_deg"] >= 8]
    use_planes = pitched or planes
    if use_planes:
        weights = np.array([max(1, p["inliers"]) for p in use_planes], dtype=float)
        pitch = float(np.average([p["pitch_deg"] for p in use_planes], weights=weights))
        azimuth = float(use_planes[0]["azimuth_deg"])
    else:
        pitch, azimuth = 20.0, 180.0

    local_ring = _ring_local(footprint_m, origin_x, origin_y)
    mesh_note = "Interactive mesh follows the measured wall outline, including wings and recesses."
    site_model = _build_site_model(
        home,
        parcel_m,
        footprint_m,
        to_m,
        to_ll,
        origin_x,
        origin_y,
        cloud,
        ground_z,
        lod,
    )
    mesh = _build_site_mesh(
        local_ring,
        wall_height,
        roof_rise,
        pitch,
        azimuth,
        planes if lod == "LoD2" else [],
        footprint_m,
        origin_x,
        origin_y,
        ground_z,
        overhang_m,
        site_model,
    )
    footprint_area = float(footprint_m.area)
    stories = int(assessor_stories or home["structure"]["stories"]["value"] or max(1, round(wall_height / 3.0)))
    inferred_living = footprint_area * stories * 0.72
    assessor_living = assessor.get("living_m2")
    living_area = float(assessor_living) if assessor_living else inferred_living
    living_source = (
        (assessor.get("source") or "Austin appraisal district") + " living area"
        if assessor_living
        else "Footprint × stories × 0.72 interior factor for walls, stairs, and garage"
    )
    roof_area = _roof_area(footprint_area, pitch)
    dwelling = home["structure"]["dwelling_type"]
    usable_fraction = 0.50 if dwelling.get("shared_roof") else 0.72
    usable_roof = roof_area * usable_fraction
    yard_area = site_model["yard_area_m2"]
    public_planes = [_public_plane(p) for p in planes]
    omissions = list(site_model["omissions"])
    if lod != "LoD2":
        omissions.append(lidar_info.get("fallback_reason") or "LiDAR roof reconstruction was unavailable; LoD1 fallback extrusion is shown.")
    if home["structure"].get("fallback_note"):
        omissions.append(home["structure"]["fallback_note"])

    return {
        "lod": lod,
        "method": method,
        "lidar": lidar_info,
        "origin": {"lon": lon, "lat": lat, "utm_x": origin_x, "utm_y": origin_y},
        "wall_height_m": round(wall_height, 2),
        "roof_rise_m": round(roof_rise, 2),
        "ground_z_m": round(ground_z, 2),
        "pitch_deg": round(pitch, 2),
        "azimuth_deg": round(azimuth, 1),
        "roof_residual_rmse_m": roof_residual,
        "overhang_m": round(overhang_m, 2),
        "planes": public_planes,
        "ridges": site_model.get("ridges_geojson") or mesh.get("ridges") or [],
        "footprint_local_m": local_ring,
        "mesh": mesh,
        "mesh_note": mesh_note,
        "site": site_model["payload"],
        "omissions": omissions,
        "areas": {
            "footprint_m2": quantity(round(footprint_area, 2), "m^2", home["structure"]["source"], None, uncertainty, method),
            "living_m2": quantity(
                round(living_area, 2),
                "m^2",
                living_source,
                assessor.get("source_date"),
                "Living area drives thermal and energy loads. Assessor records are preferred when published.",
                "Assessor join or geometric inference",
            ),
            "inferred_living_m2": quantity(
                round(inferred_living, 2),
                "m^2",
                "Unit footprint × stories × 0.72",
                None,
                "Compare with assessor living area when that record exists.",
                "Geometric inference",
            ),
            "roof_m2": quantity(round(roof_area, 2), "m^2", method, None, uncertainty, "Footprint / cos(pitch)"),
            "usable_roof_m2": quantity(
                round(usable_roof, 2),
                "m^2",
                method,
                None,
                "Setbacks, vents, and shared townhome roofs reduce usable PV area.",
                "Usable fraction of reconstructed unit roof",
            ),
            "yard_m2": quantity(
                round(yard_area, 2),
                "m^2",
                "Parcel remainder after building, driveway, patio, and deck",
                None,
                "Yard area drives bunker and hydroponic placement limits. Townhome lots can be fully occupied by the unit.",
                "Parcel remainder",
            ),
        },
        "stories": stories,
        "fallback": lod != "LoD2",
        "year_built": assessor.get("year_built"),
    }


def _roof_points_from_lidar(
    path: Path,
    unit_ll: Polygon,
    building_ll: Polygon,
    lon: float,
    lat: float,
    origin_x: float,
    origin_y: float,
    parcel_m=None,
):
    las = laspy.read(str(path))
    crs = _las_crs(las)
    xs = np.asarray(las.x)
    ys = np.asarray(las.y)
    zs = np.asarray(las.z)
    classes = np.asarray(las.classification) if hasattr(las, "classification") else np.zeros(len(xs), dtype=int)

    to_m, _ = local_transformers(lon, lat)
    if crs is None:
        if np.nanmax(np.abs(xs)) <= 180 and np.nanmax(np.abs(ys)) <= 90:
            src = CRS.from_epsg(4326)
        else:
            src = CRS.from_epsg(to_m.target_crs.to_epsg())
    else:
        src = crs
    transformer = Transformer.from_crs(src, to_m.target_crs, always_xy=True)
    mx, my = transformer.transform(xs, ys)

    unit_m = project_geom(unit_ll, to_m)
    building_m = project_geom(building_ll, to_m)
    clip_geom = parcel_m if parcel_m is not None else building_m
    minx, miny, maxx, maxy = clip_geom.bounds
    pad = 20.0
    mask = (mx >= minx - pad) & (mx <= maxx + pad) & (my >= miny - pad) & (my <= maxy + pad)
    mx, my, zs, classes = mx[mask], my[mask], zs[mask], classes[mask]
    if mx.size == 0:
        raise ValueError("No LiDAR points fall near the footprint")

    inside_unit = contains_xy(unit_m.buffer(0.8), mx, my)
    inside_building = contains_xy(building_m, mx, my)
    near = distance(building_m, points(mx, my)) <= 6.0
    ground_sel = near & ((classes == 2) | (classes == 8))
    if ground_sel.sum() >= 8:
        ground_z = float(np.median(zs[ground_sel]))
    else:
        ground_z = float(np.percentile(zs[near], 10)) if near.any() else float(np.percentile(zs, 5))

    if (inside_unit & (classes == 6)).sum() >= 20:
        building_sel = inside_unit & (classes == 6)
    else:
        unit_sel = inside_unit & (zs >= ground_z + 1.6)
        if unit_sel.sum() >= 25:
            building_sel = unit_sel
        elif (inside_building & (classes == 6)).sum() >= 20:
            building_sel = inside_building & (classes == 6)
        else:
            building_sel = inside_building & (zs >= ground_z + 1.6)
    if building_sel.sum() >= 25:
        roof_floor = max(ground_z + 2.2, float(np.percentile(zs[building_sel], 35)))
        roof_sel = building_sel & (zs >= roof_floor)
        if roof_sel.sum() >= 25:
            building_sel = roof_sel
    roof = np.column_stack([mx[building_sel] - origin_x, my[building_sel] - origin_y, zs[building_sel]])
    info = {
        "used": roof.shape[0] >= 25,
        "point_count": int(roof.shape[0]),
        "crs": src.to_string() if src else None,
        "fallback_reason": None if roof.shape[0] >= 25 else "Too few roof points after clipping.",
        "class_6_count": int((classes == 6).sum()),
        "unit_clip": True,
        "site_clip": True,
    }
    cloud = {
        "mx": mx,
        "my": my,
        "zs": zs,
        "classes": classes,
        "origin_x": origin_x,
        "origin_y": origin_y,
    }
    return roof, ground_z, info, cloud


def _public_plane(plane: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in plane.items() if k != "points"}


def _overhang_m(roof_points_local, footprint_m, origin_x, origin_y) -> float:
    if roof_points_local.shape[0] == 0:
        return 0.0
    from shapely import distance, points

    mx = roof_points_local[:, 0] + origin_x
    my = roof_points_local[:, 1] + origin_y
    dist = distance(footprint_m, points(mx, my))
    outside = dist[dist > 0.15]
    if outside.size < 8:
        return 0.0
    return float(min(1.8, max(0.0, np.percentile(outside, 80))))


def _plane_z(plane: dict[str, Any], x: float, y: float, origin_x: float, origin_y: float) -> float:
    normal = plane.get("normal")
    if not normal:
        return float(plane.get("z_mean") or 0.0)
    nx, ny, nz = normal
    if abs(nz) < 1e-6:
        return float(plane.get("z_mean") or 0.0)
    d = float(plane.get("d") or 0.0)
    return -(nx * x + ny * y + d) / nz


def _build_site_model(home, parcel_m, footprint_m, to_m, to_ll, origin_x, origin_y, cloud, ground_z, lod):
    layers = home.get("site_layers") or {}
    omissions = list(layers.get("omissions") or [])
    frontage = None if parcel_m is None else parcel_m.buffer(8.0)
    impervious = clip_features_to_site(layers.get("impervious") or [], parcel_m, frontage, to_m, "feature")
    sidewalk_lines = []
    for item in layers.get("sidewalk_network") or []:
        for line in lines_from_geojson(item.get("geometry")):
            sidewalk_lines.append((item, project_geom(line, to_m)))
    driveway_polys = [item["polygon_m"] for item in impervious if item.get("feature") in DRIVEWAY_FEATURES]
    sidewalk_polys = [item["polygon_m"] for item in impervious if item.get("feature") in SIDEWALK_FEATURES]
    patio_polys = [item["polygon_m"] for item in impervious if item.get("feature") in PATIO_FEATURES]
    pavement_polys = [item["polygon_m"] for item in impervious if item.get("feature") in PAVEMENT_FEATURES]
    deck_items = [item for item in impervious if item.get("feature") in DECK_FEATURES]
    for item, line in sidewalk_lines:
        width_ft = item.get("width_ft") or 4.0
        width_m = max(0.9, float(width_ft) * 0.3048)
        buffered = as_polygon(line.buffer(width_m / 2.0, cap_style=2))
        if buffered is None:
            continue
        if parcel_m is not None:
            clipped = as_polygon(buffered.intersection(frontage if frontage is not None else parcel_m))
            if clipped is None or clipped.area < 0.6:
                continue
            buffered = clipped
        if item.get("facility") == "DRIVEWAY":
            driveway_polys.append(buffered)
        elif item.get("facility") == "EXISTING_SIDEWALK":
            sidewalk_polys.append(buffered)
    if not driveway_polys:
        omissions.append("No paved or unpaved driveway polygon or DRIVEWAY line intersected this parcel or street frontage.")
    if not sidewalk_polys:
        omissions.append("No sidewalk polygon or EXISTING_SIDEWALK line intersected this parcel or street frontage.")

    mx = my = zs = classes = None
    if cloud:
        mx, my, zs, classes = cloud["mx"], cloud["my"], cloud["zs"], cloud["classes"]
    decks, deck_omissions = supported_decks(deck_items, mx, my, zs, ground_z)
    omissions.extend(deck_omissions)
    if deck_items and not decks and not deck_omissions:
        omissions.append("Published deck polygons were omitted because LiDAR did not support a deck above grade.")
    if not deck_items:
        omissions.append("No covered or uncovered deck polygon from impervious cover intersected this parcel.")

    occupied_parts = [footprint_m]
    occupied_parts.extend(driveway_polys)
    occupied_parts.extend(patio_polys)
    occupied_parts.extend([d["polygon_m"] for d in decks])
    occupied = unary_union(occupied_parts) if occupied_parts else footprint_m
    street = street_edge_geometry(parcel_m, sidewalk_polys, [line for _, line in sidewalk_lines], pavement_polys)
    yards = {"front": None, "side": None, "back": None, "remainder": None, "omission": "No parcel polygon was available for yard reconstruction."}
    if parcel_m is not None:
        yards = split_yards(parcel_m, occupied, street)
        if yards.get("omission"):
            omissions.append(yards["omission"])

    fences = []
    if parcel_m is None:
        omissions.append("Fences were omitted because no parcel edge was available.")
    elif cloud is None:
        omissions.append("Fences were omitted because the 2017 LiDAR cloud was unavailable.")
    else:
        fences = extract_fences(parcel_m, mx, my, zs, classes, ground_z)
        if not fences:
            omissions.append("The 2017 LiDAR cloud did not support a fence line of 0.8-2.2 m height breaks along the parcel edges.")

    def to_geo(geom):
        if geom is None or geom.is_empty:
            return None
        from ..geo import geom_to_geojson

        return geom_to_geojson(project_geom(geom, to_ll))

    yard_area = 0.0
    if yards.get("remainder") is not None:
        yard_area = float(yards["remainder"].area)
    elif parcel_m is not None:
        yard_area = max(0.0, float(parcel_m.area) - float(footprint_m.area))

    payload = {
        "parcel": None if parcel_ll_safe(home) is None else home["parcel"]["geometry"],
        "driveway": [to_geo(p) for p in driveway_polys],
        "sidewalk": [to_geo(p) for p in sidewalk_polys],
        "patio": [to_geo(p) for p in patio_polys],
        "deck": [{"geometry": to_geo(d["polygon_m"]), "height_m": d.get("height_m"), "feature": d.get("feature")} for d in decks],
        "fence": [geom_to_geojson(project_geom(line, to_ll)) for line in fences],
        "yards": {
            "front": to_geo(yards.get("front")),
            "side": to_geo(yards.get("side")),
            "back": to_geo(yards.get("back")),
            "remainder": to_geo(yards.get("remainder")),
        },
        "lod": lod,
    }
    return {
        "omissions": omissions,
        "yard_area_m2": yard_area,
        "payload": payload,
        "parcel_m": parcel_m,
        "driveway_polys": driveway_polys,
        "sidewalk_polys": sidewalk_polys,
        "patio_polys": patio_polys,
        "decks": decks,
        "fences": fences,
        "yards": yards,
        "origin_x": origin_x,
        "origin_y": origin_y,
        "ridges_geojson": [],
    }


def parcel_ll_safe(home):
    geom = (home.get("parcel") or {}).get("geometry")
    return geom


def _geom_rings_local(geom, origin_x, origin_y):
    if geom is None or geom.is_empty:
        return []
    polys = []
    if geom.geom_type == "Polygon":
        polys = [geom]
    elif geom.geom_type == "MultiPolygon":
        polys = list(geom.geoms)
    rings = []
    for poly in polys:
        rings.append([[float(x - origin_x), float(y - origin_y)] for x, y in poly.exterior.coords])
    return rings


def _add_polygon_group(positions, indices, groups, name, geom, origin_x, origin_y, z):
    start = len(indices)
    for ring in _geom_rings_local(geom, origin_x, origin_y):
        if len(ring) >= 2 and ring[0] == ring[-1]:
            ring = ring[:-1]
        ring = _simplify_ring(ring, 0.2)
        if len(ring) < 3:
            continue
        ids = []
        for x, y in ring:
            positions.extend([x, z, -y])
            ids.append(len(positions) // 3 - 1)
        for a, b, c in _earclip(ring):
            indices.extend([ids[a], ids[b], ids[c]])
    groups[name] = [start, len(indices) - start]


def _build_site_mesh(ring, wall_height, roof_rise, pitch, azimuth, planes, footprint_m, origin_x, origin_y, ground_z, overhang_m, site_model):
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    ring = _simplify_ring(ring, 0.12)
    n = len(ring)
    positions: list[float] = []
    indices: list[int] = []
    groups: dict[str, list[int]] = {}

    def add_vertex(x, y, z):
        positions.extend([x, z, -y])
        return len(positions) // 3 - 1

    _add_polygon_group(positions, indices, groups, "parcel", site_model.get("parcel_m"), origin_x, origin_y, 0.01)
    yards = site_model.get("yards") or {}
    _add_polygon_group(positions, indices, groups, "front_yard", yards.get("front"), origin_x, origin_y, 0.03)
    _add_polygon_group(positions, indices, groups, "side_yard", yards.get("side"), origin_x, origin_y, 0.03)
    _add_polygon_group(positions, indices, groups, "back_yard", yards.get("back"), origin_x, origin_y, 0.03)
    if yards.get("front") is None and yards.get("remainder") is not None:
        _add_polygon_group(positions, indices, groups, "yard", yards.get("remainder"), origin_x, origin_y, 0.03)
    driveway = unary_union(site_model.get("driveway_polys") or []) if site_model.get("driveway_polys") else None
    sidewalk = unary_union(site_model.get("sidewalk_polys") or []) if site_model.get("sidewalk_polys") else None
    _add_polygon_group(positions, indices, groups, "driveway", driveway, origin_x, origin_y, 0.05)
    _add_polygon_group(positions, indices, groups, "sidewalk", sidewalk, origin_x, origin_y, 0.06)
    deck_union = None
    deck_z = 0.35
    if site_model.get("decks"):
        deck_union = unary_union([d["polygon_m"] for d in site_model["decks"]])
        deck_z = float(np.median([d.get("height_m") or 0.35 for d in site_model["decks"]]))
    _add_polygon_group(positions, indices, groups, "deck", deck_union, origin_x, origin_y, deck_z)

    wall_start = len(indices)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        a = add_vertex(x1, y1, 0.0)
        b = add_vertex(x2, y2, 0.0)
        c = add_vertex(x2, y2, wall_height)
        d = add_vertex(x1, y1, wall_height)
        indices.extend([a, b, c, a, c, d])
    groups["walls"] = [wall_start, len(indices) - wall_start]

    roof_start = len(indices)
    ridges_local = []
    if planes:
        clip = footprint_m.buffer(max(0.05, overhang_m))
        plane_clips = []
        for plane in planes:
            pts = plane.get("points")
            if pts is None or len(pts) < 3:
                continue
            hull = MultiPoint([(float(x), float(y)) for x, y in pts[:, :2]]).convex_hull
            local_clip = Polygon([(x - origin_x, y - origin_y) for x, y in clip.exterior.coords]) if clip.geom_type == "Polygon" else None
            if local_clip is None:
                continue
            face = hull.intersection(local_clip)
            poly = as_polygon(face) if hasattr(face, "geom_type") else None
            if poly is None or poly.area < 1.0:
                continue
            plane_clips.append((plane, poly))
            for tri in triangulate(poly):
                if not poly.contains(tri.centroid):
                    continue
                ids = []
                for x, y in list(tri.exterior.coords)[:3]:
                    z = _plane_z(plane, x, y, origin_x, origin_y) - ground_z
                    ids.append(add_vertex(x, y, max(wall_height * 0.7, z)))
                indices.extend(ids)
        roof_end = len(indices)
        ridge_start = len(indices)
        for i in range(len(plane_clips)):
            for j in range(i + 1, len(plane_clips)):
                shared = plane_clips[i][1].boundary.intersection(plane_clips[j][1].boundary.buffer(0.28))
                if shared.is_empty:
                    continue
                lines = [shared] if shared.geom_type == "LineString" else list(getattr(shared, "geoms", []))
                for line in lines:
                    if getattr(line, "geom_type", "") != "LineString" or line.length < 1.2:
                        continue
                    ridges_local.append([[float(x), float(y)] for x, y in line.coords])
                    coords = list(line.coords)
                    for k in range(len(coords) - 1):
                        x1, y1 = coords[k]
                        x2, y2 = coords[k + 1]
                        z1 = _plane_z(plane_clips[i][0], x1, y1, origin_x, origin_y) - ground_z
                        z2 = _plane_z(plane_clips[i][0], x2, y2, origin_x, origin_y) - ground_z
                        a = add_vertex(x1, y1, z1 + 0.04)
                        b = add_vertex(x2, y2, z2 + 0.04)
                        c = add_vertex(x2, y2, z2 + 0.12)
                        d = add_vertex(x1, y1, z1 + 0.12)
                        indices.extend([a, b, c, a, c, d])
        groups["roof"] = [roof_start, roof_end - roof_start]
        groups["ridges"] = [ridge_start, len(indices) - ridge_start]
    if len(indices) == roof_start:
        triangles = _earclip(ring)
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        cx, cy = sum(xs) / n, sum(ys) / n
        if pitch >= 8:
            ridge_rad = math.radians((azimuth + 90.0) % 180.0)
            nx, ny = math.cos(ridge_rad), -math.sin(ridge_rad)
            dists = [abs((x - cx) * nx + (y - cy) * ny) for x, y in ring]
            max_dist = max(dists) or 1.0
            roof_ids = [
                add_vertex(x, y, wall_height + roof_rise * (1.0 - dist / max_dist))
                for (x, y), dist in zip(ring, dists)
            ]
        else:
            roof_ids = [add_vertex(x, y, wall_height + 0.15) for x, y in ring]
        for a, b, c in triangles:
            indices.extend([roof_ids[a], roof_ids[c], roof_ids[b]])
    if "roof" not in groups:
        groups["roof"] = [roof_start, len(indices) - roof_start]

    fence_start = len(indices)
    for line in site_model.get("fences") or []:
        coords = [(x - origin_x, y - origin_y) for x, y in line.coords]
        for i in range(len(coords) - 1):
            x1, y1 = coords[i]
            x2, y2 = coords[i + 1]
            a = add_vertex(x1, y1, 0.0)
            b = add_vertex(x2, y2, 0.0)
            c = add_vertex(x2, y2, 1.4)
            d = add_vertex(x1, y1, 1.4)
            indices.extend([a, b, c, a, c, d])
    groups["fence"] = [fence_start, len(indices) - fence_start]
    site_model["ridges_geojson"] = ridges_local
    return {"positions": positions, "indices": indices, "groups": groups, "ridges": ridges_local}


def _las_crs(las) -> CRS | None:
    try:
        parsed = las.header.parse_crs()
        if parsed:
            return CRS.from_user_input(parsed)
    except Exception:
        return None
    return None


def _ring_local(footprint_m, origin_x: float, origin_y: float) -> list[list[float]]:
    coords = list(footprint_m.exterior.coords)
    return [[float(x - origin_x), float(y - origin_y)] for x, y in coords]


def _roof_area(footprint_area: float, pitch_deg: float) -> float:
    pitch = min(max(pitch_deg, 0.0), 60.0)
    return footprint_area / max(0.35, math.cos(math.radians(pitch)))


def _build_mesh(ring, wall_height: float, roof_rise: float, pitch: float, azimuth: float) -> dict[str, Any]:
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    ring = _simplify_ring(ring)
    n = len(ring)
    positions: list[float] = []
    indices: list[int] = []

    def add_vertex(x, y, z):
        positions.extend([x, z, -y])  # Three.js Y-up
        return len(positions) // 3 - 1

    triangles = _earclip(ring)
    ground_ids = [add_vertex(x, y, 0.0) for x, y in ring]
    for a, b, c in triangles:
        indices.extend([ground_ids[a], ground_ids[b], ground_ids[c]])
    ground_count = len(indices)

    wall_start = len(indices)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        a = add_vertex(x1, y1, 0.0)
        b = add_vertex(x2, y2, 0.0)
        c = add_vertex(x2, y2, wall_height)
        d = add_vertex(x1, y1, wall_height)
        indices.extend([a, b, c, a, c, d])
    wall_count = len(indices) - wall_start

    roof_start = len(indices)
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    cx, cy = sum(xs) / n, sum(ys) / n
    if pitch >= 8:
        ridge_rad = math.radians((azimuth + 90.0) % 180.0)
        nx, ny = math.cos(ridge_rad), -math.sin(ridge_rad)
        dists = [abs((x - cx) * nx + (y - cy) * ny) for x, y in ring]
        max_dist = max(dists) or 1.0
        roof_ids = [
            add_vertex(x, y, wall_height + roof_rise * (1.0 - dist / max_dist))
            for (x, y), dist in zip(ring, dists)
        ]
    else:
        roof_ids = [add_vertex(x, y, wall_height + 0.15) for x, y in ring]
    for a, b, c in triangles:
        indices.extend([roof_ids[a], roof_ids[c], roof_ids[b]])
    roof_count = len(indices) - roof_start
    return {
        "positions": positions,
        "indices": indices,
        "groups": {
            "ground": [0, ground_count],
            "walls": [wall_start, wall_count],
            "roof": [roof_start, roof_count],
        },
    }


def _simplify_ring(ring: list[list[float]], tol: float = 0.25) -> list[list[float]]:
    if len(ring) < 4:
        return ring
    simplified = [ring[0]]
    for point in ring[1:]:
        prev = simplified[-1]
        if math.hypot(point[0] - prev[0], point[1] - prev[1]) >= tol:
            simplified.append(point)
    if len(simplified) >= 2 and math.hypot(simplified[0][0] - simplified[-1][0], simplified[0][1] - simplified[-1][1]) < tol:
        simplified = simplified[:-1]
    return simplified if len(simplified) >= 3 else ring


def _earclip(ring: list[list[float]]) -> list[tuple[int, int, int]]:
    idx = list(range(len(ring)))
    if _signed_area(ring) < 0:
        idx.reverse()
    triangles: list[tuple[int, int, int]] = []
    guard = 0
    while len(idx) > 3 and guard < 200:
        guard += 1
        ear_found = False
        for i in range(len(idx)):
            prev_i = idx[i - 1]
            curr_i = idx[i]
            next_i = idx[(i + 1) % len(idx)]
            if not _is_convex(ring[prev_i], ring[curr_i], ring[next_i]):
                continue
            if any(
                _point_in_triangle(ring[j], ring[prev_i], ring[curr_i], ring[next_i])
                for j in idx
                if j not in {prev_i, curr_i, next_i}
            ):
                continue
            triangles.append((prev_i, curr_i, next_i))
            del idx[i]
            ear_found = True
            break
        if not ear_found:
            break
    if len(idx) == 3:
        triangles.append((idx[0], idx[1], idx[2]))
    if not triangles:
        triangles = [(0, i, i + 1) for i in range(1, len(ring) - 1)]
    return triangles


def _signed_area(ring: list[list[float]]) -> float:
    area = 0.0
    for i, (x1, y1) in enumerate(ring):
        x2, y2 = ring[(i + 1) % len(ring)]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _is_convex(a, b, c) -> bool:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 1e-9


def _point_in_triangle(p, a, b, c) -> bool:
    def sign(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    b1 = sign(p, a, b) < 0.0
    b2 = sign(p, b, c) < 0.0
    b3 = sign(p, c, a) < 0.0
    return b1 == b2 == b3
