#!/usr/bin/env python3
"""
The four curated walks: what they hold, and what a visitor sees of them.

    python3 tests/walks.test.py [--shots DIR]

  DATA     membership is the one published before the 2026-12 reorder; the order
           and the start and finish are the reviewed ones.
  PAGES    the committed walks/ pages, their structured data and the plaque pages
           that link up to them say the same as data/walks.json.
  APP      js/walks.js, in headless Chrome, gives the same numbers as the page
           generator; every stop number on the list, the stop card and the map
           list is the stop's place on the walk.
  PROGRESS saves made before the reorder (none, some, out of order, one walk,
           all walks) and a backup link still count, and no finished walk is
           reported a second time.
  LAYOUT   320px, 375px and desktop, and 320px and 375px at the largest text.
"""

import functools
import html
import http.server
import json
import os
import re
import sys
import threading
import time
from urllib.parse import unquote

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]
import generate_seo_pages as gen  # noqa: E402
from cdp import CHROME, MOCK_TILES, TILE_HOST, Chrome  # noqa: E402

SHOTS = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
failures, passed = [], 0

# Reviewed order. The sets are the published membership and must not change.
ORDER = {
    "bloomsbury-writers": "426 186 664 577 161 307 559 409",
    "chelsea-riverside": "287 63 505 52362 70 380 203 473",
    "mayfair-handel-to-hendrix": "6 22 297 599 4866 337 595",
    "hampstead-village": "629 231 371 165 105 474 1758 469",
}
ORDER = {k: v.split() for k, v in ORDER.items()}
MEMBERS = {
    "bloomsbury-writers": {"426", "186", "664", "577", "161", "307", "559", "409"},
    "chelsea-riverside": {"287", "63", "505", "52362", "70", "380", "203", "473"},
    "mayfair-handel-to-hendrix": {"595", "337", "4866", "599", "297", "22", "6"},
    "hampstead-village": {"469", "1758", "474", "105", "629", "231", "371", "165"},
}
FACTS = {
    "bloomsbury-writers": ["8 plaques", "3 km", "40 min walking", "Allow 1 hr 15 min"],
    "chelsea-riverside": ["8 plaques", "2 km", "25 min walking", "Allow 1 hr"],
    "mayfair-handel-to-hendrix": ["7 plaques", "3 km", "40 min walking", "Allow 1 hr 15 min"],
    "hampstead-village": ["8 plaques", "2.5 km", "30 min walking", "Allow 1 hr 15 min"],
}
ENDS = {
    "bloomsbury-writers": ("48 Doughty Street", "29 Fitzroy Square"),
    "chelsea-riverside": ("34 Tite Street", "120 Cheyne Walk"),
    "mayfair-handel-to-hendrix": ("10 South Street", "23 Brook Street"),
    "hampstead-village": ("5 Holly Bush Hill", "Keats House, Keats Grove"),
}


