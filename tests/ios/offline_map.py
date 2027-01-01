#!/usr/bin/env python3
"""
Session 7: the bundled street map in the installed Release app (simulator).

    python3 tests/ios/offline_map.py <evidence-dir> [--reuse-apps] [--keep-devices]
                                     [--skip-online] [--skip-update] [--only-update] [--old-commit 264b01e]

What it does, in order:

  1. Builds the Release app for the simulator (release bundle, cap sync, clean
     DerivedData), the UI tests, the test-only network block
     (tests/ios/netblock/LUNetBlock.m → a simulator dylib injected at launch,
     nothing compiled into the app) and the OCR helper (tests/ios/ocr.swift).
     Records the Release .app size, the map file inside it and the licence
     files shipped with it.
  2. OFFLINE, device A (new simulator, empty container): a loopback proxy that
     refuses and logs every connection is set on WebKit's default data store
     before the app's main() runs, so the web view has no route out from its
     first request. lsof watches the app and its WebKit processes for any
     socket off the loopback. M1 (first launch → overview → Walks › Chelsea
     Riverside › Oscar Wilde → stops → a marker → the outermost plaque → pan
     and pinch into new areas → Near you refused) then M2 (relaunch, location
     allowed, position in Hampstead, never opened) run there. A probe image
     load from the booted page shows the block was live. Memory of the app
     and WebKit processes is sampled throughout: the app must never hold the
     whole map file (control: a process that does hold it fails the check).
  3. Screens: tests/ios/basemap_check.py (pixels + Vision OCR) on every map
     screenshot; the Tite Street screen must read "Tite Street" ON THE MAP,
     above the sheet. Negative control: the map file is deleted from the
     installed app, the app relaunched (M3), and the same check must FAIL;
     the Session 6 grey screenshot must FAIL too.
  4. ONLINE, device B: the same M1 flow with a logging FORWARDING proxy (the
     web view can reach the internet through it), so every host the web view
     contacts is recorded by name, plus lsof. A probe loads to show the
     network was reachable; any other host is a finding.
  5. UPDATE, device C: the Session 6 Release build (--old-commit) is installed,
     two finds are saved with real taps, then this Release build is installed
     over it (no uninstall) and relaunched: the finds must still be there.

Exit: 0 PASS · 1 FAIL · 2 BLOCKED (tooling missing).
"""

import datetime
import json
import os
import pathlib
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402
import release_flow as rf  # noqa: E402
import basemap_check as bc  # noqa: E402

run, stamp, BUNDLE_ID = dt.run, dt.stamp, dt.BUNDLE_ID
dt.UIT_DERIVED = os.path.join(dt.DD, "LondonUncovered-uitests-release")
DERIVED = os.path.join(dt.DD, "LondonUncovered-release-sim")
APP = os.path.join(DERIVED, "Build/Products/Release-iphonesimulator/App.app")
OLD_DERIVED = os.path.join(dt.DD, "LondonUncovered-old-release-sim")
APPS = os.path.join(ROOT, "build", "offline-map-apps")
DYLIB = os.path.join(ROOT, "build", "netblock", "LUNetBlock.dylib")
PROBE = "https://www.apple.com/favicon.ico"
HAMPSTEAD = (51.5560, -0.1690)          # Keats Grove, NW3: not opened by M1
SEED = [{"query": "freddie mercury", "title": "Freddie Mercury", "id": "41802"},
        {"query": "george eliot", "title": "George Eliot", "id": "63"}]
SHIPPED_NOTICES = [                     # inside App.app/public/blueplaques/
    "basemap/london.pmtiles", "basemap/README.txt", "basemap/ODbL-1.0.txt", "licences.html",
    "vendor/protomaps-leaflet/LICENSE", "vendor/protomaps-leaflet/protomaps-leaflet.js", "vendor/leaflet/LICENSE",
]


def sh_node(cmd, cwd):
    return run(["bash", "-c", 'export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh" >/dev/null; nvm use >/dev/null; ' + cmd],
               cwd=cwd)


def du_bytes(path):
    total = 0
    for d, _, names in os.walk(path):
        for n in names:
            p = os.path.join(d, n)
            if not os.path.islink(p):
                total += os.path.getsize(p)
    return total


# ── a logging forwarding proxy (online pass) ─────────────────────────────────

