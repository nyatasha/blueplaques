#!/usr/bin/env python3
"""
Following a walk, in headless Chrome, on all four walks.

    python3 tests/walk_mode.test.py [--root DIR]     DIR: a built www/ folder; the website by default

  JOURNEY  one browser per walk: start, choose stops by marker, list and buttons,
           discover, skip, go out of order, open a plaque, refresh, leave, return,
           finish and walk again. Progress and rewards are compared before and
           after every step that must not award anything.
  STATE    the saved walk: damaged and obsolete values, another walk, ending,
           resetting, a backup from before this feature, a shared walk link.
  LAYOUT   320, 375, 390 px, a phone on its side and a desktop window, at normal
           and largest text: nothing cut off, controls 44 px, the selected marker
           in the open part of the map, no two markers touching.
  REPEAT   forty changes of walk leave the same markers, lines and listeners.
"""

import concurrent.futures
import functools
import http.server
import json
import os
import sys
import threading
import time

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from cdp import CHROME, MOCK_TILES, TILE_HOST, Chrome  # noqa: E402

SITE = os.path.abspath(sys.argv[sys.argv.index("--root") + 1]) if "--root" in sys.argv else ROOT
PACKAGED = SITE != ROOT
APP = "Apple Maps" if PACKAGED else "Google Maps"
KEY, WALK_KEY = "londonUncovered:v0", "londonUncovered:walk:v1"
with open(os.path.join(SITE, "data", "walks.json"), encoding="utf-8") as f:
    WALKS = {w["slug"]: [s["id"] for s in w["stops"]] for w in json.load(f)["walks"]}
SLUGS = list(WALKS)

lock = threading.Lock()
failures, passed = [], 0


def check(name, ok, detail=""):
    global passed
    with lock:
        if ok:
            passed += 1
        else:
            failures.append(name)
            print(f"  FAIL {name}  {str(detail)[:500]}", flush=True)


def eq(name, got, want):
    check(name, got == want, f"expected {want!r}, got {got!r}")


WATCH = """;window.__errs = [];
addEventListener('error', e => __errs.push(e.message));
addEventListener('unhandledrejection', e => __errs.push(String(e.reason)));"""

# Everything a visitor can see of the active walk, read from the page.
VIEW = r"""(() => { const t = s => (document.querySelector(s)?.textContent || '').replace(/\s+/g, ' ').trim(), m = '#walk-mode ';
  const pins = [...document.querySelectorAll('#map .route-pin')].sort((a, b) => a.dataset.index - b.dataset.index);
  return { on: !document.querySelector('#walk-mode').hidden && __lu.walk().active, stop: t(m + '.wm-count .eyebrow'), name: t(m + '.wm-name'),
    badge: t(m + '.wm-count .badge'), progress: t(m + '.wm-progress'), address: t(m + '.wm-addr'), note: t(m + '.wm-note'),
    main: t(m + '.wm-acts .btn-primary'), dir: document.querySelector(m + '.wm-dir')?.href, dirName: document.querySelector(m + '.wm-dir')?.getAttribute('aria-label'),
    prev: document.querySelector(m + '[data-act=wm-prev]')?.disabled, next: document.querySelector(m + '[data-act=wm-next]')?.disabled,
    numbers: pins.map(p => p.textContent).join(' '), lit: pins.filter(p => p.parentElement.classList.contains('selected')).map(p => p.textContent).join(),
    row: [...document.querySelectorAll(m + '.wm-row[aria-current=step] .walk-stop-num')].map(x => x.textContent.trim()).join(),
    found: pins.filter(p => p.parentElement.querySelector('.route-pin-found')).map(p => +p.textContent),
    verified: pins.filter(p => p.parentElement.querySelector('.route-pin-verified')).map(p => +p.textContent),
    others: document.querySelectorAll('#map .marker-cluster, #map .leaflet-marker-icon:not(.route-pin-wrap):not(.route-arrow-wrap)').length,
    resume: !document.querySelector('#walk-resume').hidden && t('#walk-resume'), saved: localStorage.getItem('londonUncovered:walk:v1') }; })()"""
