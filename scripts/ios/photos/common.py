"""Shared paths and helpers for the iOS photo pipeline (scripts/ios/photos/).

Everything fetched from the network is cached under build/photos/ (gitignored),
one file per request, so any stage can be rerun without repeating finished work.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GEOJSON = ROOT / "data" / "plaques.geojson"
WORK = ROOT / "build" / "photos"
CACHE = WORK / "cache"
ORIG = WORK / "originals"
MANIFEST = Path(__file__).resolve().parent / "manifest.json"
OUT_DIR = ROOT / "photos"            # processed, bundled images (gitignored, like basemap/)

# Wikimedia asks automated clients for a descriptive User-Agent; no personal contact details.
UA = "LondonUncoveredPhotoAudit/1.0 (build-time licence check for an offline app; python-urllib)"


def load_plaques() -> list[dict]:
    geo = json.loads(GEOJSON.read_text())
    out = []
    for ft in geo["features"]:
        p = dict(ft["properties"])
        p["lon"], p["lat"] = ft["geometry"]["coordinates"]
        out.append(p)
    return out


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:180]


def http_get(url: str, *, binary: bool = False, tries: int = 4, timeout: int = 60):
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                return data if binary else data.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (404, 410, 400):
                raise
            time.sleep(2 * (attempt + 1) + (10 if e.code == 429 else 0))
        except Exception as e:  # network hiccup
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def cached_json(kind: str, key: str, url: str, *, delay: float = 0.0):
    """GET url as JSON, cached at build/photos/cache/<kind>/<key>.json. 404 cached as {"_error": 404}."""
    path = CACHE / kind / f"{safe_name(key)}.json"
    if path.exists():
        return json.loads(path.read_text())
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = http_get(url)
        data = json.loads(text)
    except urllib.error.HTTPError as e:
        data = {"_error": e.code, "_url": url}
    data_out = {"_fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "_url": url, "data": data} \
        if not (isinstance(data, dict) and "_error" in data) else data
    path.write_text(json.dumps(data_out, ensure_ascii=False))
    if delay:
        time.sleep(delay)
    return data_out


def classify_url(url: str) -> tuple[str, str] | None:
    """(host, key) for a photo URL: commons → file title, flickr → photo id, geograph → photo id."""
    if not url:
        return None
    u = urllib.parse.unquote(url)
    m = re.search(r"Special:FilePath/([^?]+)", u) or re.search(r"commons\.wikimedia\.org/wiki/File:([^?#]+)", u)
    if m:
        return "commons", m.group(1).replace(" ", "_")
    m = re.search(r"(?:staticflickr\.com|static\.flickr\.com)/(?:\d+/)?\d+/(\d+)_", u) or re.search(r"flickr\.com/photos/[^/]+/(\d+)", u)
    if m:
        return "flickr", m.group(1)
    m = re.search(r"geograph\.org\.uk/(?:geo)?photos/(?:\d+/)+(\d+)_", u) or re.search(r"geograph\.org\.uk/photo/(\d+)", u)
    if m:
        return "geograph", m.group(1)
    return None