def check(name, ok, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        failures.append(name)
        print(f"  FAIL {name}  {str(detail)[:600]}")


def eq(name, got, want):
    check(name, got == want, f"expected {want!r}, got {got!r}")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


defs = json.loads(read("data", "walks.json"))["walks"]
plaques = {p["id"]: p for p in gen.load_plaques()}
walks = gen.load_walks(list(plaques.values()))


def data_checks():
    eq("the four walks, in their published order", [w["slug"] for w in defs], list(MEMBERS))
    for w, d in zip(walks, defs):
        s = w["slug"]
        ids = [x["id"] for x in d["stops"]]
        eq(f"{s}: membership unchanged", (set(ids), len(ids)), (MEMBERS[s], len(MEMBERS[s])))
        eq(f"{s}: reviewed order", ids, ORDER[s])
        eq(f"{s}: facts", gen.walk_summary(w).split(" · "), FACTS[s])
        eq(f"{s}: start and finish", (w["start"]["at"], w["finish"]["at"]), ENDS[s])
        for at, stop in ((w["start"]["at"], w["stops"][0]), (w["finish"]["at"], w["stops"][-1])):
            check(f"{s}: '{at}' is that stop's address",
                  at.split(", ")[-1] in stop["plaque"]["address"], stop["plaque"]["address"])
        words = " ".join([w["intro"], *w["good_to_know"], w["start"]["travel"], w["finish"]["travel"]]).lower()
        check(f"{s}: promises no step-free or wheelchair access, and no opening hours",
              not re.search(r"step-free|wheelchair|accessible|open daily|\d ?[ap]m\b", words), words)
    # Lines that name a neighbour on the route are only true in this order.
    note = {x["id"]: x["note"] for d in defs for x in d["stops"]}
    follows = lambda s, a, b: ORDER[s].index(b) == ORDER[s].index(a) + 1
    check("Mayfair ends on Handel, then Hendrix", ORDER["mayfair-handel-to-hendrix"][-2:] == ["337", "595"])
    check("'your next stop' is Christina Rossetti", "next stop" in note["664"] and follows("bloomsbury-writers", "664", "577"))
    check("'the next house' after Nicholson is Miller's",
          "next house" in note["474"] and follows("hampstead-village", "474", "1758"))
    check("Sitwell points ahead to Keats Grove", "Keats Grove" in note["105"] and ORDER["hampstead-village"][-1] == "469")
    # Corrections made in Steps 07B and 07B.1 that the new wording must keep.
    everything = json.dumps(defs, ensure_ascii=False)
    for wrong in ("two hundred and thirty", "fifty years", "densest", "invented the modern suit", "citizen of Ethiopia",
                  "two doors", "in a loop", "23 Downshire", "the year he met"):
        check(f"withdrawn wording stays out: {wrong!r}", wrong not in everything)
    for pid, right in (("409", "came with her"), ("307", "Thursday evenings started here"), ("4866", "the year after he met"),
                       ("6", "in 1865"), ("52362", "newest plaque on the walk, put up in 2019"), ("629", "1799"),
                       ("165", "By then he had already made"), ("380", "oldest on this walk"), ("287", "Cadogan Hotel in April 1895")):
        check(f"corrected fact kept on {pid}: {right!r}", right in note[pid], note[pid])


def page_checks():
    index = html.unescape(read("walks", "index.html"))
    for w in walks:
        s = w["slug"]
        raw = read("walks", s, "index.html")
        page = html.unescape(raw)
        order = re.findall(r'<h3><a href="../../plaques/[a-z0-9-]*?-(\d+)/">', raw)
        eq(f"page {s}: stops in walking order", order, ORDER[s])
        items = next(d for d in map(json.loads, re.findall(r'<script type="application/ld\+json">(.*?)</script>', raw, re.S))
                     if d["@type"] == "ItemList")["itemListElement"]
        eq(f"page {s}: structured data has the same order and numbers",
           [(i["position"], i["url"].rstrip("/").rsplit("-", 1)[1]) for i in items], list(enumerate(ORDER[s], 1)))
        eq(f"page {s}: badges", re.findall(r'<span class="sp-badge">(.*?)</span>', page), FACTS[s])
        check(f"page {s}: start, finish, transport and every note are in the HTML",
              all(t in page for t in (*ENDS[s], w["start"]["travel"], w["finish"]["travel"], *w["good_to_know"], w["intro"])))
        check(f"page {s}: canonical address unchanged", f'<link rel="canonical" href="{gen.SITE}walks/{s}/">' in raw)
        links = [unquote(x) for x in re.findall(r'href="(https://www\.google\.com/maps/dir/[^"]+)"', page)]
        to = lambda i: f"https://www.google.com/maps/dir/?api=1&destination={plaques[i]['lat']:.5f},{plaques[i]['lng']:.5f}&travelmode=walking"
        eq(f"page {s}: Google Maps links go to the start, then to each stop in order, with no waypoints to lose",
           sorted(links), sorted([to(ORDER[s][0])] + [to(i) for i in ORDER[s]]))
        check(f"page {s}: no trace of the old estimate", "straight line" not in page and "street layout" not in page)
        check(f"index: {s} shows its facts and where it starts",
              gen.walk_summary(w) in index and f"Starts near {w['start']['near']}" in index)
        for i in ORDER[s]:
            check(f"plaque {i}: its walk line matches", gen.walk_summary(w)
                  in html.unescape(read("plaques", plaques[i]["slug"], "index.html")))


READ = r"""(() => { const b = document.querySelector('#walks-body'), t = e => (e?.textContent || '').replace(/\s+/g, ' ').trim();
  const d = b.querySelector('.walk-practical'); if (d) d.open = true;
  const root = document.querySelector('#screen-walks'), W = innerWidth;
  return { facts: [...b.querySelectorAll('.walk-fact')].map(t), intro: t(b.querySelector('.walk-intro')),
    practical: t(d), count: t(b.querySelector('.walk-progress .collection-count')),
    card: [t(b.querySelector('#walk-step-count')), b.querySelector('#walk-step').dataset.stopId],
    rows: [...b.querySelectorAll('.walk-route .walk-stop')].map(r => [t(r.querySelector('.walk-stop-num')), r.dataset.id, r.classList.contains('done')]),
    route: b.querySelector('[data-act=route]').href,
    wide: root.scrollWidth - root.clientWidth,
    // The route map clips its own tiles; the map itself is still measured.
    off: [...b.querySelectorAll('*')].filter(e => !e.parentElement.closest('.walk-route-map')).filter(e => { const r = e.getBoundingClientRect(); return r.width && (r.left < root.getBoundingClientRect().left - .5 || r.right > root.getBoundingClientRect().right + .5); }).length,
    clipped: [...b.querySelectorAll('.walk-fact b, .walk-fact span, .walk-ends > span, .walk-practical dd')].filter(e => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline').map(t),
    summary: b.querySelector('.walk-practical summary').getBoundingClientRect().height,
    screens: (d.getBoundingClientRect().top + root.scrollTop) / innerHeight }; })()"""


def app_checks(chrome, base):
    url = base + "index.html"

    def boot(collected=None, settings=None, target=url):
        save = {"version": 1, "collected": {i: {"collectedAt": f"2026-0{1 + n % 9}-0{1 + n % 9}T10:00:00.000Z", "verified": n % 2 == 0,
                "seq": n + 1} for n, i in enumerate(collected or [])},
                "unlockedAchievements": {}, "completedQuests": {}, "settings": {"seenIntro": True, **(settings or {})}}
        chrome.navigate(base + "robots.txt")
        chrome.evaluate(f"localStorage.setItem('londonUncovered:v0', {json.dumps(json.dumps(save))})")
        chrome.navigate(target)
        chrome.wait_for("!!window.__lu && document.getElementById('boot').hidden", 60)

    def tab():
        chrome.evaluate("document.querySelector('.tab[data-tab=walks]').click()")

    def open_walk(s):
        chrome.evaluate(f"document.querySelector('#walks-body [data-act=back]')?.click()")
        chrome.evaluate(f"document.querySelector('#walks-body [data-act=open-walk][data-walk=\"{s}\"]').click()")
        time.sleep(.15)

    # APP: numbers, order, stop numbers.
    chrome.set_viewport(1280, 800, mobile=False)
    boot()
    app = chrome.evaluate("JSON.parse(JSON.stringify(__lu.walks().map(w => ({slug: w.slug, ids: w.ids, km: w.km, minutes: w.minutes, visit: w.visitMinutes, metres: w.metres, legs: w.stops.map(s => s.leg)}))))")
    eq("app and page generator agree on every number", app,
       [{"slug": w["slug"], "ids": ORDER[w["slug"]], "km": w["km"], "minutes": w["minutes"], "visit": w["visit_minutes"],
         "metres": w["metres"], "legs": [s["leg"] for s in w["stops"]]} for w in walks])
    eq("no walk was dropped", chrome.evaluate("__lu.walkProblems().length"), 0)
    for w in walks:
        s, n = w["slug"], len(w["stops"])
        boot([ORDER[s][2]], target=f"{url}?walk={s}")               # the public pages link here
        m = chrome.evaluate(READ)
        eq(f"app {s}: list numbers follow the walk (stop 3 found)", m["rows"],
           [[str(i + 1), pid, i == 2] for i, pid in enumerate(ORDER[s])])
        eq(f"app {s}: the card opens at stop 1", m["card"], [f"Stop 1 of {n}", ORDER[s][0]])
        eq(f"app {s}: headline facts", m["facts"], [f"{FACTS[s][1]}{n} plaques", FACTS[s][2].replace(" w", "w"),
                                                  FACTS[s][3].replace("Allow ", "") + "to allow"])
        check(f"app {s}: introduction and practical details", m["intro"] == w["intro"] and all(
            t in m["practical"] for t in (*ENDS[s], w["start"]["travel"], w["finish"]["travel"], *w["good_to_know"])), m["practical"])
        chrome.evaluate("document.querySelector('#walks-body [data-act=start]').click()")
        time.sleep(.3)
        panel = chrome.evaluate("[...document.querySelectorAll('#walk-mode .wm-row')].map(e => [e.querySelector('.walk-stop-num').textContent.trim(), e.querySelector('.wm-row-name').textContent])")
        eq(f"app {s}: the list beside the map uses the walk's numbers", panel, [[str(i + 1), plaques[p]["title"]] for i, p in enumerate(ORDER[s])])
        for i in (0, n - 1):
            chrome.evaluate(f"__lu.open('{ORDER[s][i]}')")
            check(f"app {s}: plaque card says stop {i + 1}", f"Stop {i + 1} of {n}" in
                  chrome.evaluate("document.querySelector('#plaque-body .pq-walkstop-back')?.textContent || ''"))
    chrome.evaluate("document.querySelector('.tab[data-tab=map]').click()")

    # PROGRESS: saves from before the reorder. finishedWalks is what the old version wrote.
    every = [i for s in ORDER for i in ORDER[s]]
    h, may = ORDER["hampstead-village"], ORDER["mayfair-handel-to-hendrix"]
    counts = "Object.fromEntries([...document.querySelectorAll('.walk-card')].map(c => [c.dataset.walk, [c.classList.contains('complete'), c.querySelector('.walk-card-progress')?.textContent.trim() || '']]))"
    done_events = "__lu.events().filter(e => e.name === 'walk_completed').map(e => e.path)"

    def expect(found):
        out = {}
        for s, ids in ORDER.items():
            k = len(set(ids) & set(found))
            out[s] = [k == len(ids), "Walk complete" if k == len(ids) else f"{k} of {len(ids)} stops collected" if k else ""]
        return out
    states = {
        "no finds": ([], []),
        "partly done in the old order": (["469", "1758", "474", "595", "337"], []),
        "found out of the new order": ([h[6], h[1], h[4], may[5], may[0]], []),
        "Mayfair finished": (["595", "337", "4866", "599", "297", "22", "6"], ["mayfair-handel-to-hendrix"]),
        "all four finished": (every, list(ORDER)),
    }
    for name, (found, finished) in states.items():
        boot(found, {"finishedWalks": finished})
        tab()
        eq(f"save, {name}: every walk shows its progress", chrome.evaluate(counts), expect(found))
        # An unrelated find must not report an old completion again.
        chrome.evaluate("document.querySelector('.tab[data-tab=map]').click(); __lu.collect('41802')")
        eq(f"save, {name}: nothing is reported finished again", chrome.evaluate(done_events), [])
        eq(f"save, {name}: finds and finished walks kept", chrome.evaluate(
            "[Object.keys(__lu.state.saved.collected).length, __lu.state.saved.settings.finishedWalks]"), [len(found) + 1, finished])
    boot(h[1:], {"finishedWalks": []})
    chrome.evaluate(f"__lu.collect('{h[0]}')")
    eq("finding the last missing stop, now stop 1, finishes the walk once", chrome.evaluate(done_events), ["walk/done/hampstead-village"])
    boot(states["found out of the new order"][0] + ["41802"])
    link = chrome.evaluate("__lu.backupUrl()")
    boot(["287"], target=url)
    chrome.navigate(base + "robots.txt")
    chrome.navigate(url + link[link.index("#"):])
    chrome.wait_for("!!window.__lu && document.getElementById('boot').hidden", 60)
    chrome.wait_for("!!document.querySelector('[data-restore=accept], [data-act=restore], #restore-accept') || [...document.querySelectorAll('button')].some(b => b.offsetWidth && /^(Add|Restore|Merge|Bring)/.test(b.textContent.trim()))", 15)
    chrome.evaluate("[...document.querySelectorAll('button')].find(b => b.offsetWidth && /^(Add|Restore|Merge|Bring)/.test(b.textContent.trim())).click()")
    time.sleep(.5)
    tab()
    eq("a backup link restores walk progress beside the finds already here",
       chrome.evaluate(counts), expect(states["found out of the new order"][0] + ["287"]))

    # LAYOUT.
    boot([h[2]])
    for w_, h_, scale in ((320, 568, 1), (375, 667, 1), (1280, 800, 1), (320, 568, 1.6), (375, 667, 1.6)):
        chrome.set_viewport(w_, h_, mobile=w_ < 900)
        chrome.evaluate(f"document.documentElement.style.fontSize = '{16 * scale}px'")
        tab()
        at = f"{w_}px text ×{scale}"
        chrome.evaluate("document.querySelector('#walks-body [data-act=back]')?.click()")
        time.sleep(.25)
        c = chrome.evaluate(r"""(() => { const r = document.querySelector('#screen-walks');
            return { wide: r.scrollWidth - r.clientWidth, cards: [...document.querySelectorAll('.walk-card')].map(c => c.scrollWidth <= c.clientWidth),
              meta: [...document.querySelectorAll('.walk-card')].map(c => c.querySelector('.walk-meta').textContent.replace(/\s+/g, ' ').trim() + ' | ' + c.querySelector('.walk-card-start').textContent) }; })()""")
        check(f"{at}: walk list fits its width", c["wide"] <= 0 and all(c["cards"]), c)
        eq(f"{at}: cards carry the facts and the start", [re.sub(r"\s*·\s*", " · ", x) for x in c["meta"]],
           [f"{gen.walk_summary(w)} | Starts near {w['start']['near']}" for w in walks])
        shot(chrome, f"{w_}-x{scale}-list")
        for w in walks:
            open_walk(w["slug"])
            m = chrome.evaluate(READ)
            check(f"{at}: {w['slug']} fits, nothing cut off", m["wide"] <= 0 and not m["off"] and not m["clipped"],
                  {k: m[k] for k in ("wide", "off", "clipped")})
            check(f"{at}: {w['slug']} practical details open with a full-size tap", m["summary"] >= 44, m["summary"])
            if scale == 1:
                check(f"{at}: {w['slug']} start and finish within a screen and a half", m["screens"] < 1.5, m["screens"])
            shot(chrome, f"{w_}-x{scale}-{w['slug']}")
        if w_ < 900 and scale == 1 or w_ > 900:
            for w in walks:
                chrome.navigate(f"{base}walks/{w['slug']}/")
                chrome.wait_for("document.readyState === 'complete'", 20)
                chrome.evaluate("document.querySelector('.walk-practical').open = true")
                check(f"{at}: public page {w['slug']} fits its width",
                      chrome.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                shot(chrome, f"{w_}-page-{w['slug']}")
            chrome.navigate(f"{base}walks/")
            chrome.wait_for("document.readyState === 'complete'", 20)
            check(f"{at}: public walk list fits its width", chrome.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            shot(chrome, f"{w_}-page-index")
            chrome.navigate(url)
            chrome.wait_for("!!window.__lu && document.getElementById('boot').hidden", 60)


def shot(chrome, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        chrome.screenshot(os.path.join(SHOTS, name + ".png"))


def main():
    data_checks()
    page_checks()
    if not os.path.exists(CHROME):
        print("SKIP  Google Chrome not installed: app, progress and layout checks")
    else:
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=ROOT))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        chrome = Chrome(width=1280, height=800, extra_args=[f"--host-resolver-rules=MAP {TILE_HOST} ~NOTFOUND"])
        try:
            chrome.call("Page.addScriptToEvaluateOnNewDocument", {"source": MOCK_TILES})
            app_checks(chrome, f"http://127.0.0.1:{server.server_address[1]}/")
        finally:
            chrome.close()
    print(f"WALKS {'FAIL' if failures else 'PASS'}  {passed} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
