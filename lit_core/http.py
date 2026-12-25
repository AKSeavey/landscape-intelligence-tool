"""The only network path in LIT: free hosts only, bounded size, bounded retries, cached."""

import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from lit_core import __version__
from lit_core.errors import PolicyError, ProviderError

# Each host was checked to be free and usable without an account. See docs/datasets.md.
FREE_HOSTS = frozenset(
    {
        "www.mrlc.gov",
        "geodata.epa.gov",
        "data-gis.unep-wcmc.org",
        "earth-search.aws.element84.com",
        "planetarycomputer.microsoft.com",
        "elevation.nationalmap.gov",
        "e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com",
    }
)
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
ATTEMPTS = 3
RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass(frozen=True)
class Fetched:
    content: bytes
    url: str
    accessed_at: datetime

    def json(self) -> Any:
        try:
            return json.loads(self.content)
        except ValueError as exc:
            raise ProviderError(f"{httpx.URL(self.url).host} returned invalid JSON.") from exc


class DataClient:
    def __init__(
        self,
        cache_dir: Path | str | None = None,
        max_cache_mb: int | None = None,
        transport: httpx.BaseTransport | None = None,
        backoff_seconds: float = 1.0,
    ):
        root = cache_dir or os.environ.get("LIT_CACHE_DIR") or ".lit-cache"
        self.cache = Path(root) / "http"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.max_cache_bytes = (
            max_cache_mb or int(os.environ.get("LIT_CACHE_MAX_MB", "1024"))
        ) * 1024**2
        self.backoff = backoff_seconds
        self._lock = threading.Lock()
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(60, connect=15),
            follow_redirects=False,
            headers={"User-Agent": f"landscape-intelligence-tool/{__version__}"},
        )

    def get(self, url: str, params: dict[str, Any], ttl_seconds: float | None = None) -> Fetched:
        return self._fetch(self._client.build_request("GET", url, params=params), ttl_seconds)

    def post(self, url: str, body: dict[str, Any], ttl_seconds: float | None = None) -> Fetched:
        return self._fetch(self._client.build_request("POST", url, json=body), ttl_seconds)

    def size(self, url: str) -> int:
        """Total bytes of a remote file, read from a one-byte range."""
        request = self._client.build_request("GET", url, headers={"Range": "bytes=0-0"})
        return int(self._fetch(request, None, 0).content)

    def get_range(self, url: str, start: int, end: int) -> bytes:
        """Bytes from start up to, but not including, end."""
        headers = {"Range": f"bytes={start}-{end - 1}"}
        request = self._client.build_request("GET", url, headers=headers)
        return self._fetch(request, None, end - start).content

    def forget(self, fetched: Fetched, request_body: bytes = b"") -> None:
        """Drop a cached response that turned out to be unusable."""
        for path in self._paths("GET", fetched.url, request_body):
            path.unlink(missing_ok=True)

    def _paths(self, method: str, url: str, body: bytes) -> tuple[Path, Path]:
        key = hashlib.sha256(b"\0".join([method.encode(), url.encode(), body])).hexdigest()
        return self.cache / f"{key}.bin", self.cache / f"{key}.json"

    def _fetch(self, request: httpx.Request, ttl: float | None, part: int | None = None) -> Fetched:
        """Set part to the number of bytes asked for, or to 0 to learn the file size."""
        if request.url.scheme != "https" or request.url.host not in FREE_HOSTS:
            raise PolicyError(f"{request.url.host} is not on the list of approved free services.")
        url = str(request.url)
        data_path, meta_path = self._paths(
            request.method, url, request.content + request.headers.get("Range", "").encode()
        )
        try:
            accessed = datetime.fromisoformat(json.loads(meta_path.read_text())["accessed_at"])
            if ttl is None or (datetime.now(UTC) - accessed).total_seconds() < ttl:
                content = data_path.read_bytes()
                os.utime(data_path)
                return Fetched(content, url, accessed)
        except (OSError, ValueError, KeyError):
            pass

        content = self._download(request, part)
        accessed = datetime.now(UTC)
        with self._lock:
            self._write(data_path, content)
            self._write(meta_path, json.dumps({"accessed_at": accessed.isoformat()}).encode())
            self._evict()
        return Fetched(content, url, accessed)

    def _download(self, request: httpx.Request, part: int | None = None) -> bytes:
        host = request.url.host
        reason = "no response"
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(self.backoff * 2 ** (attempt - 1))
            try:
                response = self._client.send(request, stream=True)
                try:
                    if response.status_code in RETRY_STATUS:
                        reason = f"HTTP {response.status_code}"
                        continue
                    if response.status_code != (200 if part is None else 206):
                        raise ProviderError(f"{host} returned HTTP {response.status_code}.")
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > MAX_RESPONSE_BYTES:
                            raise PolicyError(f"{host} sent more than the transfer limit.")
                        chunks.append(chunk)
                    if part == 0:
                        total = response.headers.get("Content-Range", "").rpartition("/")[2]
                        if not total.isdigit():
                            raise ProviderError(f"{host} did not report a file size.")
                        return total.encode()
                    if part is not None and size != part:
                        reason = "incomplete response"
                        continue
                    return b"".join(chunks)
                finally:
                    response.close()
            except httpx.HTTPError as exc:
                reason = type(exc).__name__
        raise ProviderError(f"{host} is not responding ({reason}). Try again later.")

    def _write(self, path: Path, content: bytes) -> None:
        with tempfile.NamedTemporaryFile(dir=self.cache, delete=False) as tmp:
            tmp.write(content)
        os.replace(tmp.name, path)

    def _evict(self) -> None:
        files = sorted(self.cache.glob("*.bin"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        for path in files[:-1]:
            if total <= self.max_cache_bytes:
                break
            total -= path.stat().st_size
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)
