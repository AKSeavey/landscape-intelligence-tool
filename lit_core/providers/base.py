"""Provider contracts. Providers acquire data; they do not compute statistics."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import numpy as np
from affine import Affine
from numpy.typing import NDArray

from lit_core.contracts import AOI, SourceRef
from lit_core.http import Fetched


@dataclass(frozen=True)
class ClassInfo:
    name: str
    group: str
    color: str


@dataclass(frozen=True)
class CategoricalRaster:
    """A classified raster in a projected equal-area CRS with units of meters."""

    data: NDArray[np.uint8]
    transform: Affine
    crs: str
    nodata: int
    legend: Mapping[int, ClassInfo]
    classification_system: str
    year: int | None
    source: SourceRef


class LandCoverProvider(Protocol):
    """Implement this to add ESA WorldCover or another product.

    Each provider keeps its own classification system. Results from different
    systems must not be compared or merged without an explicit crosswalk.
    """

    classification_system: str

    def years(self) -> list[int]: ...

    def fetch(self, aoi: AOI, year: int) -> CategoricalRaster: ...


def cite(source: SourceRef, *fetched: Fetched, **updates: str) -> SourceRef:
    accessed: datetime | None = min((f.accessed_at for f in fetched), default=None)
    urls = [f.url for f in fetched]
    return source.model_copy(update={"request_urls": urls, "accessed_at": accessed, **updates})
