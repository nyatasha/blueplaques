#!/usr/bin/env python3
"""
Session 4: progress on the installed iOS app (simulator), with real taps.

    # Xcode 26.3 at /Applications/Xcode.app (xcode-selected); else set DEVELOPER_DIR
    python3 tests/ios/progress_tests.py <evidence-dir> [--old-commit 6a05bac] [--keep-devices]

What it does, in order:

  0. Website reference: tests/ios/web_progress.py makes the website's real
     backup link from the Session 1 fixture through its own UI, and records
     the website's results for first discovery, import and repeat import.
  1. Builds the current app twice (Debug, simulator) with build numbers 2 and
     3, the UI tests, and the app as it was at --old-commit (build 1, before
     the durable store) from a git worktree outside iCloud.
  2. Device A, new simulator device (empty container), build 2:
       P1 first discovery + a burst of taps, app killed at once
       P2 relaunch: the find is there once; the sheet offers no second collect;
          a duplicate collect through the app's own path changes nothing
       P3 paste the website's link → confirm → expected totals
       P4 paste it again → unchanged totals
       P5 malformed pastes → refused, profile and stores unchanged
       E  localStorage deleted while the app is closed (what iOS may do under
          storage pressure) → relaunch → progress restored from Preferences
       U  build 3 installed over build 2, no uninstall → relaunch → unchanged
  3. Device B, new simulator device, the old build (localStorage only):
       seed two finds with real taps → install build 2 over it → relaunch:
       progress migrated into Preferences → relaunch → install build 3 over
       it → relaunch: unchanged.

Numbers on the device come from the Debug progress hook
(ios/App/App/SceneDelegate.swift TestProgressHook): `__lu.snapshot()` after
every change, written to Library/Caches/LUTest/progress.jsonl in the app
container. Both stores are also read straight from the container: the
UserDefaults plist (Preferences) and WebKit's localStorage SQLite file.

Exit: 0 PASS · 1 FAIL · 2 BLOCKED (tooling missing).
"""

import datetime
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402

HOME = os.path.expanduser("~")
DD = os.path.join(HOME, "Library/Developer/Xcode/DerivedData")
# One build folder for the current tree (builds 2 and 3 differ only in their
# build number), and the finished apps copied aside. Three full build folders
# filled the disk in the first attempt.
CUR_DERIVED = os.path.join(DD, "LondonUncovered-s4")
OLD_DERIVED = os.path.join(DD, "LondonUncovered-s4-old")
APPS = os.path.join(DD, "LondonUncovered-s4-apps")
BUNDLE_ID = dt.BUNDLE_ID
STORE_KEY = "londonUncovered:v0"
PREFS_KEY = f"CapacitorStorage.{STORE_KEY}"
FIXTURE = json.load(open(os.path.join(HERE, "fixtures", "progress-v1.json")))
FIRST = {"query": "freddie mercury", "title": "Freddie Mercury", "id": "41802"}
SEED = [FIRST, {"query": "george eliot", "title": "George Eliot", "id": "63"}]
RAPID_TAPS = 6
COMPARE = ("ids", "count", "total", "xp", "level", "verified", "iconic", "famous", "achievements", "quests")


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def sh_node(cmd, cwd):
    return run(["bash", "-c", 'export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh" >/dev/null; nvm use >/dev/null; ' + cmd],
               cwd=cwd)


# ── builds ──────────────────────────────────────────────────────────────────

