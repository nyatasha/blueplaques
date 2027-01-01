#!/usr/bin/env python3
"""
Release review: one person's first walk in the installed app, end to end.

    python3 tests/ios/release_flow.py <evidence-dir> [--debug] [--keep-device] [--reuse-apps]

Builds the app in the chosen configuration (default **Release**, the one that
ships: no Debug test hooks are compiled in, so nothing here relies on them) for
the simulator, installs it on a **new** simulator device (clean container),
resets location permission and puts the simulated position on the fixture
walk's first stop. Then XCUITest (tests/ios/xcuitest/LUUITests/LUReleaseFlowTests.swift)
makes the taps a person would make:

  R1  launch → search → plaque (no position: "Mark as seen" only) → walk stop by
      stop → Plaque details → "Use my location to verify finds" → iOS alert →
      Allow → "Collect this discovery" (inside the verify radius) → the Iconic
      card shows the XP the rules give → stop 2 (outside the radius) offers
      only "Mark as seen" → My London totals → app terminated.
  --  the runner reads the durable store straight from the app container
      (UserDefaults plist, key CapacitorStorage.londonUncovered:v0) while the
      app is not running: the find is there, verified.
  R2  relaunch → My London totals unchanged → plaque "Found · verified".
  R6  (runs before R3) share picture → iOS share sheet → Save Image → the photo
      permission → still running; the backup link is a public https address;
      sharing a link opens the share sheet.
  R3  Wikipedia opens in Safari and Directions in Apple Maps; the app keeps its place.
  R4  About tells the app's privacy facts, licences list every shipped notice,
      the privacy policy and support pages open offline,
      and the app stays portrait when the phone turns.
  R5  position moved to Cupertino: Near you lists plaques in km, says how far
      they are, and the map keeps its plaques (no empty screen).

During R1 and R2 an lsof watch (device_tests.SocketWatch) records every
non-loopback socket of the app and its WebKit processes; it is stopped before
R3, because Safari's own WebKit processes would be indistinguishable.

Expected values come from the bundled data (www/blueplaques/data) and the rules
in js/config.js (XP table, VERIFY_RADIUS_M), not from the test.

Exit: 0 PASS · 1 FAIL · 2 BLOCKED (tooling missing).
"""

import datetime
import json
import math
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402

ROOT, BUNDLE_ID, run, stamp = dt.ROOT, dt.BUNDLE_ID, dt.run, dt.stamp
# Own UI-test build folder, so this can be built while device_tests/location_tests use theirs.
dt.UIT_DERIVED = os.path.join(dt.DD, "LondonUncovered-uitests-release")
WALK = "chelsea-riverside"
DURABLE_KEY = "CapacitorStorage.londonUncovered:v0"
FAR = (37.3349, -122.0090)                # Apple Park, Cupertino: where App Review may be
HOOK_STRINGS = ("LUBlockNetworkVia", "LULocationLog", "LULocationFault", "LUProgressDump", "LUProgressCollect",
                "LUNetProbe", "LU_NET ", "LU_LOC ")


def haversine(a, b):                      # same formula as js/geo.js distanceMetres
    r = 6371008.8
    p1, p2 = math.radians(a[1]), math.radians(b[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[0] - a[0]) / 2) ** 2
    return 2 * r * math.asin(min(1, math.sqrt(h)))


def rules():
    src = open(os.path.join(ROOT, "www", "blueplaques", "js", "config.js"), encoding="utf-8").read()
    radius = int(re.search(r"VERIFY_RADIUS_M\s*=\s*(\d+)", src).group(1))
    block = re.search(r"export const XP = \{(.*?)\};", src, re.S).group(1)
    xp = {k: int(v) for k, v in re.findall(r"(\w+):\s*(\d+)", block)}
    return radius, xp


