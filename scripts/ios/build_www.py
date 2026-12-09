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
    www/blueplaques/licences.html  open-source notices

What differs from the website, and why (docs/ios-rights.md §12–13):
  * Leaflet 1.9.4 and markercluster 1.5.3 come from node_modules (pinned in
    package-lock.json) instead of unpkg, so the app loads no remote code.
  * js/app-env.js sets LU_ENV: no basemap (D-1 open), no analytics (D-4).
  * js/durable-store.js mirrors the save to native Preferences (UserDefaults),
    because iOS may reclaim a web view's localStorage (js/storage.js).
  * js/native-location.js asks iOS for a foreground location through
    @capacitor/geolocation, only when Near you (or another location control)
    is tapped (decision-log #53).
  * js/text-size.js follows the iPhone's Dynamic Type text size (rem-based type
    scales; px spacing does not).
  * The bundled catalogue has no `photo` field: no photo is licence-cleared (D-3).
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
             "geograph.org.uk", "gc.zgo.at"]


APP_PRIVACY = """<h2>Privacy</h2>
        <p>This app makes no network requests of its own: no analytics, no advertising, no account,
           no map tiles and no photos. It asks for your location only when you tap Near you, the locate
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

    # ── catalogue: photo URLs removed (D-3) ──────────────────────────────────
    with open(os.path.join(ROOT, "data", "plaques.geojson"), encoding="utf-8") as f:
        geo = json.load(f)
    stripped = sum(1 for ft in geo["features"] if ft["properties"].pop("photo", None))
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
                        '<span id="map-credit">This version of the app shows no map tiles. '
                        '<a href="licences.html">Open-source licences</a>.</span>')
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
    ])
    write(os.path.join(APP, "licences.html"), f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Open-source licences — London Uncovered</title>
<style>body{{font:15px/1.5 -apple-system,system-ui,sans-serif;margin:0;padding:max(16px,env(safe-area-inset-top)) 16px 32px;color:#14202B}}
pre{{white-space:pre-wrap;font-size:12px;background:#F2F4F7;padding:12px;border-radius:8px}}h2{{font-size:17px;margin-top:28px}}
a{{color:#1456A0}}</style></head><body>
<p><a href="index.html">← Back to the app</a></p>
<h1>Open-source licences</h1>
<p>Plaque data: <a href="https://openplaques.org">OpenPlaques</a>, released under the
Open Data Commons Public Domain Dedication and License (PDDL) 1.0. No credit is required; we give it anyway.</p>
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
            if n.endswith((".html", ".css", ".json")):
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

    digest = hashlib.sha256(read(os.path.join(APP, "data", "plaques.geojson")).encode()).hexdigest()[:12]
    print(f"build_www: OK  {files} files, {total / 1e6:.2f} MB  base=/{BASE}/  "
          f"plaques={len(geo['features'])} photos_stripped={stripped} geojson_sha256={digest}  "
          f"smoke_driver={'yes' if with_smoke else 'no'}  [{walk_summary}]  "
          + " ".join(f"{k}@{v}" for k, v in versions.items()))


if __name__ == "__main__":
    main("--with-smoke" in sys.argv[1:])
