# Measured Home Resilience Twin

East Austin single-family homes and townhomes can be resolved from a street address into a measured site model. The player then places solar, batteries, a bunker, and hydroponics and runs named hazard scenarios for power, water, indoor temperature, and food.

Accepted neighborhood planning areas: Chestnut, Central East Austin, East Cesar Chavez, Holly, Rosewood, Govalle, Upper Boggy Creek, MLK, and Johnston Terrace. Other Austin addresses are rejected with a labeled East Austin message.

Enter a street address in one of those planning areas. The repository does not ship a sample street address.

## Run

```powershell
.\start.cmd
```

`start.cmd` creates the Python environment and installs frontend packages if they are missing, starts the API on port 8000 and the app on port 5173, then opens `http://127.0.0.1:5173`. Press Enter in that window to stop the servers it started. You can also run `.\start.ps1`.

EnergyPlus 26.2 should be present under `vendor/EnergyPlus`. If it is missing, scenarios fall back to a labeled degree-hour HVAC model.

## What is measured

- Census Geocoder, then City of Austin address points or Overture rooftop/address points
- City of Austin full-purpose jurisdiction and Neighborhood Planning Area
- City of Austin Building Footprints 2023, with FEMA USA Structures or Overture as a labeled fallback
- City of Austin Impervious Cover 2023 driveway, sidewalk, patio, pavement, and deck polygons
- City of Austin Sidewalk Network EXISTING_SIDEWALK and DRIVEWAY lines
- Travis County appraisal-district parcel polygons, plus public appraisal living area, stories, year built, and occupancy
- USGS 3DEP / StratMap TX Central B1 2017 LiDAR via Planetary Computer COPC clips, with TNM LAZ fallback
- FEMA NFHL flood zones, FEMA National Risk Index, USGS seismic design maps
- TMY3 EPW weather selected with the OpenStudio-HPXML zipcode map
- EnergyPlus ideal-loads HVAC and a PVWatts-class hourly PV model

Every published quantity carries source, date, and uncertainty. Missing LiDAR, parcel, footprint, or site layers produce a labeled fallback or omission. Driveways, sidewalks, fences, decks, and yard splits are drawn only when a public layer or LiDAR height supports them.

Townhomes use the building footprint clipped to the tax parcel, a shared-roof usable-area reduction, and party-wall heat-loss adjustments.

## External checks

`POST /api/validate` compares the East Austin dwelling against appraisal records, NAIP overlay, FEMA NFHL, PVWatts v8, EnergyPlus, LiDAR roof-plane residual, and the recomputable hourly sheet:

- battery hours = usable kWh / critical load kW
- water days = stored gallons / (occupants × gallons per person-day)