# What a visitor has earned. Looking at stops must leave every part of it alone.
SAVED = ("JSON.stringify((s => [s.collected, s.unlockedAchievements, s.completedQuests, s.settings?.finishedWalks])"
         "(JSON.parse(localStorage.getItem('londonUncovered:v0') || '{}')))")
EARNED = f"[{SAVED}, __lu.events().filter(e => /collected|completed|unlocked/.test(e.name)).length]"
STARTS = "__lu.events().filter(e => e.name === 'walk_started').length"
FINDS = "Object.keys(__lu.state.saved.collected)"
START = "document.querySelector('#walks-body [data-act=start]').textContent.trim()"
CAMERA = "(({zoom, center}) => [zoom, center.lat, center.lng])(__lu.mainRoute())"


class Page:
    def __init__(self, base, width=390, height=844):
        self.base = base
        self.c = Chrome(width=1280, height=900, extra_args=[f"--host-resolver-rules=MAP {TILE_HOST} ~NOTFOUND"])
        self.c.call("Page.addScriptToEvaluateOnNewDocument", {"source": MOCK_TILES + WATCH})
        self.size(width, height)

    def size(self, w, h, text=1):
        self.c.set_viewport(w, h, mobile=w < 900, scale=1)
        if text != 1:
            self.js(f"document.documentElement.style.fontSize = '{16 * text}px'")

    def js(self, code):
        return self.c.evaluate(code)

    def boot(self, query="", found=(), walk=None, verified=(), fresh=True):
        """A new visit. `walk` is the raw saved walk; `found` a list of plaque ids."""
        self.c.navigate(self.base + "data/walks.json")
        time.sleep(.1)
        if fresh:
            save = {"version": 1, "collected": {i: {"collectedAt": "2026-06-01T10:00:00.000Z", "verified": i in verified, "seq": n + 1}
                                                for n, i in enumerate(found)},
                    "unlockedAchievements": {}, "completedQuests": {}, "settings": {"seenIntro": True}}
            self.js(f"localStorage.clear(); sessionStorage.clear(); localStorage.setItem('{KEY}', {json.dumps(json.dumps(save))})")
            if walk is not None:
                self.js(f"localStorage.setItem('{WALK_KEY}', {json.dumps(walk)})")
        self.c.navigate(self.base + "index.html" + query)
        self.ready()

    def ready(self, also="true"):
        self.c.wait_for(f"{also} && !!window.__lu && document.getElementById('boot').hidden", 60)
        time.sleep(.25)

    def reload(self):
        self.js("window.__old = true")
        self.c.call("Page.reload")
        self.ready("!window.__old")

    def tap(self, sel):
        done = self.js(f"(e => !!e && !e.disabled && (e.click(), true))(document.querySelector({json.dumps(sel)}))")
        if not done:
            check(f"control is there: {sel}", False, self.js("document.body.dataset.tab"))
        time.sleep(.08)

    def act(self, name):
        self.tap(f"#walk-mode [data-act={name}]")

    def pin(self, i):
        self.tap(f'#map .route-pin[data-index="{i}"]')

    def collect(self):
        self.act("wm-collect")
        time.sleep(.25)
        self.js("document.querySelector('.cel-done')?.click()")      # an Iconic plaque's own moment
        time.sleep(.1)

    def open_walk(self, slug):
        self.tap(".tab[data-tab=walks]")
        self.js("document.querySelector('#walks-body [data-act=back]')?.click()")
        self.tap(f"#walks-body .walk-card[data-walk='{slug}']")

    def start(self, slug):
        self.open_walk(slug)
        self.tap("#walks-body [data-act=start]")

    def view(self):
        return self.js(VIEW)

    def errors(self, where):
        eq(f"{where}: no script errors", self.js("__errs"), [])


def at_stop(name, v, ids, i):
    """Panel, marker and list all say stop i."""
    n = len(ids)
    eq(f"{name}: panel, marker and list agree on stop {i + 1}", (v["stop"], v["lit"], v["row"]),
       (f"Stop {i + 1} of {n}", str(i + 1), str(i + 1)))
    eq(f"{name}: first and last stop end the buttons", (v["prev"], v["next"]), (i == 0, i == n - 1))


