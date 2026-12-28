#!/usr/bin/env python3
"""
Release gate: inspect a built app (App.app or .xcarchive) before it is uploaded.

    python3 scripts/ios/release_check.py <App.app | X.xcarchive> [--online]

FAIL   a technical defect in the build: fix before going on.
OWNER  something only the owner can supply (public map copy, contact details,
       distribution signing). The build must not be submitted while one is open.
--online also asks whether the public pages and the map copy answer (HTTP HEAD).

Exit: 0 ready · 1 technical failure · 3 only owner items open.
Read-only; nothing is uploaded.
"""

import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import generate_info_pages as info  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "scripts", "ios"))
import photo_gate  # noqa: E402

DEBUG_MARKERS = ("LUBlockNetworkVia", "LUNetProbe", "LUProgressDump", "LULocationLog", "LULocationFault")
SECRETS = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|AIza[0-9A-Za-z_-]{35}|sk-[A-Za-z0-9_-]{20,}")
DEV = re.compile(rb"https?://(?:localhost|127\.0\.0\.1|10\.\d|192\.168)")
# Apple's required-reason API symbols outside UserDefaults (which the manifest declares).
REASON = ("NSFileCreationDate", "NSFileModificationDate", "NSURLContentModificationDateKey", "NSURLCreationDateKey",
          "systemUptime", "mach_absolute_time", "NSFileSystemFreeSize", "NSURLVolumeAvailableCapacity",
          "activeInputModes", "_stat$", "_fstat$", "_getattrlist", "_statfs", "_fstatfs")
results = []


def report(kind, name, ok, detail=""):
    results.append((kind, ok))
    print(f"{'ok   ' if ok else kind:5} {name}{'  ' + str(detail) if detail else ''}")


def cmd(*a):
    return subprocess.run(a, capture_output=True, text=True).stdout


