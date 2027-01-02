#!/usr/bin/env python3
"""
Give every plaque its Wikipedia readership and its tier.

Adds to every feature in data/plaques.geojson:
    views   reads of the linked English Wikipedia article over PERIOD, by people
            (known bots and spiders left out); null when it was not measured
    fame    3 iconic, 2 famous, 1 or 0 notable, from THRESHOLDS

null and 0 are different. 0 is a measurement. null means nobody knows: there is
no article, the link leads to a list of namesakes, or Wikimedia holds no count.
Both get the lowest tier, and every null is listed at the end of a run.

Readership is a proxy for how well known someone is today. It says nothing
about their importance, and a film or an anniversary can move it.

Every plaque is measured over the same fixed PERIOD, so they can be compared and
a run can be repeated. Figures already recorded are kept; only gaps are fetched.
445 of them date from before this script recorded a period. That they are from
this one is inferred: re-measured over it, their 437 articles differ by 2.8% in
the median, and no other start date fits better.
To measure a new period, change PERIOD and run with --all. That re-ranks the
whole map, and with it the XP of people who are already playing.

Either every gap is settled or nothing is written. An earlier version asked for
fifty articles at a time and read only the first page of each answer, so more
than half the figures were saved as 0 (found 2027-01-01).

Source: Wikimedia Analytics API, CC0 1.0
    https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html
Limits, read 2027-01-01: 10 requests a minute without contact details, 200 with
    https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits

Usage:
    python3 scripts/add_fame.py --cache /somewhere/views.jsonl
    WIKIMEDIA_CONTACT=you@example.org python3 scripts/add_fame.py   # 20 times faster
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEOJSON = os.path.join(PROJECT_ROOT, "data", "plaques.geojson")

PERIOD = ("20260807", "20260905")                 # first and last day, 30 days
THRESHOLDS = {3: 100_000, 2: 10_000, 1: 1_000}    # reads over PERIOD

PAGEVIEWS = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
             "en.wikipedia/all-access/user/{title}/daily/{first}/{last}")
ACTION_API = "https://en.wikipedia.org/w/api.php"
BATCH = 50
CONTACT = os.environ.get("WIKIMEDIA_CONTACT", "").strip()
PAUSE = 0.35 if CONTACT else 6.0                  # seconds between requests
TRIES = 6


def article_from_url(url):
    """'https://en.wikipedia.org/wiki/No%C3%ABl_Coward#Life' → 'Noël Coward'."""
    if not url or "/wiki/" not in url:
        return None
    raw = url.split("/wiki/", 1)[1].split("#", 1)[0].split("?", 1)[0]
    return urllib.parse.unquote(raw).replace("_", " ").strip() or None


def fame_level(views):
    """The tier for a figure. Not measured is not popular, and not a zero."""
    if views is None:
        return 0
    return next((level for level in (3, 2, 1) if views >= THRESHOLDS[level]), 0)


_last = 0.0


def get_json(url):
    """Parsed JSON, or None for 404. Waits its turn, retries, then raises."""
    global _last
    agent = "plaque-readership-build/2.0" + (f" ({CONTACT})" if CONTACT else "") + " python-urllib"
    for attempt in range(TRIES):
        time.sleep(max(0.0, _last + PAUSE - time.monotonic()))
        _last = time.monotonic()
        wait = 5 * 2 ** attempt
        try:
            request = urllib.request.Request(url, headers={"User-Agent": agent})
            with urllib.request.urlopen(request, timeout=40) as response:
                return json.load(response)
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            if err.code != 429 and err.code < 500:
                raise
            after = err.headers.get("Retry-After") or ""
            wait = int(after) if after.isdigit() else wait
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
        time.sleep(wait)
    raise RuntimeError(f"no answer after {TRIES} tries: {url}")


def resolve(titles, get=get_json):
    """{title: (current title, problem)} — follows redirects, spots bad links."""
    out = {}
    for start in range(0, len(titles), BATCH):
        batch = titles[start:start + BATCH]
        renamed, pages, more = {}, {}, {}
        while True:                                # one answer can span several pages
            answer = get(ACTION_API + "?" + urllib.parse.urlencode({
                "action": "query", "format": "json", "formatversion": 2, "redirects": 1,
                "prop": "pageprops", "ppprop": "disambiguation", "titles": "|".join(batch), **more}))
            query = answer["query"]
            for step in query.get("normalized", []) + query.get("redirects", []):
                renamed[step["from"]] = step["to"]
            for page in query["pages"]:
                pages.setdefault(page["title"], {}).update(page)
            more = answer.get("continue")
            if not more:
                break
        for title in batch:
            now, seen = title, set()
            while now in renamed and now not in seen:
                seen.add(now)
                now = renamed[now]
            page = pages.get(now)
            problem = ("no such article" if page is None or "missing" in page
                       else "a list of namesakes" if "disambiguation" in page.get("pageprops", {})
                       else None)
            out[title] = (now, problem)
    return out


def period_views(title, get=get_json):
    """Reads over PERIOD, or None when Wikimedia holds no count for the title."""
    answer = get(PAGEVIEWS.format(title=urllib.parse.quote(title.replace(" ", "_"), safe=""),
                                  first=PERIOD[0], last=PERIOD[1]))
    if answer is None:
        return None
    return sum(day["views"] for day in answer["items"])


def measure(titles, get=get_json, cache=None):
    """{linked title: (views or None, problem or None)}."""
    cache = {} if cache is None else cache
    out = {}
    for title, (now, problem) in resolve(titles, get).items():
        if problem:
            out[title] = (None, problem)
            continue
        # Reads are counted under the name the page had that day, so a renamed
        # article's readers are split between the two names.
        counts = []
        for name in dict.fromkeys((title, now)):
            if name not in cache:
                cache[name] = period_views(name, get)
            counts.append(cache[name])
        known = [c for c in counts if c is not None]
        out[title] = (sum(known), None) if known else (None, "no count for the period")
    return out


def apply(features, measured, redo=False):
    """Sets views and fame on every feature. Returns [(id, title, why)] for each null."""
    unknown = []
    for feature in features:
        p = feature["properties"]
        title = article_from_url(p.get("wikipedia", ""))
        why = None
        if title is None:
            views, why = None, "no article linked"
        elif p.get("views") and not redo:
            views = p["views"]
        else:
            views, why = measured[title]           # KeyError: a gap nobody settled
        p["views"], p["fame"] = views, fame_level(views)
        if views is None:
            unknown.append((p["id"], p["title"], why))
    return unknown


class Cache(dict):
    """Answers kept in a file, so an interrupted run carries on where it stopped."""

    def __init__(self, path):
        super().__init__()
        self.path = path
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for row in map(json.loads, f):
                    if tuple(row["period"]) == PERIOD:
                        super().__setitem__(row["title"], row["views"])

    def __setitem__(self, title, views):
        super().__setitem__(title, views)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"title": title, "period": PERIOD, "views": views}, ensure_ascii=False) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    ap.add_argument("--all", action="store_true", help="measure every article again, not only the gaps")
    ap.add_argument("--cache", help="file that keeps the answers, so a run can be resumed")
    args = ap.parse_args(argv)

    with open(GEOJSON, encoding="utf-8") as f:
        data = json.load(f)
    features = data["features"]
    titles = list(dict.fromkeys(
        title for p in (feature["properties"] for feature in features)
        if (title := article_from_url(p.get("wikipedia", ""))) and (args.all or not p.get("views"))))
    print(f"{len(titles)} articles to measure, {PERIOD[0]} to {PERIOD[1]}, one every {PAUSE} s")
    unknown = apply(features, measure(titles, cache=Cache(args.cache)), redo=args.all)

    partial = GEOJSON + ".partial"
    with open(partial, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(partial, GEOJSON)

    tiers = [feature["properties"]["fame"] for feature in features]
    for level, name in ((3, "iconic"), (2, "famous"), (1, "notable"), (0, "notable, few reads or unknown")):
        print(f"  {level} {name:<30} {tiers.count(level):>4}")
    print(f"  not measured: {len(unknown)}")
    for pid, title, why in unknown:
        print(f"    {pid:>6} {title}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
