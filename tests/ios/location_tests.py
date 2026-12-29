#!/usr/bin/env python3
"""
Location, Near you, traffic and layout tests for the iOS app, on the simulator.

    python3 tests/ios/location_tests.py <evidence-dir> [--only perms,nofix,layout] [--reuse-apps]
                                        [--sizes large,accessibility-extra-large] [--keep-devices]

XCUITest: tests/ios/xcuitest/LUUITests/LULocationTests.swift (real taps on the
app and on the iOS permission alert). Expected values come from the data
bundled in the app (www/blueplaques/data), not from the test.

perms   On the usual simulator ("iPhone 17"). For each case the app is
        uninstalled, reinstalled, its location permission reset with
        `simctl privacy reset location`, and the simulated location set to
        the fixture plaque's coordinates with `simctl location set`.
          L1  start-up shows no prompt (15 s watch: no SpringBoard alert, no
              in-app invitation); tap Near you → the system alert; Allow While
              Using App → Near you lists the fixture plaque first, then the next
              two by distance.
          L2  same start; Don't Allow → Near you explains and offers Search /
              Browse walks / a Best known list; search and a walk work; a
              second tap asks nothing.
        Both run with traffic capture (below). The app's Debug-only
        TestLocationHook logs its CoreLocation authorisation and each step of
        js/native-location.js, so the order "tap → ask → alert → answer" is
        read from the app, not inferred.

traffic During L1 and L2 every request the web view makes goes through a
        forwarding proxy on 127.0.0.1 (this process): it logs each CONNECT
        host:port and plain-HTTP URL with byte counts, then relays it. An lsof
        watcher (from device_tests.py) records any non-loopback socket of the
        app and its WebKit processes (native traffic the proxy cannot see). The
        page itself lists every resource it loaded that did not come from the
        app bundle (LU_LOC resource …). A probe (3 images) fires 45 s after
        boot, after the Near you steps, to show the capture sees traffic.

nofix   Permission pre-granted (`simctl privacy grant location`), so no alert:
          timeout-mocked      MOCKED: native call skipped, OS-PLUG-GLOC-0010 (plugin timeout) returned
          unavailable-mocked  MOCKED: native call skipped, OS-PLUG-GLOC-0002 returned
          hang-mocked         MOCKED: native call skipped; only the 17 s watchdog ends it
          real-no-location    (opt-in) real plugin after `simctl location clear`; on iOS 26.2 the
                              simulator still returned the last simulated fix, so not a no-fix case
        Each must show the no-fix explanation with Try again, and browsing must work.

layout  New devices "iPhone SE (3rd generation)" (small, 375×667 pt) and
        "iPhone 17 Pro Max" (large, 440×956 pt), each at every --sizes Dynamic
        Type category (`simctl ui content_size`): map credits on screen and
        uncovered, Near you tappable and clear of Find my next discovery, the
        search field and first suggestion above the keyboard, the backup paste
        field and "Add from link" above the keyboard, walk Previous / Next /
        Plaque details tappable above the tab bar. Then the header with 0, 42
        and 1,001 plaques saved: nothing overlaps, every control can be tapped,
        and the product name grows with the text size.

Exit: 0 PASS · 1 FAIL · 2 BLOCKED (tooling missing).
"""

import datetime
import json
import math
import os
import re
import select
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402  (shared simulator helpers)

ROOT = dt.ROOT
BUNDLE_ID = dt.BUNDLE_ID
FIXTURE_ID = "41802"                      # Freddie Mercury, Feltham: next plaque is 5.2 km away
FINDS = (0, 42, 1001)                     # no progress, ordinary progress, everything found
SEARCH = {"query": "oscar wilde", "id": "287"}
WALK = "chelsea-riverside"
PROBE_DELAY_S = 45
STARTUP_WATCH_S = 15
SMALL = ("iPhone SE (3rd generation)", "com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation")
LARGE = ("iPhone 17 Pro Max", "com.apple.CoreSimulator.SimDeviceType.iPhone-17-Pro-Max")
TITLES = {"timeout": "Your location is taking too long", "unavailable": "We couldn't find your location"}

run, stamp = dt.run, dt.stamp


# ── expected values ─────────────────────────────────────────────────────────

