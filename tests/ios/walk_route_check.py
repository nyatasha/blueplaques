#!/usr/bin/env python3
"""
Walk route overview, checked in the iOS bundle in headless Chrome (desktop
Chrome at iPhone size: a logic and layout check, not an iOS result).

    python3 tests/ios/walk_route_check.py <out-dir> [--no-build] [--width 375 --height 667] [--text 1.6]

For every curated walk in data/walks.json:
  W1  the overview map shows N markers numbered 1..N, in the authored order
  W2  the drawn line visits every stop in that order, ending at the final stop
      (line vertices = authored stop coordinates, compared to 1e-5 degrees)
  W3  start and finish markers are distinct; every marker is inside the view on
      first opening (the whole route fits)
  W4  map tap on stop 2 selects list entry 2 and the card "Stop 2 of N";
      Next → stop 3 (marker, card and list move together); line still drawn
  W5  zoom in, "Show full route" → every marker back in view
  W6  switching walks leaves no marker or line of the previous walk
  W7  plaque details → back to the walk keeps the selected stop and the zoom
Also reports stops with missing coordinates or broken plaque references.
Writes results.json and screenshots to <out-dir>.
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

results = []


def check(name, ok, detail=""):
    results.append({"check": name, "pass": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def arg(name, default):
    return type(default)(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


STATE = """(() => {
  const m = document.querySelector('#walk-route-map');
  if (!m) return null;
  const pins = [...m.querySelectorAll('.route-pin')];
  const rect = m.getBoundingClientRect();
  const inView = pins.map(p => { const r = p.getBoundingClientRect();
    return r.left >= rect.left - 1 && r.right <= rect.right + 1 && r.top >= rect.top - 1 && r.bottom <= rect.bottom + 1; });
  const s = __lu.route();
  return {
    walk: m.dataset.walk, line: m.dataset.line, selected: m.dataset.selected,
    numbers: pins.map(p => p.textContent.trim()),
    classes: pins.map(p => p.className),
    inView, paths: m.querySelectorAll('path.route-line').length,
    allPaths: m.querySelectorAll('.leaflet-overlay-pane path').length,
    card: document.querySelector('#walk-step-count')?.textContent.trim(),
    cardName: document.querySelector('#walk-step-title')?.textContent.trim(),
    cardAddr: document.querySelector('#walk-step-address-text')?.textContent.trim(),
    listSel: [...document.querySelectorAll('.walk-route .walk-stop.selected')].map(n => n.dataset.index),
    state: s,
  };
})()"""

# A nudged marker's leader ends at its true spot; no other marker's number may lie under it.
LEADERS = r"""(() => {
  const mid = e => { const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };
  const wraps = [...document.querySelectorAll('#walk-route-map .route-pin-wrap')];
  return wraps.flatMap(w => {
    const leader = w.querySelector('.route-pin-leader');
    if (!leader) return [];
    const [x, y] = mid(w.querySelector('.route-pin')), [mx, my] = mid(leader), dx = 2 * (mx - x), dy = 2 * (my - y);
    return wraps.filter(o => o !== w).filter(o => {
      const [px, py] = mid(o.querySelector('.route-pin'));
      const t = Math.max(0, Math.min(1, ((px - x) * dx + (py - y) * dy) / (dx * dx + dy * dy || 1)));
      return Math.hypot(x + t * dx - px, y + t * dy - py) < 12;
    }).map(o => w.textContent.trim() + ' over ' + o.textContent.trim());
  });
})()"""


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--") and not a.replace('.', '').isdigit()]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "walk-route"))
    os.makedirs(out, exist_ok=True)
    w, h, text = arg("--width", 402), arg("--height", 874), arg("--text", 1.0)
    if "--no-build" not in sys.argv:
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ios", "build_www.py")], check=True)
    walks = json.load(open(os.path.join(ROOT, "www", "blueplaques", "data", "walks.json")))["walks"]
    geo = json.load(open(os.path.join(ROOT, "www", "blueplaques", "data", "plaques.geojson")))
    coords = {str(f["properties"]["id"]): f["geometry"]["coordinates"] for f in geo["features"]}
    broken = [(wk["slug"], s["id"]) for wk in walks for s in wk["stops"] if str(s["id"]) not in coords]
    check("W0 every stop resolves to a plaque with coordinates", not broken, f"broken={broken}")

    httpd, port, _ = serve(os.path.join(ROOT, "www"))
    browser = Chrome(width=w, height=h)
    try:
        browser.set_viewport(w, h, mobile=True, scale=2)
        base = f"http://localhost:{port}/blueplaques/index.html"
        browser.navigate(base)
        browser.wait_for("!!window.__lu && document.querySelectorAll('.pin, .cluster').length > 0", timeout=60)
        if text != 1.0:
            browser.evaluate(f"void document.documentElement.style.setProperty('font-size', '{16 * text}px')", False)
        browser.evaluate("void document.querySelector('.tab[data-tab=walks]').click()", False)
        prev = None
        for wk in walks:
            slug, n = wk["slug"], len(wk["stops"])
            browser.evaluate(f"void document.querySelector('[data-act=open-walk][data-walk=\"{slug}\"]')"
                             f"?.click() ?? document.querySelector('[data-act=back]')?.click()", False)
            if not browser.evaluate(f"document.querySelector('#walk-route-map')?.dataset.walk === '{slug}'", False):
                browser.evaluate("void document.querySelector('[data-act=back]')?.click()", False)
                time.sleep(0.3)
                browser.evaluate(f"void document.querySelector('[data-act=open-walk][data-walk=\"{slug}\"]').click()", False)
            browser.wait_for(f"document.querySelector('#walk-route-map')?.dataset.walk === '{slug}'", timeout=20)
            time.sleep(1.5)
            st = browser.evaluate(STATE, False)
            expect_line = ";".join(f"{coords[str(s['id'])][1]:.5f},{coords[str(s['id'])][0]:.5f}" for s in wk["stops"])
            check(f"W1 {slug}: markers numbered 1..{n} in order", st["numbers"] == [str(i + 1) for i in range(n)],
                  f"got={st['numbers']}")
            check(f"W2 {slug}: one line through all {n} stops in authored order, ending at the last",
                  st["line"] == expect_line and st["paths"] == 1, f"paths={st['paths']}")
            looks = browser.evaluate("JSON.stringify([...document.querySelectorAll('#walk-route-map .route-pin-start, "
                                     "#walk-route-map .route-pin-finish')].map(e => { const c = getComputedStyle(e); "
                                     "return [c.borderTopLeftRadius, c.backgroundColor]; }))", False)
            looks = json.loads(looks)
            check(f"W3 {slug}: distinct start/finish (shape), whole route in view on first open",
                  "route-pin-start" in st["classes"][0] and "route-pin-finish" in st["classes"][-1]
                  and len(looks) == 2 and looks[0][0] != looks[1][0] and all(st["inView"]),
                  f"inView={st['inView']} start/finish={looks}")
            crossed = browser.evaluate(LEADERS, False)
            check(f"W8 {slug}: no leader line runs across another stop's number", not crossed, str(crossed))
            if prev:
                check(f"W6 {slug}: nothing left from {prev}", st["state"]["markers"] == n
                      and st["allPaths"] == 2, f"markers={st['state']['markers']} paths={st['allPaths']}")
            if slug == "chelsea-riverside":
                browser.evaluate("void document.querySelector('[data-act=route-fit]').click()", False)
                time.sleep(1.2)
                browser.evaluate("void document.querySelector('.walk-overview').scrollIntoView({block:'start'})", False)
                time.sleep(0.8)
                browser.screenshot(os.path.join(out, f"chelsea-whole-{w}x{h}.png"))
            prev = slug

        # Interaction checks on a walk with ≥ 3 stops (Chelsea Riverside, 8 stops).
        slug = "chelsea-riverside"
        browser.evaluate("void document.querySelector('[data-act=back]').click()", False)
        time.sleep(0.3)
        browser.evaluate(f"void document.querySelector('[data-act=open-walk][data-walk=\"{slug}\"]').click()", False)
        browser.wait_for(f"document.querySelector('#walk-route-map')?.dataset.walk === '{slug}'", timeout=20)
        time.sleep(1)
        browser.evaluate("void document.querySelector('.walk-overview').scrollIntoView({block:'start'})", False)
        time.sleep(0.5)
        # a real tap on marker 2 (mouse events at its centre)
        box = browser.evaluate("(() => { const r = document.querySelector('.route-pin[data-index=\"1\"]').getBoundingClientRect();"
                               " return [r.left + r.width / 2, r.top + r.height / 2]; })()", False)
        for t in ("mousePressed", "mouseReleased"):
            browser.call("Input.dispatchMouseEvent", {"type": t, "x": box[0], "y": box[1], "button": "left", "clickCount": 1})
        time.sleep(0.8)
        st = browser.evaluate(STATE, False)
        n = len(walks[[x["slug"] for x in walks].index(slug)]["stops"])
        check("W4a map tap on marker 2 selects card + list entry 2",
              st["selected"] == "1" and st["card"] == f"Stop 2 of {n}" and st["listSel"] == ["1"],
              f"card={st['card']} list={st['listSel']} name={st['cardName']}")
        browser.screenshot(os.path.join(out, f"chelsea-stop2-selected-{w}x{h}.png"))
        browser.evaluate("void document.querySelector('#walk-step [data-act=step-next]').click()", False)
        time.sleep(0.8)
        st = browser.evaluate(STATE, False)
        check("W4b Next → stop 3: marker, card and list move together, line still drawn",
              st["selected"] == "2" and st["card"] == f"Stop 3 of {n}" and st["listSel"] == ["2"] and st["paths"] == 1,
              f"card={st['card']} {st['cardName']} / {st['cardAddr']}")
        browser.evaluate("void document.querySelector('.walk-overview').scrollIntoView({block:'start'})", False)
        time.sleep(0.5)
        browser.screenshot(os.path.join(out, f"chelsea-stop3-selected-{w}x{h}.png"))
        # list entry 5 → marker 5
        browser.evaluate("void document.querySelector('.walk-route .walk-stop[data-index=\"4\"]').click()", False)
        time.sleep(1)
        st = browser.evaluate(STATE, False)
        check("W4c list entry 5 highlights marker 5 and shows its name and address",
              st["selected"] == "4" and st["card"] == f"Stop 5 of {n}" and bool(st["cardAddr"]),
              f"{st['cardName']} / {st['cardAddr']}")
        # W5 zoom in, then show full route
        browser.evaluate("void __lu.routeMap().setZoom(18, {animate:false})", False)
        time.sleep(0.8)
        z_in = browser.evaluate(STATE, False)
        browser.evaluate("void document.querySelector('[data-act=route-fit]').click()", False)
        time.sleep(1)
        st = browser.evaluate(STATE, False)
        check("W5 zoomed in (some markers off-screen), Show full route brings all back",
              not all(z_in["inView"]) and all(st["inView"]), f"before={z_in['inView']} after={st['inView']}")
        # W7 open plaque details, then back to the walk
        # Zoom in on stop 5 first, so "the view survived" means more than "still at the fitted zoom".
        browser.evaluate("void __lu.routeMap().setZoom(16, {animate: false})", False)
        time.sleep(0.8)
        VIEW = "JSON.stringify({z: __lu.routeMap().getZoom(), c: __lu.routeMap().getCenter()})"
        view_before = json.loads(browser.evaluate(VIEW, False))
        browser.evaluate("void document.querySelector('#walk-step [data-act=step-details]').click()", False)
        browser.wait_for("document.querySelector('#sheet-plaque.open') !== null", timeout=20)
        time.sleep(1.5)
        photo = browser.evaluate("document.querySelectorAll('#sheet-plaque img').length", False)
        browser.evaluate("void document.querySelector('#plaque-close').click()", False)
        time.sleep(1.2)
        st = browser.evaluate(STATE, False)
        view_after = json.loads(browser.evaluate(VIEW, False))
        same_view = view_after["z"] == view_before["z"] == 16 and \
            abs(view_after["c"]["lat"] - view_before["c"]["lat"]) < 1e-6 and abs(view_after["c"]["lng"] - view_before["c"]["lng"]) < 1e-6
        check("W7 the plaque card shows no photo", photo == 0, f"images={photo}")
        check("W7 zoom 16 → plaque details → close: stop 5 still selected, same zoom and centre",
              st and st["selected"] == "4" and st["card"] == f"Stop 5 of {n}" and same_view,
              f"view {view_before}->{view_after} card={st and st['card']} photo={photo}")
        check("no page errors", not browser.evaluate("(window.__luErrors || []).length", False),
              str(browser.evaluate("(window.__luErrors || []).slice(0, 3)", False)))
    finally:
        browser.close()
        httpd.shutdown()
    json.dump(results, open(os.path.join(out, "results.json"), "w"), indent=2)
    fails = [r for r in results if not r["pass"]]
    print(f"walk_route_check: {len(results) - len(fails)} pass, {len(fails)} fail")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
