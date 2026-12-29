#!/usr/bin/env python3
"""
The header and the map controls at every text size and collection size.

    python3 tests/header.test.py [--shots DIR]

Opens the real app in headless Chrome with a real save (0, 42 or all 1,001
plaques), sets the root font size the way the iOS app does for Dynamic Type
(scripts/ios/shell/text-size.js: up to 1.6×), and checks that

  - the product name grows in full proportion to the text size, and is never
    clipped, shortened or covered;
  - name, counter, About, search, filters and the category row never overlap;
  - every main control is on screen and is what a tap at its centre reaches;
  - at the default size the layout is the usual one: one row, controls at 62px.

tests/ios/location_tests.py checks the same in the installed app (WebKit).
"""

import functools
import http.server
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from cdp import Chrome, MOCK_TILES, TILE_HOST, CHROME  # noqa: E402

NAME = "Once Lived Here: London"
SIZES = [(320, 568), (375, 667), (402, 874), (440, 956), (1280, 800)]
SCALES = [1, 1.35, 1.6]
FINDS = [0, 42, 1001]
SHOTS = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
failures = []
passed = 0


def check(name, ok, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        failures.append(name)
        print(f"  FAIL {name}  {detail}")


MEASURE = r"""(() => {
  const box = r => ({l: r.left, t: r.top, r: r.right, b: r.bottom});
  const q = s => document.querySelector(s);
  const name = q('.brand-name'), range = document.createRange();
  range.selectNodeContents(name);
  const parts = {name: '.brand', counter: '#counter', about: '#about-open', search: '.searchbox',
                 filters: '#filters-open', chips: '#chips'};
  const taps = {counter: '#counter', about: '#about-open', search: '#search', filters: '#filters-open',
                chip: '#chips .chip', locate: '#locate', near: '#near-open, #nearby-open', next: '#find-next',
                map: '[data-tab=map]', walks: '[data-tab=walks]', quest: '[data-tab=quest]', mine: '[data-tab=mylondon]'};
  const boxes = {}, reach = {};
  for (const [k, s] of Object.entries(parts)) boxes[k] = box(q(s).getBoundingClientRect());
  for (const [k, s] of Object.entries(taps)) {
    const e = [...document.querySelectorAll(s)].find(x => x.offsetWidth);
    if (!e) { reach[k] = null; continue; }
    const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    const hit = document.elementFromPoint(x, y);
    reach[k] = !!hit && (hit === e || e.contains(hit) || (e.id === 'search' && hit.closest('.searchbox') !== null));
  }
  const cs = getComputedStyle(name), c = q('#counter');
  return {boxes, reach, text: name.innerText.replace(/\s+/g, ' ').trim(), font: parseFloat(cs.fontSize),
          inked: [...range.getClientRects()].map(box), nameBox: box(name.getBoundingClientRect()),
          clip: [name.scrollWidth - name.clientWidth, name.scrollHeight - name.clientHeight],
          counterText: c.innerText.replace(/\s+/g, ' ').trim(), counterClip: c.scrollWidth - c.clientWidth,
          W: innerWidth, H: innerHeight, page: document.documentElement.scrollWidth};
})()"""


def apart(a, b):
    return a["r"] <= b["l"] + .5 or b["r"] <= a["l"] + .5 or a["b"] <= b["t"] + .5 or b["b"] <= a["t"] + .5


def main():
    if not os.path.exists(CHROME):
        print("SKIP  Google Chrome not installed")
        return 0
    with open(os.path.join(ROOT, "data/plaques.geojson"), encoding="utf-8") as f:
        ids = [str(x["properties"]["id"]) for x in json.load(f)["features"]]

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=ROOT))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
    chrome = Chrome(width=375, height=667, extra_args=[f"--host-resolver-rules=MAP {TILE_HOST} ~NOTFOUND"])
    try:
        chrome.call("Page.addScriptToEvaluateOnNewDocument", {"source": MOCK_TILES})
        chrome.navigate(url)
        for finds in FINDS:
            save = {"version": 1, "collected": {
                i: {"collectedAt": "2026-06-01T10:00:00.000Z", "verified": False, "seq": n + 1}
                for n, i in enumerate(ids[:finds])},
                "unlockedAchievements": {}, "completedQuests": {}, "settings": {"seenIntro": True}}
            for w, h in SIZES:
                chrome.set_viewport(w, h, mobile=w < 900)
                chrome.evaluate(f"localStorage.setItem('londonUncovered:v0', {json.dumps(json.dumps(save))})")
                chrome.navigate(url)
                chrome.wait_for("!!window.__lu && document.getElementById('boot').hidden", 60)
                base = None
                for scale in SCALES:
                    chrome.evaluate(f"document.documentElement.style.fontSize = '{16 * scale}px'")
                    time.sleep(.25)                    # ResizeObserver, then layout
                    m = chrome.evaluate(MEASURE)
                    at = f"{w}px, text ×{scale}, {finds} finds:"
                    base = base or m["font"]
                    b = m["boxes"]
                    check(f"{at} name grows with the text size", abs(m["font"] - base * scale) < .1,
                          f"{base}px → {m['font']}px")
                    check(f"{at} whole name shown, not clipped", m["text"] == NAME and max(m["clip"]) <= 1 and all(
                        r["l"] >= b["name"]["l"] and r["r"] <= b["name"]["r"] + .5
                        and r["t"] >= b["name"]["t"] - 1 and r["b"] <= b["name"]["b"] + 1 for r in m["inked"]), m)
                    check(f"{at} progress shown in full", m["counterText"] == f"{finds:,} / 1,001"
                          and m["counterClip"] <= 1, m["counterText"])
                    keys = list(b)
                    clash = [(x, y) for i, x in enumerate(keys) for y in keys[i + 1:] if not apart(b[x], b[y])]
                    check(f"{at} header and controls do not overlap", not clash, f"{clash} {b}")
                    check(f"{at} header stays on screen", m["page"] <= m["W"] and all(
                        b[k]["l"] >= 0 and b[k]["r"] <= m["W"] and b[k]["t"] >= 0 for k in keys if k != "chips"), b)
                    check(f"{at} counter and About stay together", abs((b["counter"]["t"] + b["counter"]["b"])
                          - (b["about"]["t"] + b["about"]["b"])) < 3 and b["about"]["l"] > b["counter"]["r"], b)
                    lost = [k for k, v in m["reach"].items() if v is False]
                    check(f"{at} main controls can be tapped", not lost and m["reach"]["counter"] and m["reach"]["search"],
                          m["reach"])
                    if w < 900 and scale == 1:
                        check(f"{at} usual layout kept", abs(b["search"]["t"] - 62) < .5
                              and abs(b["name"]["t"] - b["counter"]["t"]) < 3, b)
                    if SHOTS:
                        os.makedirs(SHOTS, exist_ok=True)
                        chrome.screenshot(os.path.join(SHOTS, f"{w}-x{scale}-{finds}.png"))
                chrome.evaluate("document.documentElement.style.fontSize = ''")
                time.sleep(.25)
                m = chrome.evaluate(MEASURE)
                check(f"{w}px, {finds} finds: controls return when the text size goes back",
                      w >= 900 or abs(m["boxes"]["search"]["t"] - 62) < .5, m["boxes"]["search"])
    finally:
        chrome.close()
    print(f"\nHEADER {'FAIL' if failures else 'PASS'}  {passed} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
