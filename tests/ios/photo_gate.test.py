#!/usr/bin/env python3
"""
No unapproved plaque photograph can enter the iOS app, and the export can be
switched back on one approved photo at a time.

    python3 tests/ios/photo_gate.test.py

Needs neither node_modules nor the map file: it drives build_www.bundle_photos
and photo_gate against temporary folders. The "photos" are tiny generated images.
"""
import base64
import io
import json
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stderr

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ios"))
import build_www as build  # noqa: E402
import photo_gate as gate  # noqa: E402

passed, failed = 0, []


def check(name, ok, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        failed.append(name)
        print(f"  FAIL {name} {detail}")


# Smallest valid images: a 1×1 WebP, JPEG header bytes, HEIC header bytes.
WEBP = base64.b64decode("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA")
JPEG = b"\xff\xd8\xff\xe0\0\x10JFIF\0\1\1\0\0\1\0\1\0\0" + bytes(64) + b"\xff\xd9"
HEIC = b"\0\0\0\x18ftypheic\0\0\0\0mif1heic" + bytes(64)
RECORD = {"size": [1, 1], "creator": "A <Tester>", "licence": "CC BY-SA 4.0",
          "licence_url": "https://creativecommons.org/licenses/by-sa/4.0/", "host": "commons",
          "source_page": "https://commons.wikimedia.org/wiki/File:Test.jpg", "edits": "None.", "approved": "2026-01-01"}

tmp = tempfile.mkdtemp(prefix="lu-photo-gate-")
real_allowlist, real_photos, real_app = gate.ALLOWLIST, gate.PHOTO_DIR, build.APP
gate.PHOTO_DIR = os.path.join(tmp, "photos")
os.makedirs(gate.PHOTO_DIR)


def catalogue():
    with open(os.path.join(ROOT, "data", "plaques.geojson"), encoding="utf-8") as f:
        return json.load(f)


def allow(photos):
    gate.ALLOWLIST = os.path.join(tmp, "allowlist.json")
    with open(gate.ALLOWLIST, "w", encoding="utf-8") as f:
        json.dump({"photos": photos}, f)


def bundle(name):
    """Run the real photo step into a fresh folder. Returns (folder, catalogue, error)."""
    build.APP = os.path.join(tmp, name)
    os.makedirs(os.path.join(build.APP, "data"))
    geo, err = catalogue(), io.StringIO()
    try:
        with redirect_stderr(err):
            build.bundle_photos(geo)
    except SystemExit as e:
        return build.APP, geo, str(e)
    with open(os.path.join(build.APP, "data", "plaques.geojson"), "w", encoding="utf-8") as f:
        json.dump(geo, f)
    return build.APP, geo, ""


def put(root, rel, data):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    return path


try:
    # ── the committed state ──────────────────────────────────────────────────
    check("the committed allowlist is empty", gate.approved(real_allowlist) == {})
    source = catalogue()["features"]
    check("the source catalogue still records its photo URLs", sum(bool(f["properties"].get("photo")) for f in source) >= 1000)

    # ── a photo on disk but not allowlisted ──────────────────────────────────
    put(gate.PHOTO_DIR, "41802.webp", WEBP)
    allow({})
    app, geo, err = bundle("empty")
    check("empty allowlist: a photo lying in photos/ is not copied", not err and gate.count_photos(app) == 0
          and [n for _, _, names in os.walk(app) for n in names] == ["plaques.geojson"], err)
    check("empty allowlist: all 1,001 plaques stay, none with a photo field",
          len(geo["features"]) == 1001 and not any("photo" in k for f in geo["features"] for k in f["properties"]))
    check("empty allowlist: the clean bundle passes the scan", gate.problems(app, {}) == [], gate.problems(app, {}))

    # ── the scan rejects a photo however it gets in ──────────────────────────
    def planted(name, rel, data, photos=None):
        root = os.path.join(tmp, "plant-" + name.replace(" ", "-").replace("/", "-"))
        shutil.copytree(app, root)
        put(root, rel, data)
        check(f"rejected: {name}", len(gate.problems(root, photos or {})) == 1, gate.problems(root, photos or {}))

    planted("photos/41802.webp", "photos/41802.webp", WEBP)
    planted("a JPEG", "assets/plaque.jpg", JPEG)
    planted("a HEIC", "assets/plaque.heic", HEIC)
    planted("a photo named like an app icon", "assets/app-icons/icon-192.png", JPEG)
    planted("a photo with a harmless extension", "data/notes.bin", WEBP)
    planted("a photo inside vendor", "vendor/leaflet/images/x.png", WEBP)
    planted("an inlined photo", "js/x.js", "var a='data:image/jpeg;base64," + "A" * 400 + "'")
    for host in ("https://live.staticflickr.com/1/2.jpg", "https://upload.wikimedia.org/a.jpg",
                 "https://commons.wikimedia.org/wiki/Special:FilePath/A.jpg?width=800", "https://s0.geograph.org.uk/1.jpg"):
        planted(f"remote {host.split('/')[2]} {len(host)} in a script", "js/x.js", f"img.src = '{host}'")
    planted("photo code without approved photos", "js/photos.js", "window.LU_CARD_MEDIA = 1")
    one = catalogue()
    one["features"] = one["features"][:1]
    one["features"][0]["properties"]["photo"] = "photos/1.webp"
    planted("a catalogue entry with a photo field", "data/plaques.geojson", json.dumps(one))

    # ── allowlist records must be complete, free and exact ───────────────────
    good = {**RECORD, "sha256": gate.sha256(os.path.join(gate.PHOTO_DIR, "41802.webp"))}
    for field in gate.REQUIRED:
        allow({"41802": {k: v for k, v in good.items() if k != field}})
        _, _, err = bundle(f"without-{field}")
        check(f"build refused: allowlist entry without {field}", field in err, err)
    for licence in ("CC BY-NC 2.0", "CC BY-ND 4.0", "CC BY-NC-SA 2.0"):
        allow({"41802": {**good, "licence": licence}})
        check(f"build refused: {licence}", "NonCommercial or NoDerivatives" in bundle("lic-" + licence.replace(" ", ""))[2])
    allow({"41802": {**good, "sha256": "0" * 64}})
    check("build refused: the file is not the approved one", "differs" in bundle("sha")[2])
    allow({"63": good})
    check("build refused: approved photo missing on disk", "missing" in bundle("gone")[2])
    allow({"999999999": good})
    check("build refused: unknown plaque", "unknown plaque" in bundle("unknown")[2])

    # ── reversible: one approved photo ships, with its credit, and only that ─
    put(gate.PHOTO_DIR, "63.webp", WEBP + b"\0")
    allow({"41802": good})
    app1, geo, err = bundle("one")
    script = open(os.path.join(app1, "js", "photos.js"), encoding="utf-8").read() if not err else ""
    check("one approved photo: exactly that file ships", not err and os.listdir(os.path.join(app1, "photos")) == ["41802.webp"], err)
    check("one approved photo: credit and styles ship with it", '"41802"' in script and "CC BY-SA 4.0" in script
          and "A \\u003cTester>" in script and os.path.exists(os.path.join(app1, "css", "photos.css"))
          and "A &lt;Tester&gt;" in open(os.path.join(app1, "photo-credits.html"), encoding="utf-8").read())
    check("one approved photo: the bundle passes the scan", gate.problems(app1, gate.approved()) == [],
          gate.problems(app1, gate.approved()))
    put(app1, "photos/63.webp", WEBP + b"\0")
    check("rejected: a second, unapproved photo beside an approved one", len(gate.problems(app1, gate.approved())) == 1)
finally:
    gate.ALLOWLIST, gate.PHOTO_DIR, build.APP = real_allowlist, real_photos, real_app
    shutil.rmtree(tmp, ignore_errors=True)

print(f"PHOTO GATE {'FAIL ' + str(len(failed)) if failed else 'PASS'} — {passed} checks")
sys.exit(bool(failed))