OVERVIEW = """(() => { const b = document.querySelector('#walks-body'), r = b.querySelector('.walk-route-map').getBoundingClientRect();
  const pins = [...b.querySelectorAll('.route-pin')].sort((x, y) => x.dataset.index - y.dataset.index);
  return { start: b.querySelector('[data-act=start]').textContent.trim(), numbers: pins.map(x => x.textContent).join(' '),
    line: b.querySelector('.walk-route-map').dataset.line.split(';').length, dashed: getComputedStyle(b.querySelector('path.route-line')).strokeDasharray,
    inside: pins.every(x => { const q = x.getBoundingClientRect(); return q.left >= r.left && q.right <= r.right && q.top >= r.top && q.bottom <= r.bottom; }),
    tags: [...b.querySelectorAll('.route-pin-tag')].map(x => x.textContent).sort().join(), note: /visit order, not the streets/.test(b.textContent),
    list: [...b.querySelectorAll('.walk-route .walk-stop')].map(x => x.dataset.id).join(' ') }; })()"""


def journey(base, slug):
    ids, n = WALKS[slug], len(WALKS[slug])
    numbers = " ".join(str(i + 1) for i in range(n))
    p = Page(base)
    try:
        t = slug.split("-")[0]
        p.boot()
        v = p.view()
        eq(f"{t}: a first visit offers no walk to continue", (bool(v["on"]), v["resume"]), (False, False))
        # Overview, before starting.
        p.open_walk(slug)
        eq(f"{t}: overview shows the whole numbered route", p.js(OVERVIEW), {
            "start": "Start walk", "numbers": numbers, "line": n, "dashed": "8px, 7px", "inside": True,
            "tags": "Finish,Start", "note": True, "list": " ".join(ids)})
        eq(f"{t}: looking at a walk saves nothing", p.view()["saved"], None)
        before = p.js(EARNED)
        p.js("document.querySelectorAll('#walks-body .walk-stop')[3].click()")
        eq(f"{t}: a list entry lights its marker and fills the card",
           p.js("[document.querySelector('.walk-route-map .selected .route-pin').textContent, document.querySelector('#walk-step').dataset.stopId, " + START + "]"),
           ["4", ids[3], "Start from stop 4"])
        p.js("document.querySelectorAll('#walks-body .walk-stop')[0].click()")

        # A: start.
        p.tap("#walks-body [data-act=start]")
        v = p.view()
        eq(f"{t}: A Start opens the active walk on the map", (v["on"], p.js("document.body.dataset.tab"), v["progress"]),
           (slug, "map", f"0 of {n} found"))
        at_stop(f"{t}: A", v, ids, 0)
        eq(f"{t}: A only this walk's stops are on the map", (v["numbers"], v["others"]), (numbers, 0))
        eq(f"{t}: A the walk is saved by its ids", json.loads(v["saved"]), {"version": 1, "walk": slug, "stop": ids[0]})
        eq(f"{t}: A start is counted once", p.js(STARTS), 1)

        # B and N: each marker's stop shows its own name, address and directions.
        for i in range(n):
            p.pin(i)
            v = p.view()
            at_stop(f"{t}: B marker {i + 1}", v, ids, i)
            title, address, lat, lng = p.js(f"(p => [p.title, p.address, p.lat, p.lng])(__lu.state.byId.get('{ids[i]}'))")
            eq(f"{t}: B stop {i + 1} shows its plaque", (v["name"], (address or "No street address recorded") in v["address"]), (title, True))
            want = (f"https://maps.apple.com/?daddr={lat},{lng}&dirflg=w" if PACKAGED else
                    f"https://www.google.com/maps/dir/?api=1&destination={lat},{lng}&travelmode=walking")
            eq(f"{t}: N directions go to stop {i + 1} alone", (v["dir"].replace("%2C", ","), APP in v["dirName"]), (want, True))

        # C and D: the list, then the buttons.
        p.act("wm-toggle")
        p.tap('#walk-mode .wm-row[data-index="2"]')
        at_stop(f"{t}: C list", p.view(), ids, 2)
        eq(f"{t}: C choosing from the list shows the map again", p.js("document.querySelector('.wm-panel').dataset.open"), "false")
        p.act("wm-next")
        at_stop(f"{t}: D next", p.view(), ids, 3)
        p.act("wm-prev")
        p.act("wm-prev")
        at_stop(f"{t}: D previous", p.view(), ids, 1)
        p.act("wm-prev")
        eq(f"{t}: looking round and skipping awards nothing", p.js(EARNED), before)

        # E: discover the current stop. Nothing moves on by itself.
        p.collect()
        v = p.view()
        at_stop(f"{t}: E found", v, ids, 0)
        eq(f"{t}: E badge, marker and progress follow", (v["badge"], v["found"], v["verified"], v["progress"]), ("Found", [1], [], f"1 of {n} found"))
        eq(f"{t}: E the way on is the next stop to find", v["main"], "Go to stop 2")
        once = p.js(EARNED)
        p.js(f"__lu.collect('{ids[0]}', false)")
        eq(f"{t}: E finding it again adds nothing", p.js(EARNED), once)
        p.act("wm-suggested")
        at_stop(f"{t}: E continue", p.view(), ids, 1)

        # F and G: skip 2, find 4 then 3, come back to 2.
        p.act("wm-next")
        p.act("wm-next")
        p.collect()
        p.act("wm-prev")
        p.collect()
        v = p.view()
        eq(f"{t}: G out of order counts the same", (v["found"], v["progress"]), ([1, 3, 4], f"3 of {n} found"))
        eq(f"{t}: F the next to find is after this one, past those found", v["main"], "Go to stop 5")
        eq(f"{t}: F a skipped stop stays to be found", ids[1] in p.js(FINDS), False)
        p.pin(1)
        eq(f"{t}: F going back to it offers it", p.view()["main"], "Mark as seen")

        # H: plaque details and back; from the card to another stop and back.
        camera = p.js(CAMERA)
        p.act("wm-details")
        eq(f"{t}: H details open that plaque", p.js("__lu.state.openPlaqueId"), ids[1])
        p.tap("#plaque-close")
        time.sleep(.35)
        at_stop(f"{t}: H closing returns", p.view(), ids, 1)
        eq(f"{t}: H the map has not moved", p.js(CAMERA), camera)
        p.act("wm-details")
        p.tap("#plaque-body [data-act=walk-next]")
        p.tap("#plaque-close")
        time.sleep(.35)
        at_stop(f"{t}: H Next on the card moves the walk too", p.view(), ids, 2)
        p.js("__lu.open('41802')")
        time.sleep(.2)
        p.tap("#plaque-close")
        time.sleep(.35)
        at_stop(f"{t}: H an unrelated plaque, then back", p.view(), ids, 2)

        # I: refresh in the middle returns to the walk; a new visit offers it.
        p.reload()
        v = p.view()
        eq(f"{t}: I a refresh returns to the walk", (v["on"], v["found"]), (slug, [1, 3, 4]))
        at_stop(f"{t}: I refresh", v, ids, 2)
        p.js("sessionStorage.clear()")
        p.boot(fresh=False)
        v = p.view()
        eq(f"{t}: I reopening shows the whole map and Continue walk",
           (bool(v["on"]), v["others"] > 0, f"stop 3 of {n}" in (v["resume"] or "")), (False, True, True))
        p.tap("#walk-resume")
        at_stop(f"{t}: I continue", p.view(), ids, 2)
        eq(f"{t}: I continuing is not a new start", p.js(STARTS), 0)

        # N: coming back from a maps app is the page being shown again.
        p.js("document.dispatchEvent(new Event('visibilitychange')); dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
        at_stop(f"{t}: N back from directions", p.view(), ids, 2)

        # J: leave keeps the place; the catalogue comes back; return from the walk's page.
        p.act("wm-leave")
        time.sleep(.2)
        v = p.view()
        eq(f"{t}: J leaving gives the whole map back", (bool(v["on"]), v["numbers"], v["others"] > 0, json.loads(v["saved"])["stop"]),
           (False, "", True, ids[2]))
        p.open_walk(slug)
        eq(f"{t}: J the walk's page offers to continue", p.js(START), "Continue walk")
        p.tap("#walks-body [data-act=start]")
        at_stop(f"{t}: J return", p.view(), ids, 2)

        # L: the rest, a completion counted once, finish, and walk it again.
        for _ in range(n):
            if p.view()["main"].startswith("Go to"):
                p.act("wm-suggested")
            if p.view()["main"] == "Mark as seen":
                p.collect()
        v = p.view()
        eq(f"{t}: L the last find completes the walk, in place", (v["on"], v["progress"], v["main"]), (slug, "Walk complete", "Finish walk"))
        eq(f"{t}: L completion is counted once", p.js("__lu.events().filter(e => e.name === 'walk_completed').length"), 1)
        eq(f"{t}: L a finished walk is no longer one to continue", v["saved"], None)
        p.act("wm-finish")
        eq(f"{t}: L Finish goes to the completed walk",
           p.js("[document.body.dataset.tab, /Walk complete/.test(document.querySelector('#walk-start').textContent), " + START + "]"),
           ["walks", True, "Walk it again"])
        done = p.js(SAVED)
        p.tap("#walks-body [data-act=start]")
        v = p.view()
        eq(f"{t}: L walking again starts at stop 1", (v["on"], v["stop"], json.loads(v["saved"]).get("again")), (slug, f"Stop 1 of {n}", True))
        for _ in range(n - 1):
            p.act("wm-next")
        p.reload()
        at_stop(f"{t}: L a second time round is saved too", p.view(), ids, n - 1)
        p.act("wm-finish")
        eq(f"{t}: L a second time awards nothing", p.js(SAVED), done)
        p.errors(t)
    finally:
        p.c.close()


def saved_state(base):
    p = Page(base)
    try:
        a, b = SLUGS[2], SLUGS[0]
        ids = WALKS[a]
        good = json.dumps({"version": 1, "walk": a, "stop": ids[3]})
        # T: nothing wrong with the save may stop the app or open a walk by itself.
        for name, raw in {"cut short": good[:25], "not JSON": "%%%", "a list": "[]",
                          "a later version": good.replace('"version": 1', '"version": 9'),
                          "a walk that is gone": good.replace(a, "no-such-walk"),
                          "wrong types": '{"version":1,"walk":5,"stop":{}}'}.items():
            p.boot(walk=raw, found=ids[:1])
            v = p.view()
            eq(f"T {name}: dropped, finds kept, no walk offered", (bool(v["on"]), v["resume"], v["saved"], p.js(FINDS)),
               (False, False, None, ids[:1]))
        p.boot(walk=good.replace(ids[3], "0"), found=ids[:2])
        resume = p.view()["resume"] or ""
        check("T a stop that left the walk: continues at the first still to find", f"stop 3 of {len(ids)}" in resume, resume)

        # K: another walk takes the place of the first; finds stand.
        p.boot(walk=good, found=ids[:2])
        p.tap("#walk-resume")
        at_stop("K first walk", p.view(), ids, 3)
        p.start(b)
        v = p.view()
        eq("K the second walk replaces the first on the map", (v["on"], json.loads(v["saved"])["walk"], v["numbers"].split()[-1]),
           (b, b, str(len(WALKS[b]))))
        eq("K no discovery is lost", sorted(p.js(FINDS)), sorted(ids[:2]))
        p.open_walk(a)
        eq("K the first walk can be taken up at a stop to find", p.js(START), "Start from stop 3")
        # Partly done, no saved walk: starts at the first undiscovered stop, whole route in reach.
        p.boot(found=ids[:2])
        p.start(a)
        at_stop("partly done", p.view(), ids, 2)
        eq("partly done: every stop is on the map", len(p.view()["numbers"].split()), len(ids))

        # Ending is not leaving.
        p.act("wm-toggle")
        p.act("wm-end")
        v = p.view()
        eq("End walk forgets the place and keeps the finds", (bool(v["on"]), v["resume"], v["saved"], len(p.js(FINDS))), (False, False, None, 2))
        # S: reset.
        p.boot(walk=good, found=ids[:2])
        p.tap("#walk-resume")
        p.js("__lu.reset()")
        time.sleep(.2)
        v = p.view()
        eq("S reset clears the walk in progress too", (bool(v["on"]), v["resume"], v["saved"], p.js(FINDS)), (False, False, None, []))

        # R: a backup link (the format is the one from before this feature).
        p.boot(found=ids[:3])
        link = p.js("__lu.backupUrl()")
        check("R the backup link carries no walk in progress", "walk" not in link and "#" in link, link[:80])
        p.boot(walk=json.dumps({"version": 1, "walk": a, "stop": ids[5]}), found=ids[5:6])
        p.boot("#" + link.split("#", 1)[1], fresh=False)
        button = "[...document.querySelectorAll('button')].find(b => b.offsetWidth && /^(Add|Restore|Merge|Bring)/.test(b.textContent.trim()))"
        p.c.wait_for(f"!!{button}", 15)
        p.js(f"{button}.click()")
        time.sleep(.5)
        eq("R restoring adds finds and keeps the walk in progress", (len(p.js(FINDS)), json.loads(p.view()["saved"])["stop"]), (4, ids[5]))

        # M: a shared link opens that walk's page, and starts nothing.
        for s in SLUGS:
            p.boot(f"?walk={s}")
            eq(f"M shared link opens {s} and starts nothing",
               p.js("[document.body.dataset.tab, " + START + ", document.querySelector('.walk-route-map').dataset.walk, "
                    "localStorage.getItem('londonUncovered:walk:v1'), " + STARTS + "]"),
               ["walks", "Start walk", s, None, 0])

        # P: location refused. Nothing is asked for, nothing is called verified.
        p.c.call("Browser.setPermission", {"permission": {"name": "geolocation"}, "setting": "denied"})
        p.boot()
        p.js("""window.__asked = 0; for (const k of ['getCurrentPosition', 'watchPosition']) {
          const f = navigator.geolocation[k].bind(navigator.geolocation); navigator.geolocation[k] = (...a) => { __asked++; return f(...a); }; }""")
        p.start(a)
        for _ in range(3):
            p.act("wm-next")
        p.collect()
        v = p.view()
        eq("P location refused: found by hand, not verified, never asked", (v["found"], v["verified"], v["badge"], p.js("__asked")),
           ([4], [], "Found", 0))
        # Verified finds show as such.
        p.boot(found=ids[:2], verified=ids[:1])
        p.start(a)
        v = p.view()
        eq("a verified find has its own badge", (v["found"], v["verified"]), ([1, 2], [1]))
        p.pin(0)
        eq("and says so in words", p.view()["badge"], "Found, verified")

        # Keyboard: Enter on a marker, focus kept on the button used, Escape shuts the list.
        p.js("""document.querySelector('#map .route-pin[data-index="2"]').focus()""")
        key = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13}
        p.c.call("Input.dispatchKeyEvent", {"type": "keyDown", "text": "\r", **key})
        p.c.call("Input.dispatchKeyEvent", {"type": "keyUp", **key})
        time.sleep(.15)
        at_stop("keyboard: Enter on a marker", p.view(), ids, 2)
        p.js("document.querySelector('#walk-mode [data-act=wm-next]').focus()")
        p.act("wm-next")
        eq("keyboard: focus stays on Next", p.js("document.activeElement.dataset.act"), "wm-next")
        p.js("document.querySelector('#walk-mode [data-act=wm-toggle]').focus()")
        p.act("wm-toggle")
        p.js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        eq("keyboard: Escape shuts the list", p.js("[document.querySelector('.wm-panel').dataset.open, document.activeElement.dataset.act]"),
           ["false", "wm-toggle"])
        p.errors("saved state")
    finally:
        p.c.close()


