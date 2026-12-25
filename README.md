# Landscape Intelligence Tool (LIT)

LIT turns free, public environmental datasets into a traceable profile of any area you choose. Draw a boundary on a map and LIT retrieves the data, measures it, and shows where every number came from.

LIT runs on your own computer. It needs no account, API key, paid service or language model.

## What works today

- Choose an area by drawing, uploading GeoJSON or KML, entering coordinates, or picking an example near Albuquerque, New Mexico.
- Map and measure Annual NLCD land cover (30 m) for any year from 1985.
- Compare any two of those years: net change, conversions and a change map.
- Play land cover from 1985 to today with a time slider, swipe between two years, and graph the trend.
- Measure impervious surface for every year, split into roads and other built surfaces.
- Map elevation, slope, aspect and hillshade, and find contiguous low-slope land under a limit you choose.
- Measure plant greenness (NDVI), moisture (NDMI) and likely open water (NDWI) from the clearest recent Sentinel-2 day.
- Fade any overlay from 0 to 100% over an aerial photo.
- Save the map as an image with its legend, scale, north arrow and sources, from the current view or a dragged rectangle.
- Measure overlap with RESOLVE 2017 biomes and EPA Level III and IV ecoregions.
- Find Sentinel-2 and Landsat scenes by date and cloud cover.
- Export JSON, CSV, GeoJSON, GeoTIFF and an HTML report.

Land cover and EPA ecoregions cover the conterminous United States. Biomes and satellite search work worldwide.

Not built yet: soils, hydrology and an MCP server. See the [backlog](docs/backlog.md).

## Install and run

You need Python 3.11 or later and Node.js 22.12 or later.

```sh
git clone https://github.com/AKSeavey/landscape-intelligence-tool.git
cd landscape-intelligence-tool
python3 -m venv .venv
.venv/bin/pip install -e '.[api,dev]'
(cd frontend && npm ci && npm run build)
.venv/bin/uvicorn --factory lit_api.main:create_app
```

Open <http://localhost:8000>.

**On an iPhone:** add `--host 0.0.0.0` to the last command, connect the phone to the same Wi-Fi network, and open `http://<your computer's IP address>:8000`. LIT has no login, so do this only on a network you trust.

Settings are listed in [.env.example](.env.example).

## Reproduce the demonstration

```sh
.venv/bin/lit --demo middle-rio-grande --year 2025 --out output
```

This writes every export format to `output/`, including change since 1985. Use `--compare-year 2001` for another starting year and `--aoi site.geojson` for your own boundary.

## Use the Python package

```python
from lit_core.contracts import ProfileRequest
from lit_core.demo import DEMO_AREAS
from lit_core.profile import LandscapeEngine

area = DEMO_AREAS["corrales-bosque"]
profile = LandscapeEngine().characterize(ProfileRequest(geometry=area["geometry"]))
for c in profile.land_cover.result.classes:
    print(c.name, round(c.area_ha, 1))
```

`lit_core` does not depend on the API or the web interface.

## Develop

```sh
.venv/bin/pytest               # unit tests, no network
.venv/bin/pytest -m network    # tests against the live services
.venv/bin/ruff check . && .venv/bin/ruff format --check .
(cd frontend && npm run dev)   # live reload, with the API running on port 8000
```

- [Architecture](docs/architecture.md)
- [Datasets, licenses and limits](docs/datasets.md)
- [Decision log](docs/decisions.md)
- [Backlog](docs/backlog.md)

## Limitations

LIT summarizes public datasets. A profile is not a professional environmental assessment and does not replace field verification. Land cover change shows where to look, not proof of change. Ecoregions describe broad context and do not show that a species or habitat is present.

## License

Code is under the [MIT License](LICENSE). Each dataset has its own terms, listed in [docs/datasets.md](docs/datasets.md).
