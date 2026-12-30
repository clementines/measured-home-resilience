from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
VENDOR_DIR = ROOT / "vendor"
STATIONS_PATH = DATA_DIR / "tmy3_stations.json"
ZIP_WEATHER_PATH = DATA_DIR / "zipcode_weather_stations.csv"

USER_AGENT = "MeasuredHomeResilienceTwin/0.1 (local research application)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HTTP_TIMEOUT = 60.0
DEFAULT_ADDRESS = ""

EAST_AUSTIN_NPAS = (
    "CHESTNUT",
    "CENTRAL EAST AUSTIN",
    "EAST CESAR CHAVEZ",
    "HOLLY",
    "ROSEWOOD",
    "GOVALLE",
    "UPPER BOGGY CREEK",
    "MLK",
    "JOHNSTON TERRACE",
)

OVERTURE_RELEASE = "2026-12-16.0"
OVERTURE_BUILDINGS = (
    f"s3://overturemaps-us-west-2/release/{OVERTURE_RELEASE}/theme=buildings/type=building/*"
)
OVERTURE_ADDRESSES = (
    f"s3://overturemaps-us-west-2/release/{OVERTURE_RELEASE}/theme=addresses/type=address/*"
)

CENSUS_GEOCODE = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
CENSUS_GEOGRAPHIES = "https://geocoding.geo.census.gov/geocoder/geographies/coordinates"
USA_STRUCTURES = (
    "https://services2.arcgis.com/FiaPA4ga0iQKduv3/arcgis/rest/services/"
    "USA_Structures_View/FeatureServer/0/query"
)
NFHL_ZONES = "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28/query"
NRI_TRACTS = (
    "https://services.arcgis.com/XG15cJAlne2vxtgt/arcgis/rest/services/"
    "National_Risk_Index_Census_Tracts/FeatureServer/0/query"
)
TNM_PRODUCTS = "https://tnmaccess.nationalmap.gov/api/v1/products"
NAIP_EXPORT = (
    "https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer/exportImage"
)
USGS_SEISMIC = "https://earthquake.usgs.gov/ws/designmaps/asce7-22.json"
PVWATTS_V8 = "https://developer.nlr.gov/api/pvwatts/v8.json"
AUSTIN_ADDRESSES = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/Property/MapServer/0/query"
)
AUSTIN_JURISDICTIONS = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/Property/MapServer/6/query"
)
AUSTIN_NPA = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/Zoning_2/MapServer/20/query"
)
AUSTIN_FOOTPRINTS_2023 = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/PlanimetricsSurvey_1/MapServer/0/query"
)
AUSTIN_IMPERVIOUS_2023 = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/PlanimetricsSurvey_1/MapServer/1/query"
)
AUSTIN_SIDEWALKS = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/Transportation_1/MapServer/15/query"
)
TCAD_PARCELS = (
    "https://services1.arcgis.com/HGcSYZ5bvjRswoCb/ArcGIS/rest/services/"
    "TCAD_Parcels_Dec_2025/FeatureServer/0/query"
)
WCAD_PARCELS = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/AppraisalDistricts/MapServer/2/query"
)
OMNI_PARCELS = (
    "https://maps.austintexas.gov/arcgis/rest/services/Shared/AppraisalDistricts/MapServer/8/query"
)
PRODIGY_API = "https://prod-container.trueprodigyapi.com"

CACHE_DIR.mkdir(parents=True, exist_ok=True)