class ForwardingProxy:
    """Loopback HTTP CONNECT / absolute-URI proxy that forwards and logs every host."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self.log = []
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        self.sock.settimeout(0.5)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _pipe(self, a, b):
        moved = 0
        socks = [a, b]
        while True:
            r, _, _ = select.select(socks, [], [], 30)
            if not r:
                return moved
            for s in r:
                data = s.recv(65536)
                if not data:
                    return moved
                (b if s is a else a).sendall(data)
                moved += len(data)

    def _handle(self, conn):
        entry = {"time": stamp()}
        up = None
        try:
            conn.settimeout(10)
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                head += chunk
            line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            entry["request"] = line
            method, target = (line.split(" ") + ["", ""])[:2]
            if method == "CONNECT":
                host, port = target.rsplit(":", 1)
                entry["host"] = host
                up = socket.create_connection((host, int(port)), timeout=10)
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                rest = head.split(b"\r\n\r\n", 1)[1]
                if rest:
                    up.sendall(rest)
            else:
                m = re.match(r"https?://([^/:]+)(?::(\d+))?(/.*)?$", target)
                if not m:
                    raise ValueError("not a proxy request")
                entry["host"] = m.group(1)
                up = socket.create_connection((m.group(1), int(m.group(2) or 80)), timeout=10)
                up.sendall(head.replace(target.encode(), (m.group(3) or "/").encode(), 1))
            conn.settimeout(None)
            up.settimeout(None)
            entry["bytes"] = self._pipe(conn, up)
        except Exception as e:  # noqa: BLE001 — logged, the connection is dropped
            entry["error"] = str(e)[:200]
        finally:
            self.log.append(entry)
            for s in (conn, up):
                try:
                    s and s.close()
                except OSError:
                    pass

    def stop(self):
        self._stop = True
        self.sock.close()


# ── memory sampler ───────────────────────────────────────────────────────────

MAP_MB = 56_543_794 / 2**20


def own_memory(pid):
    """What a process holds itself, from vmmap, in MB: its peak physical footprint
    (kept by the kernel, so no peak falls between samples) and how much of its
    mapped files is in memory. None when the process has gone."""
    try:
        text = run(["vmmap", "-summary", str(pid)], timeout=60).stdout
    except subprocess.TimeoutExpired:
        return None
    mb = lambda v: float(v[:-1]) * {"K": 1 / 1024, "M": 1, "G": 1024}[v[-1]]
    peak = re.search(r"^Physical footprint \(peak\):\s+([\d.]+[KMG])", text, re.M)
    mapped = re.search(r"^mapped file\s+[\d.]+[KMG]\s+([\d.]+[KMG])", text, re.M)
    return {"footprint_peak_mb": mb(peak[1]), "mapped_files_mb": mb(mapped[1]) if mapped else 0.0} if peak else None


def map_not_loaded(own):
    """The app reads the map in ranges. Loading the file whole adds 54 MB to its
    footprint (read) or to its mapped files (mapped), so each must stay under what
    it is without that (45-46 and 11 MB, Step 07C) plus half the file. RSS cannot
    show this: nearly all of it is iOS's shared libraries, and the same build has
    peaked at 187 and at 207 MB."""
    return bool(own) and own["footprint_peak_mb"] < 46 + MAP_MB / 2 and own["mapped_files_mb"] < 11 + MAP_MB / 2


def whole_map_cost():
    """Control: what loading the whole map file adds to a process, measured the same way."""
    code = ("import mmap,sys,time; f=open(sys.argv[1],'rb'); print('a',flush=True); sys.stdin.readline();"
            "d=f.read() if sys.argv[2]=='read' else mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ);"
            "n=sum(d[::4096]); print('b',flush=True); sys.stdin.readline()")
    path, cost = next(str(p) for p in pathlib.Path(APP).rglob("*.pmtiles")), {}
    for how in ("read", "mapped"):
        p = subprocess.Popen([sys.executable, "-c", code, path, how], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            p.stdout.readline()
            before = own_memory(p.pid)
            p.stdin.write("\n"); p.stdin.flush(); p.stdout.readline()
            after = own_memory(p.pid)
            cost[how] = {k: after[k] - before[k] for k in after}
        finally:
            p.kill()
            p.wait()
    return cost


class MemSampler:
    """RSS of the app and its WebKit processes on one simulator, every second;
    the app's own memory every ten."""

    def __init__(self, watch):
        self.watch, self.rows, self.own, self._stop = watch, [], [], False
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        due = 0
        while not self._stop:
            procs = self.watch._device_pids()
            mine = {pid: cmd for pid, cmd in procs.items() if "/App.app/App" in cmd or "WebKit" in cmd}
            if mine:
                out = run(["ps", "-o", "pid=,rss=", "-p", ",".join(map(str, mine))]).stdout.split("\n")
                t = stamp()
                for l in out:
                    parts = l.split()
                    if len(parts) == 2:
                        pid = int(parts[0])
                        exe = re.split(r"\s+-", mine[pid], 1)[0].rsplit("/", 1)[-1]
                        self.rows.append({"time": t, "pid": pid, "process": exe, "rss_kb": int(parts[1])})
                app = next((pid for pid, cmd in mine.items() if "/App.app/App" in cmd), None)
                if app and time.time() >= due:
                    due = time.time() + 10
                    o = own_memory(app)
                    if o:
                        self.own.append({"time": t, "pid": app, **o})
            time.sleep(1)

    def stop(self):
        self._stop = True
        self.thread.join(timeout=30)

    def own_peak(self):
        keys = ("footprint_peak_mb", "mapped_files_mb")
        return {k: max(o[k] for o in self.own) for k in keys} if self.own else {}

    def peak(self, since=None, until=None, kind=None):
        best = {}
        for r in self.rows:
            if (since and r["time"] < since) or (until and r["time"] > until):
                continue
            if kind and kind not in r["process"]:
                continue
            best[r["process"]] = max(best.get(r["process"], 0), r["rss_kb"])
        return best