LAYOUT = r"""(() => { const R = e => e.getBoundingClientRect(), q = s => document.querySelector(s), map = R(q('#map')), W = innerWidth, H = innerHeight;
  const shown = e => e && e.offsetWidth && getComputedStyle(e).visibility !== 'hidden', bar = R(q('.wm-bar')), panel = R(q('.wm-panel')), desk = W >= 900;
  const side = desk || panel.width < W * .6, foot = R(q('.wm-foot')), nav = R(q('#tabbar')), acts = R(q('#map-actions'));
  const btns = [...document.querySelectorAll('#walk-mode .btn, #walk-mode .wm-row, #map-actions .map-btn')].filter(shown).map(e => [e.textContent.trim().slice(0, 20) || e.id, R(e)]);
  const pins = [...document.querySelectorAll('#map .route-pin')].sort((a, b) => a.dataset.index - b.dataset.index).map(e => { const r = R(e); return [r.left + r.width / 2, r.top + r.height / 2]; });
  const covers = (r, [x, y]) => x > r.left - 15 && x < r.right + 15 && y > r.top - 15 && y < r.bottom + 15;
  const sel = pins[__lu.mainRoute().selected], credit = R(q('#map .leaflet-control-attribution'));
  let gap = 1e9; pins.forEach((a, i) => pins.forEach((b, j) => { if (i < j) gap = Math.min(gap, Math.hypot(a[0] - b[0], a[1] - b[1])); }));
  const tags = [...document.querySelectorAll('#map .route-pin-tag')].map(R);
  const over = tags.flatMap((t, k) => pins.map(([x, y], i) => i === (k ? pins.length - 1 : 0) ? 0 : x > t.left - 8 && x < t.right + 8 && y > t.top - 8 && y < t.bottom + 8 ? i + 1 : 0)).filter(Boolean);
  const cut = tags.filter(t => t.left < map.left || t.right > map.right).length;
  return { over, cut, west: pins[6][0] < pins[5][0], small: btns.filter(([, r]) => r.height < 43.5 || r.width < 43.5).map(b => b[0]), off: btns.filter(([, r]) => r.left < -.5 || r.right > W + .5).map(b => b[0]),
    clipped: [...document.querySelectorAll('#walk-mode .btn, .wm-title, .wm-name, .wm-addr')].filter(e => shown(e) && e.scrollWidth > e.clientWidth + 1).map(e => e.textContent.trim()),
    hidden: pins.map((x, i) => covers(panel, x) || (!desk && covers(bar, x)) || covers(acts, x) || x[0] < map.left || x[0] > map.right || x[1] < map.top || x[1] > H ? i + 1 : 0).filter(Boolean),
    selected: !covers(panel, sel) && (desk || !covers(bar, sel)), gap: Math.round(gap), foot: foot.bottom <= (desk ? H : nav.top) + 1 && foot.top >= 0,
    share: side ? 0 : +(panel.height / H).toFixed(2), credit: credit.height > 0 && credit.bottom <= (side ? H : panel.top) + 1 }; })()"""


