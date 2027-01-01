#!/usr/bin/env python3
"""
Following a walk in the installed Release app (simulator).

    caffeinate -dis python3 tests/ios/active_walk_tests.py <evidence-dir>
        [--reuse-apps] [--keep-devices] [--skip-layout]

  OFFLINE  new simulator, clean install, web view network blocked before main()
           (refusing proxy): AW1 follow, force quit, resume, end; the saved walk
           read from the app's own storage before and after; AW5 a damaged saved
           walk; then location refused and AW2, every walk and one finished.
  MAPS     network on: AW3 Directions hands over to Apple Maps and back.
           (A simulator result; a real iPhone is checked by a person.)
  LAYOUT   AW4 on iPhone SE (3rd generation) at normal size and at Dynamic Type
           accessibility-large.
Exit 0 PASS, 1 FAIL, 2 BLOCKED.
"""

import datetime
import json
import os
import plistlib
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402
import offline_map as om  # noqa: E402
import walk_route_tests as wr  # noqa: E402

run, stamp, BUNDLE_ID = dt.run, dt.stamp, dt.BUNDLE_ID
WALK_KEY = "CapacitorStorage.londonUncovered:walk:v1"
SAVE_KEY = "CapacitorStorage.londonUncovered:v0"


def stored(udid):
    """Both records as iOS has them on disk: the walk in progress and the finds."""
    home = run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "data"]).stdout.strip()
    path = os.path.join(home, "Library", "Preferences", f"{BUNDLE_ID}.plist")
    data = plistlib.loads(open(path, "rb").read()) if os.path.exists(path) else {}
    finds = ((json.loads(data.get(SAVE_KEY) or "{}").get("save")) or {}).get("collected", {})
    return data.get(WALK_KEY), finds, home


def settled(rep, udid, ready):
    """What the app last saved. iOS answers the app from memory and writes the file a little
    later, so wait up to 30 s for it. The UI test has already reopened the app and looked."""
    for waited in range(1, 31):
        time.sleep(1)
        walk, finds, home = stored(udid)
        if ready(walk):
            break
    rep.say(f"  settings file read after {waited} s")
    return walk, finds, home


def offline_pass(rep, out, expect, keep):
    o = os.path.join(out, "offline")
    os.makedirs(o, exist_ok=True)
    name, udid = om.new_device(rep, "follow")
    proxy = dt.RefusingProxy()
    try:
        if not om.install(rep, udid, om.APP, "Release app (clean)"):
            return
        run(["xcrun", "simctl", "privacy", udid, "reset", "location", BUNDLE_ID])
        env = {"LU_ROUTE": json.dumps(expect), "LU_NETBLOCK_DYLIB": om.DYLIB, "LU_NETBLOCK_PROXY": f"127.0.0.1:{proxy.port}",
               "LU_NETBLOCK_PROBE": om.PROBE, "LU_NETBLOCK_PROBE_DELAY": "8"}
        since = stamp()
        rep.say(f"\n── AW1 follow, force quit, resume, offline ({stamp()}) ──")
        om.uitest("testAW1FollowLeaveResume", udid, o, env, rep, "AW1")
        walk, finds, home = settled(rep, udid, lambda w: w == "")
        ids = [s["id"] for s in expect["other"]["stops"]]
        rep.check("storage", "End walk leaves no walk in progress", walk == "", repr(walk))
        rep.check("storage", "the two finds, neither verified, are stored", sorted(finds) == sorted([ids[0], ids[2]])
                  and not any(f.get("verified") for f in finds.values()), json.dumps(finds)[:300])

        rep.say(f"\n── AW5 a damaged saved walk ({stamp()}) ──")
        run(["xcrun", "simctl", "spawn", udid, "defaults", "write", f"{home}/Library/Preferences/{BUNDLE_ID}", WALK_KEY, "-string",
             '{"version":1,"walk":"mayfair-han'])
        rep.check("storage", "damaged value written", (stored(udid)[0] or "").endswith("mayfair-han"), repr(stored(udid)[0]))
        om.uitest("testAW5DamagedSave", udid, o, env, rep, "AW5")
        walk, after, _ = settled(rep, udid, lambda w: w == "")
        rep.check("storage", "the damaged value is gone and the finds are untouched", walk == "" and after == finds, repr(walk))

        rep.say(f"\n── AW2 every walk, location refused, offline ({stamp()}) ──")
        run(["xcrun", "simctl", "privacy", udid, "revoke", "location", BUNDLE_ID])
        # A walk page opens at the first stop still to find: this pass needs none found.
        run(["xcrun", "simctl", "uninstall", udid, BUNDLE_ID])
        om.install(rep, udid, om.APP, "Release app (clean, location refused)")
        run(["xcrun", "simctl", "privacy", udid, "revoke", "location", BUNDLE_ID])
        om.uitest("testAW2EveryWalk", udid, o, env, rep, "AW2")
        walk, finds, _ = settled(rep, udid, bool)
        last = expect["all"][-1]["stops"]
        rep.check("storage", "a finished walk's stops are stored once each, none verified", sorted(finds) == sorted(s["id"] for s in last)
                  and not any(f.get("verified") for f in finds.values()), sorted(finds))
        saved = json.loads(walk or "{}")
        rep.check("storage", "walking it again is stored by ids and nothing more",
                  set(saved) == {"version", "walk", "stop", "again"} and saved["stop"] == last[0]["id"], repr(walk))
        nb = om.netblock_log(udid, since)
        rep.check("network", "block set before main() on every launch",
                  len([l for l in nb if "LU_NETBLOCK proxy=127.0.0.1" in l and "before-main=yes" in l]) >= 4, f"{len(nb)} log lines")
        hosts = {re.sub(r"^CONNECT (\S+?):\d+.*$", r"\1", x["request"]) for x in proxy.log}
        rep.check("network", "no request from the app (only the test's probe)", not hosts - {"www.apple.com"}, sorted(hosts))
    finally:
        proxy.stop()
        om.drop(rep, name, udid, keep)


