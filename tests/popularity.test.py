#!/usr/bin/env python3
"""
Readership figures and tiers: scripts/add_fame.py and what it wrote.

    python3 tests/popularity.test.py

No network: the API is a stand-in that answers as Wikimedia's does.
"""

import io
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.dont_write_bytecode = True
import add_fame as fame             # noqa: E402
import corrections                  # noqa: E402
import fetch_plaques                # noqa: E402

passed = failed = 0


def eq(name, actual, expected):
    global passed, failed
    if actual == expected:
        passed += 1
        print(f"  ok  {name}")
    else:
        failed += 1
        print(f"  FAIL {name} — expected {expected!r}, got {actual!r}")


WIKI = "https://en.wikipedia.org/wiki/"

print("\nreading the article out of a link")
for url, want in [
        (WIKI + "Karl_Marx", "Karl Marx"), (WIKI + "No%C3%ABl_Coward", "Noël Coward"),
        (WIKI + "Noël_Coward", "Noël Coward"), (WIKI + "Eugène_Goossens,_fils", "Eugène Goossens, fils"),
        (WIKI + "William_Nicholson_(artist,_born_1872)", "William Nicholson (artist, born 1872)"),
        (WIKI + "Matchgirls%27_strike", "Matchgirls' strike"), (WIKI + "AC%2FDC", "AC/DC"),
        (WIKI + "Karl_Marx#Legacy", "Karl Marx"), (WIKI + "Karl_Marx?action=raw", "Karl Marx"),
        ("", None), (None, None), ("https://example.org/Karl_Marx", None), (WIKI, None)]:
    eq(repr(url), fame.article_from_url(url), want)

print("\ntier bounds")
for views, want in [(None, 0), (0, 0), (999, 0), (1_000, 1), (9_999, 1), (10_000, 2),
                    (99_999, 2), (100_000, 3), (5_000_000, 3)]:
    eq(f"{views} reads", fame.fame_level(views), want)


class Wikimedia:
    """Redirects, namesakes, missing pages, and answers split over several pages."""
    redirects = {"Old Name": "New Name", "Older Name": "Old Name"}
    namesakes = {"John Smith"}
    missing = {"Nobody"}
    reads = {"New Name": 9_000, "Old Name": 2_000, "Plain": 400, "Never Read": 0, "Café": 70}

    def __init__(self, page_size=2):
        self.page_size, self.calls = page_size, []

    def __call__(self, url):
        self.calls.append(url)
        if url.startswith(fame.ACTION_API):
            q = dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))
            titles, hops = q["titles"].split("|"), []
            for t in titles:
                while t in self.redirects:
                    hops.append({"from": t, "to": self.redirects[t]})
                    t = self.redirects[t]
            final = list(dict.fromkeys(t if t not in self.redirects else None for t in
                                       titles + [h["to"] for h in hops]))
            final = [t for t in final if t]
            at = int(q.get("ppcontinue", 0))
            pages = []
            for i, t in enumerate(final):
                page = {"title": t}
                if t in self.missing:
                    page["missing"] = True
                # Like Wikimedia: every page is listed every time, its properties only once.
                if t in self.namesakes and at <= i < at + self.page_size:
                    page["pageprops"] = {"disambiguation": ""}
                pages.append(page)
            out = {"query": {"pages": pages, "redirects": hops}}
            if at + self.page_size < len(final):
                out["continue"] = {"ppcontinue": str(at + self.page_size), "continue": "||"}
            return out
        title = urllib.parse.unquote(url.split("/user/", 1)[1].split("/daily/")[0]).replace("_", " ")
        if title not in self.reads:
            return None
        return {"items": [{"views": self.reads[title] - 1}, {"views": 1}] if self.reads[title] else [{"views": 0}]}


