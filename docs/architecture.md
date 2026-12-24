# Architecture

```text
frontend/            React and MapLibre. Displays results; computes no statistics.
lit_api/             FastAPI. Requests, limits, saved profiles, errors.
lit_core/
  profile.py         Runs the modules and assembles the profile.
  analysis/          Deterministic calculations. No network access.
  providers/         Data retrieval and validation. No statistics.
  export.py          JSON, CSV, GeoJSON, GeoTIFF, HTML and map images.
  http.py            The only network path.
  contracts.py       Typed inputs and outputs shared by every layer.
```

## How a profile is made

1. `geometry.build_aoi` validates and repairs the boundary, checks size limits and measures geodesic area.
2. `LandscapeEngine` runs the land cover, land cover change, biome, ecoregion, Sentinel-2 and Landsat modules in parallel.
3. Each provider downloads and validates data, then passes it to an analysis function with a `SourceRef`.
4. Each module returns a `ModuleOutcome`: a result with its sources, or the reason it is missing. One failed service does not block the others.
5. The API saves the profile as JSON. Exports are rendered from that file. Raster exports read the cached download.

A profile ID is a hash of the LIT version, name, boundary and parameters, so repeating a request gives the same ID. Satellite catalogs grow over time, so scene lists can differ between runs.

## Limits

| Limit | Value |
|---|---|
| Area | 0.1 to 250,000 ha |
| Bounding box | 1,000,000 ha |
| Boundary vertices | 10,000 |
| Request or upload | 2 MB |
| One download | 64 MiB |
| Attempts per request | 3 |
| Scenes per catalog | 50 |
| Simultaneous analyses | 2 |
| Download cache | 1 GB by default |

## Extending LIT

**Another land cover product:** implement `LandCoverProvider` in `providers/base.py`. Return its own legend and classification system. Never merge two systems without an explicit crosswalk.

**A new module:** add a provider, an analysis function, a result contract and a `ModuleOutcome` field on `LandscapeProfile`, then register it in `profile.py` and `export.MODULES`. Remove it from `NOT_ASSESSED`.

**A new service:** confirm it is free and needs no account, record it in [datasets.md](datasets.md), then add its host to `FREE_HOSTS`. Requests to any other host fail.
