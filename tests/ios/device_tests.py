#!/usr/bin/env python3
"""
Installed-app tests for the iOS beta, on the iOS simulator, with real taps.

    export DEVELOPER_DIR=~/Downloads/Xcode.app/Contents/Developer
    python3 tests/ios/device_tests.py [online|offline|both] [evidence-dir] [--keep-device]

Two distinct tests (XCUITest, tests/ios/xcuitest/LUUITests/LUUITests.swift):

online   On the usual simulator ("iPhone 17"), freshly installed, network as
         normal. Walks → the fixture walk → Start walk → tap a real map pin →
         the sheet must show that plaque's name, dates and address, and the
         map credits must be on screen at the tap. An in-app probe fetches
         three external URLs and must reach them (proof the run was online
         and that the probe can see the network).

offline  On a NEW simulator device created for this run, so the app container,
         WebKit caches and the whole simulated OS are empty. The app is
         installed and never launched before the block is in place:
           1. A refusing proxy starts on 127.0.0.1:<random port> (this
              process). It answers every connection with 403 and logs it.
           2. The app is launched for the first time with
              -LUBlockNetworkVia 127.0.0.1:<port>. Its Debug-only hook sets
              that proxy on the web view's data store before the web view
              exists (ios/App/App/SceneDelegate.swift), so every request to
              every host goes to the refusing proxy, from the first request.
           3. A watcher polls `lsof` for the app's process and the device's
              WebKit processes every 0.25 s and records any socket that is
              not loopback.
         The test opens the fixture walk, reads stop 1's address, advances to
         stop 2, opens its plaque details, then searches the catalogue. The
         same probe must fail for all three URLs, and the proxy log must show
         those attempts arriving at it.

Nothing on the host changes: no pf rule, no system proxy, no Network Link
Conditioner, no interface change. The proxy listens on loopback only and
stops with this script. The temporary device is deleted afterwards unless
--keep-device is given.

Exit: 0 PASS · 1 FAIL · 2 BLOCKED (tooling missing).
"""

import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
HOME = os.path.expanduser("~")
# Build caches: outside iCloud folders. LU_DERIVED_ROOT keeps two checkouts from sharing one.
DD = os.environ.get("LU_DERIVED_ROOT") or os.path.join(HOME, "Library/Developer/Xcode/DerivedData")
# Build products outside the iCloud-synced ~/Documents (handoff Session 2, failure 1).
APP_DERIVED = os.path.join(DD, "LondonUncovered-sim")
UIT_DERIVED = os.path.join(DD, "LondonUncovered-uitests")
APP_PATH = os.path.join(APP_DERIVED, "Build/Products/Debug-iphonesimulator/App.app")
UIT_PROJECT = os.path.join(HERE, "xcuitest", "LUUITests.xcodeproj")
SIM_NAME = os.environ.get("SIM_NAME", "iPhone 17")
BUNDLE_ID = json.load(open(os.path.join(ROOT, "capacitor.config.json")))["appId"]

WALK = "chelsea-riverside"          # Session 1 fixture walk
PIN_ID = "473"                      # its last stop, Sylvia Pankhurst: a pin on its own at the walk's fitted zoom (iPhone 17)
SEARCH = {"query": "freddie mercury", "id": "41802"}
CREDITS = ["© OpenStreetMap contributors", "Protomaps", "OpenPlaques"]   # the app map credits since Session 7 (js/config.js PMTILES_BASEMAP)
# One generic host, the website's map provider (its home site, not its tiles), and a photo host.
PROBE_URLS = [                      # all images: the probe loads them as <img>
    "https://www.apple.com/favicon.ico",
    "https://www.openstreetmap.org/favicon.ico",
    "https://commons.wikimedia.org/favicon.ico",
]
DEV_PORTS = (8123, 8000, 8080, 3000, 4173, 5173)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def stamp():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Report:
    def __init__(self, out):
        self.out = out
        self.lines = []
        self.checks = []

    def say(self, s=""):
        print(s, flush=True)
        self.lines.append(s)

    def check(self, group, name, ok, detail=""):
        self.checks.append({"group": group, "name": name, "ok": bool(ok), "detail": detail})
        self.say(f"  {'ok  ' if ok else 'FAIL'} [{group}] {name}  {detail}")
        return ok

    def save(self, name="summary.txt"):
        with open(os.path.join(self.out, name), "w") as f:
            f.write("\n".join(self.lines) + "\n")
        with open(os.path.join(self.out, "checks.json"), "w") as f:
            json.dump(self.checks, f, indent=2, ensure_ascii=False)