# ── devices ──────────────────────────────────────────────────────────────────

def new_device(rep, label):
    base = dt.find_device(dt.SIM_NAME)
    _, _, runtime, devtype = base
    name = f"LU-map-{label}-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    r = run(["xcrun", "simctl", "create", name, devtype, runtime])
    udid = r.stdout.strip()
    rep.check("device", f"new simulator {name} ({dt.SIM_NAME}, {runtime.rsplit('.', 1)[-1]})", r.returncode == 0 and udid,
              udid or r.stderr.strip())
    rep.check("device", f"{name} booted", dt.boot(udid))
    return name, udid


def install(rep, udid, app, what, group="device"):
    for attempt in range(3):
        r = run(["xcrun", "simctl", "install", udid, app])
        if r.returncode == 0:
            break
        time.sleep(5)
    rep.check(group, f"install {what}", r.returncode == 0, r.stderr.strip()[:200] or app)
    return r.returncode == 0


def drop(rep, name, udid, keep):
    if keep:
        rep.say(f"kept device {name} {udid}")
        return
    run(["xcrun", "simctl", "shutdown", udid])
    d = run(["xcrun", "simctl", "delete", udid])
    rep.say(f"deleted device {name}: {'ok' if d.returncode == 0 else d.stderr.strip()}")


def netblock_log(udid, since):
    r = run(["xcrun", "simctl", "spawn", udid, "log", "show", "--style", "compact", "--info", "--debug",
             "--start", since, "--predicate", 'process == "App" AND eventMessage CONTAINS "LU_NETBLOCK"'])
    return [l for l in r.stdout.splitlines() if "LU_NETBLOCK" in l]


def ui_metric(lines, key):
    for l in lines:
        m = re.search(rf"LU_UI metric {key} ([\d.]+)", l)
        if m:
            return float(m.group(1))
    return None


def ui_time(lines, event):
    for l in lines:
        m = re.search(rf"LU_UI time {re.escape(event)} (\S+)", l)
        if m:
            # LU_UI time is UTC ISO; stamp() is local "%Y-%m-%d %H:%M:%S"
            t = datetime.datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).astimezone()
            return t.strftime("%Y-%m-%d %H:%M:%S")
    return None


def uitest(test, udid, out_dir, env, rep, group):
    """dt.run_uitest, retried once when XCTest itself failed to start on a new
    simulator ("Timed out waiting for AX loaded notification"): no step ran,
    so the retry repeats nothing. The retry is written into the report."""
    n = len(rep.checks)
    res = dt.run_uitest(test, udid, out_dir, env, rep, group)
    log = os.path.join(out_dir, f"{test}.xcodebuild.log")
    if not res[0] and os.path.exists(log) and "failed to initialize for UI testing" in open(log).read():
        del rep.checks[n:]
        rep.say(f"  RETRY {test}: XCTest runner failed to initialise (AX loaded timeout); no step ran. Waiting 20 s.")
        time.sleep(20)
        res = dt.run_uitest(test, udid, out_dir, env, rep, group)
    return res


# ── screens ──────────────────────────────────────────────────────────────────

SCREENS = [  # (file, what, options)
    ("M1-1-overview.png", "London overview at first launch", {"water": True, "park": True, "labels": 3}),
    ("M1-2-tite-street.png", "walk stop 1, Oscar Wilde, as opened", {"text": "Tite Street", "above": "Stop 1 of"}),
    ("M1-4-stop2.png", "walk stop 2", {"above": "Stop 2 of"}),
    ("M1-5-marker-tap.png", "a tapped marker", {"above_sheet": True}),
    ("M1-6-outer-plaque.png", "the outermost plaque (Red House, Bexleyheath)", {"above_sheet": True}),
    ("M1-7-panned.png", "panned east into new streets", {}),
    ("M1-8-zoomed-out.png", "zoomed out and panned", {}),
    ("M1-9-zoomed-in-elsewhere.png", "zoomed in on an area not opened before", {}),
    ("M1-12-map-after-denied.png", "map after location refused", {}),
    ("M2-1-relaunch.png", "relaunch", {}),
    ("M2-3-map-at-position.png", "Near you: Hampstead, never opened", {}),
]


def map_box(path, opts):
    """The map area, as fractions: above the sheet when one is open."""
    if not (opts.get("above") or opts.get("above_sheet")):
        return bc.DEFAULT_BOX
    text = bc.ocr(path)
    h = text["height"]
    if opts.get("above"):
        ys = [l["y"] for l in text["lines"] if opts["above"].lower() in l["text"].lower()]
    else:   # the sheet's first line: the action row or the name; the topmost text below 45 %
        ys = [l["y"] for l in text["lines"] if l["y"] > 0.45 * h and len(l["text"]) > 3]
    bottom = (min(ys) / h - 0.06) if ys else 0.55
    return (0.04, 0.17, 0.96, max(0.3, bottom))