def haversine(a, b):                      # same formula as js/geo.js distanceMetres
    r = 6371008.8
    p1, p2 = math.radians(a[1]), math.radians(b[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[0] - a[0]) / 2) ** 2
    return 2 * r * math.asin(min(1, math.sqrt(h)))


def expectations():
    data = os.path.join(ROOT, "www", "blueplaques", "data")
    feats = json.load(open(os.path.join(data, "plaques.geojson"), encoding="utf-8"))["features"]
    by = {str(f["properties"]["id"]): f for f in feats}
    lng, lat = by[FIXTURE_ID]["geometry"]["coordinates"]
    ranked = sorted((haversine((lng, lat), f["geometry"]["coordinates"]), f["properties"]["title"]) for f in feats)
    walks = json.load(open(os.path.join(data, "walks.json"), encoding="utf-8"))["walks"]
    walk = next(w for w in walks if w["slug"] == WALK)
    return {
        "plaque": {"id": FIXTURE_ID, "title": by[FIXTURE_ID]["properties"]["title"], "lat": lat, "lng": lng},
        "nearest": [t for _, t in ranked[:3]],
        "nearestMetres": [round(d) for d, _ in ranked[:3]],
        "search": {**SEARCH, "title": by[SEARCH["id"]]["properties"]["title"]},
        "walkName": walk["name"],
        "walkStops": len(walk["stops"]),
    }


# ── forwarding proxy that logs ──────────────────────────────────────────────