def build_app(rep, src_root, build_no, derived, log, dest, keep_as):
    r = run(["xcodebuild", "-project", os.path.join(src_root, "ios/App/App.xcodeproj"), "-scheme", "App",
             "-configuration", "Debug", "-destination", dest, "-derivedDataPath", derived,
             f"CURRENT_PROJECT_VERSION={build_no}", "build"], timeout=1800)
    open(log, "w").write(r.stdout + r.stderr)
    app = os.path.join(derived, "Build/Products/Debug-iphonesimulator/App.app")
    ok = r.returncode == 0 and os.path.isdir(app)
    ver = plistlib.load(open(os.path.join(app, "Info.plist"), "rb")) if ok else {}
    rep.check("build", f"app build {build_no} from {os.path.relpath(src_root, ROOT) if src_root.startswith(ROOT) else src_root}",
              ok and ver.get("CFBundleVersion") == str(build_no),
              f"CFBundleVersion {ver.get('CFBundleVersion')} CFBundleShortVersionString {ver.get('CFBundleShortVersionString')}; "
              f"log {os.path.relpath(log, ROOT)}")
    if not ok:
        return None
    os.makedirs(APPS, exist_ok=True)
    kept = os.path.join(APPS, keep_as)
    shutil.rmtree(kept, ignore_errors=True)
    shutil.copytree(app, kept, symlinks=True)
    return kept


def build_old(rep, commit, out, dest):
    """The app as it was at `commit`, built from a worktree outside iCloud."""
    wt = os.path.join(tempfile.gettempdir(), f"lu-old-{commit}")
    run(["git", "worktree", "remove", "--force", wt], cwd=ROOT)
    shutil.rmtree(wt, ignore_errors=True)
    r = run(["git", "worktree", "add", "--detach", wt, commit], cwd=ROOT)
    if not rep.check("build", f"worktree at {commit}", r.returncode == 0, wt + " " + r.stderr.strip()[:200]):
        return None, wt
    has_durable = os.path.exists(os.path.join(wt, "scripts/ios/shell/durable-store.js"))
    rep.check("build", "old build has no durable store (localStorage only)", not has_durable, commit)
    shutil.copytree(os.path.join(ROOT, "node_modules"), os.path.join(wt, "node_modules"), symlinks=True)
    b = run([sys.executable, os.path.join(wt, "scripts/ios/build_www.py")], cwd=wt)
    s = sh_node("npx cap sync ios", wt)
    open(os.path.join(out, "old-build-www-sync.log"), "w").write(b.stdout + b.stderr + s.stdout + s.stderr)
    if not rep.check("build", "old bundle + cap sync", b.returncode == 0 and s.returncode == 0, "old-build-www-sync.log"):
        return None, wt
    app = build_app(rep, wt, 1, OLD_DERIVED, os.path.join(out, "xcodebuild-old.log"), dest, "App-b1-old.app")
    # The app is copied aside; its build folder and the worktree are not needed again.
    shutil.rmtree(OLD_DERIVED, ignore_errors=True)
    run(["git", "worktree", "remove", "--force", wt], cwd=ROOT)
    return app, wt


# ── reading the device ──────────────────────────────────────────────────────

def container(udid):
    return run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "data"]).stdout.strip()


def appinfo_build(udid):
    r = run(["xcrun", "simctl", "appinfo", udid, BUNDLE_ID])
    m = re.search(r'CFBundleVersion = "?([^";\n]+)"?;', r.stdout)
    return m.group(1) if m else None


def progress_rows(udid):
    path = os.path.join(container(udid), "Library/Caches/LUTest/progress.jsonl")
    rows = []
    if os.path.exists(path):
        for line in open(path):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def launches(rows):
    """Rows grouped per app launch, in order."""
    out = []
    for r in rows:
        if r.get("event") == "launch" or not out or out[-1]["id"] != r["launch"]:
            out.append({"id": r["launch"], "launch": r if r.get("event") == "launch" else None, "rows": []})
        if r.get("event") != "launch":
            out[-1]["rows"].append(r)
    return out


def states(launch):
    return [r["data"] for r in launch["rows"] if r.get("event") == "state" and isinstance(r.get("data"), dict)]


def read_prefs(udid):
    """The Preferences record, read from the UserDefaults plist in the container."""
    path = os.path.join(container(udid), "Library/Preferences", f"{BUNDLE_ID}.plist")
    if not os.path.exists(path):
        return None, path
    try:
        data = plistlib.load(open(path, "rb"))
    except Exception as e:
        return {"error": str(e)}, path
    raw = data.get(PREFS_KEY)
    return (json.loads(raw) if raw else None), path


