"""Polite HTTP layer: per-platform token bucket, retry with backoff, and an on-disk cache.

Why: every platform throttles (X 429 + x-rate-limit-reset, YouTube daily quota units,
Telegram FloodWaitError). Centralising this keeps collectors small and means a re-run
of the same query during a demo is served from cache instead of burning quota.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import time
from pathlib import Path
from typing import Any, Optional

import requests

log = logging.getLogger(__name__)

CACHE_DIR = Path(os.environ.get("SOCMINT_CACHE", ".cache/http"))


class TokenBucket:
    """Allows `rate` requests per `per` seconds, with bursts up to `rate`."""

    def __init__(self, rate: int, per: float):
        self.capacity = rate
        self.tokens = float(rate)
        self.fill_rate = rate / per
        self.last = time.monotonic()

    def take(self) -> None:
        while True:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.fill_rate)
            self.last = now
            if self.tokens >= 1:
                self.tokens -= 1
                return
            time.sleep((1 - self.tokens) / self.fill_rate)


class PoliteClient:
    def __init__(self, name: str, rate: int, per: float, headers: Optional[dict] = None,
                 max_retries: int = 5, cache_ttl: int = 6 * 3600):
        self.name = name
        self.bucket = TokenBucket(rate, per)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "socmint-coord/1.0 (research)"})
        if headers:
            self.session.headers.update(headers)
        self.max_retries = max_retries
        self.cache_ttl = cache_ttl
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, url: str, params: Optional[dict]) -> Path:
        h = hashlib.sha256((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
        return CACHE_DIR / f"{self.name}_{h[:24]}.json"

    def get_json(self, url: str, params: Optional[dict] = None) -> Any:
        cp = self._cache_path(url, params)
        if cp.exists() and time.time() - cp.stat().st_mtime < self.cache_ttl:
            return json.loads(cp.read_text())

        for attempt in range(self.max_retries):
            self.bucket.take()
            try:
                r = self.session.get(url, params=params, timeout=30)
            except requests.RequestException as e:
                wait = min(60, 2 ** attempt + random.random())
                log.warning("%s network error %s, retry in %.1fs", self.name, e, wait)
                time.sleep(wait)
                continue

            if r.status_code == 200:
                data = r.json()
                cp.write_text(json.dumps(data))
                return data
            if r.status_code == 429 or r.status_code >= 500:
                reset = r.headers.get("x-rate-limit-reset") or r.headers.get("retry-after")
                if reset and reset.isdigit():
                    reset_i = int(reset)
                    wait = reset_i - time.time() if reset_i > 10**9 else reset_i
                else:
                    wait = 2 ** attempt + random.random()
                wait = max(1.0, min(wait, 900))
                log.warning("%s HTTP %s, backing off %.0fs", self.name, r.status_code, wait)
                time.sleep(wait)
                continue
            if r.status_code in (401, 403):
                raise PermissionError(f"{self.name}: HTTP {r.status_code} - check credentials / access tier: {r.text[:200]}")
            r.raise_for_status()
        raise RuntimeError(f"{self.name}: gave up after {self.max_retries} retries on {url}")

    def get_bytes(self, url: str) -> Optional[bytes]:
        try:
            self.bucket.take()
            r = self.session.get(url, timeout=20)
            return r.content if r.ok else None
        except requests.RequestException:
            return None


def image_hash(data: Optional[bytes]) -> str:
    """Perceptual average-hash if Pillow is installed (survives resizing/recompression),
    otherwise sha1 of the bytes (exact reuse only)."""
    if not data:
        return ""
    try:
        from io import BytesIO
        from PIL import Image
        img = Image.open(BytesIO(data)).convert("L").resize((8, 8))
        px = list(img.getdata())
        avg = sum(px) / len(px)
        bits = "".join("1" if p > avg else "0" for p in px)
        return "a" + f"{int(bits, 2):016x}"
    except Exception:
        return "s" + hashlib.sha1(data).hexdigest()[:16]
