# Datasets

Each service was checked in December 2026. All answered without an account, key or payment.

## Analysis data

| Dataset | Service | Coverage | Resolution | Vintage | License |
|---|---|---|---|---|---|
| Annual NLCD Collection 1: land cover, fractional impervious surface, impervious descriptor | [MRLC](https://www.mrlc.gov/data/project/annual-nlcd) WCS | Conterminous U.S. | 30 m | 1985-2025 | U.S. public domain |
| Terrestrial Ecoregions | [RESOLVE](https://ecoregions.appspot.com/), hosted by UNEP-WCMC | Global | Global-scale polygons | 2017 | CC BY 4.0 |
| Level III and IV Ecoregions | [EPA](https://www.epa.gov/eco-research/ecoregions) MapServer | Conterminous U.S. | 1:250,000 | 2011 layer | U.S. public domain |
| Sentinel-2 L2A | [Earth Search](https://earth-search.aws.element84.com/v1) STAC | Global | 10-60 m | Current | Copernicus open terms |
| Landsat Collection 2 L2 | [Planetary Computer](https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2) STAC | Global | 30 m | Current | U.S. public domain |

Limitations for each dataset are in `lit_core/catalog.py` and appear in every profile.

## Map background

| Layer | Service | Terms |
|---|---|---|
| Street map | [OpenFreeMap](https://openfreemap.org/) | Free, no key; data © OpenStreetMap contributors |
| Aerial photo | [USGS The National Map](https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer) | U.S. public domain |

## Not used

**`usgs-landcover` S3 bucket:** it holds Annual NLCD but charges the person downloading, so LIT uses MRLC.

## Checked for later milestones

| Dataset | Service |
|---|---|
| Elevation | USGS 3DEP `3DEPElevation` ImageServer |
| Streams and water bodies | USGS National Hydrography Dataset MapServer |
| Soils | USDA Soil Data Access (SSURGO) |
