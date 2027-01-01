#!/usr/bin/env python3
"""
Plaque cards without photos and the walk route overview in the installed
Release app (simulator), plus a scan of the built app itself.

    caffeinate -dis python3 tests/ios/walk_route_tests.py <evidence-dir>
        [--reuse-apps] [--keep-devices] [--skip-offline] [--skip-layout]
        [--skip-update] [--old-commit f5beac0]

  1. Build (as tests/ios/offline_map.py): release bundle, cap sync, Release app
     for the simulator, UI tests, test-only network block, OCR helper.
  2. BUNDLE: scripts/ios/photo_gate.py over the whole App.app: no photograph,
     photo host or photo field.
  3. OFFLINE, new simulator, clean install, web view network blocked before
     main() (refusing proxy + lsof): NP1 plaque cards from search, a map marker
     and walk stops show their text and actions with no image and no credit
     line; WR1 walk route overview; WR2 what each of the walks tells a visitor.
  4. LAYOUT: iPhone SE (3rd generation) at Dynamic Type accessibility-large,
     WR2 again there.
  5. UPDATE: offline_map.update_pass over the previous Release build
     (--old-commit): two finds saved, this build installed over it, finds kept.
Exit 0 PASS · 1 FAIL · 2 BLOCKED.
"""

import datetime
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402
import offline_map as om  # noqa: E402

run, stamp, BUNDLE_ID = dt.run, dt.stamp, dt.BUNDLE_ID
APP = om.APP
sys.path.insert(0, os.path.join(ROOT, "scripts", "ios"))
import photo_gate  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import generate_seo_pages as gen  # noqa: E402


def bundle_check(rep):
    """No photograph anywhere in the built app."""
    approved = photo_gate.approved()
    shipped, bad = photo_gate.count_photos(APP), photo_gate.problems(APP, approved)
    geo = json.load(open(os.path.join(APP, "public", "blueplaques", "data", "plaques.geojson")))
    rep.check("bundle", "the photo allowlist is empty and the app holds no plaque photo", not approved and shipped == 0,
              f"{len(approved)} approved, {shipped} photo files")
    rep.check("bundle", "no photograph, photo host or photo field anywhere in App.app", not bad, f"{bad[:5]}")
    rep.check("bundle", "all 1,001 plaques are in the app", len({f["properties"]["id"] for f in geo["features"]}) == 1001)
    return {"approved": len(approved), "photo_files": shipped, "problems": bad}


# ── expectations ─────────────────────────────────────────────────────────────

def expectations():
    pub = os.path.join(ROOT, "www", "blueplaques")
    geo = json.load(open(os.path.join(pub, "data", "plaques.geojson")))
    walks = json.load(open(os.path.join(pub, "data", "walks.json")))["walks"]
    by = {str(f["properties"]["id"]): f["properties"] for f in geo["features"]}

    def case(key, pid):
        p = by[pid]
        return {"key": key, "id": pid, "title": p["title"], "query": p["title"].lower(), "address": p["address"]}

    # On a walk; on no walk; iconic; and the one plaque that never had a photo.
    source = json.load(open(os.path.join(ROOT, "data", "plaques.geojson")))["features"]
    bare = next(str(f["properties"]["id"]) for f in source if not f["properties"].get("photo"))
    cases = [case("oscar-wilde", "287"), case("barbara-pym", "75918"), case("freddie-mercury", "41802"), case("never-had-one", bare)]
    stops = lambda w: [{"id": str(s["id"]), "title": by[str(s["id"])]["title"], "address": by[str(s["id"])]["address"]}
                       for s in w["stops"]]

    def facts(w):
        n = len(w["stops"])
        e = gen.walk_estimate(sum(s.get("legMetres", 0) for s in w["stops"]), n)
        return [f"{n} plaques", gen.walk_distance(e), f"{e['minutes']} min walking", f"Allow {gen.duration(e['visit_minutes'])}"]
    walk = next(w for w in walks if w["slug"] == "chelsea-riverside")
    other = next(w for w in walks if w["slug"] == "mayfair-handel-to-hendrix")
    return {"cases": cases, "walk": {"slug": walk["slug"], "name": walk["name"], "stops": stops(walk)},
            "other": {"slug": other["slug"], "name": other["name"], "stops": stops(other)},
            "all": [{"name": w["name"], "facts": facts(w), "near": w["start"]["near"], "intro": w["intro"],
                     "start": w["start"]["at"], "finish": w["finish"]["at"], "stops": stops(w),
                     "practical": [w["start"]["travel"], w["finish"]["travel"], *w["goodToKnow"]]} for w in walks]}


# ── passes ───────────────────────────────────────────────────────────────────