def check_screens(rep, out, group, screens):
    results = []
    for name, what, opts in screens:
        path = os.path.join(out, name)
        if not os.path.exists(path):
            rep.check(group, f"screen {name}", False, "screenshot missing")
            continue
        box = map_box(path, opts)
        a = bc.analyse(path, box)
        ok, reasons = bc.verdict(a, opts.get("text"), opts.get("water", False), opts.get("park", False), opts.get("labels", 1))
        a.update({"what": what, "pass": ok, "reasons": reasons, "box": box})
        results.append(a)
        rep.check(group, f"street map on screen: {what}", ok,
                  f"{name}: bare {a['bare_background_pct']}% street {a['street_pct']}% water {a['water_pct']}% "
                  f"park {a['park_pct']}% colours {a['colours']}; map text {a['map_text'][:8]}"
                  + (f" — {'; '.join(reasons)}" if reasons else ""))
    return results


# ── main ─────────────────────────────────────────────────────────────────────

def expectations():
    walks = json.load(open(os.path.join(ROOT, "www", "blueplaques", "data", "walks.json")))
    geo = json.load(open(os.path.join(ROOT, "www", "blueplaques", "data", "plaques.geojson")))
    by = {str(f["properties"]["id"]): f["properties"] for f in geo["features"]}
    walk = next(w for w in walks["walks"] if w["slug"] == "chelsea-riverside")
    ids = [str(s["id"]) for s in walk["stops"]]
    stop = lambda i: {"id": ids[i], "title": by[ids[i]]["title"], "address": by[ids[i]]["address"]}
    east = max(geo["features"], key=lambda f: f["geometry"]["coordinates"][0])["properties"]
    return {"walkName": walk["name"], "walkStops": len(ids), "first": stop(0), "second": stop(1),
            "outer": {"id": str(east["id"]), "title": east["title"], "address": east["address"]},
            "outerQuery": east["title"].split(",")[0].lower()}


def build(rep, out, reuse):
    if not (reuse and os.path.isdir(APP)):
        b = run([sys.executable, os.path.join(ROOT, "scripts", "ios", "build_www.py")])
        rep.say(b.stdout.strip())
        if not rep.check("build", "build_www (release bundle)", b.returncode == 0, b.stderr.strip()[-300:]):
            return False
        s = sh_node("npx cap sync ios", ROOT)
        open(os.path.join(out, "cap-sync.log"), "w").write(s.stdout + s.stderr)
        if not rep.check("build", "cap sync ios", s.returncode == 0, "cap-sync.log"):
            return False
        shutil.rmtree(DERIVED, ignore_errors=True)
        ab = run(["xcodebuild", "-project", os.path.join(ROOT, "ios/App/App.xcodeproj"), "-scheme", "App",
                  "-configuration", "Release", "-destination", "generic/platform=iOS Simulator",
                  "-derivedDataPath", DERIVED, "build"], timeout=1800)
        open(os.path.join(out, "xcodebuild-app.log"), "w").write(ab.stdout + ab.stderr)
        if not rep.check("build", "app (Release, simulator, clean DerivedData)", ab.returncode == 0, "xcodebuild-app.log"):
            return False
    ub = run(["xcodebuild", "build-for-testing", "-project", dt.UIT_PROJECT, "-scheme", "LUUITests",
              "-destination", "generic/platform=iOS Simulator", "-derivedDataPath", dt.UIT_DERIVED], timeout=1800)
    open(os.path.join(out, "xcodebuild-uitests.log"), "w").write(ub.stdout + ub.stderr)
    if not rep.check("build", "UI tests (build-for-testing)", ub.returncode == 0, "xcodebuild-uitests.log"):
        return False
    os.makedirs(os.path.dirname(DYLIB), exist_ok=True)
    nb = run(["xcrun", "-sdk", "iphonesimulator", "clang", "-arch", os.uname().machine, "-mios-simulator-version-min=17.0",
              "-dynamiclib", "-fobjc-arc", "-framework", "Foundation", "-framework", "UIKit", "-framework", "WebKit",
              "-framework", "Network", os.path.join(HERE, "netblock", "LUNetBlock.m"), "-o", DYLIB])
    run(["codesign", "-f", "-s", "-", DYLIB])
    if not rep.check("build", "test-only network block (simulator dylib, not in the app)", nb.returncode == 0,
                     nb.stderr.strip()[:300] or os.path.relpath(DYLIB, ROOT)):
        return False
    oc = run(["swiftc", "-O", os.path.join(HERE, "ocr.swift"), "-o", bc.OCR])
    return rep.check("build", "OCR helper (Vision)", oc.returncode == 0, oc.stderr.strip()[:300] or bc.OCR)


