from __future__ import annotations

from typing import Any

from shapely.geometry import mapping

from ..geo import area_m2, as_polygon, geojson_to_geom, local_transformers, project_geom
from ..provenance import quantity, utc_now
from ..reconstruct.model import reconstruct_dwelling
from .addresses import austin_address_from_text, rooftop_point
from .austin import AUSTIN_SCOPE_ERROR, require_east_austin
from .geocode import geocode_address, lookup_geographies
from .hazards import lookup_hazards
from .lidar import fetch_site_lidar, find_lidar_tiles, lidar_status
from .parcels import lookup_parcel
from .site import ingest_site_layers
from .structures import match_structure
from .weather import weather_for_site


def resolve_home(address: str) -> dict[str, Any]:
    address = (address or "").strip()
    if len(address) < 8:
        raise ValueError(AUSTIN_SCOPE_ERROR)

    geocode = _locate_austin_address(address)
    geo = geocode["geographies"]
    rooftop = rooftop_point(
        address,
        geocode["lon"],
        geocode["lat"],
        geo.get("county_fips"),
        geocode.get("street") or geocode.get("matched_address"),
    )
    lon, lat = rooftop["lon"], rooftop["lat"]
    jurisdiction = require_east_austin(lon, lat, geocode.get("city"), geocode.get("state"))
    geocode["jurisdiction"] = jurisdiction
    parcel = lookup_parcel(lon, lat, geocode.get("state") or "TX", geo.get("county_fips"))
    structure = match_structure(address, lon, lat, rooftop.get("matched_address") or geocode.get("matched_address"))
    if structure["dwelling_type"]["kind"] == "non_residential":
        raise ValueError("The matched structure is not a residential dwelling.")
    structure = _clip_unit_to_parcel(structure, parcel, lon, lat)
    site_layers = ingest_site_layers(lon, lat, parcel.get("geometry") if parcel.get("available") else None)
    clip_radius = _lidar_clip_radius(parcel, lon, lat)

    hazards = lookup_hazards(structure["centroid"]["lon"], structure["centroid"]["lat"])
    weather = weather_for_site(geocode.get("zip") or parcel.get("zip"), lon, lat)
    tiles = find_lidar_tiles(structure["centroid"]["lon"], structure["centroid"]["lat"])
    lidar_path, chosen = fetch_site_lidar(structure["centroid"]["lon"], structure["centroid"]["lat"], clip_radius)
    lidar_error = None if lidar_path else (chosen or {}).get("error")

    home = {
        "address_input": address,
        "resolved_at": utc_now(),
        "geocode": geocode,
        "rooftop": rooftop,
        "site": {
            "lon": structure["centroid"]["lon"],
            "lat": structure["centroid"]["lat"],
            "zip": geocode.get("zip"),
            "city": geocode.get("city"),
            "state": geocode.get("state"),
        },
        "parcel": parcel,
        "structure": structure,
        "hazards": hazards,
        "weather": {k: v for k, v in weather.items() if k != "epw_path"} | {"epw_path": weather["epw_path"]},
        "lidar": lidar_status(tiles, chosen, lidar_path) | ({"download_error": lidar_error} if lidar_error else {}),
        "site_layers": site_layers,
        "npa": jurisdiction.get("PLANNING_AREA_NAME"),
        "coverage": {
            "country": "US",
            "city": "Austin",
            "neighborhood": "East Austin",
            "state": "TX",
            "accepted_types": ["single_family", "townhome"],
            "notes": [
                "Public raw measurements support single-family homes and townhomes in East Austin neighborhood planning areas.",
                "Every quantity carries source, date, and uncertainty.",
            ],
        },
    }
    reconstruction = reconstruct_dwelling(home, lidar_path)
    home["reconstruction"] = reconstruction
    home["assessor"] = _assessor_record(home)
    return home


def _assessor_record(home: dict[str, Any]) -> dict[str, Any]:
    parcel = home.get("parcel") or {}
    structure = home["structure"]
    recon = home["reconstruction"]
    assessor = parcel.get("assessor") or {}
    living = recon["areas"]["living_m2"]["value"]
    return {
        "parcel_id": parcel.get("parcel_id") or assessor.get("pin"),
        "situs_address": parcel.get("situs_address") or assessor.get("situs_address"),
        "legal": parcel.get("legal"),
        "subdivision": parcel.get("subdivision"),
        "land_acres": parcel.get("land_acres"),
        "lot_sqft": assessor.get("lot_sqft"),
        "occupancy": assessor.get("occupancy"),
        "living_sqft": assessor.get("living_sqft"),
        "living_m2": assessor.get("living_m2"),
        "basement_sqft": assessor.get("basement_sqft"),
        "structure_sqfeet_attribute": structure.get("usa_sqfeet"),
        "inferred_living_m2": recon["areas"].get("inferred_living_m2", {}).get("value", living),
        "stories": assessor.get("stories") or recon.get("stories"),
        "year_built": assessor.get("year_built"),
        "year_built_note": None
        if assessor.get("year_built")
        else "Year built is not published on the national USA Structures view used here; envelope defaults follow a mixed-vintage construction set unless an Austin appraisal record is joined.",
        "source": assessor.get("source") or parcel.get("source") or "FEMA USA Structures attributes plus inferred geometry",
        "quantities": {
            "living_area": assessor.get("living_area"),
            "year_built": assessor.get("year_built_quantity"),
            "stories": assessor.get("stories_quantity"),
        },
    }


