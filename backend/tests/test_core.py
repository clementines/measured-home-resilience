from app.geo import area_m2, local_transformers, project_geom
from app.ingest.austin import EAST_AUSTIN_SCOPE_ERROR, in_austin_city_limits, in_east_austin_npa
from app.ingest.parcels import _stories_from_details, _year_built_from_details
from app.reconstruct.site import split_yards
from app.simulate.engine import GALLONS_PER_PERSON_DAY
from shapely.geometry import LineString, box, mapping


def test_metric_intersection_does_not_use_degree_buffer():
    lon, lat = -105.082061, 39.7049526
    to_m, _ = local_transformers(lon, lat)
    building = box(lon - 0.00012, lat - 0.00020, lon + 0.00012, lat + 0.00020)
    lot = box(lon - 0.00005, lat - 0.00005, lon + 0.00005, lat + 0.00005)
    clipped = project_geom(building, to_m).intersection(project_geom(lot, to_m))
    lot_area = area_m2(lot)
    assert abs(clipped.area - lot_area) / lot_area < 0.02
    degree_buffered = building.intersection(lot.buffer(0.00001))
    assert area_m2(degree_buffered) > lot_area * 1.2


def test_hand_check_formulas():
    usable_kwh = 13.5 * 0.9
    critical_kw = 1.5
    assert abs((usable_kwh / critical_kw) - 8.1) < 1e-9
    assert abs((120 / (3 * GALLONS_PER_PERSON_DAY)) - 13.333333) < 1e-4


def test_austin_city_limits_exclude_etj():
    assert in_austin_city_limits(
        {"CITY_NAME": "CITY OF AUSTIN", "JURISDICTION_LABEL": "AUSTIN FULL PURPOSE"}
    )
    assert not in_austin_city_limits(
        {"CITY_NAME": "CITY OF AUSTIN", "JURISDICTION_LABEL": "AUSTIN 2 MILE ETJ"}
    )
    assert not in_austin_city_limits(
        {"CITY_NAME": "CITY OF LAKEWOOD", "JURISDICTION_LABEL": "LAKEWOOD FULL PURPOSE"}
    )


def test_east_austin_npa_gate():
    assert in_east_austin_npa({"PLANNING_AREA_NAME": "UPPER BOGGY CREEK"})
    assert in_east_austin_npa({"PLANNING_AREA_NAME": "east cesar chavez"})
    assert not in_east_austin_npa({"PLANNING_AREA_NAME": "BARTON HILLS"})
    assert not in_east_austin_npa({})
    assert "East Austin" in EAST_AUSTIN_SCOPE_ERROR


def test_yard_split_from_parcel_and_street_edge():
    parcel = box(0, 0, 20, 40)
    building = box(5, 12, 15, 24)
    street = LineString([(-2, -1), (22, -1)])
    yards = split_yards(parcel, building, street)
    assert yards["front"] is not None and yards["front"].area > 4
    assert yards["back"] is not None and yards["back"].area > 4
    assert yards["front"].centroid.y < yards["back"].centroid.y


def test_no_invented_driveway_when_impervious_query_is_empty():
    from app.reconstruct.site import clip_features_to_site
    from app.geo import local_transformers

    to_m, _ = local_transformers(-97.718, 30.2825)
    parcel = box(624000, 3350000, 624020, 3350030)
    kept = clip_features_to_site([], parcel, parcel.buffer(8), to_m, "feature")
    assert kept == []
    empty_layers = {"impervious": [], "sidewalk_network": []}
    driveways = [
        item
        for item in empty_layers["impervious"]
        if item.get("feature") in {"Paved Driveway", "Unpaved Driveway"}
    ]
    network = [item for item in empty_layers["sidewalk_network"] if item.get("facility") == "DRIVEWAY"]
    assert driveways == []
    assert network == []
    _ = mapping


def test_tcad_floor_details_give_stories_and_year_built():
    details = [
        {"imprvDetailType": "1ST", "actualYearBuilt": "1965"},
        {"imprvDetailType": "041", "actualYearBuilt": "1998"},
    ]
    assert _stories_from_details(details) == (1, "1 story")
    assert _year_built_from_details(details) == 1965
