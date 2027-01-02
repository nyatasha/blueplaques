#!/usr/bin/env python3
"""
Themed collections as somebody sees them, in headless Chrome.

    python3 tests/collections.test.py [--root DIR] [--shots DIR]     DIR: a built www/ folder; the website by default

Four sets changed on 1 January 2027 (js/themes.js FORMER_SETS). Somebody who had
finished one still sees that they did, next to today's count. Nobody else does,
nothing counts as found that was not, and nothing is awarded twice.
"""

import concurrent.futures
import functools
import http.server
import json
import os
import re
import sys
import threading
import time

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from cdp import CHROME, MOCK_TILES, TILE_HOST, Chrome  # noqa: E402

arg = lambda name: os.path.abspath(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else None  # noqa: E731
SITE, SHOTS = arg("--root") or ROOT, arg("--shots")
with open(os.path.join(ROOT, "js", "themes.js"), encoding="utf-8") as f:
    block = f.read().split("export const FORMER_SETS = {", 1)[1].split("\n};", 1)[0]
FORMER = {k: re.findall(r"'(\d+)'", ids) for k, ids in re.findall(r"(\w+): new Set\(\[(.*?)\]\)", block, re.S)}
NAMES = {"icons": "Iconic Londoners", "legends": "London Legends", "sixties": "Swinging Sixties", "victorians": "Victorian Giants"}
BEFORE, AFTER = "2026-11-01T10:00:00.000Z", "2027-02-01T10:00:00.000Z"
BADGE = "Earlier set complete"
KEPT = "Some names in this set have changed. All your finds are kept."
ALL_FORMER = sorted({i for ids in FORMER.values() for i in ids}, key=int)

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
# Each set's card as it reads on screen.
CARDS = r"""Object.fromEntries([...document.querySelectorAll('[data-act=open-theme]')].map(c => { const t = s => (c.querySelector(s)?.textContent || '').replace(/\s+/g, ' ').trim();
  return [c.dataset.theme, { badge: t('.badge'), count: t('.collection-count'), note: t('.collection-note'), complete: c.classList.contains('complete') }]; }))"""
AWARDS = "__lu.events().filter(e => /unlocked|quest_completed|iconic_collected/.test(e.name)).length"
ids_of = "__lu.state.themes.map(t => [t.id, [...t.ids]])"


class Page:
    def __init__(self, base, width=390, height=844):
        self.base = base
        self.c = Chrome(width=1280, height=900, extra_args=[f"--host-resolver-rules=MAP {TILE_HOST} ~NOTFOUND"])
        self.c.call("Page.addScriptToEvaluateOnNewDocument", {"source": MOCK_TILES + WATCH})
        self.c.set_viewport(width, height, mobile=width < 900, scale=2 if SHOTS else 1)

    def js(self, code):
        return self.c.evaluate(code)

    def go(self, query=""):
        self.c.navigate("about:blank")
        self.c.navigate(self.base + "index.html" + query)
        self.c.wait_for("!!window.__lu && document.getElementById('boot').hidden", 60)
        time.sleep(.25)

    def player(self, found):
        """A new visit by somebody holding `found`, {plaque id: date}."""
        self.c.navigate(self.base + "data/walks.json")
        save = {"version": 1, "collected": {i: {"collectedAt": d, "verified": n % 2 == 0, "seq": n + 1} for n, (i, d) in enumerate(found.items())},
                "unlockedAchievements": {}, "completedQuests": {}, "settings": {"seenIntro": True, "locationInviteSeen": True}}
        self.js(f"localStorage.clear(); sessionStorage.clear(); localStorage.setItem('londonUncovered:v0', {json.dumps(json.dumps(save))})")
        self.go()

    def cards(self):
        self.js("document.querySelector('.tab[data-tab=mylondon]').click()")
        time.sleep(.15)
        self.js("document.querySelector('[data-seg=collections]').click()")
        time.sleep(.15)
        return self.js(CARDS)

    def shot(self, name, theme):
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            self.js(f"document.querySelector('[data-theme={theme}]').scrollIntoView({{block: 'center'}})")
            time.sleep(.3)
            self.c.screenshot(os.path.join(SHOTS, name + ".png"))

    def collect(self, pid):
        """Finds a plaque the way a person does; returns the XP it gave."""
        self.go(f"?plaque={pid}")
        self.c.wait_for("document.querySelector('#sheet-plaque').classList.contains('open')", 20)
        before = self.js("__lu.progress().xp")
        self.js("document.querySelector('#plaque-foot [data-act=collect]').click()")
        time.sleep(.6)
        self.js("document.querySelector('.cel-done')?.click()")
        time.sleep(.2)
        return self.js("__lu.progress().xp") - before


def dates(ids, when=BEFORE):
    return {i: when for i in ids}


def note_for(theme, total):
    had = len(FORMER[theme])
    return f"You found all {had} plaques in the earlier set. " + (f"It now has {total}." if total > had else "Some of its names have since changed.")


def recognised(base):
    """Everything in all four former sets found before the change."""
    p = Page(base)
    try:
        p.player(dates(ALL_FORMER))
        members = dict(p.js(ids_of))
        cards = p.cards()
        for t in FORMER:
            found = len(set(ALL_FORMER) & set(members[t]))
            eq(f"{NAMES[t]}: recognised, with today's count", cards[t],
               {"badge": BADGE, "count": f"{found} / {len(members[t])} discovered", "note": note_for(t, len(members[t])), "complete": False})
            p.shot(f"earlier-complete-{t}", t)
        eq("no other set mentions an earlier list", [k for k, c in cards.items() if k not in FORMER and (c["note"] or BADGE in c["badge"])], [])
        eq("only what was found is found", sorted(p.js("Object.keys(__lu.state.saved.collected)"), key=int), ALL_FORMER)
        snap = p.js("JSON.stringify(__lu.snapshot())")
        link = p.js("__lu.backupUrl()")
        p.go()
        eq("opened again: the same cards", p.cards(), cards)
        eq("  the same record, and nothing awarded again", [p.js("JSON.stringify(__lu.snapshot())"), p.js(AWARDS)], [snap, 0])

        # The same backup on a new device.
        p.c.navigate(p.base + "data/walks.json")
        p.js("localStorage.clear(); sessionStorage.clear()")
        p.go(link[link.index("#"):])
        button = "[...document.querySelectorAll('button')].find(x => x.offsetWidth && /^(Add|Restore|Merge|Bring)/.test(x.textContent.trim()))"
        p.c.wait_for(f"!!{button}", 15)
        p.js(f"{button}.click()")
        time.sleep(.8)
        eq("restored from a backup: the same cards", p.cards(), cards)
        eq("  and the same XP", p.js("__lu.progress().xp"), json.loads(snap)["xp"])

        # A plaque that joined a set is there to find, and worth its tier once.
        new = next(i for i in members["icons"] if i not in ALL_FORMER)
        p.js("document.querySelector('[data-theme=icons]').click()")
        time.sleep(.4)
        eq("the set opens on the map with the newcomers left to find", p.js("document.querySelector('#map-count').textContent"),
           f"Iconic Londoners · {len(set(members['icons']) - set(ALL_FORMER))} left")
        eq("finding a newcomer gives its XP", p.collect(new), 50)
        after = p.cards()
        had = len(set(ALL_FORMER) & set(members["icons"]))
        eq("  and moves today's count by one; the recognition stays", after["icons"],
           {**cards["icons"], "count": f"{had + 1} / {len(members['icons'])} discovered"})
        p.js("__lu.reset()")
        eq("after a reset: no recognition left", [c for c in p.cards().values() if c["badge"] or c["note"]], [])
        p.go()
        eq("  nor after opening it again", [c for c in p.cards().values() if c["badge"] or c["note"]], [])
        eq("no page errors", p.js("__errs"), [])
    finally:
        p.c.close()


def others(base):
    """People who had not finished a set, and people who are new."""
    p = Page(base)
    try:
        for t, ids in FORMER.items():
            p.player(dates(ids[1:]))
            c = p.cards()[t]
            fell = t == "legends"
            eq(f"{NAMES[t]} one short: not called complete", [c["badge"], c["note"]], ["", KEPT if fell else ""])
            if fell:
                p.shot("legends-partial", t)
            p.player(dates(ids, AFTER))
            c = p.cards()[t]
            eq(f"{NAMES[t]}: the old list found by somebody new is not called complete", [c["badge"], c["note"], c["complete"]], ["", "", False])
            p.player({**dates(ids), ids[0]: AFTER})
            eq(f"{NAMES[t]}: nor when the last one came after the change", p.cards()[t]["badge"], "")
        p.player({})
        eq("a new visitor sees no badge and no note", p.js("document.querySelector('.tab[data-tab=mylondon]').click(), document.querySelector('#mylondon-body, [data-screen=mylondon], body').textContent.includes('earlier set')"), False)
        eq("no page errors", p.js("__errs"), [])
    finally:
        p.c.close()


def finishing(base):
    """Today's list finished: the ordinary Complete, and no older recognition beside it."""
    p = Page(base)
    try:
        p.player({})
        members = dict(p.js(ids_of))
        for t in FORMER:
            last = next(i for i in members[t] if i not in FORMER[t])
            p.player({**dates(FORMER[t]), **dates([i for i in members[t] if i not in FORMER[t] and i != last], AFTER)})
            eq(f"{NAMES[t]} one short of today's list: earlier completion shown", p.cards()[t]["badge"], BADGE)
            p.collect(last)
            c = p.cards()[t]
            eq(f"  the last one found: Complete", c, {"badge": "Complete", "count": f"{len(members[t])} / {len(members[t])} discovered", "note": "", "complete": True})
            p.shot(f"today-complete-{t}", t)
            n = p.js(AWARDS)
            p.cards()
            eq("  nothing awarded by looking again", p.js(AWARDS), n)
        eq("no page errors", p.js("__errs"), [])
    finally:
        p.c.close()


def layout(base, width, text):
    p = Page(base, width, 700)
    try:
        p.player(dates(ALL_FORMER))
        p.js(f"document.documentElement.style.fontSize = '{16 * text}px'")
        p.cards()
        eq(f"{width} px, text {text}: nothing is cut off", p.js("""[document.documentElement.scrollWidth <= innerWidth,
            ...[...document.querySelectorAll('[data-act=open-theme]')].flatMap(c => { const b = c.getBoundingClientRect();
              return [...c.querySelectorAll('.badge, .collection-note, .collection-chip')].map(e => { const r = e.getBoundingClientRect(); return r.left >= b.left && r.right <= b.right + .5 && e.scrollWidth <= e.clientWidth + 1; }); })].every(Boolean)"""), True)
        p.shot(f"layout-{width}-{text}", "legends")
    finally:
        p.c.close()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def main():
    if not os.path.exists(CHROME):
        print("SKIP  Google Chrome not installed")
        return 0
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=SITE))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://localhost:{srv.server_address[1]}/"
    eq("the four changed sets", {k: len(v) for k, v in FORMER.items()}, {"icons": 14, "legends": 25, "sixties": 12, "victorians": 26})
    jobs = [(recognised,), (others,), (finishing,)] + [(layout, w, t) for w, t in ((320, 1), (320, 2), (1280, 1))]
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for job, result in [(j, pool.submit(j[0], base, *j[1:])) for j in jobs]:
            try:
                result.result()
            except Exception as e:  # noqa: BLE001
                check(f"{job[0].__name__} {job[1:]} ran to the end", False, repr(e))
    print(f"COLLECTIONS {'FAIL' if failures else 'PASS'}  {passed} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
