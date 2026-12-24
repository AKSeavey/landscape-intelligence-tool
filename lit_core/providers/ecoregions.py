"""Ecoregion polygons from the public RESOLVE and EPA feature services."""

from dataclasses import dataclass
from typing import Any, Literal

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from lit_core.catalog import EPA_ECOREGIONS, RESOLVE
from lit_core.contracts import AOI, SourceRef
from lit_core.errors import CoverageError, ProviderError
from lit_core.http import DataClient
from lit_core.providers.base import cite

System = Literal["RESOLVE 2017", "EPA Level IV"]


@dataclass(frozen=True)
class Region:
    code: str
    name: str
    hierarchy: dict[str, str]
    geometry: BaseGeometry


@dataclass(frozen=True)
class RegionSet:
    system: System
    group_level: str
    regions: list[Region]
    source: SourceRef


class _ArcGISProvider:
    system: System
    group_level: str
    url: str
    fields: str
    source: SourceRef
    outside: str

    def __init__(self, client: DataClient):
        self.client = client

    def _region(self, p: dict[str, Any], geometry: BaseGeometry) -> Region:
        raise NotImplementedError

    def fetch(self, aoi: AOI) -> RegionSet:
        fetched = self.client.get(
            f"{self.url}/query",
            {
                "geometry": ",".join(f"{v:.6f}" for v in aoi.bbox),
                "geometryType": "esriGeometryEnvelope",
                "inSR": 4326,
                "outSR": 4326,
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": self.fields,
                "returnGeometry": "true",
                "f": "geojson",
            },
        )
        try:
            body = fetched.json()
            if body.get("exceededTransferLimit") or "features" not in body:
                raise ValueError
            regions = [
                self._region(f["properties"], shape(f["geometry"])) for f in body["features"]
            ]
        except (ProviderError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self.client.forget(fetched)
            message = f"The {self.system} service returned an unusable response."
            raise ProviderError(message) from exc
        if not regions:
            raise CoverageError(self.outside)
        return RegionSet(self.system, self.group_level, regions, cite(self.source, fetched))


class ResolveProvider(_ArcGISProvider):
    system = "RESOLVE 2017"
    group_level = "Biome"
    url = (
        "https://data-gis.unep-wcmc.org/server/rest/services/"
        "Bio-geographicalRegions/Resolve_Ecoregions/FeatureServer/0"
    )
    fields = "eco_id,eco_name,biome_num,biome_name,realm"
    source = RESOLVE
    outside = "RESOLVE maps no terrestrial ecoregion here."

    def _region(self, p: dict[str, Any], geometry: BaseGeometry) -> Region:
        hierarchy = {"Realm": p["realm"], "Biome": p["biome_name"], "Ecoregion": p["eco_name"]}
        return Region(str(int(p["eco_id"])), p["eco_name"], hierarchy, geometry)


class EPAProvider(_ArcGISProvider):
    system = "EPA Level IV"
    group_level = "Level III"
    url = (
        "https://geodata.epa.gov/arcgis/rest/services/ORD/"
        "USEPA_Ecoregions_Level_III_and_IV/MapServer/7"
    )
    fields = "US_L4CODE,US_L4NAME,US_L3CODE,US_L3NAME,NA_L2CODE,NA_L2NAME,NA_L1CODE,NA_L1NAME"
    source = EPA_ECOREGIONS
    outside = "EPA Level IV ecoregions are mapped for the conterminous United States only."

    def _region(self, p: dict[str, Any], geometry: BaseGeometry) -> Region:
        hierarchy = {
            "Level I": f"{p['NA_L1CODE']} {p['NA_L1NAME'].title()}",
            "Level II": f"{p['NA_L2CODE']} {p['NA_L2NAME'].title()}",
            "Level III": f"{p['US_L3CODE']} {p['US_L3NAME']}",
            "Level IV": f"{p['US_L4CODE']} {p['US_L4NAME']}",
        }
        return Region(p["US_L4CODE"], p["US_L4NAME"], hierarchy, geometry)