# ── expected values, from the data bundled in the app ───────────────────────

def dates(inscription):
    m = re.search(r"\b(1[0-9]{3})\s*[–—-]\s*(1[0-9]{3}|20[0-2][0-9])\b", inscription or "")
    return f"{m.group(1)}–{m.group(2)}" if m else ""     # same rule as js/data.js extractDates


def expectations():
    data = os.path.join(ROOT, "www", "blueplaques", "data")
    feats = json.load(open(os.path.join(data, "plaques.geojson"), encoding="utf-8"))["features"]
    by = {str(f["properties"]["id"]): f["properties"] for f in feats}
    walks = json.load(open(os.path.join(data, "walks.json"), encoding="utf-8"))["walks"]
    walk = next(w for w in walks if w["slug"] == WALK)
    ids = [str(s["id"]) for s in walk["stops"]]
    plaque = lambda i: {"id": i, "title": by[i]["title"], "address": by[i]["address"],
                        "dates": dates(by[i].get("inscription"))}
    return {
        "walkCount": len(walks),
        "walk": {"slug": WALK, "name": walk["name"], "stopCount": len(ids), "stops": [plaque(i) for i in ids[:3]]},
        "pin": plaque(PIN_ID),
        "search": {**SEARCH, "title": by[SEARCH["id"]]["title"]},
        "credits": CREDITS,
    }


# ── the refusing proxy ──────────────────────────────────────────────────────

