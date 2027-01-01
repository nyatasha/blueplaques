#!/usr/bin/env python3
"""
Walk, search and category flow in headless Chrome, with map tiles and photos
failing. A desktop-Chrome check, not an iOS result.

    python3 tests/ios/outage_smoke.py web    [evidence-dir]   # the website, tile + photo hosts blocked
    python3 tests/ios/outage_smoke.py bundle [evidence-dir]   # the iOS bundle (www/): no photos, street map bundled

`web` serves the repo in-process and blocks, through DevTools
(Network.setBlockedURLs), every basemap tile host and every photo host the
site uses, plus the analytics script. Leaflet still loads from unpkg: the
website cannot run without it, and the app bundles it. The run asserts that
tiles were requested and every one failed, and that the plaque opened has a
card shows its text with no photo or empty frame.

Then tests/ios/walk_flow.js taps through the fixture walk stop by stop, opens
stop 2's details, steps along from the sheet, searches the catalogue and picks
a category. Expected values are read here from the data the page loads.
Exit 0 only on PASS. Starts and stops its own server; leaves nothing running.
"""

import functools
import http.server
import json
import os
import socketserver
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
from cdp import Chrome  # noqa: E402
sys.path.insert(0, HERE)
from range_server import serve as serve_dir  # noqa: E402

WALK = "chelsea-riverside"                       # Session 1 fixture walk
SEARCH = {"query": "freddie mercury", "id": "41802"}
CATEGORY = {"query": "music", "slug": "music", "label": "Music"}
BLOCKED = ["*arcgisonline.com*", "*cartocdn.com*", "*tile.openstreetmap.org*",
           "*wikimedia.org*", "*staticflickr.com*", "*static.flickr.com*",
           "*geograph.org.uk*", "*gc.zgo.at*", "*goatcounter.com*"]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def expectations(data_dir):
    with open(os.path.join(data_dir, "plaques.geojson"), encoding="utf-8") as f:
        feats = json.load(f)["features"]
    by = {str(ft["properties"]["id"]): ft["properties"] for ft in feats}
    with open(os.path.join(data_dir, "walks.json"), encoding="utf-8") as f:
        walks = json.load(f)["walks"]
    walk = next(w for w in walks if w["slug"] == WALK)
    ids = [str(s["id"]) for s in walk["stops"]]
    stop = lambda i: {"id": ids[i], "title": by[ids[i]]["title"], "address": by[ids[i]]["address"]}
    return {
        "walk": WALK, "walkCount": len(walks), "stopCount": len(ids), "ids": ids,
        "stops": [stop(0), stop(1), stop(2)],
        "search": {**SEARCH, "title": by[SEARCH["id"]]["title"]},
        "category": {**CATEGORY, "count": sum(1 for p in by.values() if p.get("category") == CATEGORY["slug"])},
    }