def main():
    path = os.path.abspath(sys.argv[1])
    app = os.path.join(path, "Products", "Applications", "App.app") if path.endswith(".xcarchive") else path
    plist = plistlib.load(open(os.path.join(app, "Info.plist"), "rb"))
    pub = os.path.join(app, "public", "blueplaques")
    cfg = json.load(open(os.path.join(ROOT, "capacitor.config.json")))
    print(f"{plist['CFBundleIdentifier']}  {plist['CFBundleShortVersionString']} ({plist['CFBundleVersion']})  "
          f"min iOS {plist['MinimumOSVersion']}  SDK {plist.get('DTSDKName')}  Xcode {plist.get('DTXcode')}")

    report("FAIL", "bundle identifier unchanged", plist["CFBundleIdentifier"] == cfg["appId"], plist["CFBundleIdentifier"])
    report("FAIL", "built with the iOS 26 SDK or later", int(re.sub(r"\D", "", plist["DTSDKName"].split(".")[0])) >= 26, plist["DTSDKName"])
    report("FAIL", "display name and icon", bool(plist.get("CFBundleDisplayName")) and "CFBundleIcons" in plist, plist.get("CFBundleDisplayName"))
    report("FAIL", "location and photo-add wording present", all(plist.get(k) for k in (
        "NSLocationWhenInUseUsageDescription", "NSPhotoLibraryAddUsageDescription")))
    report("FAIL", "no background modes, tracking or ATS exceptions",
           not {"UIBackgroundModes", "NSUserTrackingUsageDescription", "NSAppTransportSecurity"} & set(plist))
    report("FAIL", "export compliance: ITSAppUsesNonExemptEncryption = NO", plist.get("ITSAppUsesNonExemptEncryption") is False)
    report("FAIL", "web inspector off (CAPACITOR_DEBUG empty)", not plist.get("CAPACITOR_DEBUG"))
    report("FAIL", "no server.url", "url" not in json.load(open(os.path.join(app, "capacitor.config.json"))).get("server", {}))
    pm = plistlib.load(open(os.path.join(app, "PrivacyInfo.xcprivacy"), "rb"))
    report("FAIL", "privacy manifest: no tracking, nothing collected, UserDefaults CA92.1",
           pm["NSPrivacyTracking"] is False and not pm["NSPrivacyCollectedDataTypes"]
           and pm["NSPrivacyAccessedAPITypes"] == [{"NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryUserDefaults",
                                                    "NSPrivacyAccessedAPITypeReasons": ["CA92.1"]}])

    binaries = [os.path.join(app, "App")]
    fw = os.path.join(app, "Frameworks")
    for f in sorted(os.listdir(fw)) if os.path.isdir(fw) else []:
        binaries.append(os.path.join(fw, f, f[:-10]) if f.endswith(".framework") else os.path.join(fw, f))
    debug, reasons = [], []
    for b in binaries:
        text = cmd("strings", "-a", b)
        symbols = cmd("nm", "-u", b) + "\n" + text
        debug += [m for m in DEBUG_MARKERS if m in text]
        reasons += [f"{os.path.basename(b)}:{r}" for r in REASON if re.search(r, symbols, re.M)]
    report("FAIL", f"no debug hooks in {len(binaries)} binaries", not debug, debug or "")
    report("FAIL", "no undeclared required-reason API", not reasons, reasons or "")
    print("      architectures " + cmd("lipo", "-archs", binaries[0]).strip()
          + "; frameworks " + ", ".join(os.path.basename(b) for b in binaries[1:]))

    hits, files, size = [], 0, 0
    for d, _, names in os.walk(app):
        for n in names:
            p = os.path.join(d, n)
            files += 1
            size += os.path.getsize(p)
            if n.endswith((".js", ".html", ".json", ".css", ".plist", ".txt")):
                data = open(p, "rb").read()
                hits += [f"{os.path.relpath(p, app)}: {m.group(0)[:40]!r}" for rx in (SECRETS, DEV) for m in rx.finditer(data)]
            if n in ("ios-smoke.js", ".DS_Store", ".env") or re.search(r" \d+\.", n):
                hits.append(os.path.relpath(p, app))
    report("FAIL", "no secrets, development addresses or stray files", not hits, hits[:5] or "")

    lock = json.load(open(os.path.join(ROOT, "scripts", "ios", "basemap.lock.json")))
    digest = hashlib.sha256(open(os.path.join(pub, "basemap", "london.pmtiles"), "rb").read()).hexdigest()
    report("FAIL", "offline map is the pinned file", digest == lock["sha256"], digest[:12])
    photos = photo_gate.approved()
    shipped = photo_gate.count_photos(app)
    report("FAIL", f"plaque photos: {len(photos)} approved, {shipped} in the app", shipped == len(photos))
    bad = photo_gate.problems(app, photos)
    report("FAIL", "no unapproved photograph, photo host or photo field anywhere in the app", not bad, bad[:5] or "")
    tiles = [os.path.relpath(os.path.join(d, n), app) for d, _, names in os.walk(app) for n in names
             if n.endswith((".js", ".html", ".json", ".css")) and re.search(
                 rb"tile\.openstreetmap\.org|arcgisonline|cartocdn", open(os.path.join(d, n), "rb").read())]
    report("FAIL", "no tile server address in the app", not tiles, tiles or "")
    pages = ("privacy.html", "support.html", "licences.html") + (("photo-credits.html",) if photos else ())
    # iCloud leaves "blueplaques 2" beside generated folders; Xcode would copy it into the app.
    extra = sorted(set(os.listdir(os.path.join(app, "public"))) - {"blueplaques", "index.html", "cordova.js", "cordova_plugins.js"})
    report("FAIL", "only the generated bundle under public/", not extra, extra or "")
    report("FAIL", "privacy, support and licence pages bundled", all(os.path.exists(os.path.join(pub, p)) for p in pages))
    stale = [k for k, v in info.app_pages().items() if open(os.path.join(pub, k), encoding="utf-8").read() != v]
    report("FAIL", "bundled privacy and support pages are current", not stale, stale or "")
    print(f"      {files} files, {size / 1e6:.1f} MB uncompressed")

    report("OWNER", "developer name and contact email set (scripts/info_pages.json)", not info.missing(), info.missing() or "")
    url = lock.get("public_copy_url")
    report("OWNER", "public copy of the map file named (ODbL 4.6)", bool(url), url or "basemap.lock.json public_copy_url unset")
    sign = subprocess.run(["codesign", "-dvv", app], capture_output=True, text=True).stderr
    report("OWNER", "signed for distribution", "Apple Distribution" in sign or "iPhone Distribution" in sign,
           "; ".join(re.findall(r"Authority=(Apple [^\n:]*|iPhone [^\n:]*)", sign)) or "unsigned")
    if "--online" in sys.argv:
        for u in [info.SITE + p for p in ("privacy/", "support/", "attribution/")] + ([url] if url else []):
            try:
                code = urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=15).status
            except Exception as e:  # noqa: BLE001 - reported, not hidden
                code = getattr(e, "code", e)
            report("OWNER", f"public address answers: {u}", code == 200, code)

    fails = sum(1 for k, ok in results if k == "FAIL" and not ok)
    owner = sum(1 for k, ok in results if k == "OWNER" and not ok)
    print(f"\nRELEASE CHECK {'FAIL' if fails else 'READY' if not owner else 'TECHNICAL PASS, OWNER ITEMS OPEN'}: "
          f"{sum(ok for _, ok in results)} ok, {fails} fail, {owner} owner")
    return 1 if fails else 3 if owner else 0


if __name__ == "__main__":
    sys.exit(main())