def inspect_app(rep, out):
    info = json.loads(run(["plutil", "-convert", "json", "-o", "-", os.path.join(APP, "Info.plist")]).stdout)
    binary = run(["strings", "-a", os.path.join(APP, "App")]).stdout
    hooks = sorted({h for h in rf.HOOK_STRINGS if h in binary})
    rep.check("app", "Release: CAPACITOR_DEBUG empty", info.get("CAPACITOR_DEBUG", "") == "", repr(info.get("CAPACITOR_DEBUG")))
    rep.check("app", "Release: no Debug test hooks in the binary", not hooks, ", ".join(hooks) or "none")
    rep.check("app", "Release: no LU_NETBLOCK in the app (the block is injected by the test only)",
              "LU_NETBLOCK" not in binary)
    pub = os.path.join(APP, "public", "blueplaques")
    missing = [f for f in SHIPPED_NOTICES if not os.path.exists(os.path.join(pub, f))]
    lic = sorted(os.listdir(os.path.join(pub, "vendor", "protomaps-leaflet", "licences"))) \
        if os.path.isdir(os.path.join(pub, "vendor", "protomaps-leaflet", "licences")) else []
    rep.check("app", "map data, renderer and their licence files are in the Release app", not missing and len(lic) >= 10,
              f"missing {missing or 'none'}; vendor/protomaps-leaflet/licences: {len(lic)} files")
    lock = json.load(open(os.path.join(ROOT, "scripts", "ios", "basemap.lock.json")))
    pm = os.path.join(pub, "basemap", "london.pmtiles")
    sha = run(["shasum", "-a", "256", pm]).stdout.split()[0] if os.path.exists(pm) else None
    rep.check("app", "map file in the app = the locked extract", sha == lock["sha256"], f"sha256 {sha}")
    html = re.sub(r"\s+", " ", open(os.path.join(pub, "licences.html"), encoding="utf-8").read())
    rep.check("app", "licences page: OpenStreetMap credit, ODbL text and build recorded",
              "OpenStreetMap contributors" in html and "Open Database License" in html and lock["source"]["build"] in html)
    size = {"app_bytes": du_bytes(APP), "pmtiles_bytes": os.path.getsize(pm) if os.path.exists(pm) else None,
            "public_bytes": du_bytes(os.path.join(APP, "public"))}
    rep.say(f"  Release .app {size['app_bytes'] / 1e6:.1f} MB (map {size['pmtiles_bytes'] / 1e6:.1f} MB, "
            f"web bundle {size['public_bytes'] / 1e6:.1f} MB); CFBundleIdentifier {info.get('CFBundleIdentifier')} "
            f"CFBundleVersion {info.get('CFBundleVersion')}")
    json.dump({**size, "licences": lic, "info": {k: info.get(k) for k in ("CFBundleIdentifier", "CFBundleVersion",
               "CFBundleShortVersionString", "CFBundleDisplayName")}}, open(os.path.join(out, "app-size.json"), "w"), indent=2)
    return size


