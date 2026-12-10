#!/usr/bin/env python3
"""
Build the Capacitor web bundle for the iOS app: www/ (gitignored).

    python3 scripts/ios/build_www.py               # release bundle
    python3 scripts/ios/build_www.py --with-smoke  # + the on-device smoke driver

Layout keeps the GitHub Pages base path, so every relative URL resolves exactly
as it does on https://nyatasha.github.io/blueplaques/:

    www/index.html                 fallback redirect → blueplaques/index.html
    www/blueplaques/index.html     app shell (Capacitor server.appStartPath)
    www/blueplaques/{css,js,data,assets/app-icons,vendor}/
    www/blueplaques/basemap/london.pmtiles  offline Greater London street map
    www/blueplaques/basemap/{README.txt,ODbL-1.0.txt}  its licence notice
    www/blueplaques/licences.html  map data notice and open-source notices

What differs from the website, and why (docs/ios-rights.md §12–13):
  * Leaflet 1.9.4 and markercluster 1.5.3 come from node_modules (pinned in
    package-lock.json) instead of unpkg, so the app loads no remote code.
  * js/app-env.js sets LU_ENV: the bundled street map (D-1, 2026-12-10), no
    analytics (D-4), map-first plaque cards.
  * The street map is the file pinned by scripts/ios/basemap.lock.json (a
    Greater London extract of the official Protomaps build, OpenStreetMap data,
    ODbL), drawn by the vendored protomaps-leaflet 5.1.0, which is loaded as a
    plain script before the app. The build fails if either file's SHA-256
    differs from the pinned one. Notices: docs/ios-rights.md §15.
  * js/durable-store.js mirrors the save to native Preferences (UserDefaults),
    because iOS may reclaim a web view's localStorage (js/storage.js).
  * js/native-location.js asks iOS for a foreground location through
    @capacitor/geolocation, only when Near you (or another location control)
    is tapped (decision-log #53).
  * js/text-size.js follows the iPhone's Dynamic Type text size (rem-based type
    scales; px spacing does not).
  * Plaque photos are bundled: one licence-checked, verified photo per plaque at
    photos/<id>.webp (scripts/ios/photos/manifest.json, docs/ios-rights.md §16).
    The catalogue's `photo` field points at that file, `photo_size` gives its
    pixels; credits go to data/photo-credits.json and photo-credits.html. The
    build fails if a manifest entry's file is missing or its SHA-256 differs,
    or if any remote photo URL survives. Plaques without a verified photo ship
    with no `photo` field (the card closes up).
  * The static SEO pages are not bundled (they embed hotlinked photos).

The build fails if any rewrite does not apply or if a forbidden host survives.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHELL = os.path.join(ROOT, "scripts", "ios", "shell")
NM = os.path.join(ROOT, "node_modules")
WWW = os.path.join(ROOT, "www")
BASE = "blueplaques"
APP = os.path.join(WWW, BASE)

# Hosts the bundle must never load from. Outbound links (Wikipedia, Google
# Maps, OpenPlaques) are allowed: Capacitor opens them outside the app.
ION_GEO_VERSION = "3.0.0"   # must match Package.resolved (checked below)

FORBIDDEN = ["unpkg.com", "cartocdn.com", "arcgisonline.com", "staticflickr.com",
             "static.flickr.com", "commons.wikimedia.org/wiki/Special:FilePath",
             "geograph.org.uk", "gc.zgo.at",
             # hosted tiles, styles, fonts and glyphs: the map must need none
             "build.protomaps.com", "api.protomaps.com", "tile.openstreetmap.org",
             "fonts.googleapis.com", "fonts.gstatic.com", "protomaps.github.io"]

RENDERER = os.path.join(ROOT, "vendor", "protomaps-leaflet")
RENDERER_SHA256 = "26af014f7b1af308ec120b791cff76657bb9c3383633b52033e6edf9e5e4cdb5"   # npm protomaps-leaflet@5.1.0 dist
BASEMAP_LOCK = os.path.join(ROOT, "scripts", "ios", "basemap.lock.json")
PHOTO_MANIFEST = os.path.join(ROOT, "scripts", "ios", "photos", "manifest.json")
PHOTO_DIR = os.path.join(ROOT, "photos")
# Packages inlined in the renderer build: (name, version, licence, file in vendor/protomaps-leaflet/licences)
RENDERER_PARTS = [
    ("pmtiles", "3.2.1", "BSD 3-Clause", "pmtiles-3.2.1-LICENSE"),
    ("@protomaps/basemaps", "5.0.0", "BSD 3-Clause (code), CC0 1.0 (visual design), MIT (Mapzen/Tilezen schema)",
     "protomaps-basemaps-5.0.0-LICENSE.md"),
    ("@mapbox/point-geometry", "1.1.0", "ISC", "mapbox-point-geometry-1.1.0-LICENSE"),
    ("@mapbox/vector-tile", "2.0.3", "BSD 3-Clause", "mapbox-vector-tile-2.0.3-LICENSE"),
    ("pbf", "4.0.1", "BSD 3-Clause", "pbf-4.0.1-LICENSE"),
    ("rbush", "3.0.1", "MIT", "rbush-3.0.1-LICENSE"),
    ("quickselect", "2.0.0", "ISC", "quickselect-2.0.0-LICENSE"),
    ("potpack", "1.0.2", "ISC", "potpack-1.0.2-LICENSE"),
    ("color2k", "2.0.3", "MIT", "color2k-2.0.3-LICENSE"),
    ("fflate", "0.8.2", "MIT", "fflate-0.8.2-LICENSE"),
]


APP_PRIVACY = """<h2>Privacy</h2>
        <p>This app makes no network requests of its own: no analytics, no advertising, no account,
           no photo downloads and no map tiles &mdash; the street map and the plaque photos are stored inside the app. It asks for your location only when you tap Near you, the locate
           button or &ldquo;Use my location to verify finds&rdquo;, and only while you are using it. Your
           position is used on this iPhone to sort plaques by distance and to verify finds within 100&nbsp;m;
           it is not stored or sent anywhere. Your discoveries are saved on this iPhone and are deleted if
           you delete the app; the backup link holds only plaque numbers and dates.</p>"""
AZ_PARAGRAPH = """<p>Or see the <a href="blue-plaques/">full list of London blue plaques</a>, A–Z, with
           search and a link to every plaque's page.</p>"""