def offline_pass(rep, out, expect, keep):
    o = os.path.join(out, "offline")
    os.makedirs(o, exist_ok=True)
    name, udid = om.new_device(rep, "routes")
    res = {}
    try:
        if not om.install(rep, udid, APP, "Release app (clean)"):
            return res
        run(["xcrun", "simctl", "privacy", udid, "reset", "location", BUNDLE_ID])
        proxy = dt.RefusingProxy()
        since = stamp()
        watch = dt.SocketWatch(udid)
        env = {"LU_ROUTE": json.dumps(expect), "LU_NETBLOCK_DYLIB": om.DYLIB,
               "LU_NETBLOCK_PROXY": f"127.0.0.1:{proxy.port}", "LU_NETBLOCK_PROBE": om.PROBE,
               "LU_NETBLOCK_PROBE_DELAY": "8"}
        rep.say(f"\n── NP1 plaque cards, offline from first launch ({stamp()}) ──")
        _, ui1, _ = om.uitest("testNP1CardsWithoutPhotos", udid, o, env, rep, "NP1")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        rep.say(f"\n── WR1 walk route overview, offline ({stamp()}) ──")
        om.uitest("testWR1WalkRoute", udid, o, env, rep, "WR1")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        rep.say(f"\n── WR2 every walk, offline ({stamp()}) ──")
        om.uitest("testWR2EveryWalk", udid, o, env, rep, "WR2")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        watch.stop()
        proxy.stop()
        nb = om.netblock_log(udid, since)
        open(os.path.join(o, "netblock-log.txt"), "w").write("\n".join(nb) + "\n")
        configured = [l for l in nb if "LU_NETBLOCK proxy=127.0.0.1" in l and "before-main=yes" in l]
        rep.check("network", "block set before main() on every launch", len(configured) >= 2, f"{len(configured)} log lines")
        hosts = sorted({re.sub(r"^CONNECT (\S+?):\d+.*$", r"\1", e["request"]) for e in proxy.log})
        json.dump({"port": proxy.port, "log": proxy.log}, open(os.path.join(o, "proxy-log.json"), "w"), indent=2)
        other = [h for h in hosts if h != "www.apple.com"]
        rep.check("network", "no request for photos or anything else (only the test's probe)", not other,
                  f"{len(proxy.log)} proxied connection(s), hosts {hosts}")
        app_s, webkit_s, _ = watch.classify()
        ext = [s for s in app_s + webkit_s if s["external"]]
        json.dump({"polls": watch.polls, "app": app_s, "webkit": webkit_s}, open(os.path.join(o, "sockets.json"), "w"), indent=2)
        rep.check("network", "no non-loopback socket from the app or WebKit", not ext,
                  f"{watch.polls} lsof polls; external {[s['socket'] for s in ext] or 'none'}")
        res["first_drawn_map_s"] = om.ui_metric(ui1, "first_drawn_map_s")
        rep.say(f"  first drawn map {res['first_drawn_map_s']} s")
    finally:
        om.drop(rep, name, udid, keep)
    return res


def layout_pass(rep, out, expect, keep, size="accessibility-large"):
    o = os.path.join(out, "layout")
    os.makedirs(o, exist_ok=True)
    # Create the small iPhone from its device type (no SE simulator needs to exist beforehand).
    _, _, runtime, _ = dt.find_device(dt.SIM_NAME)
    devtype = "com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation"
    if devtype not in run(["xcrun", "simctl", "list", "devicetypes"]).stdout:
        rep.check("layout", "iPhone SE (3rd generation) device type installed", False)
        return
    dev = f"LU-routes-SE-{datetime.datetime.now():%H%M%S}"
    udid = run(["xcrun", "simctl", "create", dev, devtype, runtime]).stdout.strip()
    try:
        rep.check("layout", f"{dev} booted", dt.boot(udid), udid)
        om.install(rep, udid, APP, "Release app", "layout")
        r = run(["xcrun", "simctl", "ui", udid, "content_size", size])
        got = run(["xcrun", "simctl", "ui", udid, "content_size"]).stdout.strip()
        rep.check("layout", f"Dynamic Type {size}", r.returncode == 0 and got == size, f"reads back {got}")
        om.uitest("testLY1Layout", udid, o, {"LU_ROUTE": json.dumps(expect), "LU_SHOT": "LY1-SE-AXL"},
                             rep, "LY1")
        om.uitest("testWR2EveryWalk", udid, o, {"LU_ROUTE": json.dumps(expect), "LU_SHOT": "WR2-SE-AXL"}, rep, "WR2-SE-AXL")
    finally:
        om.drop(rep, dev, udid, keep)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "walk-route-app"))
    keep, reuse = "--keep-devices" in sys.argv, "--reuse-apps" in sys.argv
    commit = sys.argv[sys.argv.index("--old-commit") + 1] if "--old-commit" in sys.argv else "f5beac0"
    os.makedirs(out, exist_ok=True)
    rep = dt.Report(out)
    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=ROOT).stdout.strip()
    rep.say(f"walk_route_tests Release  {stamp()} {time.strftime('%Z')}  commit {head}{'+dirty' if dirty else ''}")
    if run(["xcrun", "--find", "xcodebuild"]).returncode:
        rep.say("BLOCKED: no Xcode")
        rep.save()
        return 2
    if not om.build(rep, out, reuse):
        rep.save()
        return 1
    size = om.inspect_app(rep, out)
    result = {"size": size, "bundle": bundle_check(rep)}
    expect = expectations()
    json.dump(expect, open(os.path.join(out, "expectations.json"), "w"), indent=2, ensure_ascii=False)
    rep.say(f"expectations: {json.dumps(expect, ensure_ascii=False)[:600]}…")
    if "--skip-offline" not in sys.argv:
        result["offline"] = offline_pass(rep, out, expect, keep)
    if "--skip-layout" not in sys.argv:
        layout_pass(rep, out, expect, keep)
    if "--skip-update" not in sys.argv:
        om.update_pass(rep, out, commit, keep)
    json.dump(result, open(os.path.join(out, "result.json"), "w"), indent=2, ensure_ascii=False, default=str)
    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\nwalk_route_tests: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / "
            f"{len(failed)} fail / 0 skip")
    for c in failed:
        rep.say(f"  FAIL [{c['group']}] {c['name']}  {c.get('detail', '')}")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