def maps_pass(rep, out, expect, keep):
    o = os.path.join(out, "maps")
    os.makedirs(o, exist_ok=True)
    name, udid = om.new_device(rep, "maps")
    try:
        run(["xcrun", "simctl", "location", udid, "set", "51.5090,-0.1480"])
        if om.install(rep, udid, om.APP, "Release app"):
            om.uitest("testAW3DirectionsAndBack", udid, o, {"LU_ROUTE": json.dumps(expect)}, rep, "AW3")
    finally:
        om.drop(rep, name, udid, keep)


def layout_pass(rep, out, expect, keep):
    o = os.path.join(out, "layout")
    os.makedirs(o, exist_ok=True)
    _, _, runtime, _ = dt.find_device(dt.SIM_NAME)
    dev = f"LU-follow-SE-{datetime.datetime.now():%H%M%S}"
    udid = run(["xcrun", "simctl", "create", dev, "com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation", runtime]).stdout.strip()
    try:
        rep.check("layout", f"{dev} booted", dt.boot(udid), udid)
        om.install(rep, udid, om.APP, "Release app", "layout")
        for tag, size in (("AW4-SE", "large"), ("AW4-SE-AXL", "accessibility-large")):
            run(["xcrun", "simctl", "ui", udid, "content_size", size])
            om.uitest("testAW4Layout", udid, o, {"LU_ROUTE": json.dumps(expect), "LU_SHOT": tag}, rep, tag)
            run(["xcrun", "simctl", "uninstall", udid, BUNDLE_ID])
            om.install(rep, udid, om.APP, "Release app (clean)", "layout")
    finally:
        om.drop(rep, dev, udid, keep)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "active-walk"))
    keep = "--keep-devices" in sys.argv
    os.makedirs(out, exist_ok=True)
    rep = dt.Report(out)
    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    rep.say(f"active_walk_tests Release  {stamp()}  commit {head}")
    if subprocess.run(["xcrun", "--find", "xcodebuild"], capture_output=True).returncode:
        rep.say("BLOCKED: no Xcode")
        rep.save()
        return 2
    if not om.build(rep, out, "--reuse-apps" in sys.argv):
        rep.save()
        return 1
    expect = wr.expectations()
    offline_pass(rep, out, expect, keep)
    maps_pass(rep, out, expect, keep)
    if "--skip-layout" not in sys.argv:
        layout_pass(rep, out, expect, keep)
    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\nactive_walk_tests: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / {len(failed)} fail / 0 skip")
    for c in failed:
        rep.say(f"  FAIL [{c['group']}] {c['name']}  {c.get('detail', '')}")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
