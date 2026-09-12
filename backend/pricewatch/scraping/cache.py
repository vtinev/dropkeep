"""On-disk HTTP response cache.

Re-parsing a page (after fixing a selector, or when several watches hit the same
listing page) must not cost another request. Keyed by URL, TTL per source.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from loguru import logger

from pricewatch.config import settings


class HttpCache:
    def __init__(self, root: Path | None = None):
        self.root = root or (settings.data_dir / "http_cache")
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode()).hexdigest()
        # Shard so a single directory never holds a million files.
        bucket = self.root / digest[:2]
        bucket.mkdir(exist_ok=True)
        return bucket / f"{digest}.json"

    def get(self, url: str, ttl: int | None = None) -> str | None:
        ttl = ttl if ttl is not None else settings.http_cache_ttl_seconds
        if ttl <= 0:
            return None
        path = self._path(url)
        if not path.exists():
            return None
        try:
            blob = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return None
        if time.time() - blob.get("stored_at", 0) > ttl:
            return None
        return blob.get("body")

    def set(self, url: str, body: str, status: int = 200) -> None:
        try:
            self._path(url).write_text(
                json.dumps({"stored_at": time.time(), "status": status, "body": body})
            )
        except OSError as exc:  # pragma: no cover
            logger.debug("Cache write failed for {}: {}", url, exc)

    def purge(self, older_than_seconds: int = 7 * 86400) -> int:
        cutoff = time.time() - older_than_seconds
        removed = 0
        for path in self.root.rglob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed


cache = HttpCache()