def offline_pass(rep, out, expect, keep):
    o = os.path.join(out, "offline")
    os.makedirs(o, exist_ok=True)
    name, udid = new_device(rep, "offline")
    result = {}
    try:
        if not install(rep, udid, APP, "Release app (clean)"):
            return result
        path, files = dt.container_listing(udid)
        rep.check("device", "container empty before first launch (empty cache)",
                  all(f.startswith(".com.apple.mobile_container_manager") for f, _ in files), f"{len(files)} file(s)")
        run(["xcrun", "simctl", "privacy", udid, "reset", "location", BUNDLE_ID])
        run(["xcrun", "simctl", "location", udid, "set", f"{HAMPSTEAD[0]},{HAMPSTEAD[1]}"])
        listening = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"]).stdout
        busy = [p for p in dt.DEV_PORTS if re.search(rf":{p} \(LISTEN\)", listening)]
        rep.check("setup", "development server stopped (no dev ports listening)", not busy, f"busy {busy}")
        proxy = dt.RefusingProxy()
        since = stamp()
        watch = dt.SocketWatch(udid)
        mem = MemSampler(watch)
        env = {"LU_MAP": json.dumps(expect), "LU_NETBLOCK_DYLIB": DYLIB, "LU_NETBLOCK_PROXY": f"127.0.0.1:{proxy.port}",
               "LU_NETBLOCK_PROBE": PROBE, "LU_NETBLOCK_PROBE_DELAY": "8"}
        rep.say(f"\n── M1 offline first launch ({stamp()}) ──  refusing proxy 127.0.0.1:{proxy.port}")
        _, ui1, _ = uitest("testM1OfflineFirstLaunch", udid, o, env, rep, "M1")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        g = run(["xcrun", "simctl", "privacy", udid, "grant", "location", BUNDLE_ID])
        rep.check("device", "location granted for M2 (after M1 refused it)", g.returncode == 0, g.stderr.strip()[:200])
        rep.say(f"\n── M2 relaunch, Near you allowed ({stamp()}) ──")
        _, ui2, _ = uitest("testM2RelaunchNearYou", udid, o, env, rep, "M2")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        watch.stop()
        mem.stop()
        proxy.stop()

        nb = netblock_log(udid, since)
        open(os.path.join(o, "netblock-log.txt"), "w").write("\n".join(nb) + "\n")
        configured = [l for l in nb if "LU_NETBLOCK proxy=127.0.0.1" in l and "before-main=yes" in l]
        probes = [l for l in nb if "LU_NETBLOCK probe" in l]
        rep.check("network", "block set before main() on both launches", len(configured) >= 2, f"{len(configured)} log lines")
        rep.check("network", "probe from the booted page failed (block live in the web view)",
                  probes and all(l.rstrip().endswith(" error") for l in probes), " | ".join(l.split("LU_NETBLOCK ")[-1] for l in probes))
        hosts = sorted({re.sub(r"^CONNECT (\S+?):\d+.*$", r"\1", e["request"]) for e in proxy.log})
        other = [h for h in hosts if h != "www.apple.com"]
        json.dump({"port": proxy.port, "log": proxy.log}, open(os.path.join(o, "proxy-log.json"), "w"), indent=2)
        rep.check("network", "proxy saw the probe host (so it was in the path)", "www.apple.com" in hosts, ", ".join(hosts))
        rep.check("network", "no request for tiles, glyphs, fonts, sprites, styles, telemetry or anything else",
                  not other, f"{len(proxy.log)} proxied connection(s); hosts other than the probe: {other or 'none'}")
        app_s, webkit_s, _ = watch.classify()
        ext = [s for s in app_s + webkit_s if s["external"]]
        json.dump({"polls": watch.polls, "watched": watch.watched, "app": app_s, "webkit": webkit_s},
                  open(os.path.join(o, "sockets.json"), "w"), indent=2)
        rep.check("network", "no non-loopback socket from the app or its WebKit processes", not ext,
                  f"{watch.polls} lsof polls, {len(watch.watched)} processes; external {[s['socket'] for s in ext] or 'none'}")

        json.dump(mem.rows, open(os.path.join(o, "memory-samples.json"), "w"))
        ui = ui1 + ui2
        pan0, pan1 = ui_time(ui, "pan-start"), ui_time(ui, "pan-end")
        result["first_drawn_map_s"] = ui_metric(ui, "first_drawn_map_s")
        result["relaunch_drawn_map_s"] = ui_metric(ui, "relaunch_drawn_map_s")
        result["peak_rss_kb_all"] = mem.peak()
        result["peak_rss_kb_panning"] = mem.peak(pan0, pan1)
        result["pan_window"] = [pan0, pan1]
        rep.say(f"  first drawn map {result['first_drawn_map_s']} s after launch; relaunch {result['relaunch_drawn_map_s']} s")
        rep.say(f"  peak RSS while panning ({pan0} → {pan1}): {result['peak_rss_kb_panning']}")
        rep.say(f"  peak RSS whole run: {result['peak_rss_kb_all']}")
        own = result["app_own_memory_mb"] = mem.own_peak()
        json.dump(mem.own, open(os.path.join(o, "memory-own.json"), "w"))
        say = lambda m: f"footprint peak {m['footprint_peak_mb']:.0f} MB, mapped files {m['mapped_files_mb']:.0f} MB" if m else "no sample"
        rep.check("memory", "app does not load the whole map file (ranges only)",
                  len(mem.own) >= 10 and map_not_loaded(own), f"{say(own)}; {len(mem.own)} samples")
        for how, cost in whole_map_cost().items():
            loaded = {k: own.get(k, 0) + cost[k] for k in cost}
            rep.check("memory", f"control: the check fails with the map file {how} whole",
                      bool(own) and not map_not_loaded(loaded), say(loaded))

        result["screens"] = check_screens(rep, o, "screens", SCREENS)

        # Negative control on the same device: the map file is deleted from the installed app.
        rep.say(f"\n── M3 negative control: map file removed from the installed app ({stamp()}) ──")
        app_dir = run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "app"]).stdout.strip()
        pm = os.path.join(app_dir, "public", "blueplaques", "basemap", "london.pmtiles")
        removed = os.path.exists(pm)
        if removed:
            os.remove(pm)
        rep.check("control", "map file deleted from the installed app (test fixture)", removed and not os.path.exists(pm), pm)
        uitest("testM3ScreenOnly", udid, o, {"LU_MAP": json.dumps(expect)}, rep, "M3")
        neg = os.path.join(o, "M3-1-no-basemap-file.png")
        if os.path.exists(neg):
            a = bc.analyse(neg)
            ok, reasons = bc.verdict(a)
            rep.check("control", "basemap check FAILS when the map file is missing", not ok,
                      f"bare {a['bare_background_pct']}% street {a['street_pct']}% map text {a['map_text'][:6]} — {'; '.join(reasons)}")
            result["negative_control"] = {**a, "pass": ok, "reasons": reasons}
        else:
            rep.check("control", "basemap check FAILS when the map file is missing", False, "no screenshot")
        old = os.path.join(ROOT, "docs/ios-evidence/2026-12-09/session6/checkpoint/release-flow-5/R1-1-launch.png")
        if os.path.exists(old):
            a = bc.analyse(old)
            ok, reasons = bc.verdict(a)
            rep.check("control", "basemap check FAILS on the Session 6 grey screen", not ok, "; ".join(reasons))
        old2 = os.path.join(ROOT, "docs/ios-evidence/2026-12-09/session6/checkpoint/release-flow-5/R1-5-collect-offered.png")
        if os.path.exists(old2):
            a = bc.analyse(old2, map_box(old2, {"above": "Stop 1 of"}))
            ok, reasons = bc.verdict(a, "Tite Street")
            rep.check("control", "Tite Street check FAILS on the Session 6 stop (address only in the sheet)", not ok,
                      "; ".join(reasons))
    finally:
        drop(rep, name, udid, keep)
    return result


