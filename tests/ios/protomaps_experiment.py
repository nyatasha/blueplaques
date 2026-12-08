#!/usr/bin/env python3
"""
iOS basemap experiment: today's Esri raster tiles vs a bundled Protomaps
PMTiles extract, drawn in the real app at phone size.

    python3 tests/ios/protomaps_experiment.py <extract.pmtiles> <out-dir> [--max-data-zoom N] [--flavor F]

Starts two local servers in this process (stopped on exit):
  esri      the app exactly as checked out
  pmtiles   the same app with BASEMAP swapped for PMTILES_BASEMAP at serve time
            (js/config.js is rewritten in the response only) and the extract
            served at basemap/london.pmtiles with HTTP Range support

For each variant it records every network request, screenshots four views
(390x844 @2x) and times how long each view takes to finish drawing. It then
runs the full smoke suite against the pmtiles variant. Nothing is sent to
GoatCounter: on localhost the analytics adapter loads but does not send.

Outputs in <out-dir>: <variant>-<view>.png, compare.html, results.json, summary.md
"""

import functools
import http.server
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from cdp import PROJECT_ROOT, run_smoke  # noqa: E402  (tests/cdp.py)
from ios.audit_requests import Recorder, redact  # noqa: E402

VIEWS = [  # name, lat, lng, zoom, what it shows
    ("city", 51.5074, -0.1278, 12, "MAP_START: all of central London"),
    ("chelsea", 51.4846, -0.1700, 15, "Chelsea Riverside walk area"),
    ("street", 51.4858, -0.1609, 17, "Oscar Wilde 287, Tite Street (beyond both data zooms)"),
    ("outer", 51.45373, -0.41016, 18, "Freddie Mercury 41802, Feltham (max zoom, outer London)"),
]


class Handler(http.server.SimpleHTTPRequestHandler):
    """Static files with byte-range support, plus the pmtiles variant's overrides."""

    pmtiles_path = None   # set on a subclass for the pmtiles variant
    max_data_zoom = 15
    flavor = "light"

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if self.pmtiles_path and path == "/js/config.js":
            return self._send_bytes(self._patched_config(), "text/javascript")
        if self.pmtiles_path and path == "/basemap/london.pmtiles":
            return self._send_file(self.pmtiles_path, "application/octet-stream")
        local = self.translate_path(self.path)
        if os.path.isfile(local) and self.headers.get("Range"):
            return self._send_file(local, self.guess_type(local))
        return super().do_GET()

    def _patched_config(self):
        with open(os.path.join(PROJECT_ROOT, "js", "config.js"), encoding="utf-8") as f:
            src = f.read()
        src, n = re.subn(r"export const BASEMAP = \{", "export const ESRI_BASEMAP = {", src)
        assert n == 1, "BASEMAP declaration not found in js/config.js"
        src += ("\nexport const BASEMAP = { ...PMTILES_BASEMAP, "
                f"maxNativeZoom: {int(self.max_data_zoom)}, flavor: {json.dumps(self.flavor)} }};\n")
        return src.encode("utf-8")

    def _send_bytes(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, local, ctype):
        size = os.path.getsize(local)
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if m:
            start = int(m.group(1)) if m.group(1) else size - int(m.group(2))
            end = int(m.group(2)) if m.group(1) and m.group(2) else size - 1
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            start, end = 0, size - 1
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with open(local, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(left, 1 << 16))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def serve(handler_cls):
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(handler_cls, directory=PROJECT_ROOT))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# Every basemap GridLayer fires 'load' once all tiles for the new view are drawn.
ARM = ("(() => { window.__drawnMs = null; let pending = 0; const t0 = performance.now();"
       " __lu.map().eachLayer(l => { if (l instanceof L.GridLayer) { pending++;"
       " l.once('load', () => { if (--pending === 0) window.__drawnMs = performance.now() - t0; }); } });"
       " return pending; })()")
DRAWN = "window.__drawnMs !== null"
SEEN_INVITE = ("localStorage.setItem('londonUncovered:v0', JSON.stringify({version: 1, collected: {},"
               " unlockedAchievements: {}, completedQuests: {}, settings: {locationInviteSeen: true}})); 0")


