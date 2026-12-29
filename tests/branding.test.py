#!/usr/bin/env python3
"""
The product's public name, and the identifiers a rename must never touch.

    python3 tests/branding.test.py

The product was called "London Uncovered" until 2026-12-28. The name people see
changed; the storage key, bundle id and backup format did not, because existing
collections and links depend on them. Plain Python 3, no dependencies.
"""

import html
import json
import os
import plistlib
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FULL = "Once Lived Here: London"
SHORT = "Once Lived Here"
SITE = "https://nyatasha.github.io/blueplaques/"
BUNDLE_ID = "io.github.nyatasha.londonuncovered"

failures = 0


def check(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {name}{'  ' + str(detail) if detail and not ok else ''}")


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


print("the public name")
home = read("index.html")
manifest = json.loads(read("manifest.json"))
config = json.loads(read("capacitor.config.json"))
with open(os.path.join(ROOT, "ios/App/App/Info.plist"), "rb") as f:
    plist = plistlib.load(f)
TITLE = f"{FULL} — Blue Plaques Map &amp; History Quest"
check("homepage title", re.findall(r"<title>(.*?)</title>", home) == [TITLE], re.findall(r"<title>(.*?)</title>", home))
check("homepage og:title matches it", re.search(rf'og:title"\s+content="{re.escape(TITLE)}"', home))
check("homepage twitter:title", re.search(rf'twitter:title"\s+content="{re.escape(FULL)} — Blue Plaques Map"', home))
check("homepage brand bar", f'<span class="brand-name">{FULL}</span>' in home)
check("homepage og:site_name", re.search(rf'og:site_name"\s+content="{FULL}"', home))
check("homepage structured data", f'"name": "{FULL}"' in home)
check("web app name when added to a Home Screen",
      f'apple-mobile-web-app-title" content="{SHORT}"' in home)
check("manifest names", (manifest["name"], manifest["short_name"]) == (FULL, SHORT), manifest)
check("generator site name", f'SITE_NAME = "{FULL}"' in read("scripts/generate_seo_pages.py"))
check("iOS display name", plist["CFBundleDisplayName"] == SHORT, plist["CFBundleDisplayName"])
check("Capacitor app name", config["appName"] == FULL, config["appName"])
check("permission texts that name the product use the new name",
      all(FULL in v for k, v in plist.items() if k.endswith("UsageDescription")))
suffix = re.search(r"replace\(/\\s\+—\\s\+(.+?)\$/", read("js/static-page.js"))
check("static pages trim the current name off shared titles", suffix and suffix[1] == FULL)
walk = html.unescape(read("walks/chelsea-riverside/index.html"))
check("static page title ends with the name", f" — {FULL}</title>" in walk)

print("identifiers that stay")
cfg_js, backup, storage = read("js/config.js"), read("js/backup.js"), read("js/storage.js")
check("localStorage and Preferences key", "STORAGE_KEY = 'londonUncovered:v0'" in cfg_js)
check("backup format lu1, #restore=", "PREFIX = 'lu1'" in backup and "HASH_KEY = 'restore'" in backup)
check("durable record format", "DURABLE_FORMAT = 'lu-durable-1'" in storage)
check("Capacitor app id", config["appId"] == BUNDLE_ID, config["appId"])
check("no hostname or scheme override (saved web data belongs to the origin)",
      not {"hostname", "iosScheme", "url"} & set(config.get("server", {})), config.get("server"))
project = read("ios/App/App.xcodeproj/project.pbxproj")
check("bundle id in every configuration",
      set(re.findall(r"PRODUCT_BUNDLE_IDENTIFIER = (.+?);", project)) == {BUNDLE_ID})
check("product name follows the target", set(re.findall(r"PRODUCT_NAME = (.+?);", project)) == {'"$(TARGET_NAME)"'})
check("Info.plist takes its id and executable from the project",
      (plist["CFBundleIdentifier"], plist["CFBundleExecutable"]) == ("$(PRODUCT_BUNDLE_IDENTIFIER)", "$(EXECUTABLE_NAME)"))
check("manifest start_url and scope", (manifest["start_url"], manifest["scope"]) == ("./", "./"))
check("homepage canonical", f'<link rel="canonical" href="{SITE}">' in home)

print("no old name left in public files")
# "uncovered" in lower case is an ordinary verb here ("of London uncovered").
OLD = re.compile(r"london[_.\-]?uncovered|London[\s_.\-]*Uncovered|LONDON UNCOVERED|\bUncovered\b")
IDENT = re.compile("|".join([
    r"londonUncovered:v0", re.escape(BUNDLE_ID),
    r"LondonUncovered-",               # test build folders
    r"london-uncovered-chrome-",       # test browser profiles
    r'"name": "london-uncovered"',     # private npm package name
    r"^London Uncovered v0\.md$",      # .gitignore: a private file's name
]))
tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True).stdout.split("\0")
left = []
for path in filter(None, tracked):
    if path == "tests/branding.test.py" or not os.path.isfile(os.path.join(ROOT, path)):
        continue
    try:
        text = read(path)
    except UnicodeDecodeError:
        continue                       # images
    left += [f"{path}:{n}" for n, line in enumerate(text.splitlines(), 1) if OLD.search(IDENT.sub("", line))]
check(f"{len(tracked) - 1} tracked files", len(tracked) > 1000 and not left, left[:10])

print(f"\nBRANDING {'PASS' if not failures else 'FAIL'}")
sys.exit(1 if failures else 0)