class LoggingProxy:
    """Loopback HTTP proxy: logs CONNECT host:port and absolute HTTP URLs, then relays the bytes."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self.log, self.started, self._stop = [], stamp(), False
        self.lock = threading.Lock()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        self.sock.settimeout(0.5)
        while not self._stop:
            try:
                conn, peer = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        row = {"time": stamp(), "t": time.time(), "request": "", "up": 0, "down": 0}
        upstream = None
        try:
            conn.settimeout(10)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            head, _, rest = data.partition(b"\r\n\r\n")
            line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            row["request"] = line
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "CONNECT":
                host, port = parts[1].rsplit(":", 1)
                upstream = socket.create_connection((host, int(port)), timeout=10)
                conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            elif len(parts) >= 2 and parts[1].startswith("http://"):
                m = re.match(r"http://([^/:]+)(?::(\d+))?", parts[1])
                upstream = socket.create_connection((m.group(1), int(m.group(2) or 80)), timeout=10)
                upstream.sendall(data)
                row["up"] += len(data)
                rest = b""
            else:
                conn.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                return
            if rest:
                upstream.sendall(rest)
                row["up"] += len(rest)
            self._pipe(conn, upstream, row)
        except OSError as e:
            row["error"] = str(e)
        finally:
            row["seconds"] = round(time.time() - row["t"], 2)
            with self.lock:
                self.log.append(row)
            for s in (conn, upstream):
                try:
                    s and s.close()
                except OSError:
                    pass

    @staticmethod
    def _pipe(a, b, row):
        a.settimeout(None)
        b.settimeout(None)
        while True:
            r, _, _ = select.select([a, b], [], [], 30)
            if not r:
                return
            for s in r:
                chunk = s.recv(65536)
                if not chunk:
                    return
                (b if s is a else a).sendall(chunk)
                row["up" if s is a else "down"] += len(chunk)

    def stop(self):
        self._stop = True
        self.sock.close()


# ── logs ────────────────────────────────────────────────────────────────────

def app_log(udid, since):
    r = run(["xcrun", "simctl", "spawn", udid, "log", "show", "--style", "compact", "--info", "--debug",
             "--start", since, "--predicate",
             'process == "App" AND (eventMessage BEGINSWITH "LU_LOC " OR eventMessage BEGINSWITH "LU_NET ")'])
    return [l for l in r.stdout.splitlines() if "LU_LOC " in l or "LU_NET " in l]


def log_time(line):
    """Unified-log compact lines start 'YYYY-MM-DD HH:MM:SS.mmm' in local time."""
    m = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+)", line)
    return datetime.datetime.strptime(m.group(1)[:26], "%Y-%m-%d %H:%M:%S.%f").timestamp() if m else None


def ui_times(ui):
    out = {}
    for l in ui:
        m = re.match(r"LU_UI time (\S+) (\S+)", l)
        if m and m.group(1) not in out:
            out[m.group(1)] = datetime.datetime.fromisoformat(m.group(2).replace("Z", "+00:00")).timestamp()
    return out


def js_steps(lines):
    steps = []
    for l in lines:
        m = re.search(r"LU_LOC js (\S+) (.*?) t=(\d+)", l)
        if m:
            steps.append({"ev": m.group(1), "detail": m.group(2).strip(), "t": int(m.group(3)) / 1000})
    return steps


def auth_changes(lines):
    return [(log_time(l), l.split("LU_LOC auth=", 1)[1].strip()) for l in lines if "LU_LOC auth=" in l]


def fmt_t(t):
    return datetime.datetime.fromtimestamp(t).strftime("%H:%M:%S.%f")[:-3] if t else "?"


# ── one case ────────────────────────────────────────────────────────────────

def prepare(udid, location, privacy):
    run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
    run(["xcrun", "simctl", "uninstall", udid, BUNDLE_ID])
    ok = run(["xcrun", "simctl", "install", udid, dt.APP_PATH]).returncode == 0
    reset = run(["xcrun", "simctl", "privacy", udid, "reset", "location", BUNDLE_ID])
    extra = run(["xcrun", "simctl", "privacy", udid, privacy, "location", BUNDLE_ID]) if privacy else None
    if location == "clear":
        loc = run(["xcrun", "simctl", "location", udid, "clear"])
    else:
        loc = run(["xcrun", "simctl", "location", udid, "set", f"{location[0]},{location[1]}"])
    return ok, reset, extra, loc


def permission_case(rep, udid, out, expect, test, deny):
    group = "perms-deny" if deny else "perms-allow"
    p = expect["plaque"]
    rep.say(f"\n── {group}: {test} on {udid} ──")
    ok, reset, _, loc = prepare(udid, (p["lat"], p["lng"]), None)
    rep.check(group, "fresh install", ok, dt.APP_PATH)
    rep.check(group, "location permission reset (simctl privacy reset location)", reset.returncode == 0,
              (reset.stderr or reset.stdout).strip() or "exit 0")
    rep.check(group, f"simulated location set to {p['title']} ({p['lat']}, {p['lng']})", loc.returncode == 0,
              (loc.stderr or loc.stdout).strip() or "exit 0")
    proxy = dt_watch = None
    try:
        proxy = LoggingProxy()
        dt_watch = dt.SocketWatch(udid)
        time.sleep(1.0)
        since = stamp()
        t_start = time.time()
        okt, ui, shots = dt.run_uitest(test, udid, out, {
            "LU_LOC": json.dumps(expect),
            "LU_LOCATION_LOG": "1",
            "LU_BLOCK_PROXY": f"127.0.0.1:{proxy.port}",     # forwarding proxy, not a block
            "LU_NET_PROBE": ",".join(dt.PROBE_URLS),
            "LU_NET_PROBE_DELAY": str(PROBE_DELAY_S),
            "LU_STARTUP_WATCH_S": str(STARTUP_WATCH_S),
            "LU_LINGER_S": "32",
        }, rep, group)
        time.sleep(1)
    finally:
        if dt_watch:
            dt_watch.stop()
        if proxy:
            proxy.stop()
    lines = app_log(udid, since)
    tag = "L2" if deny else "L1"
    with open(os.path.join(out, f"{tag}-app-log.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    times = ui_times(ui)
    steps = js_steps(lines)
    auths = auth_changes(lines)
    tap = times.get("tap-near-you")
    alert_t = times.get("system-alert-shown")
    answer_key = "alert-Don’t-Allow" if deny else "alert-Allow-While-Using-App"
    answer_t = times.get(answer_key)
    first = steps[0] if steps else None
    ask = next((s for s in steps if s["ev"] == "ask"), None)
    rep.check(group, "hook on (Debug build logs LU_LOC)", any("LU_LOC hook on" in l for l in lines),
              next((l.split("LU_LOC", 1)[1].strip() for l in lines if "hook on" in l), "no hook line"))
    before_tap = [a for t, a in auths if tap and t and t < tap]
    rep.check(group, "authorisation notDetermined from launch until the tap",
              bool(tap and before_tap) and set(before_tap) == {"notDetermined"},
              " → ".join(f"{a}@{fmt_t(t)}" for t, a in auths) + f"; tap@{fmt_t(tap)}")
    rep.check(group, "the app's first location step comes after the tap",
              bool(first and tap and first["t"] >= tap - 0.05),
              f"first js step '{first['ev'] if first else None}'@{fmt_t(first['t']) if first else '?'}, tap@{fmt_t(tap)}")
    rep.check(group, "the app asked iOS (requestPermissions) after the tap and before the alert appeared",
              bool(ask and tap and alert_t and tap - 0.05 <= ask["t"] <= alert_t + 0.05),
              f"ask@{fmt_t(ask['t']) if ask else '?'} tap@{fmt_t(tap)} alert@{fmt_t(alert_t)}")
    want = "denied" if deny else "authorizedWhenInUse"
    after = [(t, a) for t, a in auths if a == want]
    rep.check(group, f"authorisation became {want} after the answer",
              bool(after and answer_t and after[0][0] >= answer_t - 0.05),
              f"{want}@{fmt_t(after[0][0]) if after else '?'} answer@{fmt_t(answer_t)}")
    pos = next((l for l in lines if "LU_LOC pos " in l), "")
    if deny:
        rep.check(group, "the page never held a position", not pos, pos.split("LU_LOC", 1)[-1].strip() or "none")
        fail = next((s for s in steps if s["ev"] == "fail"), None)
        rep.check(group, "native-location reported denied", bool(fail and fail["detail"].startswith("denied")),
                  fail["detail"] if fail else "no fail step")
    else:
        m = re.search(r"LU_LOC pos (-?[\d.]+),(-?[\d.]+)", pos)
        okpos = bool(m) and abs(float(m.group(1)) - p["lat"]) < 1e-4 and abs(float(m.group(2)) - p["lng"]) < 1e-4
        rep.check(group, "the injected coordinates reached the page", okpos,
                  f"page {m.group(1)},{m.group(2)} vs injected {p['lat']},{p['lng']}" if m else "no pos line")
    traffic(rep, group, tag, out, proxy, dt_watch, lines, tap, t_start)
    run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
    return okt


def traffic(rep, group, tag, out, proxy, watch, lines, tap, t_start):
    probe_hosts = {re.sub(r"^https?://([^/]+)/.*", r"\1", u) for u in dt.PROBE_URLS}
    conns = [dict(c, phase=("start-up" if tap is None or c["t"] < tap else "near-you")) for c in proxy.log]
    hostname = lambda c: re.sub(r"^CONNECT (\S+?):\d+.*", r"\1", c["request"]).split()[-1] if c["request"] else "?"
    app_conns = [c for c in conns if hostname(c) not in probe_hosts]
    probe_conns = [c for c in conns if hostname(c) in probe_hosts]
    resources = [l.split("LU_LOC resource ", 1)[1].strip() for l in lines if "LU_LOC resource " in l]
    app_res = [u for u in resources if "lu_probe=" not in u]
    block = next((l.split("LU_NET", 1)[1].strip() for l in lines if "LU_NET block=" in l), "no LU_NET block line")
    probes = dt.probe_results(lines)
    app_s, webkit_s, other = watch.classify()
    ext = [s for s in app_s + webkit_s if s["external"]]
    coord = re.compile(r"(-?\d{1,3}\.\d{3,})[,/ ]+(-?\d{1,3}\.\d{3,})")
    tile = re.compile(r"/(\d{1,2})/(\d{2,7})/(\d{2,7})(?:\.\w+)?(?:[?#]|$)")
    leaks = [u for u in app_res + [c["request"] for c in app_conns] if coord.search(u) or tile.search(u)]
    summary = {
        "proxy": f"127.0.0.1:{proxy.port}", "proxy_configured": block,
        "connections": conns, "app_hosts": sorted({hostname(c) for c in app_conns}),
        "probe_hosts_seen": sorted({hostname(c) for c in probe_conns}),
        "page_resources_not_from_bundle": resources, "probe_results": probes,
        "coordinate_or_tile_patterns": leaks,
        "sockets": {"polls": watch.polls, "app_pids": sorted(watch.app_pids), "watched": watch.watched,
                    "app": app_s, "webkit": webkit_s,
                    "other_device_processes_external": sorted({f"{s['process']}→{s['socket']}" for s in other if s["external"]})},
    }
    with open(os.path.join(out, f"{tag}-traffic.json"), "w") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    rep.check(group, "traffic: web view used the capture proxy from its first request",
              f"block=proxy 127.0.0.1:{proxy.port}" in block and "configured-before-webview=yes" in block, block)
    rep.check(group, "traffic: capture works (delayed probe seen by the proxy and reached its hosts)",
              set(probe_hosts) <= {hostname(c) for c in probe_conns} and probes and all(v.startswith("reachable") for v in probes.values()),
              " | ".join(probes.values()) or "no probe result")
    for phase in ("start-up", "near-you"):
        rows = [c for c in app_conns if c["phase"] == phase]
        rep.say(f"  traffic {phase}: {len(rows)} app connection(s): "
                + (", ".join(f"{hostname(c)} ({c['up']}↑/{c['down']}↓ B)" for c in rows) or "none"))
    rep.check(group, "traffic: app made no request to any host (start-up and Near you)", not app_conns and not app_res,
              f"proxy: {len(app_conns)} non-probe connection(s) {sorted({hostname(c) for c in app_conns})}; "
              f"page resources not from the bundle: {app_res or 'none'}")
    rep.check(group, "traffic: no raw coordinates or tile coordinates in any observed URL", not leaks,
              f"{len(leaks)} match(es)" + (f": {leaks[:3]}" if leaks else ""))
    rep.check(group, "traffic: no non-loopback socket from the app or WebKit processes", not ext,
              f"{watch.polls} polls; external: " + (", ".join(f"{s['process']}:{s['socket']}" for s in ext) or "none"))
    rep.say(f"  {tag}-traffic.json written; outside the app, {len(summary['sockets']['other_device_processes_external'])} "
            f"external socket(s) from simulated-iOS system processes (not the app; listed in the file)")


# ── no fix ──────────────────────────────────────────────────────────────────

def keep_run(out, test, name):
    for ext in ("xcodebuild.log", "xcresult"):
        src = os.path.join(out, f"{test}.{ext}")
        if os.path.exists(src):
            dst = os.path.join(out, f"{name}.{ext}")
            run(["rm", "-rf", dst])
            os.replace(src, dst)


def nofix_case(rep, udid, out, expect, case):
    group = f"nofix-{case}"
    p = expect["plaque"]
    fault = {"timeout-mocked": "timeout", "unavailable-mocked": "unavailable", "hang-mocked": "hang"}.get(case, "")
    titles = {"timeout-mocked": [TITLES["timeout"]], "hang-mocked": [TITLES["timeout"]],
              "unavailable-mocked": [TITLES["unavailable"]]}.get(case, [TITLES["timeout"], TITLES["unavailable"]])
    rep.say(f"\n── {group}: {'MOCKED' if 'mocked' in case else 'real plugin'}"
            " ──")
    ok, reset, grant, loc = prepare(udid, "clear" if case == "real-no-location" else (p["lat"], p["lng"]), "grant")
    rep.check(group, "fresh install, permission granted beforehand", ok and grant.returncode == 0,
              (grant.stderr or grant.stdout).strip() or "simctl privacy grant location: exit 0")
    rep.check(group, "simulated location " + ("cleared" if case == "real-no-location" else "set"), loc.returncode == 0,
              (loc.stderr or loc.stdout).strip() or "exit 0")
    since = stamp()
    okt, ui, _ = dt.run_uitest("testL3NoFix", udid, out, {
        "LU_LOC": json.dumps(expect), "LU_LOCATION_LOG": "1", "LU_LOCATION_FAULT": fault,
        "LU_EXPECT_TITLE": "|".join(titles), "LU_CASE": case, "LU_NOFIX_WAIT_S": "45",
    }, rep, group)
    keep_run(out, "testL3NoFix", f"L3-{case}")
    lines = app_log(udid, since)
    with open(os.path.join(out, f"L3-{case}-app-log.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    steps = js_steps(lines)
    fail = next((s for s in steps if s["ev"] == "fail"), None)
    locate = next((s for s in steps if s["ev"] == "locate"), None)
    rep.check(group, "fault reached the page (as labelled)" if fault else "no fault injected (real path)",
              (bool(locate) and locate["detail"] == f"test-fault={fault}") if fault
              else (bool(locate) and "test-fault" not in locate["detail"]),
              f"locate step: {locate['detail'] if locate else '?'}")
    expect_reason = {"timeout-mocked": "timeout OS-PLUG-GLOC-0010", "unavailable-mocked": "unavailable OS-PLUG-GLOC-0002",
                     "hang-mocked": "timeout"}.get(case)
    rep.check(group, "native-location failure reason", bool(fail) and (expect_reason is None or fail["detail"] == expect_reason),
              f"expected {expect_reason or 'timeout or unavailable'}, actual {fail['detail'] if fail else 'no fail step'}"
              + (f"; watchdog fired" if any(s['ev'] == 'watchdog' for s in steps) else ""))
    rep.check(group, "no permission prompt (already granted)", not any("system-alert-shown" in l for l in ui))
    run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])


# ── layout ──────────────────────────────────────────────────────────────────

def seed_finds(udid, ids):
    """Put a saved collection in the app's own store (UserDefaults), as the app would have written it."""
    run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
    home = run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "data"]).stdout.strip()
    record = {"format": "lu-durable-1", "rev": int(time.time()), "savedAt": "2026-06-01T10:00:00.000Z", "save": {
        "version": 1, "unlockedAchievements": {}, "completedQuests": {}, "settings": {"seenIntro": True},
        "collected": {i: {"collectedAt": "2026-06-01T10:00:00.000Z", "verified": False, "seq": n + 1}
                      for n, i in enumerate(ids)}}}
    return run(["xcrun", "simctl", "spawn", udid, "defaults", "write", f"{home}/Library/Preferences/{BUNDLE_ID}",
                "CapacitorStorage.londonUncovered:v0", "-string", json.dumps(record)]).returncode == 0


