#!/usr/bin/env python3
"""
The app's privacy and support pages: their main claims match the code.

The website's privacy, support and credits pages are switched off in
scripts/info_pages.json. While they are, this checks that the pages, their
wording and every link to them are absent. Once they are switched on, it checks
that the committed copies match the generator, that their links resolve, that
About links them and that their claims match the code.

    python3 tests/info_pages.test.py
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import generate_info_pages as gen  # noqa: E402

passed, failed = 0, []


def read(*rel):
    with open(os.path.join(ROOT, *rel), encoding="utf-8") as f:
        return f.read()


def check(name, ok, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        failed.append(name)
        print(f"  FAIL {name} {detail}")


web, app = gen.web_pages(), gen.app_pages()
website_on = gen.config()["website_pages"]
for rel, text in web.items():
    check(f"{rel} is what the generator writes", os.path.exists(os.path.join(ROOT, rel)) and read(rel) == text,
          "run scripts/generate_info_pages.py")
    for href in re.findall(r'(?:href|src)="(\.\./[^"]*)"', text):
        target = os.path.normpath(os.path.join(ROOT, os.path.dirname(rel), href))
        check(f"{rel}: {href} exists", os.path.exists(target))
for name, text in {**web, **app}.items():
    check(f"{name}: no unfilled placeholder", not re.search(r"\{\w+\}|\bNone\b|TODO|example\.com", text))
    check(f"{name}: one h1", text.count("<h1>") == 1)
    check(f"{name}: no script but the app's text size", re.findall(r"<script[^>]*>", text)
          in ([], ['<script src="js/text-size.js">']))

index = read("index.html")
if website_on:
    check("website: all three pages are generated", set(web) == {f"{s}/index.html" for s in gen.WEBSITE_SLUGS}, sorted(web))
    for slug in gen.WEBSITE_SLUGS:
        check(f"About links {slug}/", f'href="{slug}/"' in index)
else:
    check("website pages off: the generator writes none", web == {}, sorted(web))
    check("website pages off: no website wording module", not os.path.exists(os.path.join(ROOT, "scripts", "info_pages_website.py")))
    check("website pages off: no website policy text in the app's source",
          not re.search(r"goatcounter|openstreetmap|unpkg", read("scripts", "generate_info_pages.py"), re.I))
    slugs = "|".join(gen.WEBSITE_SLUGS)
    # A relative or absolute link to one of the pages, or its public address written out.
    link = re.compile(rf"""(?:href|src|action)\s*=\s*["'](?:\.{{1,2}}/|/blueplaques/|/)*(?:{slugs})(?:/|["'#?])"""
                      rf"""|blueplaques/(?:{slugs})\b""")
    for sample in ('href="privacy/"', 'href="../support/"', "href='attribution/index.html'", "github.io/blueplaques/privacy"):
        check(f"website pages off: the link check recognises {sample}", bool(link.search(sample)))
    for slug in gen.WEBSITE_SLUGS:
        check(f"website pages off: no {slug}/", not os.path.exists(os.path.join(ROOT, slug)))
        check(f"website pages off: no {slug}.html", not os.path.exists(os.path.join(ROOT, f"{slug}.html")))
    served, linked = 0, []
    for top in ("index.html", "404.html", "manifest.json", "robots.txt", "sitemap.xml",
                "js", "css", "data", "plaques", "categories", "walks", "blue-plaques"):
        path = os.path.join(ROOT, top)
        for file in [path] if os.path.isfile(path) else [os.path.join(d, n) for d, _, names in os.walk(path) for n in names]:
            if file.endswith((".html", ".js", ".css", ".json", ".geojson", ".xml", ".txt")):
                served += 1
                with open(file, encoding="utf-8") as f:
                    if link.search(f.read()):
                        linked.append(os.path.relpath(file, ROOT))
    check("website pages off: nothing on the website links to them", served > 1000 and not linked, (served, linked[:5]))
    for name, text in app.items():
        check(f"{name}: no link to an unpublished website page", not link.search(text))

# The claims, against the code that makes them true.
env = read("scripts", "ios", "shell", "app-env.js")
check("app: no analytics", "analytics: false" in env and "no analytics" in app["privacy.html"])
check("app: map bundled", "basemap: 'pmtiles'" in env and "street map is stored inside the app" in app["privacy.html"])
shipped = json.loads(read("scripts", "ios", "photos", "allowlist.json"))["photos"]
claims = re.compile(r"plaque photos|photo sources|Photos in the iPhone app|Photo credits|the photos", re.I)
for name, text in {**web, **app}.items():
    check(f"{name}: speaks of plaque photos only if some are approved", bool(shipped) or not claims.search(text),
          str(claims.findall(text)[:3]))
check("app: public links", f"publicUrl: '{gen.SITE}'" in env)
check("verify radius", "VERIFY_RADIUS_M = 100;" in read("js", "config.js") and "within 100 metres" in app["privacy.html"])
if website_on:
    site = web["privacy/index.html"]
    services = {"goatcounter.com": "GoatCounter", "tile.openstreetmap.org": "OpenStreetMap", "unpkg.com": "unpkg"}
    code = index + read("js", "config.js") + read("js", "analytics.js")
    for host, name in services.items():
        check(f"website policy names {name}", (host in code) == (name in site))
    check("website policy names no former map provider", not re.search(r"Esri|CARTO|HERE,", site + web["attribution/index.html"]))
    # The site stopped loading plaque photos, so its policy must not list photo hosts as services that see a visit.
    check("website policy names no photo host", not re.search(r"Wikimedia|Flickr|Geograph", site))
plist = read("ios", "App", "App", "Info.plist")
check("Info.plist: photo-add wording", "NSPhotoLibraryAddUsageDescription" in plist)
check("Info.plist: no photo-read, tracking, camera or background use",
      not re.search(r"NSPhotoLibraryUsageDescription|NSUserTracking|NSCamera|UIBackgroundModes", plist))

print(f"INFO PAGES {'FAIL ' + str(len(failed)) if failed else 'PASS'} — {passed} checks")
sys.exit(bool(failed))