print("\nasking Wikimedia")
api = Wikimedia()
got = fame.measure(["Plain", "Never Read", "Older Name", "Café", "Nobody", "Unheard Of", "John Smith"], api)
eq("a plain article", got["Plain"], (400, None))
eq("read by nobody is a measured 0", got["Never Read"], (0, None))
eq("a renamed article adds the reads under both names", got["Older Name"], (9_000, None))
eq("  (the name in between is not asked for)", any("Old_Name" in u for u in api.calls if "/user/" in u), False)
eq("accents survive the round trip", got["Café"], (70, None))
eq("a missing article is unknown, not 0", got["Nobody"], (None, "no such article"))
eq("no count held is unknown, not 0", got["Unheard Of"], (None, "no count for the period"))
eq("namesakes found on a later page of the answer", got["John Smith"], (None, "a list of namesakes"))
eq("one hop: both names counted", fame.measure(["Old Name"], Wikimedia())["Old Name"], (11_000, None))
eq("every request names the one fixed period",
   all(f"/daily/{fame.PERIOD[0]}/{fame.PERIOD[1]}" in u for u in api.calls if "/user/" in u), True)
many = [f"A{i}" for i in range(120)]
wide = Wikimedia(page_size=7)
eq("120 articles in batches with paged answers: none lost", sorted(fame.resolve(many, wide)), sorted(many))


def features(*rows):
    return [{"properties": {"id": str(i), "title": "T", **row}} for i, row in enumerate(rows)]


print("\nwriting figures down")
rows = features({"wikipedia": WIKI + "Kept", "views": 250_000, "fame": 0}, {"wikipedia": "", "views": 0},
                {"wikipedia": WIKI + "Gap", "views": 0}, {"wikipedia": WIKI + "Gap", "views": None},
                {"wikipedia": WIKI + "Zero"}, {"wikipedia": WIKI + "Lost", "views": None})
unknown = fame.apply(rows, {"Gap": (10_000, None), "Zero": (0, None), "Lost": (None, "no such article")})
eq("figures", [f["properties"]["views"] for f in rows], [250_000, None, 10_000, 10_000, 0, None])
eq("tiers, always from the figure", [f["properties"]["fame"] for f in rows], [3, 0, 2, 2, 0, 0])
eq("every unknown is reported with its reason", [(i, why) for i, _, why in unknown],
   [("1", "no article linked"), ("5", "no such article")])
try:
    fame.apply(features({"wikipedia": WIKI + "Skipped", "views": 0}), {})
    eq("a gap nobody settled stops the run", "carried on", "stopped")
except KeyError:
    eq("a gap nobody settled stops the run", "stopped", "stopped")

print("\na failed or interrupted run")
with tempfile.TemporaryDirectory() as tmp:
    path, cache = os.path.join(tmp, "p.geojson"), os.path.join(tmp, "c.jsonl")
    before = json.dumps({"features": features({"wikipedia": WIKI + "Plain", "views": 0}, {"wikipedia": WIKI + "Café", "views": 0})})
    with open(path, "w", encoding="utf-8") as f:
        f.write(before)
    real = fame.GEOJSON, fame.get_json, fame.measure.__defaults__
    good = Wikimedia()

    def breaks(url):
        if "Caf%C3%A9" in url and "/user/" in url:
            raise RuntimeError("no answer")
        return good(url)

    def run(get):
        fame.GEOJSON = path
        fame.measure.__defaults__ = (get, None)
        out, sys.stdout = sys.stdout, io.StringIO()
        try:
            return fame.main(["--cache", cache])
        except RuntimeError:
            return "stopped"
        finally:
            sys.stdout = out
    eq("one unanswered article stops the run", run(breaks), "stopped")
    eq("  and the catalogue is untouched", open(path, encoding="utf-8").read(), before)
    good.calls.clear()
    eq("the next run finishes", run(good), 0)
    eq("  without asking again for what it has", [u for u in good.calls if "/user/Plain/" in u], [])
    eq("  and writes both figures", [f["properties"]["views"] for f in json.load(open(path, encoding="utf-8"))["features"]], [400, 70])
    fame.GEOJSON, _, fame.measure.__defaults__ = real

    answers = []

    class Busy:
        def __call__(self, request, timeout):
            answers.append(request)
            if len(answers) == 1:
                raise urllib.error.HTTPError(request.full_url, 429, "busy", {"Retry-After": "7"}, None)
            if len(answers) == 2:
                raise urllib.error.HTTPError(request.full_url, 404, "none", {}, None)
    slept = []
    opener, sleeper = fame.urllib.request.urlopen, fame.time.sleep
    fame.urllib.request.urlopen, fame.time.sleep = Busy(), slept.append
    eq("429 is waited out, then 404 means no data", fame.get_json("https://example.org/"), None)
    eq("  for as long as the server asked", 7 in slept, True)
    fame.urllib.request.urlopen, fame.time.sleep = opener, sleeper