def _locate_austin_address(address: str) -> dict[str, Any]:
    census = None
    try:
        census = geocode_address(address)
    except ValueError:
        census = None
    austin_hit = austin_address_from_text(address)
    if census is None and austin_hit is None:
        raise ValueError(AUSTIN_SCOPE_ERROR)
    if census is None and austin_hit is not None:
        geographies = lookup_geographies(austin_hit["lon"], austin_hit["lat"])
        return {
            "input": address,
            "matched_address": austin_hit.get("matched_address") or address,
            "lon": austin_hit["lon"],
            "lat": austin_hit["lat"],
            "zip": None,
            "city": "AUSTIN",
            "state": "TX",
            "street": austin_hit.get("matched_address"),
            "match_count": 1,
            "geographies": geographies,
            "point": austin_hit["point"],
        }
    return census


def _clip_unit_to_parcel(structure: dict, parcel: dict, lon: float, lat: float) -> dict:
    if not parcel.get("available") or not parcel.get("geometry"):
        return structure
    footprint = as_polygon(geojson_to_geom(structure["footprint_geojson"]))
    lot = as_polygon(geojson_to_geom(parcel["geometry"]))
    if footprint is None or lot is None:
        return structure
    to_m, to_ll = local_transformers(lon, lat)
    footprint_m = as_polygon(project_geom(footprint, to_m))
    lot_m = as_polygon(project_geom(lot, to_m))
    if footprint_m is None or lot_m is None:
        return structure
    footprint_area = float(footprint_m.area)
    lot_area = float(lot_m.area)
    clipped_m = as_polygon(footprint_m.intersection(lot_m))
    if clipped_m is None or clipped_m.area < 8:
        clipped_m = as_polygon(footprint_m.intersection(lot_m.buffer(0.4)))
    subdivision = (parcel.get("subdivision") or "").upper()
    occupancy = str((parcel.get("assessor") or {}).get("occupancy") or "").upper()
    townhome_hint = (
        lot_area < 220
        or any(token in subdivision for token in ("TOWN", "COMMONS", "ROW", "TH "))
        or "TOWN" in occupancy
    )
    if clipped_m is None or clipped_m.area <= 0:
        if townhome_hint:
            structure = dict(structure)
            structure["unit_footprint_geojson"] = parcel["geometry"]
            structure["building_footprint_geojson"] = structure["footprint_geojson"]
            structure["footprint_geojson"] = parcel["geometry"]
            structure["centroid"] = {"lon": lot.centroid.x, "lat": lot.centroid.y}
            structure["party_wall_m"] = 0.0
            structure["dwelling_type"] = {
                "kind": "townhome",
                "shared_roof": True,
                "party_walls": 1,
                "reasons": ["Parcel is a small attached-housing lot; unit envelope uses the parcel where the building intersection was empty."],
            }
        return structure
    clipped_area = float(clipped_m.area)
    if townhome_hint or clipped_area < 0.72 * footprint_area:
        clipped = as_polygon(project_geom(clipped_m, to_ll))
        if clipped is None:
            return structure
        structure = dict(structure)
        structure["building_footprint_geojson"] = structure["footprint_geojson"]
        structure["unit_footprint_geojson"] = mapping(clipped)
        structure["footprint_geojson"] = mapping(clipped)
        structure["centroid"] = {"lon": clipped.centroid.x, "lat": clipped.centroid.y}
        share = clipped_area / max(footprint_area, 1.0)
        structure["roof_share"] = round(share, 3)
        party_m, party_count = _party_walls(clipped_m, footprint_m)
        structure["party_wall_m"] = round(party_m, 2)
        reasons = [r for r in (structure["dwelling_type"].get("reasons") or []) if r != "Detached residential footprint."]
        reasons.append("Unit envelope is the building footprint clipped to the tax parcel.")
        if townhome_hint:
            reasons.append("Parcel size, subdivision, or assessor occupancy indicates attached housing.")
        reasons.append("Shared roof and party walls are taken from the unclipped building and the unit-parcel boundary.")
        structure["dwelling_type"] = {
            "kind": "townhome",
            "shared_roof": True,
            "party_walls": max(1, party_count, structure["dwelling_type"].get("party_walls") or 0),
            "reasons": reasons,
        }
        structure["footprint_area_m2"] = quantity(
            round(clipped_area, 2),
            "m^2",
            "Building footprint clipped to the tax parcel in local meters",
            None,
            "Townhome unit area depends on parcel and footprint alignment.",
            "Metric polygon intersection",
        )
    return structure


def _lidar_clip_radius(parcel: dict, lon: float, lat: float) -> float:
    radius = 55.0
    if parcel.get("available") and parcel.get("geometry"):
        try:
            lot = as_polygon(geojson_to_geom(parcel["geometry"]))
            if lot is not None:
                minx, miny, maxx, maxy = lot.bounds
                from ..geo import meters_between

                radius = max(radius, meters_between(minx, miny, maxx, maxy) / 2.0 + 20.0)
        except Exception:
            pass
    return min(max(radius, 45.0), 120.0)


def _party_walls(unit_m, building_m) -> tuple[float, int]:
    unit_boundary = unit_m.boundary
    exterior = building_m.boundary.buffer(0.45)
    interior = unit_boundary.difference(exterior)
    length = float(getattr(interior, "length", 0.0) or 0.0)
    count = 0
    if length >= 2.0:
        count = 1
    if length >= 8.0:
        count = 2
    return length, count