def fail(msg):
    sys.exit(f"build_www: FAIL {msg}")


def replace_once(text, old, new, what):
    n = text.count(old)
    if n != 1:
        fail(f"{what}: expected 1 match, found {n}")
    return text.replace(old, new)


def copy(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def basemap_readme(lock, public_url):
    src, ex = lock["source"], lock["extract"]
    copy_line = (f"A copy of this exact file is available free of charge at:\n  {public_url}\n"
                 if public_url else
                 "A public download of this exact file has not been published yet (see docs/ios-rights.md §15).\n")
    return f"""london.pmtiles: offline street map of Greater London used by the London Uncovered app

Map data (c) OpenStreetMap contributors. https://www.openstreetmap.org/copyright
Contains information from OpenStreetMap, which is made available here under the
Open Database License (ODbL) 1.0: https://opendatacommons.org/licenses/odbl/1-0/
The licence text is in ODbL-1.0.txt in this folder. Low-zoom land and water
outlines include Natural Earth data (public domain). The file is offered under
ODbL 1.0; nothing in the app's terms restricts the rights ODbL gives you in it.

Source: the official Protomaps Basemap daily build {src['build']} (basemap
version {src['basemap_version']}, OpenStreetMap data to {src['osm_replication_time']}),
{src['url']}
(planet file BLAKE3 {src['planet_b3sum']}).
Protomaps describes this build as an ODbL Produced Work of OpenStreetMap.

How this file was made (the only change to the source: a regional cut, unmodified tiles):
  {ex['install']}
  {ex['command']}
bbox (W,S,E,N) {lock['bbox']}, zooms {lock['zoom'][0]}-{lock['zoom'][1]}, {lock['tiles']} tiles,
{lock['bytes']} bytes, SHA-256 {lock['sha256']}.
The app restyles the map when it draws it (colours only); the file is unchanged.
{copy_line}"""


PHOTO_HOSTS = {"commons": "Wikimedia Commons", "flickr": "Flickr", "geograph": "Geograph"}


def bundle_photos(geo):
    """Copy every verified photo into the bundle by plaque id; return (credits, bytes)."""
    if not os.path.exists(PHOTO_MANIFEST):
        fail("scripts/ios/photos/manifest.json missing")
    man = json.load(open(PHOTO_MANIFEST))
    entries = man["photos"]
    credits, total = {}, 0
    for ft in geo["features"]:
        props = ft["properties"]
        pid = str(props["id"])
        props.pop("photo", None)
        e = entries.get(pid)
        if not e or e.get("status") != "verified":
            continue
        src = os.path.join(ROOT, e["file"])
        if not os.path.exists(src):
            fail(f"photo for plaque {pid} missing: {e['file']} (run scripts/ios/photos/build_photos.py)")
        if sha256(src) != e["sha256"]:
            fail(f"photo for plaque {pid}: {e['file']} differs from the manifest SHA-256")
        for k in ("creator", "licence", "licence_url", "source_page", "title", "edits"):
            if not e.get(k) and k != "title":
                fail(f"photo for plaque {pid}: manifest field {k} empty")
        dst_rel = f"photos/{pid}.webp"
        copy(src, os.path.join(APP, dst_rel))
        total += e["bytes"]
        props["photo"] = dst_rel
        props["photo_size"] = e["size"]
        credits[pid] = {"creator": e["creator"], "creatorUrl": e.get("creator_url") or "", "title": e.get("title") or "",
                        "licence": e["licence"], "licenceUrl": e["licence_url"], "source": e["source_page"],
                        "host": e["host"], "edits": e["edits"], "notice": e.get("notice") or ""}
    write(os.path.join(APP, "data", "photo-credits.json"),
          json.dumps({"checked": man.get("checked"), "photos": credits}, ensure_ascii=False, separators=(",", ":")))
    rows = "".join(
        f"<li id=\"p{pid}\"><b>{esc(next(f['properties']['title'] for f in geo['features'] if str(f['properties']['id']) == pid))}</b>"
        f" (plaque {pid}): “{esc(c['title'] or 'Photo')}” by "
        + (f"<a href=\"{esc(c['creatorUrl'])}\" target=\"_blank\" rel=\"noopener\">{esc(c['creator'])}</a>" if c["creatorUrl"] else esc(c["creator"]))
        + f", <a href=\"{esc(c['licenceUrl'])}\" target=\"_blank\" rel=\"noopener\">{esc(c['licence'])}</a>"
        + (f" {esc(c['notice'])}" if c["notice"] else "")
        + f", from <a href=\"{esc(c['source'])}\" target=\"_blank\" rel=\"noopener\">{PHOTO_HOSTS.get(c['host'], c['host'])}</a>. {esc(c['edits'])}</li>"
        for pid, c in sorted(credits.items(), key=lambda kv: int(kv[0])))
    write(os.path.join(APP, "photo-credits.html"), f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Photo credits — London Uncovered</title>
<style>body{{font:15px/1.5 -apple-system,system-ui,sans-serif;margin:0;padding:max(16px,env(safe-area-inset-top)) 16px 32px;color:#14202B}}
li{{margin:0 0 10px;overflow-wrap:anywhere}}a{{color:#1456A0}}ol{{padding-left:22px}}</style></head><body>
<p><a href="index.html">← Back to the app</a> · <a href="licences.html">Map data and open-source licences</a></p>
<h1>Photo credits</h1>
<p>Every plaque photo in this app was taken by the person named below and is used under the licence shown,
as stated on the photo's own source page when it was checked ({esc(man.get("checked", ""))}). Each photo was
scaled down and saved in a smaller format for the app; none was cropped or otherwise altered. Photos under a
ShareAlike licence are offered under that same licence. The links open the original photo and the licence
text when you are online; this list itself works offline.</p>
<ol>{rows}</ol>
</body></html>
""")
    return credits, total


def main(with_smoke):
    if not os.path.isdir(os.path.join(NM, "leaflet")):
        fail("node_modules missing: run `npm ci` first")
    shutil.rmtree(WWW, ignore_errors=True)

    # ── app shell, scripts, styles, icons ────────────────────────────────────
    for d in ("css", "js"):
        shutil.copytree(os.path.join(ROOT, d), os.path.join(APP, d))
    shutil.copytree(os.path.join(ROOT, "assets", "app-icons"), os.path.join(APP, "assets", "app-icons"))
    copy(os.path.join(ROOT, "manifest.json"), os.path.join(APP, "manifest.json"))
    copy(os.path.join(SHELL, "app-env.js"), os.path.join(APP, "js", "app-env.js"))
    copy(os.path.join(SHELL, "durable-store.js"), os.path.join(APP, "js", "durable-store.js"))
    copy(os.path.join(SHELL, "native-location.js"), os.path.join(APP, "js", "native-location.js"))
    copy(os.path.join(SHELL, "text-size.js"), os.path.join(APP, "js", "text-size.js"))
    copy(os.path.join(SHELL, "root-index.html"), os.path.join(WWW, "index.html"))

    # ── vendored libraries (exact versions from package-lock.json) ───────────
    lf, mc = os.path.join(NM, "leaflet"), os.path.join(NM, "leaflet.markercluster")
    for name in ("leaflet.js", "leaflet.css"):
        copy(os.path.join(lf, "dist", name), os.path.join(APP, "vendor", "leaflet", name))
    shutil.copytree(os.path.join(lf, "dist", "images"), os.path.join(APP, "vendor", "leaflet", "images"))
    copy(os.path.join(lf, "LICENSE"), os.path.join(APP, "vendor", "leaflet", "LICENSE"))
    for name in ("leaflet.markercluster.js", "MarkerCluster.css"):
        copy(os.path.join(mc, "dist", name), os.path.join(APP, "vendor", "leaflet.markercluster", name))
    copy(os.path.join(mc, "MIT-LICENCE.txt"), os.path.join(APP, "vendor", "leaflet.markercluster", "MIT-LICENCE.txt"))
    versions = {p: json.load(open(os.path.join(NM, *p.split("/"), "package.json")))["version"]
                for p in ("leaflet", "leaflet.markercluster", "@capacitor/core", "@capacitor/ios",
                          "@capacitor/preferences", "@capacitor/geolocation")}
    if versions["leaflet"] != "1.9.4" or versions["leaflet.markercluster"] != "1.5.3":
        fail(f"vendored versions differ from the website's: {versions}")

    # ── offline street map: renderer + the pinned London extract ─────────────
    if sha256(os.path.join(RENDERER, "protomaps-leaflet.js")) != RENDERER_SHA256:
        fail("vendor/protomaps-leaflet/protomaps-leaflet.js is not the pinned 5.1.0 build")
    for name in ("protomaps-leaflet.js", "LICENSE"):
        copy(os.path.join(RENDERER, name), os.path.join(APP, "vendor", "protomaps-leaflet", name))
    for _, _, _, lic in RENDERER_PARTS:
        copy(os.path.join(RENDERER, "licences", lic), os.path.join(APP, "vendor", "protomaps-leaflet", "licences", lic))
    lock = json.load(open(BASEMAP_LOCK))
    src_map = os.path.join(ROOT, "basemap", lock["file"])
    if not os.path.exists(src_map):
        fail(f"basemap/{lock['file']} missing: run scripts/ios/extract_basemap.sh (needs go-pmtiles {lock['extract']['tool_version']})")
    got = sha256(src_map)
    if got != lock["sha256"]:
        fail(f"basemap/{lock['file']} sha256 {got} differs from scripts/ios/basemap.lock.json {lock['sha256']}")
    copy(src_map, os.path.join(APP, "basemap", "london.pmtiles"))
    public_url = lock.get("public_copy_url")
    write(os.path.join(APP, "basemap", "README.txt"), basemap_readme(lock, public_url))
    copy(os.path.join(ROOT, "scripts", "ios", "licences", "ODbL-1.0.txt"), os.path.join(APP, "basemap", "ODbL-1.0.txt"))

    # ── catalogue: remote photo URLs replaced by the bundled, verified photos ─
    with open(os.path.join(ROOT, "data", "plaques.geojson"), encoding="utf-8") as f:
        geo = json.load(f)
    photo_credits, photo_bytes = bundle_photos(geo)
    stripped = sum(1 for ft in geo["features"] if "photo" not in ft["properties"])
    write(os.path.join(APP, "data", "plaques.geojson"),
          json.dumps(geo, ensure_ascii=False, separators=(",", ":")))
    for name in ("plaque-urls.json", "walks.json", "iconic-notes.json"):
        copy(os.path.join(ROOT, "data", name), os.path.join(APP, "data", name))

    # ── index.html rewrites ──────────────────────────────────────────────────
    html = read(os.path.join(ROOT, "index.html"))
    html = replace_once(html, 'href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"',
                        'href="vendor/leaflet/leaflet.css"', "leaflet css")
    html = replace_once(html, 'href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css"',
                        'href="vendor/leaflet.markercluster/MarkerCluster.css"', "markercluster css")
    html = replace_once(html, 'src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"',
                        'src="vendor/leaflet/leaflet.js"', "leaflet js")
    html = replace_once(html, 'src="https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js"',
                        'src="vendor/leaflet.markercluster/leaflet.markercluster.js"', "markercluster js")
    html = replace_once(html, '<script type="module" src="js/app.js"></script>',
                        '<script src="vendor/protomaps-leaflet/protomaps-leaflet.js"></script>\n'
                        '<script src="js/app-env.js"></script>\n<script src="js/durable-store.js"></script>\n'
                        '<script src="js/native-location.js"></script>\n'
                        '<script type="module" src="js/app.js"></script>'
                        + ('\n<script type="module" src="js/ios-smoke.js"></script>' if with_smoke else ''),
                        "app-env injection")
    # Dynamic Type: before the stylesheets apply, so the first paint is already the right size.
    html = replace_once(html, "</head>", '<script src="js/text-size.js"></script>\n</head>', "text-size injection")
    credit = re.search(r'<span id="map-credit">.*?</span>', html, re.S)
    if not credit:
        fail("About map credit (#map-credit) not found in index.html")
    html = html.replace(credit.group(0),
                        '<span id="map-credit">Street map &copy; <a href="https://www.openstreetmap.org/copyright" '
                        'target="_blank" rel="noopener">OpenStreetMap contributors</a>, available under the Open Database '
                        'License (ODbL) 1.0, from a <a href="https://protomaps.com" target="_blank" rel="noopener">Protomaps</a> '
                        'build, stored in the app so it works offline. '
                        '<a href="licences.html">Map data and open-source licences</a>.</span>')
    # About › Privacy: the website's paragraph talks about "this browser"; in the
    # app the facts differ (two on-device stores, deleted with the app) and the
    # app sends nothing at all (docs/ios-privacy.md §1, Session 5 traffic runs).
    privacy = re.search(r"<h2>Privacy</h2>\s*<p>.*?</p>", html, re.S)
    if not privacy or "browser's local storage" not in privacy.group(0):
        fail("About privacy paragraph not found in index.html")
    html = html.replace(privacy.group(0), APP_PRIVACY)
    # The A–Z directory is a static page the bundle does not hold; its link
    # would be a dead tap in the app (app-env.js leaves it in place).
    html = replace_once(html, AZ_PARAGRAPH, '<p>Or search any name from the map.</p>', "A–Z directory link")
    write(os.path.join(APP, "index.html"), html)

    if with_smoke:
        copy(os.path.join(ROOT, "tests", "ios", "app_smoke.js"), os.path.join(APP, "js", "ios-smoke.js"))

    # ── licences page, built from the shipped licence files ──────────────────
    def section(title, version, licence, path):
        return (f"<h2>{esc(title)} {esc(version)}</h2><p>{esc(licence)}</p>"
                f"<pre>{esc(read(path))}</pre>")
    cap_ios = os.path.join(NM, "@capacitor", "ios", "LICENSE")
    cap_core = os.path.join(NM, "@capacitor", "core", "LICENSE")
    body = "".join([
        section("Leaflet", versions["leaflet"], "BSD 2-Clause", os.path.join(lf, "LICENSE")),
        section("Leaflet.markercluster", versions["leaflet.markercluster"], "MIT",
                os.path.join(mc, "MIT-LICENCE.txt")),
        section("Capacitor iOS", versions["@capacitor/ios"], "MIT", cap_ios),
        section("Capacitor Core", versions["@capacitor/core"], "MIT", cap_core),
        section("Capacitor Preferences", versions["@capacitor/preferences"], "MIT",
                os.path.join(NM, "@capacitor", "preferences", "LICENSE")),
        section("Capacitor Geolocation", versions["@capacitor/geolocation"], "MIT",
                os.path.join(NM, "@capacitor", "geolocation", "LICENSE")),
        # Native dependency of the Geolocation plugin, fetched by Swift Package
        # Manager (ios/App/App.xcodeproj Package.resolved pins the revision);
        # its MIT notice is kept in the repo so the build needs no network.
        section("ion-ios-geolocation (IONGeolocationLib)", ION_GEO_VERSION, "MIT",
                os.path.join(ROOT, "scripts", "ios", "licences", f"ion-ios-geolocation-{ION_GEO_VERSION}-LICENSE")),
        # Cordova.framework (Capacitor's Cordova bridge) ships in the app and is
        # built from @capacitor/ios/CapacitorCordova, whose Apache Cordova files
        # carry the Apache License 2.0 header; §4(a) asks for a copy of the
        # licence with any redistribution. Text: apache.org/licenses/LICENSE-2.0.txt
        # (fetched 2026-12-09, SHA-256 cfc7749b…3d30).
        section("Capacitor Cordova bridge (contains Apache Cordova code, © The Apache Software Foundation)",
                versions["@capacitor/ios"], "Apache License 2.0",
                os.path.join(ROOT, "scripts", "ios", "licences", "Apache-2.0.txt")),
        # The street-map renderer and the packages its build inlines.
        section("protomaps-leaflet (draws the street map)", "5.1.0", "BSD 3-Clause",
                os.path.join(RENDERER, "LICENSE")),
        *[section(f"{name} (inside protomaps-leaflet)", ver, lic, os.path.join(RENDERER, "licences", f))
          for name, ver, lic, f in RENDERER_PARTS],
    ])
    src = lock["source"]
    copy_offer = (f'<p>A copy of this exact map file is available free of charge at '
                  f'<a href="{esc(public_url)}" target="_blank" rel="noopener">{esc(public_url)}</a>.</p>'
                  if public_url else "")
    map_data = f"""<h2 id="map-data">Map data</h2>
<p>Street map &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap
contributors</a>. Contains information from
<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>, which is made
available here under the <a href="https://opendatacommons.org/licenses/odbl/1-0/" target="_blank"
rel="noopener">Open Database License (ODbL) 1.0</a>. The full licence text is below, so it can be read offline.</p>
<p>The map is a Greater London cut of the official
<a href="https://protomaps.com" target="_blank" rel="noopener">Protomaps</a> basemap build {esc(src["build"])}
(basemap {esc(src["basemap_version"])}, OpenStreetMap data to {esc(src["osm_replication_time"][:10])}), stored inside this
app as one file (basemap/london.pmtiles, {lock["bytes"] / 1e6:.1f}&nbsp;MB). It was made with
<code>pmtiles extract</code> ({esc(lock["extract"]["tool"])} {esc(lock["extract"]["tool_version"])}, area
{esc(lock["bbox"])}, zooms {lock["zoom"][0]}&ndash;{lock["zoom"][1]}); the map data itself is not changed. The app
chooses its own colours when it draws the map, starting from the Protomaps &ldquo;light&rdquo; style (visual design
released under CC0 1.0). Low-zoom land and water outlines include
<a href="https://www.naturalearthdata.com" target="_blank" rel="noopener">Natural Earth</a> data (public domain).
The map file is offered under ODbL 1.0, and nothing in this app&rsquo;s terms limits the rights that licence gives
you in it.</p>
{copy_offer}
<p>The plaques drawn on the map are not OpenStreetMap data: they come from OpenPlaques (below). Walk descriptions,
notes and the app itself are London Uncovered&rsquo;s own.</p>
<details><summary>Open Database License (ODbL) 1.0, full text</summary>
<pre>{esc(read(os.path.join(ROOT, "scripts", "ios", "licences", "ODbL-1.0.txt")))}</pre></details>"""
    write(os.path.join(APP, "licences.html"), f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Map data and open-source licences — London Uncovered</title>
<style>body{{font:15px/1.5 -apple-system,system-ui,sans-serif;margin:0;padding:max(16px,env(safe-area-inset-top)) 16px 32px;color:#14202B}}
pre{{white-space:pre-wrap;font-size:12px;background:#F2F4F7;padding:12px;border-radius:8px}}h2{{font-size:17px;margin-top:28px}}
summary{{font-weight:600;padding:8px 0;color:#1456A0}}code{{font-size:13px}}
a{{color:#1456A0}}</style></head><body>
<p><a href="index.html">← Back to the app</a></p>
<h1>Map data and open-source licences</h1>
{map_data}
<h2 id="photos">Plaque photos</h2>
<p>Each plaque photo is credited on its card (tap <b>Credit</b> under the photo) and all of them are listed on the
<a href="photo-credits.html">photo credits</a> page, with the photographer, the licence and the source.</p>
<h2>Plaque data</h2>
<p>Plaque data: <a href="https://openplaques.org">OpenPlaques</a>, released under the
Open Data Commons Public Domain Dedication and License (PDDL) 1.0. No credit is required; we give it anyway.</p>
<h2>Software</h2>
<p>The map is drawn with Leaflet and protomaps-leaflet, whose notices follow with those of the other software in this app.</p>
{body}
</body></html>
""")

    # ── checks ───────────────────────────────────────────────────────────────
    # Every route stop must resolve in the catalogue the app actually ships.
    walk_check = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "validate_walks.py"),
                                 "--data", os.path.join(APP, "data")], capture_output=True, text=True)
    if walk_check.returncode != 0:
        fail("route-stop validation of the bundled data:\n" + walk_check.stdout)
    walk_summary = walk_check.stdout.strip().splitlines()[-1]

    problems, files, total = [], 0, 0
    for dirpath, _, names in os.walk(WWW):
        for n in names:
            p = os.path.join(dirpath, n)
            files += 1
            total += os.path.getsize(p)
            if "/vendor/" in p:
                continue
            # Markup, styles and data must not name any forbidden host. JS keeps
            # inactive web config as text (the Esri URL in config.js, GoatCounter
            # in analytics.js), so for JS only remote script loads are checked;
            # what the app actually loads at run time is checked by the smoke
            # driver ("no remote resources loaded").
            if n in ("photo-credits.json", "photo-credits.html"):
                # Credits name each photo's source page (outbound links, opened in
                # Safari); no image host may appear.
                hosts = [h for h in FORBIDDEN if h != "geograph.org.uk"] + ["s0.geograph.org.uk", "upload.wikimedia.org"]
            elif n.endswith((".html", ".css", ".json")):
                hosts = FORBIDDEN
            elif n.endswith(".js"):
                hosts = ["unpkg.com"]
            else:
                continue
            text = read(p)
            for host in hosts:
                if host in text:
                    problems.append(f"{os.path.relpath(p, WWW)} mentions {host}")
    resolved = os.path.join(ROOT, "ios", "App", "App.xcodeproj", "project.xcworkspace", "xcshareddata",
                            "swiftpm", "Package.resolved")
    if os.path.exists(resolved):
        pins = {p["identity"]: p["state"].get("version") for p in json.load(open(resolved))["pins"]}
        if pins.get("ion-ios-geolocation") not in (None, ION_GEO_VERSION):
            problems.append(f"licences.html names ion-ios-geolocation {ION_GEO_VERSION}, "
                            f"Package.resolved pins {pins['ion-ios-geolocation']}")
    if not with_smoke and os.path.exists(os.path.join(APP, "js", "ios-smoke.js")):
        problems.append("release bundle contains the smoke driver")
    if problems:
        fail("; ".join(problems))

    if not public_url:
        print("build_www: WARNING scripts/ios/basemap.lock.json public_copy_url is not set: this bundle is for the "
              "owner's own devices, not for TestFlight testers or the App Store (docs/ios-rights.md §15)")
    digest = hashlib.sha256(read(os.path.join(APP, "data", "plaques.geojson")).encode()).hexdigest()[:12]
    print(f"build_www: OK  {files} files, {total / 1e6:.2f} MB  base=/{BASE}/  "
          f"plaques={len(geo['features'])} photos_bundled={len(photo_credits)} ({photo_bytes / 1e6:.1f} MB) "
          f"no_photo={stripped} geojson_sha256={digest}  "
          f"smoke_driver={'yes' if with_smoke else 'no'}  basemap={lock['file']} sha256={lock['sha256'][:12]}  "
          f"[{walk_summary}]  "
          + " ".join(f"{k}@{v}" for k, v in versions.items()))


if __name__ == "__main__":
    main("--with-smoke" in sys.argv[1:])
