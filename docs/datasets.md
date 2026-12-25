# Datasets

Each service was checked in December 2026. All answered without an account, key or payment.

## Analysis data

| Dataset | Service | Coverage | Resolution | Vintage | License |
|---|---|---|---|---|---|
| Annual NLCD Collection 1: land cover, fractional impervious surface, impervious descriptor | [MRLC](https://www.mrlc.gov/data/project/annual-nlcd) WCS | Conterminous U.S. | 30 m | 1985-2025 | U.S. public domain |
| 3DEP seamless elevation | [USGS The National Map](https://www.usgs.gov/3d-elevation-program/about-3dep-products-services) ImageServer | United States; parts of Alaska are missing | 1/3 arc-second (about 10 m); 1 arc-second (about 30 m) for large areas | Varies by tile | U.S. public domain; USGS states it is free of charge |
| Terrestrial Ecoregions | [RESOLVE](https://ecoregions.appspot.com/), hosted by UNEP-WCMC | Global | Global-scale polygons | 2017 | CC BY 4.0 |
| Level III and IV Ecoregions | [EPA](https://www.epa.gov/eco-research/ecoregions) MapServer | Conterminous U.S. | 1:250,000 | 2011 layer | U.S. public domain |
| Sentinel-2 L2A | [Earth Search](https://earth-search.aws.element84.com/v1) STAC | Global | 10-60 m | Current | Copernicus open terms |
| Sentinel-2 Collection 1 L2A pixels | [AWS Open Data](https://registry.opendata.aws/sentinel-2-l2a-cogs/), listed as not requester-pays | Global | 10-20 m | Current | Copernicus open terms |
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
| Streams and water bodies | USGS National Hydrography Dataset MapServer |
| Soils | USDA Soil Data Access (SSURGO) |