print("\na data refresh")
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "p.geojson")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"features": features({"wikipedia": WIKI + "A", "views": 5}, {"wikipedia": WIKI + "B", "views": 6},
                                        {"wikipedia": WIKI + "C", "views": 0}, {"wikipedia": "", "views": None})}, f)
    fresh = features({"wikipedia": WIKI + "A"}, {"wikipedia": WIKI + "Changed"}, {"wikipedia": WIKI + "C"},
                     {"wikipedia": ""}, {"wikipedia": WIKI + "New"})
    eq("figures are kept for the same article only", fetch_plaques.keep_views(fresh, path), 2)
    eq("  and the rest are left to measure", [f["properties"].get("views") for f in fresh], [5, None, 0, None, None])
    eq("no earlier catalogue is fine", fetch_plaques.keep_views(fresh, path + "x"), 0)

print("\nthe catalogue")
with open(os.path.join(ROOT, "data", "plaques.geojson"), encoding="utf-8") as f:
    P = {x["properties"]["id"]: x["properties"] for x in json.load(f)["features"]}
title = {i: fame.article_from_url(p["wikipedia"]) for i, p in P.items()}
eq("every plaque has both fields", [i for i, p in P.items() if "views" not in p or "fame" not in p], [])
eq("a figure is a whole number or null", [i for i, p in P.items() if p["views"] is not None and type(p["views"]) is not int], [])
eq("every tier follows from its figure", [i for i, p in P.items() if p["fame"] != fame.fame_level(p["views"])], [])
eq("no link, no figure", [i for i, p in P.items() if not title[i] and p["views"] is not None], [])
eq("every linked article has a figure", [i for i, p in P.items() if title[i] and p["views"] is None], [])
by_article = {}
for i, p in P.items():
    by_article.setdefault(title[i], set()).add(p["views"])
eq("plaques to the same person have the same figure", [t for t, v in by_article.items() if len(v) > 1], [])
with open(os.path.join(ROOT, "tests", "fixtures", "readership-f831fb6.json"), encoding="utf-8") as f:
    WAS = json.load(f)["views"]
fixed = corrections.WIKIPEDIA_CORRECTIONS
fate = {"kept": [], "replaced": [], "recovered": [], "recovered by a corrected link": [], "unknown": []}
for i, p in P.items():
    fate["unknown" if p["views"] is None else "kept" if WAS.get(i) == p["views"] else "replaced" if WAS.get(i)
         else "recovered by a corrected link" if i in fixed else "recovered"].append(i)
eq("every plaque accounted for once", {k: len(v) for k, v in fate.items()},
   {"kept": 445, "replaced": 1, "recovered": 520, "recovered by a corrected link": 3, "unknown": 32})
eq("the one replaced figure counted the wrong article", fate["replaced"], ["625"])
eq("no figure is a real 0, and none that was known is now unknown",
   [i for i, p in P.items() if p["views"] == 0 or (p["views"] is None and WAS.get(i))], [])
for pid, (wrong, right) in corrections.WIKIPEDIA_CORRECTIONS.items():
    eq(f"{P[pid]['title']} links to the right article", P[pid]["wikipedia"], right)
    eq("  and a later fix upstream is not overwritten",
       corrections.wikipedia({"id": pid, "lead_subject_wikipedia": WIKI + "Other"}), WIKI + "Other")

print("\nno tier count is typed by hand")
stale = re.compile(r"\b\d+\s+iconic\s+(plaques|londoners)", re.I)
for name in ["README.md"] + ["js/" + n for n in sorted(os.listdir(os.path.join(ROOT, "js"))) if n.endswith(".js")]:
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        text = re.sub(r"[\s*/]+", " ", f.read())
    if stale.search(text):
        eq(name, stale.search(text).group(0), "no number")
eq("README and js/ checked", stale.search("collecting one of the 49 Iconic plaques") is not None, True)

print(f"\n{'FAILED' if failed else 'POPULARITY PASS'}  {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