def expectations():
    data = os.path.join(ROOT, "www", "blueplaques", "data")
    feats = json.load(open(os.path.join(data, "plaques.geojson"), encoding="utf-8"))["features"]
    by = {str(f["properties"]["id"]): f for f in feats}
    walk = next(w for w in json.load(open(os.path.join(data, "walks.json"), encoding="utf-8"))["walks"]
                if w["slug"] == WALK)
    ids = [str(s["id"]) for s in walk["stops"]]
    radius, xp = rules()

    def stop(i):
        p = by[i]["properties"]
        return {"id": i, "title": p["title"], "address": p["address"], "query": p["title"].lower()}

    first, second = by[ids[0]], by[ids[1]]
    fame = first["properties"].get("fame") or 0
    base = xp["iconic"] if fame >= 3 else xp["famous"] if fame >= 2 else xp["standard"]
    lng, lat = first["geometry"]["coordinates"]
    return {
        "first": stop(ids[0]), "second": stop(ids[1]),
        "secondMetres": round(haversine(first["geometry"]["coordinates"], second["geometry"]["coordinates"])),
        "walkName": walk["name"], "walkStops": len(ids),
        "xp": base + xp["verified"], "count": 1, "radius": radius,
    }, (lat, lng), fame


def read_durable(udid):
    path = run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "data"]).stdout.strip()
    plist = os.path.join(path, "Library", "Preferences", f"{BUNDLE_ID}.plist")
    if not os.path.exists(plist):
        return None, plist, path
    raw = run(["plutil", "-convert", "json", "-o", "-", plist]).stdout
    try:
        value = json.loads(raw).get(DURABLE_KEY)
        return (json.loads(value) if value else None), plist, path
    except ValueError:
        return None, plist, path


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "release-flow"))
    config = "Debug" if "--debug" in sys.argv else "Release"
    keep, reuse = "--keep-device" in sys.argv, "--reuse-apps" in sys.argv
    os.makedirs(out, exist_ok=True)
    rep = dt.Report(out)
    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=ROOT).stdout.strip()
    rep.say(f"release_flow {config}  {stamp()} {time.strftime('%Z')}  commit {head}{'+dirty' if dirty else ''}  root {ROOT}")
    if run(["xcrun", "--find", "xcodebuild"]).returncode or run(["xcrun", "simctl", "help"]).returncode:
        rep.say("BLOCKED: no Xcode/simctl")
        rep.save()
        return 2
    rep.say(f"xcode: {' '.join(run(['xcodebuild', '-version']).stdout.split())}")
    cfg = json.load(open(os.path.join(ROOT, "capacitor.config.json")))
    listening = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"]).stdout
    busy = [p for p in dt.DEV_PORTS if re.search(rf":{p} \(LISTEN\)", listening)]
    if not rep.check("setup", "no dev server, no server.url", "url" not in cfg.get("server", {}) and not busy,
                     f"ports busy {busy}"):
        rep.save()
        return 1
    base = dt.find_device(dt.SIM_NAME)
    if not base:
        rep.say(f"BLOCKED: no simulator named {dt.SIM_NAME}")
        rep.save()
        return 2

    derived = os.path.join(dt.DD, f"LondonUncovered-{config.lower()}-sim")
    app_path = os.path.join(derived, f"Build/Products/{config}-iphonesimulator/App.app")
    if not (reuse and os.path.isdir(app_path)):
        b = run([sys.executable, os.path.join(ROOT, "scripts", "ios", "build_www.py")])
        rep.say(b.stdout.strip())
        if not rep.check("build", "build_www (release bundle, no smoke driver)", b.returncode == 0, b.stderr.strip()[-300:]):
            rep.save()
            return 1
        sync = run(["bash", "-c", 'export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh" >/dev/null; nvm use >/dev/null; '
                    'npx cap sync ios'], cwd=ROOT)
        open(os.path.join(out, "cap-sync.log"), "w").write(sync.stdout + sync.stderr)
        if not rep.check("build", "cap sync ios", sync.returncode == 0, "cap-sync.log"):
            rep.save()
            return 1
        shutil.rmtree(derived, ignore_errors=True)
        ab = run(["xcodebuild", "-project", os.path.join(ROOT, "ios/App/App.xcodeproj"), "-scheme", "App",
                  "-configuration", config, "-destination", "generic/platform=iOS Simulator",
                  "-derivedDataPath", derived, "build"], timeout=1800)
        open(os.path.join(out, "xcodebuild-app.log"), "w").write(ab.stdout + ab.stderr)
        if not rep.check("build", f"app ({config}, simulator, clean DerivedData)", ab.returncode == 0, "xcodebuild-app.log"):
            rep.save()
            return 1
    ub = run(["xcodebuild", "build-for-testing", "-project", dt.UIT_PROJECT, "-scheme", "LUUITests",
              "-destination", "generic/platform=iOS Simulator", "-derivedDataPath", dt.UIT_DERIVED], timeout=1800)
    open(os.path.join(out, "xcodebuild-uitests.log"), "w").write(ub.stdout + ub.stderr)
    if not rep.check("build", "UI tests (build-for-testing)", ub.returncode == 0, "xcodebuild-uitests.log"):
        rep.save()
        return 1

    # What was installed: the configuration's own markers.
    info = json.loads(run(["plutil", "-convert", "json", "-o", "-", os.path.join(app_path, "Info.plist")]).stdout)
    binary = run(["strings", "-a", os.path.join(app_path, "App")]).stdout
    hooks = sorted({h.strip() for h in HOOK_STRINGS if h in binary})
    bundled_cfg = json.load(open(os.path.join(app_path, "capacitor.config.json")))
    if config == "Release":
        rep.check("app", "Release: CAPACITOR_DEBUG empty (web inspector off)", info.get("CAPACITOR_DEBUG", "") == "",
                  repr(info.get("CAPACITOR_DEBUG")))
        rep.check("app", "Release: no Debug test hooks in the binary", not hooks, ", ".join(hooks) or "0 of "
                  f"{len(HOOK_STRINGS)} hook strings")
    rep.check("app", "no server.url in the bundled config", "url" not in bundled_cfg.get("server", {}),
              json.dumps(bundled_cfg.get("server")))
    rep.check("app", "no UIBackgroundModes", "UIBackgroundModes" not in info)
    rep.check("app", "iPhone only (the only device family tested)", info.get("UIDeviceFamily") == [1],
              str(info.get("UIDeviceFamily")))
    rep.check("app", "portrait only (the only layout tested)",
              info.get("UISupportedInterfaceOrientations") == ["UIInterfaceOrientationPortrait"],
              str(info.get("UISupportedInterfaceOrientations")))
    rep.say(f"  installed: {app_path}  CFBundleVersion {info.get('CFBundleVersion')}  "
            f"CFBundleShortVersionString {info.get('CFBundleShortVersionString')}  UIDeviceFamily {info.get('UIDeviceFamily')}")

    expect, (lat, lng), fame = expectations()
    json.dump(expect, open(os.path.join(out, "expectations.json"), "w"), indent=2, ensure_ascii=False)
    rep.say(f"expectations (bundle + js/config.js): stop 1 {expect['first']['id']} {expect['first']['title']} fame {fame} "
            f"→ verified find {expect['xp']} XP; stop 2 {expect['second']['title']} {expect['secondMetres']} m "
            f"(radius {expect['radius']} m); position {lat},{lng}")
    if not rep.check("setup", "stop 2 is outside the verify radius (precondition)", expect["secondMetres"] > expect["radius"],
                     f"{expect['secondMetres']} m > {expect['radius']} m"):
        rep.save()
        return 1

    _, _, runtime, devtype = base
    name = f"LU-release-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    r = run(["xcrun", "simctl", "create", name, devtype, runtime])
    udid = r.stdout.strip()
    if not rep.check("device", f"new simulator {name}", r.returncode == 0 and udid, udid or r.stderr.strip()):
        rep.save()
        return 1
    try:
        rep.check("device", "booted", dt.boot(udid))
        installed = False
        for attempt in range(3):
            if run(["xcrun", "simctl", "install", udid, app_path]).returncode == 0:
                installed = True
                break
            time.sleep(5)
        if not rep.check("device", f"clean install of the {config} app", installed, app_path):
            rep.save()
            return 1
        path, files = dt.container_listing(udid)
        rep.check("device", "container empty before first launch",
                  all(f.startswith(".com.apple.mobile_container_manager") for f, _ in files), f"{len(files)} file(s)")
        run(["xcrun", "simctl", "privacy", udid, "reset", "location", BUNDLE_ID])
        loc = run(["xcrun", "simctl", "location", udid, "set", f"{lat},{lng}"])
        rep.check("device", "simulated position = stop 1", loc.returncode == 0, f"{lat},{lng} {loc.stderr.strip()}")

        env = {"LU_RELEASE": json.dumps(expect)}
        watch = dt.SocketWatch(udid)
        rep.say(f"\n── R1 first walk and discovery ({stamp()}) ──")
        dt.run_uitest("testR1FirstWalkAndDiscovery", udid, out, env, rep, "R1")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        time.sleep(2)
        rep.say(f"\n── durable store after terminate ({stamp()}) ──")
        rec, plist, _ = read_durable(udid)
        json.dump(rec, open(os.path.join(out, "durable-after-R1.json"), "w"), indent=2)
        entry = ((rec or {}).get("save") or {}).get("collected", {}).get(expect["first"]["id"])
        rep.check("store", "UserDefaults holds the find, verified", bool(entry) and entry.get("verified") is True,
                  f"{plist.split('/data/')[-1]} → {json.dumps(entry)}")
        rep.check("store", "exactly one find stored", len(((rec or {}).get("save") or {}).get("collected", {})) == 1,
                  f"ids {list(((rec or {}).get('save') or {}).get('collected', {}).keys())}")
        rep.say(f"\n── R2 relaunch ({stamp()}) ──")
        dt.run_uitest("testR2RelaunchProgress", udid, out, env, rep, "R2")
        rec2, _, _ = read_durable(udid)
        json.dump(rec2, open(os.path.join(out, "durable-after-R2.json"), "w"), indent=2)
        rep.check("store", "relaunch did not re-save or change the find",
                  (rec2 or {}).get("save", {}).get("collected") == (rec or {}).get("save", {}).get("collected"),
                  f"rev {(rec or {}).get('rev')} → {(rec2 or {}).get('rev')}")
        rep.say(f"\n── R6 sharing and saving ({stamp()}) ──")
        dt.run_uitest("testR6ShareSaveBackup", udid, out, env, rep, "R6")
        watch.stop()
        app_s, webkit_s, _ = watch.classify()
        ext = [s for s in app_s + webkit_s if s["external"]]
        json.dump({"polls": watch.polls, "watched": watch.watched, "app": app_s, "webkit": webkit_s},
                  open(os.path.join(out, "sockets-R1-R2.json"), "w"), indent=2)
        rep.check("network", "R1+R2+R6: no non-loopback socket from the app or its WebKit processes", not ext,
                  f"{watch.polls} lsof polls, {len(watch.watched)} processes watched, external: "
                  f"{[s['socket'] for s in ext] or 'none'}")

        rep.say(f"\n── R3 outbound links ({stamp()}) ──")
        dt.run_uitest("testR3OutboundLinks", udid, out, env, rep, "R3")
        rep.say(f"\n── R4 About, licences, orientation ({stamp()}) ──")
        dt.run_uitest("testR4AboutLicencesOrientation", udid, out, env, rep, "R4")
        loc = run(["xcrun", "simctl", "location", udid, "set", f"{FAR[0]},{FAR[1]}"])
        rep.check("device", "simulated position moved far from London (App Review)", loc.returncode == 0,
                  f"{FAR[0]},{FAR[1]} {loc.stderr.strip()}")
        rep.say(f"\n── R5 far from London ({stamp()}) ──")
        dt.run_uitest("testR5FarAway", udid, out, env, rep, "R5")
    finally:
        if keep:
            rep.say(f"kept device {name} {udid}")
        else:
            run(["xcrun", "simctl", "shutdown", udid])
            d = run(["xcrun", "simctl", "delete", udid])
            rep.say(f"deleted device {name}: {'ok' if d.returncode == 0 else d.stderr.strip()}")

    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\nrelease_flow {config}: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / "
            f"{len(failed)} fail / 0 skip")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
