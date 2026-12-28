#!/usr/bin/env python3
"""
The rule for plaque photographs in the iOS app: none, unless allowlisted.

    python3 scripts/ios/photo_gate.py <www/blueplaques | App.app>    # scan a payload

scripts/ios/photos/allowlist.json names the approved photos; it is empty today.
Used by build_www.py (what to copy, then a scan of what was built), by
release_check.py (a scan of the built App.app) and by tests/ios/photo_gate.test.py.

The scan does not trust names. Every raster image in the payload, recognised by
its first bytes, must be a known interface image (UI_IMAGES, by SHA-256) or an
allowlisted photo with the allowlisted SHA-256. No text file outside vendor/ may
name a photo host, no catalogue entry may carry a photo field, and no raster
image may be inlined as a data: URI.
"""

import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALLOWLIST = os.path.join(ROOT, "scripts", "ios", "photos", "allowlist.json")
PHOTO_DIR = os.path.join(ROOT, "photos")
REQUIRED = ("sha256", "size", "creator", "licence", "licence_url", "source_page", "edits", "approved")

# The interface images the web bundle ships: SHA-256 → where it comes from.
UI_IMAGES = {
    "277715b6525ae1078d37a4fdde3d94414e8e30331f3ab830f7dad8d384c57a90": "assets/app-icons/apple-touch-icon.png",
    "a50a65eb7f2f56298ce72ed83098d59439864e82663cd2c15ebda74183b334e4": "assets/app-icons/icon-192.png",
    "a0803775e387a0166f89a6d3744116046ae111d7a46c611b4260b9034df96c00": "assets/app-icons/icon-512-maskable.png",
    "3b36c2d200b5e6d5a6aa0b533ec9fc90517956fec563b946b8d87aa212686555": "assets/app-icons/icon-32.png",
    "d9cc9ca54d28a7dc540f3ebc699ead78c4f9cfa983ed7c42586ca85323f15c80": "assets/app-icons/icon-512.png",
    "066daca850d8ffbef007af00b06eac0015728dee279c51f3cb6c716df7c42edf": "leaflet 1.9.4 layers-2x.png",
    "1dbbe9d028e292f36fcba8f8b3a28d5e8932754fc2215b9ac69e4cdecf5107c6": "leaflet 1.9.4 layers.png",
    "00179c4c1ee830d3a108412ae0d294f55776cfeb085c60129a39aa6fc4ae2528": "leaflet 1.9.4 marker-icon-2x.png",
    "574c3a5cca85f4114085b6841596d62f00d7c892c7b03f28cbfa301deb1dc437": "leaflet 1.9.4 marker-icon.png",
    "264f5c640339f042dd729062cfc04c17f8ea0f29882b538e3848ed8f10edb4da": "leaflet 1.9.4 marker-shadow.png",
}
# Compiled by Xcode from Assets.xcassets, so no fixed hash: allowed by name, at the app's top level only.
APP_ICON = re.compile(r"AppIcon\d+x\d+(@\dx)?(~ipad)?\.png")

PHOTO_HOSTS = re.compile(r"flickr\.com|wikimedia\.org|geograph\.org|Special:(?:FilePath|Redirect)", re.I)
# Leaflet inlines a 1×1 GIF; anything under 200 characters is too small to be a photograph.
INLINE = re.compile(r"data:image/(?!svg)[a-z0-9.+-]+[^,]{0,40},[A-Za-z0-9+/=%]{200}", re.I)
TEXT = (".html", ".css", ".js", ".mjs", ".json", ".geojson", ".txt", ".svg", ".xml")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_raster(path):
    with open(path, "rb") as f:
        b = f.read(16)
    return (b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n" or b[:4] == b"GIF8"
            or (b[:4] == b"RIFF" and b[8:12] == b"WEBP") or b[:4] in (b"II*\0", b"MM\0*") or b[:2] == b"BM"
            or b[:12] == b"\0\0\0\x0cJXL " or (b[4:8] == b"ftyp" and b[8:12] in
                                              (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif", b"avis")))


def approved(path=None):
    """The allowlisted photos {plaque id: record}. Raises ValueError on an incomplete or non-free record."""
    with open(path or ALLOWLIST, encoding="utf-8") as f:
        photos = json.load(f)["photos"]
    for pid, e in photos.items():
        if not re.fullmatch(r"\d+", pid):
            raise ValueError(f"allowlist: {pid!r} is not a plaque id")
        gaps = [k for k in REQUIRED if not e.get(k)]
        if gaps:
            raise ValueError(f"allowlist: plaque {pid} lacks {', '.join(gaps)}")
        if re.search(r"\b(NC|ND)\b", e["licence"]):
            raise ValueError(f"allowlist: plaque {pid} has a NonCommercial or NoDerivatives licence ({e['licence']})")
    return photos


def problems(root, photos):
    """Everything in `root` (the web bundle or a built App.app) that breaks the rule."""
    found = []
    for here, _, names in os.walk(root):
        for name in names:
            path = os.path.join(here, name)
            rel = os.path.relpath(path, root)
            if is_raster(path):
                pid = os.path.splitext(name)[0]
                ok = (sha256(path) == photos[pid]["sha256"] if pid in photos and os.path.basename(here) == "photos"
                      else sha256(path) in UI_IMAGES or (here == root and bool(APP_ICON.fullmatch(name))))
                if not ok:
                    found.append(f"{rel}: image is neither an interface image nor an allowlisted photo")
                continue
            if not name.endswith(TEXT):
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            if INLINE.search(text):
                found.append(f"{rel}: raster image inlined as a data: URI")
            if f"{os.sep}vendor{os.sep}" in f"{os.sep}{rel}":
                continue
            if name in ("photo-credits.html", "photos.js"):     # link to source pages; exist only with approved photos
                if not photos:
                    found.append(f"{rel}: present although no photo is approved")
                continue
            m = PHOTO_HOSTS.search(text)
            if m:
                found.append(f"{rel}: names a photo host ({m.group(0)})")
            if name.endswith(".geojson"):
                held = [str(f["properties"].get("id")) for f in json.loads(text)["features"]
                        if any("photo" in k for k in f["properties"])]
                if held:
                    found.append(f"{rel}: {len(held)} catalogue entries carry a photo field, e.g. {held[0]}")
    catalogue = os.path.join(root, "Assets.car")
    if os.path.exists(catalogue):
        out = subprocess.run(["xcrun", "assetutil", "--info", catalogue], capture_output=True, text=True)
        try:
            assets = {a["Name"] for a in json.loads(out.stdout) if a.get("Name")}
        except ValueError:
            assets = {"(unreadable)"}
        if assets - {"AppIcon"}:
            found.append(f"Assets.car: images other than the app icon: {sorted(assets - {'AppIcon'})}")
    return found


def count_photos(root):
    """Files in any photos/ folder of the payload, whatever they are."""
    return sum(len(names) for here, _, names in os.walk(root) if os.path.basename(here) == "photos")


if __name__ == "__main__":
    bad = problems(sys.argv[1], approved())
    print(f"photo_gate: {len(approved())} approved, {count_photos(sys.argv[1])} photo files, {len(bad)} problems")
    print("\n".join(f"  {b}" for b in bad))
    sys.exit(bool(bad))