class RefusingProxy:
    """Loopback-only. Logs the first request line of every connection, answers 403, closes."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self.log = []
        self.started = stamp()
        self._stop = False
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
            threading.Thread(target=self._handle, args=(conn, peer), daemon=True).start()

    def _handle(self, conn, peer):
        conn.settimeout(5)
        data = b""
        try:
            while b"\r\n" not in data and len(data) < 8192:
                chunk = conn.recv(1024)
                if not chunk:
                    break
                data += chunk
            line = data.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            self.log.append({"time": stamp(), "peer": f"{peer[0]}:{peer[1]}", "request": line})
            conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        except OSError as e:
            self.log.append({"time": stamp(), "peer": f"{peer[0]}:{peer[1]}", "request": f"<error {e}>"})
        finally:
            conn.close()

    def stop(self):
        self._stop = True
        self.sock.close()


# ── the socket watcher ──────────────────────────────────────────────────────

class SocketWatch:
    """Polls lsof for every process of one simulator device; read-only."""

    def __init__(self, udid, interval=0.25):
        self.udid = udid
        self.interval = interval
        self.seen = {}           # (comm, pid, name) → first time
        self.polls = 0
        self.app_pids = set()
        self.watched = {}        # pid → executable name, for the app and every WebKit process seen alive
        self._stop = False
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _device_pids(self):
        ps = run(["ps", "-axo", "pid=,ppid=,command="]).stdout.splitlines()
        rows = []
        for line in ps:
            parts = line.strip().split(None, 2)
            if len(parts) == 3:
                rows.append((int(parts[0]), int(parts[1]), parts[2]))
        roots = {pid for pid, _, cmd in rows if "launchd_sim" in cmd and self.udid in cmd}
        tree, changed = set(roots), True
        while changed:
            changed = False
            for pid, ppid, _ in rows:
                if ppid in tree and pid not in tree:
                    tree.add(pid)
                    changed = True
        return {pid: cmd for pid, _, cmd in rows if pid in tree}

    def _loop(self):
        while not self._stop:
            procs = self._device_pids()
            for pid, cmd in procs.items():
                exe = re.split(r"\s+-", cmd, 1)[0].rsplit("/", 1)[-1]
                if "/App.app/App" in cmd:
                    self.app_pids.add(pid)
                if "/App.app/App" in cmd or "WebKit" in cmd:
                    self.watched.setdefault(pid, exe)
            if procs:
                # +c 0: full command names. Simulator executables live under
                # ".../iOS 26.2.simruntime/...", so a path split on spaces
                # would name every process "iOS".
                out = run(["lsof", "+c", "0", "-nP", "-a", "-i", "-p", ",".join(map(str, procs))]).stdout.splitlines()[1:]
                for line in out:
                    m = re.match(r"(.+?)\s+(\d+)\s+\S+\s+\S+\s+(IPv[46])\s+\S+\s+\S+\s+(TCP|UDP)\s+(.*)$", line)
                    if not m:
                        continue
                    comm, pid, name = m.group(1).strip(), int(m.group(2)), f"{m.group(4)} {m.group(5)}"
                    self.seen.setdefault((comm, pid, name), stamp())
            self.polls += 1
            time.sleep(self.interval)

    def stop(self):
        self._stop = True
        self.thread.join(timeout=5)

    @staticmethod
    def loopback(name):
        """True when every endpoint of an lsof NAME is loopback or a wildcard (listening)."""
        for end in re.sub(r"\s*\(.*\)$", "", re.sub(r"^(TCP|UDP) ", "", name)).split("->"):
            host = end.strip().rsplit(":", 1)[0]
            if not (host in ("*", "[::1]", "localhost") or host.startswith("127.")):
                return False
        return True

    def classify(self):
        app, webkit, other = [], [], []
        for (comm, pid, name), t in sorted(self.seen.items(), key=lambda kv: kv[1]):
            row = {"time": t, "process": comm, "pid": pid, "socket": name,
                   "external": not self.loopback(name)}
            if pid in self.app_pids or comm == "App":
                app.append(row)
            elif "WebKit" in comm or "webkit" in comm.lower():
                webkit.append(row)
            else:
                other.append(row)
        return app, webkit, other


# ── simulator helpers ───────────────────────────────────────────────────────

def devices():
    return json.loads(run(["xcrun", "simctl", "list", "devices", "-j"]).stdout)["devices"]


def find_device(name):
    best = None
    for runtime, devs in devices().items():
        if ".iOS-" not in runtime:
            continue
        ver = tuple(int(x) for x in runtime.rsplit(".iOS-", 1)[1].split("-"))
        for d in devs:
            if d["name"] == name and d.get("isAvailable", True):
                if best is None or ver > best[0]:
                    best = (ver, d["udid"], runtime, d.get("deviceTypeIdentifier"))
    return best


def boot(udid):
    run(["xcrun", "simctl", "boot", udid])
    return run(["xcrun", "simctl", "bootstatus", udid, "-b"]).returncode == 0


def container_listing(udid):
    path = run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "data"]).stdout.strip()
    files = []
    if path and os.path.isdir(path):
        for dirpath, _, names in os.walk(path):
            for n in names:
                p = os.path.join(dirpath, n)
                files.append((os.path.relpath(p, path), os.path.getsize(p)))
    return path, files


def unified_log(udid, since):
    r = run(["xcrun", "simctl", "spawn", udid, "log", "show", "--style", "compact", "--info", "--debug",
             "--start", since, "--predicate", 'process == "App" AND eventMessage BEGINSWITH "LU_NET "'])
    return [l for l in r.stdout.splitlines() if "LU_NET " in l]


def export_attachments(result_bundle, out_dir, prefix):
    tmp = os.path.join(out_dir, f".{prefix}-attachments")
    shutil.rmtree(tmp, ignore_errors=True)
    r = run(["xcrun", "xcresulttool", "export", "attachments", "--path", result_bundle, "--output-path", tmp])
    saved = []
    manifest = os.path.join(tmp, "manifest.json")
    if r.returncode == 0 and os.path.exists(manifest):
        for test in json.load(open(manifest)):
            for a in test.get("attachments", []):
                ext = os.path.splitext(a["exportedFileName"])[1]
                name = re.sub(r"[^\w.-]+", "_", a.get("suggestedHumanReadableName") or a["exportedFileName"])
                name = re.sub(r"_\d+_[0-9A-F-]{36}", "", name)
                if ext and not name.endswith(ext):
                    name += ext
                dst = os.path.join(out_dir, name)
                shutil.copy(os.path.join(tmp, a["exportedFileName"]), dst)
                saved.append(os.path.relpath(dst, ROOT))
    shutil.rmtree(tmp, ignore_errors=True)
    return saved, r.stderr.strip()[:400]


def run_uitest(test, udid, out_dir, env_extra, rep, group):
    bundle = os.path.join(out_dir, f"{test}.xcresult")
    shutil.rmtree(bundle, ignore_errors=True)
    env = dict(os.environ)
    for k, v in env_extra.items():
        env[f"TEST_RUNNER_{k}"] = v
    cmd = ["xcodebuild", "test-without-building", "-project", UIT_PROJECT, "-scheme", "LUUITests",
           "-destination", f"platform=iOS Simulator,id={udid}", "-derivedDataPath", UIT_DERIVED,
           "-resultBundlePath", bundle, f"-only-testing:LUUITests/LUUITests/{test}"]
    rep.say(f"$ {' '.join(cmd)}")
    rep.say(f"  env: {', '.join(f'TEST_RUNNER_{k}' for k in env_extra)}")
    t0 = time.time()
    r = run(cmd, env=env, timeout=900)
    log_path = os.path.join(out_dir, f"{test}.xcodebuild.log")
    with open(log_path, "w") as f:
        f.write(r.stdout + "\n" + r.stderr)
    ui = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("LU_UI")]
    seen = set()
    ui = [l for l in ui if not (l in seen or seen.add(l))]
    for l in ui:
        rep.say(f"    {l}")
    passed = re.search(r"Executed (\d+) tests?, with (\d+) failures?", r.stdout)
    rep.check(group, f"XCUITest {test}", r.returncode == 0 and "** TEST EXECUTE SUCCEEDED **" in r.stdout,
              f"exit {r.returncode}, {passed.group(0) if passed else 'no summary'}, {time.time() - t0:.0f} s, "
              f"log {os.path.relpath(log_path, ROOT)}")
    ui_fail = [l for l in ui if l.startswith("LU_UI FAIL")]
    ui_ok = [l for l in ui if l.startswith("LU_UI ok")]
    rep.check(group, "UI steps", ui_ok and not ui_fail, f"{len(ui_ok)} ok, {len(ui_fail)} fail")
    shots, err = export_attachments(bundle, out_dir, test)
    rep.say(f"  screenshots: {', '.join(shots) if shots else 'none exported ' + err}")
    return r.returncode == 0, ui, shots


# ── the two tests ───────────────────────────────────────────────────────────

def probe_results(lines):
    out = {}
    for l in lines:
        if "LU_NET probe page=" in l:
            for part in l.split("LU_NET probe page=", 1)[1].split("|"):
                m = re.search(r"\b(reachable|blocked) (https?://\S+)", part)
                if m:
                    out[m.group(2)] = part[m.start():].strip()
    return out


def online(rep, base_udid, out, expect):
    group = "online"
    rep.say(f"\n── online: real pin tap on {SIM_NAME} {base_udid} ──")
    run(["xcrun", "simctl", "uninstall", base_udid, BUNDLE_ID])
    rep.check(group, "fresh install", run(["xcrun", "simctl", "install", base_udid, APP_PATH]).returncode == 0, APP_PATH)
    since = stamp()
    ok, ui, shots = run_uitest("testOnlinePinTap", base_udid, out,
                               {"LU_EXPECT": json.dumps(expect), "LU_NET_PROBE": ",".join(PROBE_URLS)}, rep, group)
    net = unified_log(base_udid, since)
    with open(os.path.join(out, "online-lu-net.log"), "w") as f:
        f.write("\n".join(net) + "\n")
    rep.check(group, "no network block in the online run", any("LU_NET block=none" in l for l in net),
              next((l.split("LU_NET", 1)[1] for l in net if "block=" in l), "no LU_NET block line"))
    probes = probe_results(net)
    rep.check(group, "in-app probe reached all external URLs (network present)",
              len(probes) == len(PROBE_URLS) and all(v.startswith("reachable") for v in probes.values()),
              " | ".join(probes.values()) or "no probe result")
    run(["xcrun", "simctl", "terminate", base_udid, BUNDLE_ID])


def offline(rep, base, out, expect, keep):
    group = "offline"
    _, base_udid, runtime, devtype = base
    name = f"LU-offline-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    rep.say(f"\n── offline: clean install on a new device {name} ({devtype}, {runtime}) ──")
    r = run(["xcrun", "simctl", "create", name, devtype, runtime])
    udid = r.stdout.strip()
    if not rep.check(group, "new simulator device created", r.returncode == 0 and udid, udid or r.stderr.strip()):
        return
    proxy = watch = None
    try:
        rep.check(group, "device booted", boot(udid), udid)
        listed = run(["xcrun", "simctl", "listapps", udid]).stdout
        rep.check(group, "app not on the device before install", BUNDLE_ID not in listed)
        for attempt in range(1, 4):
            inst = run(["xcrun", "simctl", "install", udid, APP_PATH])
            if inst.returncode == 0:
                break
            rep.say(f"  install attempt {attempt} failed: {inst.stderr.strip()[:300]}")
            time.sleep(10)
        if not rep.check(group, "install", inst.returncode == 0, f"attempt {attempt}"):
            return
        path, files = container_listing(udid)
        webkit = [f for f, _ in files if "WebKit" in f or f.startswith("Library/Caches/")]
        with open(os.path.join(out, "offline-container-before-launch.txt"), "w") as f:
            f.write(f"{stamp()}  data container {path}\n" + "".join(f"{s:>10}  {p}\n" for p, s in files))
        rep.check(group, "clean container before first launch (no WebKit data, no caches)",
                  path and not webkit, f"{len(files)} files, WebKit/cache files: {len(webkit)} "
                  f"(listing offline-container-before-launch.txt)")

        proxy = RefusingProxy()
        watch = SocketWatch(udid)
        time.sleep(1.5)
        rep.check(group, "refusing proxy listening before first launch",
                  True, f"127.0.0.1:{proxy.port} since {proxy.started}; loopback only")
        rep.say(f"  socket watcher: polling lsof every {watch.interval}s for device {udid}")
        since = stamp()
        ok, ui, shots = run_uitest("testOfflineWalkAndSearch", udid, out, {
            "LU_EXPECT": json.dumps(expect),
            "LU_BLOCK_PROXY": f"127.0.0.1:{proxy.port}",
            "LU_NET_PROBE": ",".join(PROBE_URLS),
        }, rep, group)
        time.sleep(1)
        watch.stop()
        proxy.stop()

        net = unified_log(udid, since)
        with open(os.path.join(out, "offline-lu-net.log"), "w") as f:
            f.write("\n".join(net) + "\n")
        block = next((l for l in net if "LU_NET block=" in l), "")
        rep.check(group, "app reports the block in place before its web view existed",
                  f"block=proxy 127.0.0.1:{proxy.port}" in block and "configured-before-webview=yes" in block,
                  block.split("LU_NET", 1)[-1].strip() or "no LU_NET block line")
        probes = probe_results(net)
        rep.check(group, "in-app probe: all external URLs blocked",
                  len(probes) == len(PROBE_URLS) and all(v.startswith("blocked") for v in probes.values()),
                  " | ".join(probes.values()) or "no probe result")
        with open(os.path.join(out, "offline-proxy.log"), "w") as f:
            json.dump({"listen": f"127.0.0.1:{proxy.port}", "started": proxy.started, "connections": proxy.log},
                      f, indent=2)
        hosts = sorted({re.sub(r"^CONNECT (\S+?):\d+.*", r"\1", c["request"]) for c in proxy.log})
        probe_hosts = sorted({re.sub(r"^https?://([^/]+)/.*", r"\1", u) for u in PROBE_URLS})
        rep.check(group, "proxy received the probe attempts (traffic really went to the block)",
                  set(probe_hosts) <= set(hosts), f"{len(proxy.log)} refused connection(s): {', '.join(hosts) or 'none'}")
        rep.say(f"  hosts the app tried other than the probe: {', '.join(set(hosts) - set(probe_hosts)) or 'none'}")

        app, webkit_s, other = watch.classify()
        with open(os.path.join(out, "offline-sockets.json"), "w") as f:
            json.dump({"device": udid, "polls": watch.polls, "interval_s": watch.interval,
                       "app_pids": sorted(watch.app_pids), "watched_processes": watch.watched, "app": app, "webkit": webkit_s, "other_device_processes": other},
                      f, indent=2)
        ext = [s for s in app + webkit_s if s["external"]]
        rep.check(group, "socket watcher saw the app process", bool(watch.app_pids),
                  f"pids {sorted(watch.app_pids)}, {watch.polls} polls; watched app/WebKit processes: "
                  + ", ".join(f"{n}({p})" for p, n in sorted(watch.watched.items())))
        rep.check(group, "no non-loopback socket from the app or WebKit processes", not ext,
                  f"{len(app) + len(webkit_s)} socket(s) seen, external: "
                  + (", ".join(f"{s['process']}:{s['socket']}" for s in ext) or "none"))
        other_ext = sorted({f"{s['process']}→{s['socket']}" for s in other if s["external"]})
        procs_ext = sorted({s["process"] for s in other if s["external"]})
        rep.say(f"  NOT BLOCKED (outside the app): {len(other_ext)} external socket(s) from {len(procs_ext)} simulated-iOS "
                f"system processes: {', '.join(procs_ext)}. The block is app-scoped, not device-wide.")
    finally:
        if watch:
            watch.stop()
        if proxy:
            proxy.stop()
        if keep:
            rep.say(f"  kept device {udid}")
        else:
            run(["xcrun", "simctl", "shutdown", udid])
            d = run(["xcrun", "simctl", "delete", udid])
            rep.say(f"  deleted temporary device {udid} (exit {d.returncode})")


# ── main ────────────────────────────────────────────────────────────────────

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    which = args[0] if args else "both"
    out = os.path.abspath(args[1] if len(args) > 1 else os.path.join(ROOT, "build", "device-tests"))
    keep = "--keep-device" in sys.argv
    os.makedirs(out, exist_ok=True)
    rep = Report(out)
    head = run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=ROOT).stdout.strip()
    rep.say(f"device_tests {which}  {stamp()} {time.strftime('%Z')}  commit {head}{'+dirty' if dirty else ''}")

    if run(["xcrun", "--find", "xcodebuild"]).returncode or run(["xcrun", "simctl", "help"]).returncode:
        rep.say("BLOCKED: no Xcode/simctl (set DEVELOPER_DIR)")
        rep.save()
        return 2
    rep.say(f"xcode: {' '.join(run(['xcodebuild', '-version']).stdout.split())}")
    cfg = json.load(open(os.path.join(ROOT, "capacitor.config.json")))
    listening = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"]).stdout
    busy = [p for p in DEV_PORTS if re.search(rf":{p} \(LISTEN\)", listening)]
    if "url" in cfg.get("server", {}) or busy:
        rep.say(f"FAIL: dev server or server.url present (ports {busy})")
        rep.save()
        return 1
    rep.say(f"dev server: none on {DEV_PORTS}; server.url unset")
    base = find_device(SIM_NAME)
    if not base:
        rep.say(f"BLOCKED: no simulator named {SIM_NAME}")
        rep.save()
        return 2
    rep.say(f"base simulator: {SIM_NAME} {base[1]} {base[2]}")

    # Release web bundle (no smoke driver), then the Debug app and the UI tests.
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
    if not boot(base[1]):
        rep.say("FAIL: base simulator did not boot")
        return 1
    dest = f"platform=iOS Simulator,id={base[1]}"
    ab = run(["xcodebuild", "-project", os.path.join(ROOT, "ios/App/App.xcodeproj"), "-scheme", "App",
              "-configuration", "Debug", "-destination", dest, "-derivedDataPath", APP_DERIVED, "build"], timeout=1200)
    open(os.path.join(out, "xcodebuild-app.log"), "w").write(ab.stdout + ab.stderr)
    if not rep.check("build", "app (Debug, simulator)", ab.returncode == 0, "xcodebuild-app.log"):
        return 1
    ub = run(["xcodebuild", "build-for-testing", "-project", UIT_PROJECT, "-scheme", "LUUITests",
              "-destination", dest, "-derivedDataPath", UIT_DERIVED], timeout=1200)
    open(os.path.join(out, "xcodebuild-uitests.log"), "w").write(ub.stdout + ub.stderr)
    if not rep.check("build", "UI tests (build-for-testing)", ub.returncode == 0, "xcodebuild-uitests.log"):
        return 1

    expect = expectations()
    with open(os.path.join(out, "expectations.json"), "w") as f:
        json.dump(expect, f, indent=2, ensure_ascii=False)
    rep.say(f"expectations (from www/blueplaques/data): walk {WALK} stops 1–3 "
            f"{[s['id'] for s in expect['walk']['stops']]}, pin {PIN_ID}, search {SEARCH['id']}")

    if which in ("online", "both"):
        online(rep, base[1], out, expect)
    if which in ("offline", "both"):
        offline(rep, base, out, expect, keep)

    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\ndevice_tests: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / "
            f"{len(failed)} fail / 0 skip")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