def online_pass(rep, out, expect, keep):
    o = os.path.join(out, "online")
    os.makedirs(o, exist_ok=True)
    name, udid = new_device(rep, "online")
    try:
        if not install(rep, udid, APP, "Release app (clean)"):
            return
        run(["xcrun", "simctl", "privacy", udid, "reset", "location", BUNDLE_ID])
        proxy = ForwardingProxy()
        since = stamp()
        watch = dt.SocketWatch(udid)
        env = {"LU_MAP": json.dumps(expect), "LU_NETBLOCK_DYLIB": DYLIB, "LU_NETBLOCK_PROXY": f"127.0.0.1:{proxy.port}",
               "LU_NETBLOCK_PROBE": PROBE, "LU_NETBLOCK_PROBE_DELAY": "8"}
        rep.say(f"\n── online observation: M1 with a forwarding, logging proxy 127.0.0.1:{proxy.port} ({stamp()}) ──")
        uitest("testM1OfflineFirstLaunch", udid, o, env, rep, "online M1")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        watch.stop()
        proxy.stop()
        nb = netblock_log(udid, since)
        open(os.path.join(o, "netblock-log.txt"), "w").write("\n".join(nb) + "\n")
        probes = [l for l in nb if "LU_NETBLOCK probe" in l]
        rep.check("online", "probe loaded through the proxy (network reachable)",
                  probes and all(l.rstrip().endswith(" load") for l in probes), " | ".join(l.split("LU_NETBLOCK ")[-1] for l in probes))
        json.dump({"port": proxy.port, "log": proxy.log}, open(os.path.join(o, "proxy-log.json"), "w"), indent=2)
        hosts = sorted({e.get("host", "?") for e in proxy.log})
        other = [h for h in hosts if h != "www.apple.com"]
        rep.check("online", "hosts the web view contacted: only the probe", not other,
                  f"{len(proxy.log)} connection(s); hosts {hosts}; other {other or 'none'}")
        app_s, webkit_s, _ = watch.classify()
        ext = [s for s in app_s + webkit_s if s["external"]]
        json.dump({"polls": watch.polls, "watched": watch.watched, "app": app_s, "webkit": webkit_s},
                  open(os.path.join(o, "sockets.json"), "w"), indent=2)
        # The probe goes through the loopback proxy, so no socket of the app or WebKit should leave the Mac.
        rep.check("online", "no non-loopback socket from the app or its WebKit processes", not ext,
                  f"{watch.polls} lsof polls; external {[s['socket'] for s in ext] or 'none'}")
    finally:
        drop(rep, name, udid, keep)


def build_old_release(rep, out, commit):
    # Kept as <dir>/App.app: simctl install keeps the bundle's folder name, and
    # the process watchers recognise the app by ".../App.app/App".
    kept = os.path.join(APPS, f"old-{commit}", "App.app")
    if os.path.isdir(kept):
        rep.say(f"  reusing {os.path.relpath(kept, ROOT)}")
        return kept
    wt = os.path.join(tempfile.gettempdir(), f"lu-old-{commit}")
    run(["git", "worktree", "remove", "--force", wt], cwd=ROOT)
    shutil.rmtree(wt, ignore_errors=True)
    r = run(["git", "worktree", "add", "--detach", wt, commit], cwd=ROOT)
    if not rep.check("update", f"worktree at {commit}", r.returncode == 0, r.stderr.strip()[:200]):
        return None
    try:
        shutil.copytree(os.path.join(ROOT, "node_modules"), os.path.join(wt, "node_modules"), symlinks=True)
        # Gitignored inputs a later commit's build needs (the street map since 039c391, photos since Session 8).
        # LU_OLD_INPUTS names the checkout that has them (read only); this build itself ships no photos.
        inputs = os.environ.get("LU_OLD_INPUTS") or ROOT
        for d in ("basemap", "photos"):
            if os.path.isdir(os.path.join(inputs, d)) and not os.path.exists(os.path.join(wt, d)):
                shutil.copytree(os.path.join(inputs, d), os.path.join(wt, d))
        b = run([sys.executable, os.path.join(wt, "scripts/ios/build_www.py")], cwd=wt)
        s = sh_node("npx cap sync ios", wt)
        open(os.path.join(out, "old-build-www-sync.log"), "w").write(b.stdout + b.stderr + s.stdout + s.stderr)
        if not rep.check("update", f"old bundle + cap sync ({commit})", b.returncode == 0 and s.returncode == 0,
                         "old-build-www-sync.log"):
            return None
        shutil.rmtree(OLD_DERIVED, ignore_errors=True)
        ab = run(["xcodebuild", "-project", os.path.join(wt, "ios/App/App.xcodeproj"), "-scheme", "App",
                  "-configuration", "Release", "-destination", "generic/platform=iOS Simulator",
                  "-derivedDataPath", OLD_DERIVED, "build"], timeout=1800)
        open(os.path.join(out, "xcodebuild-old.log"), "w").write(ab.stdout + ab.stderr)
        app = os.path.join(OLD_DERIVED, "Build/Products/Release-iphonesimulator/App.app")
        if not rep.check("update", f"old Release app ({commit})", ab.returncode == 0 and os.path.isdir(app), "xcodebuild-old.log"):
            return None
        os.makedirs(os.path.dirname(kept), exist_ok=True)
        shutil.copytree(app, kept, symlinks=True)
        return kept
    finally:
        shutil.rmtree(OLD_DERIVED, ignore_errors=True)
        run(["git", "worktree", "remove", "--force", wt], cwd=ROOT)