def read_local(udid):
    """WebKit's localStorage for the app, from its SQLite file (copied with its WAL)."""
    root = os.path.join(container(udid), "Library/WebKit")
    found = {}
    for dirpath, _, names in os.walk(root):
        for n in names:
            if n.endswith(".sqlite3") and "LocalStorage" in dirpath:
                tmp = tempfile.mkdtemp(prefix="lu-ls-")
                for extra in ("", "-wal", "-shm"):
                    if os.path.exists(os.path.join(dirpath, n + extra)):
                        shutil.copy(os.path.join(dirpath, n + extra), os.path.join(tmp, n + extra))
                try:
                    db = sqlite3.connect(os.path.join(tmp, n))
                    for key, value in db.execute("SELECT key, value FROM ItemTable"):
                        if isinstance(value, bytes):
                            value = value.decode("utf-16-le", "replace")
                        found[key] = value
                    db.close()
                except sqlite3.Error as e:
                    found["_error"] = str(e)
                shutil.rmtree(tmp, ignore_errors=True)
                found["_file"] = os.path.relpath(os.path.join(dirpath, n), container(udid))
    return found


def ids_of(save):
    return sorted((save or {}).get("collected", {}).keys(), key=lambda s: int(s) if s.isdigit() else 0)


def stores(rep, udid, out, label):
    time.sleep(2)            # let cfprefsd and WebKit write after the app stops
    prefs, ppath = read_prefs(udid)
    local = read_local(udid)
    lsave = json.loads(local[STORE_KEY]) if local.get(STORE_KEY) else None
    snap = {"label": label, "time": dt.stamp(), "prefs_plist": os.path.relpath(ppath, container(udid)),
            "prefs": prefs, "localStorage_file": local.get("_file"), "localStorage_rev": local.get(f"{STORE_KEY}:rev"),
            "localStorage": lsave}
    with open(os.path.join(out, f"stores-{label}.json"), "w") as f:
        json.dump(snap, f, indent=2, ensure_ascii=False)
    rep.say(f"  stores after {label}: Preferences rev {prefs.get('rev') if isinstance(prefs, dict) else None} "
            f"ids {ids_of(prefs.get('save')) if isinstance(prefs, dict) else None} · localStorage rev "
            f"{local.get(f'{STORE_KEY}:rev')} ids {ids_of(lsave)}  (stores-{label}.json)")
    return prefs, lsave, local.get(f"{STORE_KEY}:rev")


def evict_local(udid):
    root = os.path.join(container(udid), "Library/WebKit")
    gone = []
    for dirpath, dirnames, _ in os.walk(root):
        for d in list(dirnames):
            if d == "LocalStorage":
                p = os.path.join(dirpath, d)
                shutil.rmtree(p)
                gone.append(os.path.relpath(p, container(udid)))
                dirnames.remove(d)
    return gone


# ── comparisons ─────────────────────────────────────────────────────────────

def pick(s, keys=COMPARE):
    return {k: s.get(k) for k in keys}


def days(s):
    return {i: [e["collectedAt"][:10], e["verified"]] for i, e in s.get("collected", {}).items()}


def same(rep, group, name, actual, expected):
    ok = actual == expected
    rep.check(group, name, ok, f"expected {json.dumps(expected, sort_keys=True)}, actual {json.dumps(actual, sort_keys=True)}")
    return ok


# ── a step = one XCUITest launch ────────────────────────────────────────────