def run_variant(name, port, out_dir):
    base = f"http://localhost:{port}/"
    browser = Recorder(width=390, height=844)
    result = {"variant": name, "views": {}, "errors": []}
    try:
        browser.set_viewport(390, 844, mobile=True, scale=2)
        browser.call("Network.enable")
        browser.call("Runtime.enable")
        # A returning player: no location invite sheet over the map.
        browser.navigate(base + "robots.txt")
        browser.evaluate(SEEN_INVITE, False)
        t0 = time.time()
        browser.navigate(base)
        browser.wait_for("!!window.__lu && document.getElementById('boot').hidden", timeout=60)
        browser.wait_for("document.querySelectorAll('.leaflet-tile-loaded').length > 0", timeout=60)
        result["boot_to_first_tiles_s"] = round(time.time() - t0, 2)
        time.sleep(1.5)
        for view, lat, lng, zoom, what in VIEWS:
            # Step away first so every view is a fresh set of tiles that fires 'load'.
            browser.evaluate("__lu.map().setView([51.75, -0.9], 9, {animate:false}); 0", False)
            time.sleep(1.0)
            browser.evaluate(ARM, False)
            browser.evaluate(f"__lu.map().setView([{lat},{lng}], {zoom}, {{animate:false}}); 0", False)
            ok = browser.wait_for(DRAWN, timeout=60)
            drawn_s = round((browser.evaluate("window.__drawnMs", False) or 0) / 1000, 2)
            time.sleep(1.0)  # let late labels settle before the picture
            shot = os.path.join(out_dir, f"{name}-{view}.png")
            browser.screenshot(shot)
            result["views"][view] = {
                "zoom": zoom, "what": what, "drawn": bool(ok), "drawn_s": drawn_s,
                "tiles": browser.evaluate("document.querySelectorAll('.leaflet-tile-loaded').length", False),
                "screenshot": os.path.basename(shot),
            }
        result["attribution"] = browser.evaluate(
            "document.querySelector('.leaflet-control-attribution')?.textContent.trim()", False)
        result["js_heap_mb"] = browser.evaluate(
            "performance.memory ? +(performance.memory.usedJSHeapSize/1e6).toFixed(1) : null", False)
        browser.call("Runtime.evaluate", {"expression": "1"})  # flush trailing events
    finally:
        browser.close()

    reqs, sizes, ranges = {}, {}, 0
    for ev in browser.events:
        m, p = ev["method"], ev.get("params", {})
        if m == "Network.requestWillBeSent":
            reqs[p["requestId"]] = p["request"]["url"]
            if "Range" in p["request"].get("headers", {}) or "range" in p["request"].get("headers", {}):
                ranges += 1
        elif m == "Network.loadingFinished":
            sizes[p["requestId"]] = p.get("encodedDataLength", 0)
        elif m == "Runtime.exceptionThrown":
            result["errors"].append(p["exceptionDetails"].get("exception", {}).get("description")
                                    or p["exceptionDetails"].get("text"))
    hosts = Counter()
    host_bytes = Counter()
    tile_hosts = Counter()
    for rid, url in reqs.items():
        u = urllib.parse.urlsplit(url)
        host = u.netloc or u.scheme
        hosts[host] += 1
        host_bytes[host] += sizes.get(rid, 0)
        if "/tile/" in u.path or u.path.endswith(".pmtiles"):
            tile_hosts[host] += 1
    result["requests_total"] = len(reqs)
    result["requests_by_host"] = dict(hosts)
    result["bytes_by_host"] = dict(host_bytes)
    result["tile_requests_by_host"] = dict(tile_hosts)
    result["range_requests"] = ranges
    result["sample_urls"] = sorted({redact(u) for u in reqs.values()
                                    if "/tile/" in u or u.endswith(".pmtiles")})[:6]
    return result


def main():
    args = sys.argv[1:]
    if len(args) < 2:
        print(__doc__)
        return 2
    pmtiles, out_dir = os.path.abspath(args[0]), os.path.abspath(args[1])
    max_dz = int(args[args.index("--max-data-zoom") + 1]) if "--max-data-zoom" in args else 15
    flv = args[args.index("--flavor") + 1] if "--flavor" in args else "light"
    os.makedirs(out_dir, exist_ok=True)

    class PmHandler(Handler):
        pmtiles_path = pmtiles
        max_data_zoom = max_dz
        flavor = flv

    esri, pm = serve(Handler), serve(PmHandler)
    try:
        results = {
            "extract": {"path": pmtiles, "bytes": os.path.getsize(pmtiles), "max_data_zoom": max_dz,
                        "flavor": flv},
            "date": time.strftime("%Y-%m-%d %H:%M %Z"),
            "variants": [run_variant("esri", esri.server_port, out_dir),
                         run_variant("pmtiles", pm.server_port, out_dir)],
        }
        print("── smoke suite against the pmtiles variant ──")
        results["smoke_pmtiles_exit"] = run_smoke(str(pm.server_port))
    finally:
        esri.shutdown()
        pm.shutdown()

    with open(os.path.join(out_dir, "results.json"), "w") as f:
        json.dump(results, f, indent=2)

    rows = "".join(
        f"<tr><th>{v[0]} · z{v[3]}<br><small>{v[4]}</small></th>"
        f"<td><img src='esri-{v[0]}.png'></td><td><img src='pmtiles-{v[0]}.png'></td></tr>"
        for v in VIEWS)
    with open(os.path.join(out_dir, "compare.html"), "w") as f:
        f.write("<!doctype html><meta charset=utf-8><title>Esri vs Protomaps</title>"
                "<style>body{font:14px system-ui;margin:16px}img{width:390px;border:1px solid #ccc}"
                "th{text-align:left;vertical-align:top;width:160px}</style>"
                f"<h1>Esri (today) vs Protomaps extract</h1><p>{results['date']}</p>"
                f"<table><tr><th></th><th>Esri</th><th>Protomaps</th></tr>{rows}</table>")

    lines = [f"# Basemap experiment · {results['date']}", "",
             f"Extract: `{os.path.basename(pmtiles)}`, {results['extract']['bytes'] / 1e6:.1f} MB, "
             f"data to z{max_dz}, flavor `{flv}`", "",
             "| | esri | pmtiles |", "|---|---|---|"]
    e, p = results["variants"]
    lines.append(f"| boot → first tiles (s) | {e['boot_to_first_tiles_s']} | {p['boot_to_first_tiles_s']} |")
    for v in VIEWS:
        a, b = e["views"][v[0]], p["views"][v[0]]
        lines.append(f"| {v[0]} z{v[3]} drawn (s) | {a['drawn_s']}{'' if a['drawn'] else ' ✗'} "
                     f"| {b['drawn_s']}{'' if b['drawn'] else ' ✗'} |")
    for key in ("requests_total", "tile_requests_by_host", "range_requests", "js_heap_mb",
                "attribution", "errors"):
        lines.append(f"| {key} | {e.get(key)} | {p.get(key)} |")
    lines.append(f"\nSmoke suite against pmtiles variant: exit {results['smoke_pmtiles_exit']}")
    with open(os.path.join(out_dir, "summary.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if results["smoke_pmtiles_exit"] == 0 and not p["errors"] and \
        all(v["drawn"] for v in p["views"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