def update_pass(rep, out, commit, keep):
    o = os.path.join(out, "update")
    os.makedirs(o, exist_ok=True)
    old_app = build_old_release(rep, o, commit)
    if not old_app:
        return
    old_size = du_bytes(old_app)
    rep.say(f"  old Release .app ({commit}) {old_size / 1e6:.1f} MB")
    json.dump({"commit": commit, "app_bytes": old_size}, open(os.path.join(o, "old-app-size.json"), "w"))
    name, udid = new_device(rep, "update")
    try:
        if not install(rep, udid, old_app, f"Session 6 Release ({commit})", "update"):
            return
        pexp = {"first": SEED[0], "seed": SEED, "link": "", "malformed": [], "rapidTaps": 0}
        env = {"LU_PROGRESS": json.dumps(pexp)}
        rep.say(f"\n── U1 old build: save two finds with real taps ({stamp()}) ──")
        watch = dt.SocketWatch(udid)
        mem = MemSampler(watch)
        uitest("testU3SeedFindsOldBuild", udid, o, env, rep, "U1")
        mem.stop()
        watch.stop()
        json.dump(mem.rows, open(os.path.join(o, "memory-samples-old-build.json"), "w"))
        rep.say(f"  old build ({commit}, no street map) peak RSS during U1: {mem.peak()}")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        time.sleep(2)
        before, _, _ = rf.read_durable(udid)
        ids_before = sorted(((before or {}).get("save") or {}).get("collected", {}).keys())
        rep.check("update", "old build stored the two finds", ids_before == sorted(f["id"] for f in SEED), f"{ids_before}")
        if not install(rep, udid, APP, "this Release build OVER the old one (no uninstall)", "update"):
            return
        app_dir = run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "app"]).stdout.strip()
        rep.check("update", "installed app now carries the street map",
                  os.path.exists(os.path.join(app_dir, "public", "blueplaques", "basemap", "london.pmtiles")))
        mid, _, _ = rf.read_durable(udid)
        rep.check("update", "finds survive the install itself (before launch)",
                  ((mid or {}).get("save") or {}).get("collected") == ((before or {}).get("save") or {}).get("collected"))
        rep.say(f"\n── U2 relaunch after the update ({stamp()}) ──")
        _, ui, _ = uitest("testLaunchRead", udid, o, {"LU_SHOT": "U2"}, rep, "U2")
        read = next((l for l in ui if "LU_UI read count=" in l), "")
        rep.check("update", "My London shows the two finds after the update", "count=2" in read, read)
        after, _, _ = rf.read_durable(udid)
        rep.check("update", "stored finds unchanged after relaunch",
                  ((after or {}).get("save") or {}).get("collected") == ((before or {}).get("save") or {}).get("collected"),
                  f"{sorted(((after or {}).get('save') or {}).get('collected', {}).keys())}")
    finally:
        drop(rep, name, udid, keep)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "offline-map"))
    keep, reuse = "--keep-devices" in sys.argv, "--reuse-apps" in sys.argv
    commit = sys.argv[sys.argv.index("--old-commit") + 1] if "--old-commit" in sys.argv else "264b01e"
    os.makedirs(out, exist_ok=True)
    rep = dt.Report(out)
    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=ROOT).stdout.strip()
    rep.say(f"offline_map Release  {stamp()} {time.strftime('%Z')}  commit {head}{'+dirty' if dirty else ''}")
    if run(["xcrun", "--find", "xcodebuild"]).returncode:
        rep.say("BLOCKED: no Xcode")
        rep.save()
        return 2
    rep.say(f"xcode: {' '.join(run(['xcodebuild', '-version']).stdout.split())}; simulator {dt.SIM_NAME}; host {os.uname().machine}")
    if not build(rep, out, reuse):
        rep.save()
        return 1
    expect = expectations()
    json.dump(expect, open(os.path.join(out, "expectations.json"), "w"), indent=2, ensure_ascii=False)
    rep.say(f"expectations: {json.dumps(expect, ensure_ascii=False)}")
    size = inspect_app(rep, out)
    result = {"size": size}
    if "--only-update" not in sys.argv:
        result["offline"] = offline_pass(rep, out, expect, keep)
    if "--skip-online" not in sys.argv and "--only-update" not in sys.argv:
        online_pass(rep, out, expect, keep)
    if "--skip-update" not in sys.argv:
        update_pass(rep, out, commit, keep)
    json.dump(result, open(os.path.join(out, "result.json"), "w"), indent=2, ensure_ascii=False, default=str)
    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\noffline_map: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / {len(failed)} fail / 0 skip")
    for c in failed:
        rep.say(f"  FAIL [{c['group']}] {c['name']}  {c.get('detail', '')}")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