class Device:
    def __init__(self, rep, base, label, keep):
        self.rep, self.keep = rep, keep
        _, _, runtime, devtype = base
        name = f"LU-progress-{label}-{datetime.datetime.now():%H%M%S}"
        r = run(["xcrun", "simctl", "create", name, devtype, runtime])
        self.udid = r.stdout.strip()
        rep.check(label, f"new simulator device {name}", r.returncode == 0 and self.udid, self.udid or r.stderr)
        rep.check(label, "booted", dt.boot(self.udid))

    def install(self, app, group, what):
        for attempt in range(1, 4):
            r = run(["xcrun", "simctl", "install", self.udid, app])
            if r.returncode == 0:
                break
            time.sleep(8)
        build = appinfo_build(self.udid)
        self.rep.check(group, f"install {what}", r.returncode == 0, f"installed CFBundleVersion {build} (attempt {attempt})")
        return build

    def delete(self):
        if self.keep:
            self.rep.say(f"  kept device {self.udid}")
            return
        run(["xcrun", "simctl", "shutdown", self.udid])
        self.rep.say(f"  deleted device {self.udid} (exit {run(['xcrun', 'simctl', 'delete', self.udid]).returncode})")


def step(rep, dev, out, name, test, env, group):
    d = os.path.join(out, name)
    os.makedirs(d, exist_ok=True)
    rep.say(f"\n  ── {name}: {test} ──")
    before = len(launches(progress_rows(dev.udid)))
    ok, ui, shots = dt.run_uitest(test, dev.udid, d, env, rep, group)
    run(["xcrun", "simctl", "terminate", dev.udid, BUNDLE_ID])
    rows = progress_rows(dev.udid)
    with open(os.path.join(d, "progress.jsonl"), "w") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    ls = launches(rows)[before:]
    reads = [l for l in ui if l.startswith("LU_UI read")]
    return {"ok": ok, "ui": ui, "reads": reads, "launches": ls, "dir": d}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "progress-tests"))
    old_commit = sys.argv[sys.argv.index("--old-commit") + 1] if "--old-commit" in sys.argv else "6a05bac"
    if old_commit in args:
        args.remove(old_commit)
    keep = "--keep-devices" in sys.argv
    os.makedirs(out, exist_ok=True)
    rep = dt.Report(out)
    head = run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=ROOT).stdout.strip()
    rep.say(f"progress_tests  {dt.stamp()} {time.strftime('%Z')}  commit {head}{'+dirty' if dirty else ''}  old build {old_commit}")
    if run(["xcrun", "--find", "xcodebuild"]).returncode or run(["xcrun", "simctl", "help"]).returncode:
        rep.say("BLOCKED: no Xcode/simctl (set DEVELOPER_DIR)")
        rep.save()
        return 2
    rep.say(f"xcode: {' '.join(run(['xcodebuild', '-version']).stdout.split())}")
    free = shutil.disk_usage(HOME).free / 2**30
    rep.say(f"disk free: {free:.1f} GiB")
    if free < 12:
        rep.say("BLOCKED: under 12 GiB free (builds, two new simulator devices and evidence need about 8)")
        rep.save()
        return 2
    base = dt.find_device(dt.SIM_NAME)
    if not base:
        rep.say(f"BLOCKED: no simulator named {dt.SIM_NAME}")
        rep.save()
        return 2
    rep.say(f"device type/runtime from {dt.SIM_NAME}: {base[3]} {base[2]}")

    # ── 0. website reference ────────────────────────────────────────────────
    rep.say("\n── 0. website reference (headless Chrome) ──")
    w = run([sys.executable, os.path.join(HERE, "web_progress.py"), os.path.join(out, "web")], timeout=600)
    open(os.path.join(out, "web", "web-progress.log"), "w").write(w.stdout + w.stderr)
    for line in w.stdout.splitlines():
        rep.say("  web" + line[1:] if line.startswith("  ") else "  " + line)
    if not rep.check("web", "website reference run", w.returncode == 0, "web/web-progress.log"):
        rep.save()
        return 1
    ref = json.load(open(os.path.join(out, "web", "web-reference.json")))
    W = ref["steps"]
    link = ref["export"]["productionLink"]
    token = ref["export"]["token"]
    malformed = [
        {"input": "hello", "error": "That doesn't look like a London Uncovered backup link."},
        {"input": link[:-2], "error": "This link looks incomplete or damaged. Copy the whole link again and paste it here."},
        {"input": "lu1-", "error": "This link looks incomplete or damaged. Copy the whole link again and paste it here."},
        {"input": "https://nyatasha.github.io/blueplaques/", "error": "That doesn't look like a London Uncovered backup link."},
        {"input": "lu1-zzzzzz.g0m", "error": "None of the discoveries in this link are on this map."},
    ]
    pexp = {"first": FIRST, "seed": SEED, "link": link, "malformed": malformed, "rapidTaps": RAPID_TAPS}
    with open(os.path.join(out, "progress-expect.json"), "w") as f:
        json.dump({"ui": pexp, "web": {k: pick(v) for k, v in W.items() if isinstance(v, dict)}}, f, indent=2, ensure_ascii=False)
    env = {"LU_PROGRESS": json.dumps(pexp), "LU_PROGRESS_DUMP": "1"}

    # ── 1. builds ───────────────────────────────────────────────────────────
    rep.say("\n── 1. builds ──")
    b = run([sys.executable, os.path.join(ROOT, "scripts/ios/build_www.py")])
    rep.say("  " + b.stdout.strip())
    sync = sh_node("npx cap sync ios", ROOT)
    open(os.path.join(out, "cap-sync.log"), "w").write(sync.stdout + sync.stderr)
    if not rep.check("build", "bundle + cap sync (current tree)", b.returncode == 0 and sync.returncode == 0, "cap-sync.log"):
        rep.save()
        return 1
    if not dt.boot(base[1]):
        rep.say("FAIL: base simulator did not boot")
        return 1
    dest = f"platform=iOS Simulator,id={base[1]}"
    reuse = "--reuse-apps" in sys.argv and all(os.path.isdir(os.path.join(APPS, n))
                                               for n in ("App-b1-old.app", "App-b2.app", "App-b3.app"))
    if reuse:
        # Only for iterating on the UI tests: the apps from the previous run, unchanged.
        app2, app3 = os.path.join(APPS, "App-b2.app"), os.path.join(APPS, "App-b3.app")
        rep.check("build", "reusing apps from the previous run (--reuse-apps)", True, APPS)
    else:
        app2 = build_app(rep, ROOT, 2, CUR_DERIVED, os.path.join(out, "xcodebuild-b2.log"), dest, "App-b2.app")
        app3 = build_app(rep, ROOT, 3, CUR_DERIVED, os.path.join(out, "xcodebuild-b3.log"), dest, "App-b3.app")
    ub = run(["xcodebuild", "build-for-testing", "-project", dt.UIT_PROJECT, "-scheme", "LUUITests",
              "-destination", dest, "-derivedDataPath", dt.UIT_DERIVED], timeout=1200)
    open(os.path.join(out, "xcodebuild-uitests.log"), "w").write(ub.stdout + ub.stderr)
    rep.check("build", "UI tests (build-for-testing)", ub.returncode == 0, "xcodebuild-uitests.log")
    if reuse:
        old_app, wt = os.path.join(APPS, "App-b1-old.app"), os.path.join(tempfile.gettempdir(), f"lu-old-{old_commit}")
    else:
        old_app, wt = build_old(rep, old_commit, out, dest)
    if not (app2 and app3 and ub.returncode == 0):
        rep.save()
        return 1

    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else "AB"
    if only in args:
        args.remove(only)

    # ── 2. device A ─────────────────────────────────────────────────────────
    g = "A"
    rep.say("\n── 2. device A: first discovery, rapid taps, relaunch, import, malformed, eviction, update ──")
    A = Device(rep, base, "A", keep) if "A" in only else None
    try:
      if A:
        rep.check(g, "app not on the new device", BUNDLE_ID not in run(["xcrun", "simctl", "listapps", A.udid]).stdout)
        A.install(app2, g, "build 2 (fresh)")

        s = step(rep, A, out, "A1-first-discovery-rapid-taps", "testP1FirstDiscoveryRapidTaps", env, g)
        st = states(s["launches"][-1]) if s["launches"] else []
        rep.check(g, "P1 hook recorded the launch", bool(st), f"{len(st)} state change(s)")
        first_change = next((x for x in st if x["snap"]["count"] > 0), None)
        counts = [x["snap"]["count"] for x in st]
        rep.check(g, "P1 count went 0 → 1 once, never 2", counts and counts[0] == 0 and max(counts) == 1, f"counts seen {counts}")
        if first_change:
            same(rep, g, "P1 first discovery = website (ids/xp/achievements/quests…)", pick(first_change["snap"]), pick(W["B1_first"]))
        prefs, lsave, lrev = stores(rep, A.udid, s["dir"], "A1-after-kill")
        rep.check(g, "P1 Preferences holds the find after the kill", isinstance(prefs, dict) and ids_of(prefs.get("save")) == [FIRST["id"]],
                  f"rev {prefs.get('rev') if isinstance(prefs, dict) else None}")
        rep.say(f"  localStorage after the kill: ids {ids_of(lsave)} rev {lrev} (informational: WebKit may not have flushed)")

        s = step(rep, A, out, "A2-relaunch-duplicate", "testP2RelaunchDuplicate", {**env, "LU_PROGRESS_COLLECT": FIRST["id"]}, g)
        st = states(s["launches"][-1]) if s["launches"] else []
        rows = s["launches"][-1]["rows"] if s["launches"] else []
        rep.check(g, "P2 duplicate collect attempted through the app", any(r.get("event") == "collect-attempt" for r in rows),
                  next((json.dumps(r) for r in rows if r.get("event") == "collect-attempt"), "none"))
        if st:
            rep.say(f"  P2 storage source at launch: {st[0]['storage'].get('source')}")
            same(rep, g, "P2 after relaunch = website first discovery", pick(st[0]["snap"]), pick(W["B1_first"]))
            same(rep, g, "P2 after duplicate collect + taps on Found: unchanged", pick(st[-1]["snap"]), pick(W["B1_first"]))
            same(rep, g, "P2 achievement dates unchanged across relaunch", st[-1]["snap"]["achievementDates"],
                 first_change["snap"]["achievementDates"] if first_change else None)
            rep.check(g, "P2 one state across the launch (nothing re-saved)",
                      len({json.dumps(x["snap"], sort_keys=True) for x in st}) == 1, f"{len(st)} rows")
        rep.check(g, "P2 My London shows 1 and 50 XP", any("count=1 xp=50" in r for r in s["reads"]), " | ".join(s["reads"]))
        dates_first = st[-1]["snap"]["achievementDates"] if st else {}

        s = step(rep, A, out, "A3-import-web-export", "testP3ImportWebExport", env, g)
        st = states(s["launches"][-1]) if s["launches"] else []
        if st:
            last = st[-1]["snap"]
            same(rep, g, "P3 after import = website after import", pick(last), pick(W["B2_import"]))
            same(rep, g, "P3 dates and verified flags = website", days(last), days(W["B2_import"]))
            same(rep, g, "P3 totals = Session 1 fixture (count/xp/level/verified/iconic/famous)",
                 [last["count"], last["xp"], last["level"], last["verified"], last["iconic"], last["famous"]],
                 [FIXTURE["expected"][k] for k in ("count", "xp", "level", "verified", "iconic", "famous")])
            same(rep, g, "P3 earlier achievement dates kept", {k: last["achievementDates"].get(k) for k in dates_first}, dates_first)
        rep.check(g, "P3 My London shows 4 and 155 XP", any("count=4 xp=155" in r for r in s["reads"]), " | ".join(s["reads"]))
        prefs3, lsave3, _ = stores(rep, A.udid, s["dir"], "A3-after-import")
        rep.check(g, "P3 Preferences holds the 4 finds", isinstance(prefs3, dict) and ids_of(prefs3.get("save")) == W["B2_import"]["ids"],
                  f"rev {prefs3.get('rev') if isinstance(prefs3, dict) else None}")
        after_import = st[-1]["snap"] if st else None

        s = step(rep, A, out, "A4-repeat-import", "testP4RepeatImport", env, g)
        st = states(s["launches"][-1]) if s["launches"] else []
        if st:
            same(rep, g, "P4 repeat import = website repeat", pick(st[-1]["snap"]), pick(W["B3_repeat"]))
            same(rep, g, "P4 repeat import changed nothing (full snapshot incl. dates)", st[-1]["snap"], after_import)
        rep.check(g, "P4 My London shows 4 and 155 XP", any("count=4 xp=155" in r for r in s["reads"]), " | ".join(s["reads"]))
        prefs4, _, _ = stores(rep, A.udid, s["dir"], "A4-after-repeat")

        s = step(rep, A, out, "A5-malformed", "testP5Malformed", env, g)
        st = states(s["launches"][-1]) if s["launches"] else []
        if st:
            rep.check(g, "P5 malformed pastes: snapshot never changed",
                      all(json.dumps(x["snap"], sort_keys=True) == json.dumps(after_import, sort_keys=True) for x in st),
                      f"{len(st)} state row(s) in this launch, all equal to the post-import profile")
        prefs5, _, _ = stores(rep, A.udid, s["dir"], "A5-after-malformed")
        rep.check(g, "P5 Preferences record unchanged (same revision and save)",
                  isinstance(prefs5, dict) and isinstance(prefs4, dict) and prefs5.get("rev") == prefs4.get("rev")
                  and prefs5.get("save") == prefs4.get("save"), f"rev {prefs4.get('rev') if isinstance(prefs4, dict) else None} → "
                  f"{prefs5.get('rev') if isinstance(prefs5, dict) else None}")

        gone = evict_local(A.udid)
        rep.check(g, "E localStorage deleted while the app is closed", bool(gone), ", ".join(gone))
        s = step(rep, A, out, "A6-after-localstorage-eviction", "testLaunchRead", {**env, "LU_SHOT": "a6"}, g)
        st = states(s["launches"][-1]) if s["launches"] else []
        if st:
            rep.check(g, "E launch used the durable copy", st[0]["storage"].get("source") == "durable", st[0]["storage"].get("source"))
            same(rep, g, "E progress after eviction = before (full snapshot)", st[-1]["snap"], after_import)
        _, lsave6, _ = stores(rep, A.udid, s["dir"], "A6-after-eviction")
        rep.check(g, "E localStorage rewritten from Preferences", ids_of(lsave6) == W["B2_import"]["ids"], f"ids {ids_of(lsave6)}")

        build = A.install(app3, g, "build 3 over build 2 (no uninstall)")
        rep.check(g, "U installed build is now 3", build == "3", f"CFBundleVersion {build}")
        s = step(rep, A, out, "A7-after-update-b3", "testLaunchRead", {**env, "LU_SHOT": "a7"}, g)
        lch = s["launches"][-1] if s["launches"] else None
        st = states(lch) if lch else []
        if st:
            rep.check(g, "U hook reports build 3", (lch["launch"] or {}).get("build") == "3", json.dumps(lch["launch"]))
            rep.check(g, "U launch used the durable copy", st[0]["storage"].get("source") == "durable", st[0]["storage"].get("source"))
            same(rep, g, "U progress after the update = before (full snapshot)", st[-1]["snap"], after_import)
        rep.check(g, "U My London shows 4 and 155 XP", any("count=4 xp=155" in r for r in s["reads"]), " | ".join(s["reads"]))
        stores(rep, A.udid, s["dir"], "A7-after-update")
    finally:
        if A:
            A.delete()

    # ── 3. device B: old build → new build ──────────────────────────────────
    g = "B"
    rep.say(f"\n── 3. device B: old build {old_commit} (localStorage only) → build 2 → build 3 ──")
    if "B" not in only:
        rep.say("  skipped (--only)")
    elif not old_app:
        rep.check(g, "old build available", False, "see build checks")
    else:
        B = Device(rep, base, "B", keep)
        try:
            B.install(old_app, g, f"old build 1 ({old_commit})")
            s = step(rep, B, out, "B1-old-build-seed", "testU1SeedFinds", env, g)
            rep.check(g, "old build: My London shows 2 and 75 XP", any("count=2 xp=75" in r for r in s["reads"]), " | ".join(s["reads"]))
            prefs, lsave, _ = stores(rep, B.udid, s["dir"], "B1-old-build")
            rep.check(g, "old build saved to localStorage only", ids_of(lsave) == ["63", "41802"] and prefs is None,
                      f"localStorage ids {ids_of(lsave)}, Preferences {prefs}")
            seed_expect = {"ids": ["63", "41802"], "count": 2, "xp": FIXTURE["expected"]["xpBreakdown"]["41802"]
                           + FIXTURE["expected"]["xpBreakdown"]["63"], "level": 1, "achievements": ["first_find", "icon_spotter"],
                           "quests": ["icon_hunter"]}

            build = B.install(app2, g, "build 2 over the old build (no uninstall)")
            rep.check(g, "installed build is now 2", build == "2", f"CFBundleVersion {build}")
            s = step(rep, B, out, "B2-after-update-b2", "testLaunchRead", {**env, "LU_SHOT": "b2"}, g)
            st = states(s["launches"][-1]) if s["launches"] else []
            if st:
                rep.check(g, "first launch of the new build migrated localStorage",
                          st[0]["storage"].get("source") == "local (first durable copy)", st[0]["storage"].get("source"))
                same(rep, g, "progress after update = old build's (ids/count/xp/level/achievements/quests)",
                     pick(st[-1]["snap"], seed_expect.keys()), seed_expect)
                same(rep, g, "collected entries kept byte for byte", st[-1]["snap"]["collected"],
                     {k: v for k, v in sorted(lsave["collected"].items())} if lsave else None)
            prefs, _, _ = stores(rep, B.udid, s["dir"], "B2-after-update")
            rep.check(g, "Preferences now holds the migrated save", isinstance(prefs, dict) and ids_of(prefs.get("save")) == ["63", "41802"],
                      f"rev {prefs.get('rev') if isinstance(prefs, dict) else None}")
            migrated = st[-1]["snap"] if st else None

            s = step(rep, B, out, "B3-relaunch-b2", "testLaunchRead", {**env, "LU_SHOT": "b3"}, g)
            st = states(s["launches"][-1]) if s["launches"] else []
            if st:
                rep.check(g, "second launch uses the durable copy", st[0]["storage"].get("source") == "durable", st[0]["storage"].get("source"))
                same(rep, g, "relaunch unchanged (full snapshot)", st[-1]["snap"], migrated)

            build = B.install(app3, g, "build 3 over build 2 (no uninstall)")
            rep.check(g, "installed build is now 3", build == "3", f"CFBundleVersion {build}")
            s = step(rep, B, out, "B4-after-update-b3", "testLaunchRead", {**env, "LU_SHOT": "b4"}, g)
            st = states(s["launches"][-1]) if s["launches"] else []
            if st:
                rep.check(g, "after update to 3: durable copy", st[0]["storage"].get("source") == "durable", st[0]["storage"].get("source"))
                same(rep, g, "after update to 3: unchanged (full snapshot)", st[-1]["snap"], migrated)
            rep.check(g, "My London shows 2 and 75 XP", any("count=2 xp=75" in r for r in s["reads"]), " | ".join(s["reads"]))
            stores(rep, B.udid, s["dir"], "B4-after-update")
        finally:
            B.delete()
    run(["git", "worktree", "remove", "--force", wt], cwd=ROOT)

    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\nprogress_tests: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / {len(failed)} fail / 0 skip")
    for c in failed:
        rep.say(f"  ✗ [{c['group']}] {c['name']}  {c['detail']}")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