def header_states(rep, out, udid, tag, group):
    """testL5Header with no, some and all plaques found. Returns the product name's line height for each."""
    with open(os.path.join(ROOT, "www/blueplaques/data/plaques.geojson"), encoding="utf-8") as f:
        ids = [str(x["properties"]["id"]) for x in json.load(f)["features"]]
    lines = {}
    for finds in FINDS:
        rep.check(group, f"saved collection of {finds} in place", seed_finds(udid, ids[:finds]))
        case = f"{tag}-{finds}"
        _, ui, _ = dt.run_uitest("testL5Header", udid, out, {"LU_CASE": case, "LU_FINDS": f"{finds:,}"}, rep, group)
        keep_run(out, "testL5Header", f"L5-{case}")
        m = re.search(r"name=\(\d+,\d+ (\d+)×(\d+)\)", "\n".join(ui))
        if m:                                 # the name is about 9 times as wide as tall on one line, under 5 on two
            w, h = int(m.group(1)), int(m.group(2))
            lines[finds] = h / (1 if w > 5 * h else 2)
    seed_finds(udid, [])                      # the next text size starts from an empty collection again
    return lines


def layout_device(rep, out, expect, name, devtype, runtime, sizes, keep):
    label = "small" if "SE" in name else "large"
    dev = f"LU-layout-{label}-{datetime.datetime.now():%H%M%S}"
    r = run(["xcrun", "simctl", "create", dev, devtype, runtime])
    udid = r.stdout.strip()
    if not rep.check(f"layout-{label}", f"device {name} created", r.returncode == 0 and udid, udid or r.stderr.strip()):
        return
    try:
        rep.check(f"layout-{label}", "booted", dt.boot(udid), udid)
        for attempt in range(3):
            if run(["xcrun", "simctl", "install", udid, dt.APP_PATH]).returncode == 0:
                break
            time.sleep(8)
        widths, names = {}, {}
        for size in sizes:
            group = f"layout-{label}-{size}"
            rep.say(f"\n── {group}: {name} ({udid}), Dynamic Type {size} ──")
            ui = run(["xcrun", "simctl", "ui", udid, "content_size", size])
            got = run(["xcrun", "simctl", "ui", udid, "content_size"]).stdout.strip()
            rep.check(group, f"content size set to {size}", ui.returncode == 0 and got == size, f"reads back {got}")
            run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
            since = stamp()
            dt.run_uitest("testL4Layout", udid, out, {"LU_LOC": json.dumps(expect), "LU_CASE": f"{label}-{size}",
                                                      "LU_LOCATION_LOG": "1"}, rep, group)
            text = [l.split("LU_LOC text ", 1)[1] for l in app_log(udid, since) if "LU_LOC text " in l]
            rep.say(f"  page text size: {text[-1] if text else 'not logged'}")
            keep_run(out, "testL4Layout", f"L4-{label}-{size}")
            log = os.path.join(out, f"L4-{label}-{size}.xcodebuild.log")
            m = re.search(r"LU_UI metric \S+ near-you=\S+ \S+ find-next=\(\d+,\d+ (\d+)×(\d+)\)", open(log).read() if os.path.exists(log) else "")
            widths[size] = int(m.group(1)) if m else None     # not the header title: its growth is capped (css/app.css)
            names[size] = header_states(rep, out, udid, f"{label}-{size}", group)
        if len(sizes) > 1:
            base_w, big = widths.get(sizes[0]), sizes[-1]
            big_w = widths.get(big)
            rep.check(f"layout-{label}", f"text grows with Dynamic Type ({sizes[0]} → {big})",
                      bool(base_w and big_w and big_w >= base_w * 1.2),
                      f'"Find my next discovery" width {base_w} pt → {big_w} pt'
                      + (f" (×{big_w / base_w:.2f})" if base_w and big_w else ""))
            for finds in FINDS:
                small, large = names[sizes[0]].get(finds), names[big].get(finds)
                rep.check(f"layout-{label}", f"product name grows with Dynamic Type, {finds} finds ({sizes[0]} → {big})",
                          bool(small and large and large >= small * 1.35), f"line height {small} pt → {large} pt")
    finally:
        if keep:
            rep.say(f"  kept device {udid}")
        else:
            run(["xcrun", "simctl", "shutdown", udid])
            rep.say(f"  deleted {dev} (exit {run(['xcrun', 'simctl', 'delete', udid]).returncode})")


