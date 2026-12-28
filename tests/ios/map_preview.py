#!/usr/bin/env python3
"""
Look at the iOS bundle's offline street map in headless Chrome (desktop
Chrome, iPhone-sized viewport: a quick design check, not an iOS result).

    python3 tests/ios/map_preview.py <out-dir> [--no-build] [--scale 3]

Builds the release bundle (unless --no-build), serves www/ with HTTP Range
(tests/ios/range_server.py), and saves:
  1-overview.png   first screen (London overview, as the app starts)
  2-tite-street.png  Walks › Chelsea Riverside › stop 1 › Plaque details
                     (the real walk-stop path), exactly as the app opens it
  3-outer.png      Red House, Bexleyheath (the easternmost plaque) at zoom 16
  4-north-edge.png the northern edge of the map at zoom 13 (camera limits)
plus timings, Range reads and the JS heap in preview.json. The iPhone 17 safe
areas are applied (CSS --safe-t / --safe-b), as on the simulator.
"""

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from cdp import Chrome  # noqa: E402
from range_server import serve  # noqa: E402

TILES_DRAWN = ("Array.from(document.querySelectorAll('.leaflet-tile-container canvas, canvas.leaflet-tile'))"
               ".filter(c => c.width > 0).length")


def insets(browser):
    """iPhone 17 safe areas (62 pt status bar, 34 pt home indicator), which
    headless Chrome does not have, so the controls sit where they do on iOS."""
    browser.evaluate("void (document.documentElement.style.setProperty('--safe-t', '62px'),"
                     " document.documentElement.style.setProperty('--safe-b', '34px'),"
                     " window.__lu && __lu.map().invalidateSize())", False)
    time.sleep(0.5)


def settle(browser, seconds=2.5):
    """Wait until no Range read has arrived for `seconds` (the map is drawn)."""
    time.sleep(seconds)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "map-preview"))
    scale = int(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 2
    os.makedirs(out, exist_ok=True)
    if "--no-build" not in sys.argv:
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ios", "build_www.py")], check=True)
    httpd, port, log = serve(os.path.join(ROOT, "www"))
    browser = Chrome(width=402, height=874)
    result = {}
    try:
        browser.set_viewport(402, 874, mobile=True, scale=scale)
        base = f"http://localhost:{port}/blueplaques/index.html"
        t0 = time.time()
        browser.navigate(base)
        browser.wait_for("!!window.__lu && document.querySelectorAll('.pin, .cluster').length > 0", timeout=60)
        browser.wait_for(TILES_DRAWN + " > 0", timeout=30)
        insets(browser)
        result["first_tiles_s"] = round(time.time() - t0, 2)
        # Dismiss the website-only location invitation if it is up (the app has none).
        settle(browser, 3)
        result["overview_zoom"] = browser.evaluate("__lu.map().getZoom()", False)
        browser.screenshot(os.path.join(out, "1-overview.png"))

        browser.navigate(base + "?walk=chelsea-riverside")
        browser.wait_for("!!document.querySelector('[data-act=step-details]')", timeout=60)
        insets(browser)
        browser.evaluate("document.querySelector('[data-act=step-details]').click()", False)
        browser.wait_for("document.querySelector('#sheet-plaque.open') !== null", timeout=20)
        settle(browser, 3)
        result["walk_stop_sheet_state"] = browser.evaluate("document.querySelector('#sheet-plaque').dataset.state", False)
        result["walk_stop_zoom"] = browser.evaluate("__lu.map().getZoom()", False)
        browser.screenshot(os.path.join(out, "2-tite-street.png"))   # as the app opens it, no camera change

        browser.evaluate("document.querySelector('#plaque-close')?.click()", False)
        browser.evaluate("__lu.open('433')", False)
        settle(browser, 4)
        browser.screenshot(os.path.join(out, "3-outer.png"))
        browser.evaluate("document.querySelector('#plaque-close')?.click()", False)
        browser.evaluate("void __lu.map().setView([51.72, -0.08], 13, {animate:false})", False)
        settle(browser, 3)
        result["north_edge_centre"] = browser.evaluate(
            "(() => { const c = __lu.map().getCenter(); return [c.lat, c.lng]; })()", False)
        browser.screenshot(os.path.join(out, "4-north-edge.png"))
        result["js_heap_mb"] = browser.evaluate(
            "Math.round(performance.memory ? performance.memory.usedJSHeapSize / 1e6 : -1)", False)
        result["range_reads"] = len([r for r in log if r[2] == 206])
        result["range_bytes"] = sum(r[3] for r in log if r[2] == 206)
        result["whole_file_reads"] = [r for r in log if "pmtiles" in r[0] and r[2] != 206]
        result["errors"] = browser.evaluate("(window.__luErrors || []).slice(0, 5)", False)
    finally:
        browser.close()
        httpd.shutdown()
    json.dump(result, open(os.path.join(out, "preview.json"), "w"), indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
