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
  * Plaque photos: only those named in scripts/ios/photos/allowlist.json, which
    is empty, so none. The catalogue ships without its `photo` source URLs, and
    scripts/ios/photo_gate.py checks the finished bundle for any photograph or
    photo host. With approved photos the build adds photos/<id>.webp,
    js/photos.js, css/photos.css and photo-credits.html.
  * The website's tile address is cut out of js/config.js, so the app holds no
    tile server to fall back to.
  * The static SEO pages are not bundled.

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
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import generate_info_pages as info_pages  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "scripts", "ios"))
import photo_gate  # noqa: E402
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
           no map tiles from a server &mdash; the street map is stored inside the app. It asks for your
           location only when you tap Near you, the locate button or &ldquo;Use my location to verify finds&rdquo;, and only while you are using it. Your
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
                 "A public download of this exact file has not been published yet.\n")
    return f"""london.pmtiles: offline street map of Greater London used by the Once Lived Here: London app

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


WEB_TILES = re.compile(r"^  url: 'https://tile\.openstreetmap\.org/[^']*',$", re.M)


def bundle_photos(geo):
    """Copy the allowlisted photos into the bundle and drop every photo URL from the catalogue.

    Returns {plaque id: credit}. With an empty allowlist nothing is written.
    """
    try:
        entries = photo_gate.approved()
    except ValueError as e:
        fail(str(e))
    titles = {}
    for ft in geo["features"]:
        ft["properties"].pop("photo", None)
        titles[str(ft["properties"]["id"])] = ft["properties"]["title"]
    credits = {}
    for pid, e in sorted(entries.items(), key=lambda kv: int(kv[0])):
        src = os.path.join(photo_gate.PHOTO_DIR, f"{pid}.webp")
        if pid not in titles:
            fail(f"allowlisted photo for unknown plaque {pid}")
        if not os.path.exists(src):
            fail(f"allowlisted photo missing: photos/{pid}.webp")
        if sha256(src) != e["sha256"]:
            fail(f"photos/{pid}.webp differs from the SHA-256 in the allowlist")
        copy(src, os.path.join(APP, "photos", f"{pid}.webp"))
        credits[pid] = {"creator": e["creator"], "creatorUrl": e.get("creator_url") or "", "title": e.get("title") or "",
                        "licence": e["licence"], "licenceUrl": e["licence_url"], "source": e["source_page"],
                        "host": e.get("host") or "", "edits": e["edits"], "notice": e.get("notice") or "", "size": e["size"]}
    if not credits:
        return credits
    write(os.path.join(APP, "js", "photos.js"),
          replace_once(read(os.path.join(SHELL, "photos.js")), "/*PHOTOS*/{}",
                       json.dumps(credits, ensure_ascii=False).replace("<", "\\u003c"), "photo credits"))
    copy(os.path.join(SHELL, "photos.css"), os.path.join(APP, "css", "photos.css"))

    def link(url, text):
        return f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(text)}</a>' if url else esc(text)
    rows = "".join(f'<li><b>{esc(titles[pid])}</b> (plaque {pid}): “{esc(c["title"] or "Photo")}” by '
                   f'{link(c["creatorUrl"], c["creator"])}, {link(c["licenceUrl"], c["licence"])}, '
                   f'{link(c["source"], "source")}. {esc(c["notice"])} {esc(c["edits"])}</li>' for pid, c in credits.items())
    write(os.path.join(APP, "photo-credits.html"), info_pages.app_page(
        "Photo credits", f"<p>Each plaque photo in this app is used under the licence shown beside it.</p>\n<ol>{rows}</ol>"))
    return credits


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

    # The website's tile address is no use to the app and must not be reachable from it.
    config = read(os.path.join(APP, "js", "config.js"))
    if len(WEB_TILES.findall(config)) != 1:
        fail("js/config.js: the website's tile URL line not found once")
    write(os.path.join(APP, "js", "config.js"), WEB_TILES.sub("  url: '',", config))

    # ── catalogue: no photo URLs; allowlisted photos only ────────────────────
    with open(os.path.join(ROOT, "data", "plaques.geojson"), encoding="utf-8") as f:
        geo = json.load(f)
    photo_credits = bundle_photos(geo)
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
    # The website warms up its tile server; the app has none.
    html = replace_once(html, '  <link rel="preconnect" href="https://tile.openstreetmap.org">\n', "", "tile preconnect")
    if photo_credits:
        html = replace_once(html, '<script type="module" src="js/app.js"></script>',
                            '<script src="js/photos.js"></script>\n<script type="module" src="js/app.js"></script>', "photos.js")
        html = replace_once(html, "</head>", '<link rel="stylesheet" href="css/photos.css">\n</head>', "photos.css")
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
    # Privacy policy, support and credits: bundled pages, readable offline
    # (App Review guidelines 5.1.1(i) and 1.5). The links go under the app's
    # privacy paragraph, in place of the website's own links when it has any.
    html = re.sub(r'\s*<p id="about-legal">.*?</p>', "", html, flags=re.S)
    html = replace_once(html, APP_PRIVACY, APP_PRIVACY + '\n        '
                        '<p id="about-legal"><a href="privacy.html">Privacy policy</a> · '
                        '<a href="support.html">Support</a> · <a href="licences.html">Credits and licences</a>'
                        + (' · <a href="photo-credits.html">Photo credits</a>' if photo_credits else "") + '</p>',
                        "About legal links")
    for name, page in info_pages.app_pages().items():
        write(os.path.join(APP, name), page)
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
notes and the app itself are Once Lived Here: London&rsquo;s own.</p>
<details><summary>Open Database License (ODbL) 1.0, full text</summary>
<pre>{esc(read(os.path.join(ROOT, "scripts", "ios", "licences", "ODbL-1.0.txt")))}</pre></details>"""
    photo_note = ('<h2 id="photos">Plaque photos</h2>\n<p>Every plaque photo is credited on its card and on the '
                  '<a href="photo-credits.html">photo credits</a> page.</p>\n' if photo_credits else "")
    write(os.path.join(APP, "licences.html"), f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Map data and open-source licences — Once Lived Here: London</title>
<style>body{{font:15px/1.5 -apple-system,system-ui,sans-serif;margin:0;padding:max(16px,env(safe-area-inset-top)) 16px 32px;color:#14202B}}
pre{{white-space:pre-wrap;font-size:12px;background:#F2F4F7;padding:12px;border-radius:8px}}h2{{font-size:17px;margin-top:28px}}
summary{{font-weight:600;padding:8px 0;color:#1456A0}}code{{font-size:13px}}
a{{color:#1456A0}}</style></head><body>
<p><a href="index.html">← Back to the app</a></p>
<h1>Map data and open-source licences</h1>
{map_data}
{photo_note}<h2>Plaque data</h2>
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
            # GoatCounter's address in analytics.js (switched off by LU_ENV), so
            # that host is checked at run time by the smoke driver ("no remote
            # resources loaded") instead.
            if n in ("photo-credits.html", "photos.js"):
                continue                     # source-page links; photo_gate checks these exist only with approved photos
            if n.endswith((".html", ".css", ".json", ".geojson")):
                hosts = FORBIDDEN
            elif n.endswith(".js"):
                hosts = [h for h in FORBIDDEN if h != "gc.zgo.at"]
            else:
                continue
            text = read(p)
            for host in hosts:
                if host in text:
                    problems.append(f"{os.path.relpath(p, WWW)} mentions {host}")
    problems += photo_gate.problems(APP, photo_gate.approved())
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
              "owner's own devices, not for TestFlight testers or the App Store")
    for problem in info_pages.missing():
        print(f"build_www: WARNING scripts/info_pages.json {problem} is not set: do not submit this bundle to the "
              "App Store")
    digest = hashlib.sha256(read(os.path.join(APP, "data", "plaques.geojson")).encode()).hexdigest()[:12]
    print(f"build_www: OK  {files} files, {total / 1e6:.2f} MB  base=/{BASE}/  "
          f"plaques={len(geo['features'])} photos_bundled={len(photo_credits)} geojson_sha256={digest}  "
          f"smoke_driver={'yes' if with_smoke else 'no'}  basemap={lock['file']} sha256={lock['sha256'][:12]}  "
          f"[{walk_summary}]  "
          + " ".join(f"{k}@{v}" for k, v in versions.items()))


if __name__ == "__main__":
    main("--with-smoke" in sys.argv[1:])