# ── main ────────────────────────────────────────────────────────────────────

def main():
    argv = sys.argv[1:]
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    pos_args = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] not in ("--only", "--sizes"))]
    out = os.path.abspath(pos_args[0] if pos_args else os.path.join(ROOT, "build", "location-tests"))
    only = set((opt("--only") or "perms,nofix,layout").split(","))
    sizes = (opt("--sizes") or "large,accessibility-extra-large").split(",")
    os.makedirs(out, exist_ok=True)
    rep = dt.Report(out)
    head = run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=ROOT).stdout.strip()
    rep.say(f"location_tests {','.join(sorted(only))}  {stamp()} {time.strftime('%Z')}  commit {head}{'+dirty' if dirty else ''}")
    if run(["xcrun", "--find", "xcodebuild"]).returncode or run(["xcrun", "simctl", "help"]).returncode:
        rep.say("BLOCKED: no Xcode/simctl")
        rep.save()
        return 2
    rep.say(f"xcode: {' '.join(run(['xcodebuild', '-version']).stdout.split())}")
    base = dt.find_device(dt.SIM_NAME)
    if not base:
        rep.say(f"BLOCKED: no simulator named {dt.SIM_NAME}")
        rep.save()
        return 2
    rep.say(f"base simulator: {dt.SIM_NAME} {base[1]} {base[2]}")
    if not dt.boot(base[1]):
        rep.say("FAIL: base simulator did not boot")
        return 1

    if "--reuse-apps" not in argv:
        b = run([sys.executable, os.path.join(ROOT, "scripts", "ios", "build_www.py")])
        rep.say(b.stdout.strip())
        if b.returncode:
            rep.say(b.stdout + b.stderr)
            return 1
        sync = run(["bash", "-c", 'export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh" >/dev/null; nvm use >/dev/null; '
                    'npx cap sync ios'], cwd=ROOT)
        open(os.path.join(out, "cap-sync.log"), "w").write(sync.stdout + sync.stderr)
        if not rep.check("build", "cap sync ios", sync.returncode == 0, "cap-sync.log"):
            return 1
        dest = f"platform=iOS Simulator,id={base[1]}"
        ab = run(["xcodebuild", "-project", os.path.join(ROOT, "ios/App/App.xcodeproj"), "-scheme", "App",
                  "-configuration", "Debug", "-destination", dest, "-derivedDataPath", dt.APP_DERIVED, "build"], timeout=1800)
        open(os.path.join(out, "xcodebuild-app.log"), "w").write(ab.stdout + ab.stderr)
        if not rep.check("build", "app (Debug, simulator)", ab.returncode == 0, "xcodebuild-app.log"):
            return 1
        ub = run(["xcodebuild", "build-for-testing", "-project", dt.UIT_PROJECT, "-scheme", "LUUITests",
                  "-destination", dest, "-derivedDataPath", dt.UIT_DERIVED], timeout=1200)
        open(os.path.join(out, "xcodebuild-uitests.log"), "w").write(ub.stdout + ub.stderr)
        if not rep.check("build", "UI tests (build-for-testing)", ub.returncode == 0, "xcodebuild-uitests.log"):
            return 1
    else:
        rep.say("reusing the built app and UI-test bundle (--reuse-apps)")

    # What the built app declares: purpose strings, background modes, privacy manifest.
    info = json.loads(run(["plutil", "-convert", "json", "-o", "-", os.path.join(dt.APP_PATH, "Info.plist")]).stdout or "{}")
    rep.check("build", "Info.plist NSLocationWhenInUseUsageDescription", bool(info.get("NSLocationWhenInUseUsageDescription")),
              info.get("NSLocationWhenInUseUsageDescription", "missing"))
    rep.check("build", "Info.plist NSLocationAlwaysAndWhenInUseUsageDescription (plugin README)",
              bool(info.get("NSLocationAlwaysAndWhenInUseUsageDescription")))
    rep.check("build", "no UIBackgroundModes (foreground only)", "UIBackgroundModes" not in info,
              str(info.get("UIBackgroundModes", "absent")))
    manifest = os.path.join(dt.APP_PATH, "PrivacyInfo.xcprivacy")
    pm = json.loads(run(["plutil", "-convert", "json", "-o", "-", manifest]).stdout or "{}") if os.path.exists(manifest) else {}
    rep.check("build", "app bundle carries PrivacyInfo.xcprivacy (UserDefaults CA92.1, no tracking, no collected data)",
              pm.get("NSPrivacyTracking") is False and pm.get("NSPrivacyCollectedDataTypes") == [] and
              any(t.get("NSPrivacyAccessedAPIType") == "NSPrivacyAccessedAPICategoryUserDefaults" and "CA92.1" in t.get("NSPrivacyAccessedAPITypeReasons", [])
                  for t in pm.get("NSPrivacyAccessedAPITypes", [])), manifest if pm else "missing")

    expect = expectations()
    with open(os.path.join(out, "expectations.json"), "w") as f:
        json.dump(expect, f, indent=2, ensure_ascii=False)
    rep.say(f"expectations (from www/blueplaques/data): inject {expect['plaque']}; Near you first rows "
            f"{list(zip(expect['nearest'], expect['nearestMetres']))}")

    udid = base[1]
    if "perms" in only:
        permission_case(rep, udid, out, expect, "testL1StartupThenAllow", deny=False)
        permission_case(rep, udid, out, expect, "testL2Deny", deny=True)
    if "nofix" in only:
        # real-no-location is not in the default set: on the simulator `simctl location clear`
        # still delivered the last simulated fix (Session 5, nofix-try1), so it is not a no-fix case.
        for case in (opt("--nofix") or "timeout-mocked,unavailable-mocked,hang-mocked").split(","):
            nofix_case(rep, udid, out, expect, case)
        run(["xcrun", "simctl", "location", udid, "clear"])
    if "layout" in only:
        for name, devtype in (SMALL, LARGE):
            layout_device(rep, out, expect, name, devtype, base[2], sizes, "--keep-devices" in argv)

    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\nlocation_tests: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / "
            f"{len(failed)} fail / 0 skip")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
