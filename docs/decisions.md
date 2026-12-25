# Decision log

## 1. Only free services, enforced in code (2026-12-23)
All downloads go through `lit_core/http.py`, which accepts a fixed list of hosts and limits size and retries. A new dependency on a paid service cannot be added by accident.

## 2. Annual NLCD from MRLC (2026-12-23)
The USGS cloud bucket charges the requester. MRLC serves the same classification free of charge. Its WCS 2.0.1 service fails when a year is requested, so LIT uses WCS 1.0.0 for rasters.

## 3. Landsat search through Planetary Computer (2026-12-23)
Its catalog answers without an account. LIT currently reads scene records only, not pixels.

## 4. Count NLCD pixels on their native grid (2026-12-23)
NLCD is already in an equal-area projection. LIT requests whole native pixels and includes those whose centers fall inside the boundary. Class codes are never resampled for analysis. The map image is resampled with nearest neighbor for display only.

## 5. Geodesic area for boundaries (2026-12-23)
Boundary area is measured on the WGS 84 ellipsoid. Ecoregion overlap uses an equal-area projection centered on the boundary. Mapped land cover area can differ slightly from boundary area because it is a pixel count.

## 6. Independent module results (2026-12-23)
Public services fail at times. A profile reports what is missing and why, rather than failing as a whole.

## 7. Files instead of a database (2026-12-23)
Saved profiles are JSON files and downloads are cached on disk. A single-user local tool does not need a database server.

## 8. MIT license (2026-12-23)
A permissive license supports reuse by agencies, researchers and practitioners. The owner can change it before outside contributions arrive.

## 9. One developer for the first milestone (2026-12-23)
The contracts, providers and interface changed together, so splitting them would have added conflicts. Later modules are independent and can be built in parallel.

## 10. Land cover change by comparing two annual maps (2026-12-23)
USGS states that its change product can be derived from successive land cover maps, so LIT compares two maps directly. This allows any pair of years, not only consecutive ones. The default is the first and latest year, because classification error matters most over short periods. A [published assessment](https://doi.org/10.1016/j.rse.2026.115753) rates change detection accuracy as low, so LIT shows broad groups first and always shows a caution beside the results.

## 11. Load every land cover year with the profile (2026-12-24)
All 41 annual maps of a 37,788 ha area download in about 5 seconds, four at a time, and are cached. Loading them with the profile keeps the graph, report and CSV consistent. If more than three years fail, the series stops and the rest of the profile still works.

## 12. Swipe and image export on one map (2026-12-24)
The swipe divider limits drawing to each side of a single map, instead of keeping two maps in step. The saved image copies that same map, so it always matches the screen. The image is made in the browser and is not uploaded.

## 13. Impervious surface and roads (2026-12-24)
Impervious area is the sum of each pixel's percentage, not a count of built pixels, because most built pixels are only partly paved. The road split adds up those same percentages by pixel label, so the two parts equal the total. These series load after land cover to limit requests to the shared public service.

Annual NLCD land cover confidence is left out. USGS says the scores are not the chance that a class is correct, and some downloaded values are above the documented maximum of 100.

## 14. Terrain from one seamless product (2026-12-24)
The USGS elevation service blends many surveys. LIT asks only for the 1/3 arc-second product, or 1 arc-second when the bounding box exceeds 80,000 ha, so one area never mixes resolutions. Images are requested in UTM because it keeps angles true, and aspect is corrected from grid north to true north. Slope, ruggedness, hillshade and grid aspect matched GDAL's `gdaldem` on the Middle Rio Grande transect.

Low-slope land includes water, because the elevation data flattens it. LIT says so beside the result rather than removing water with a second dataset of a different resolution.

## 15. Vegetation from one clear day (2026-12-25)
Indices come from a single Sentinel-2 day, so every value has one date that can be checked against weather and imagery. The default window is the latest summer, because winter images of dormant plants say little about a site. LIT checks up to three days and uses the one with the clearest view of the area.

Pixels are read by byte range through `DataClient`, not GDAL's own network code, so the free-host list, retry limit and cache still apply. Each scene must also be marked `storage:requester_pays: false`. Landsat pixels wait for the vegetation time series: mixing two sensors in one reading would make values harder to compare.