def main(mode, out):
    os.makedirs(out, exist_ok=True)
    if mode == "bundle":
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ios", "build_www.py")], check=True)
        serve, path, data = os.path.join(ROOT, "www"), "/blueplaques/index.html", os.path.join(ROOT, "www", "blueplaques", "data")
    else:
        serve, path, data = ROOT, "/index.html", os.path.join(ROOT, "data")
    expect = expectations(data)
    # With HTTP Range, as Capacitor serves bundled files (the street map is read in ranges).
    httpd, port, _ = serve_dir(serve)
    browser = Chrome(width=390, height=844)
    log = []
    say = lambda s: (print(s), log.append(s))
    try:
        browser.set_viewport(390, 844, mobile=True, scale=2)
        if mode == "web":
            browser.call("Network.enable")
            browser.call("Network.setBlockedURLs", {"urls": BLOCKED})
            say(f"outage_smoke: blocked URL patterns (DevTools, this tab only): {', '.join(BLOCKED)}")
        url = f"http://localhost:{port}{path}"
        say(f"outage_smoke [{mode}]: {url}")
        browser.navigate(url)
        if not browser.wait_for("!!window.__lu && document.getElementById('boot').hidden", timeout=60):
            say("outage_smoke: app did not boot")
            return 1
        outage = {}
        if mode == "web":
            browser.wait_for("document.querySelectorAll('img.leaflet-tile').length > 4", timeout=20)
            time.sleep(2.5)
            outage["tiles"] = browser.evaluate("""(() => { const t = [...document.querySelectorAll('img.leaflet-tile')];
                return { requested: t.length, failed: t.filter(i => i.complete && i.naturalWidth === 0).length,
                         sample: t[0] && t[0].src }; })()""", False)
        with open(os.path.join(HERE, "walk_flow.js"), encoding="utf-8") as f:
            browser.evaluate(f.read(), False)
        result = browser.evaluate(f"window.luWalkFlow({json.dumps(expect)})", True, timeout=120)

        # Screens for the record: stop 2 on the card, then its details.
        browser.evaluate(f"""(async () => {{
            document.querySelector('#plaque-close')?.click();
            document.querySelector('.tab[data-tab="walks"]').click();
            await new Promise(r => setTimeout(r, 300));
            document.querySelector('#walks-body [data-act="back"]')?.click();
            document.querySelector('[data-walk="{WALK}"]').click();
            await new Promise(r => setTimeout(r, 300));
            document.querySelector('#walk-step [data-act="step-next"]').click();   // a walk's page opens at the first stop still to find
            document.querySelector('#walk-step').scrollIntoView({{block: 'start'}});
        }})()""", True)
        time.sleep(0.6)
        browser.screenshot(os.path.join(out, f"{mode}-walk-step2.png"))
        browser.evaluate("document.querySelector('#walk-step [data-act=\"step-details\"]').click()", False)
        time.sleep(1.2)
        if mode == "web":
            s2 = expect["stops"][1]["id"]
            outage["photo"] = browser.evaluate(f"""(() => ({{
                title: !!document.querySelector('#plaque-body').textContent.includes(window.__lu.state.byId.get('{s2}').title),
                media: document.querySelectorAll('#sheet-plaque img, #sheet-plaque [class*=thumb], #sheet-plaque [class*=hero]').length }}))()""", False)
        browser.screenshot(os.path.join(out, f"{mode}-details-step2.png"))

        checks = result["checks"]
        if mode == "web":
            t, p = outage["tiles"], outage["photo"]
            checks.insert(0, {"name": "outage: tiles requested and all failed",
                              "ok": t["requested"] > 0 and t["failed"] == t["requested"],
                              "detail": f"{t['failed']}/{t['requested']} failed, e.g. {t['sample']}"})
            checks.insert(1, {"name": "stop 2's card has its text and no photo or empty frame",
                              "ok": p["title"] and not p["media"], "detail": json.dumps(p)})
        else:
            env = browser.evaluate("JSON.stringify(window.LU_ENV)", False)
            checks.insert(0, {"name": "bundle: packaged env, bundled street map", "ok": '"basemap":"pmtiles"' in (env or ""),
                              "detail": env})
        failed = [c for c in checks if not c["ok"]]
        for c in checks:
            say(f"  {'ok  ' if c['ok'] else 'FAIL'} {c['name']}  {c.get('detail', '')}")
        verdict = "PASS" if not failed else "FAIL"
        say(f"outage_smoke [{mode}]: {verdict} passed={len(checks) - len(failed)} failed={len(failed)}")
        with open(os.path.join(out, f"{mode}-outage-smoke.json"), "w") as f:
            json.dump({"mode": mode, "url": url, "blocked": BLOCKED if mode == "web" else [],
                       "expect": expect, "outage": outage, "checks": checks, "verdict": verdict}, f, indent=2,
                      ensure_ascii=False)
        return 0 if verdict == "PASS" else 1
    finally:
        browser.close()
        httpd.shutdown()


if __name__ == "__main__":
    m = sys.argv[1] if len(sys.argv) > 1 else "web"
    sys.exit(main(m, sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "build", f"outage-{m}")))