def layout(base, sizes):
    p = Page(base)
    try:
        for w, h, text in sizes:
            for s in SLUGS:
                at, n = f"{w}x{h} text x{text} {s.split('-')[0]}", len(WALKS[s])
                p.size(w, h)
                p.boot(f"?walk={s}", found=WALKS[s][1:2])
                p.size(w, h, text)
                time.sleep(.15)
                p.tap("#walks-body [data-act=start]")
                time.sleep(.25)
                m = p.js(LAYOUT)
                check(f"{at}: controls full size, on screen, nothing cut off",
                      not m["small"] and not m["off"] and not m["clipped"] and m["foot"], m)
                check(f"{at}: map credit stays visible", m["credit"], m)
                eq(f"{at}: whole route clear of bar, panel and buttons", m["hidden"], [])
                eq(f"{at}: Start and Finish tags hide no number and are whole", (m["over"], m["cut"]), ([], 0))
                check(f"{at}: no two markers touch (they are 30 px across)", m["gap"] >= 31, m["gap"])
                if s == "mayfair-handel-to-hendrix":
                    eq(f"{at}: Hendrix is drawn west of Handel, as his door is", m["west"], True)
                if text == 1 and h > 480 and w < 900:
                    check(f"{at}: panel leaves at least 60% of the screen", m["share"] <= .4, m["share"])
                for i in (n - 1, n - 2, n // 2):
                    p.js(f"document.querySelectorAll('#walk-mode .wm-row')[{i}].click()")
                    time.sleep(.4)
                    m = p.js(LAYOUT)
                    check(f"{at}: stop {i + 1} chosen, marker in the open", m["selected"] and m["foot"] and not m["clipped"], m)
            p.errors(f"{w}x{h}")
    finally:
        p.c.close()


COUNT_GLOBAL = """(() => { const add = EventTarget.prototype.addEventListener, rem = EventTarget.prototype.removeEventListener; window.__global = 0;
  EventTarget.prototype.addEventListener = function (...a) { if (this === window || this === document) __global++; return add.apply(this, a); };
  EventTarget.prototype.removeEventListener = function (...a) { if (this === window || this === document) __global--; return rem.apply(this, a); }; })()"""
COUNTS = """(() => { const m = __lu.map(); return { map: Object.values(m._layers).length, zoomend: (m._events.zoomend || []).length, global: __global,
  pins: document.querySelectorAll('#map .route-pin').length, lines: document.querySelectorAll('#map .leaflet-overlay-pane path').length,
  small: document.querySelectorAll('.walk-route-map').length }; })()"""


def repeat(base):
    p = Page(base)
    try:
        p.boot()
        p.js(COUNT_GLOBAL)
        seen, heaps = [], []
        for k in range(40):
            p.start(SLUGS[k % 4])
            if k % 4 == 3:
                time.sleep(.3)
                seen.append(p.js(COUNTS))
                p.c.call("HeapProfiler.collectGarbage")
                heaps.append(p.c.call("Runtime.getHeapUsage")["usedSize"] / 1e6)
            if k % 2:
                p.act("wm-leave")
        eq("repeat: forty changes of walk leave one walk's markers and lines", [(c["pins"], c["lines"], c["small"]) for c in seen],
           [(len(WALKS[SLUGS[3]]), 2, seen[0]["small"])] * len(seen))
        eq("repeat: no map layers pile up", len({c["map"] for c in seen}), 1)
        eq("repeat: no listeners pile up", len({(c["zoomend"], c["global"]) for c in seen[1:]}), 1)
        check("repeat: memory settles", heaps[-1] - heaps[2] < 4, [round(x, 1) for x in heaps])
        print(f"  repeat: heap {heaps[2]:.1f} to {heaps[-1]:.1f} MB over the last 28 changes of walk")
        p.errors("repeat")
    finally:
        p.c.close()


def main():
    if not os.path.exists(CHROME):
        print("SKIP  Google Chrome not installed")
        return 0

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    if PACKAGED:        # the bundled map file is read in pieces
        sys.path.insert(0, os.path.join(ROOT, "tests", "ios"))
        from range_server import serve
        port = serve(SITE)[1]
    else:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=SITE))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
    base = f"http://localhost:{port}/"
    jobs = [(journey, s) for s in SLUGS] + [
        (saved_state,), (repeat,), (layout, [(320, 568, 1), (375, 667, 1), (390, 844, 1)]),
        (layout, [(320, 568, 1.6), (375, 667, 1.6)]), (layout, [(667, 375, 1)] + ([] if PACKAGED else [(1280, 800, 1)]))]
    # Four browsers at a time: each has its own profile, so they share nothing.
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for job, result in [(j, pool.submit(j[0], base, *j[1:])) for j in jobs]:
            try:
                result.result()
            except Exception as e:  # noqa: BLE001
                check(f"{job[0].__name__} {job[1:]} ran to the end", False, repr(e))
    print(f"WALK MODE {'FAIL' if failures else 'PASS'}  {passed} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
