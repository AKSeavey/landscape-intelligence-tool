"""Satellite scene discovery through two free STAC APIs.

Landsat uses Planetary Computer because the Landsat assets listed by Earth Search
sit in a requester-pays bucket.
"""

from datetime import date
from typing import Any

from lit_core.catalog import LANDSAT, SENTINEL2
from lit_core.contracts import AOI, SourceRef
from lit_core.errors import ProviderError
from lit_core.http import DataClient
from lit_core.providers.base import cite

MAX_SCENES = 50


class STACProvider:
    def __init__(
        self, client: DataClient, url: str, collection: str, preview_asset: str, source: SourceRef
    ):
        self.client = client
        self.url = url
        self.collection = collection
        self.preview_asset = preview_asset
        self.source = source

    def search(
        self, aoi: AOI, start: date, end: date, max_cloud: float
    ) -> tuple[list[dict[str, Any]], SourceRef]:
        fetched = self.client.post(
            f"{self.url}/search",
            {
                "collections": [self.collection],
                "intersects": aoi.geometry,
                "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
                "query": {"eo:cloud_cover": {"lte": max_cloud}},
                "sortby": [{"field": "properties.datetime", "direction": "desc"}],
                "limit": MAX_SCENES,
            },
            ttl_seconds=3_600,
        )
        items = fetched.json().get("features")
        if not isinstance(items, list):
            raise ProviderError(f"The {self.collection} catalog returned an unusable response.")
        return items, cite(self.source, fetched, vintage=f"{start} to {end}")


def sentinel2_provider(client: DataClient) -> STACProvider:
    url = "https://earth-search.aws.element84.com/v1"
    return STACProvider(client, url, "sentinel-2-l2a", "thumbnail", SENTINEL2)


def landsat_provider(client: DataClient) -> STACProvider:
    url = "https://planetarycomputer.microsoft.com/api/stac/v1"
    return STACProvider(client, url, "landsat-c2-l2", "rendered_preview", LANDSAT)
