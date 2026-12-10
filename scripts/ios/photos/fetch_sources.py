#!/usr/bin/env python3
"""Stage 1: gather every candidate photo for every plaque and its source-page terms.

    python3 scripts/ios/photos/fetch_sources.py [--only openplaques|commons|flickr|geograph]

Resumable: each request is cached under build/photos/cache/. Rerunning only fetches
what is missing. Candidates per plaque = the catalogue's own photo URL plus every photo
OpenPlaques lists for that plaque ID (https://openplaques.org/plaques/<id>.json).
Terms are read from each photo's original source, never from OpenPlaques:
  Commons  – MediaWiki API imageinfo + extmetadata (licence, artist, description, GPS)
  Flickr   – Flickr oEmbed (licence, licence URL, author, title) + photo page (description, geo)
  Geograph – Geograph oEmbed (licence, author, title, description, geo)
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import html
import json
import re
import sys
import time
import urllib.parse

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import CACHE, WORK, cached_json, classify_url, http_get, load_plaques, safe_name  # noqa: E402


def openplaques(plaques):
    def one(p):
        return cached_json("openplaques", p["id"], f"https://openplaques.org/plaques/{p['id']}.json", delay=0.2)
    with cf.ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(one, plaques), 1):
            if i % 100 == 0:
                print(f"openplaques {i}/{len(plaques)}", flush=True)


def candidates(plaques):
    """{plaque id: [(host, key, origin, shot, op_attribution)]}; origin = 'catalogue' or 'openplaques'."""
    out = {}
    for p in plaques:
        seen, lst = set(), []
        c = classify_url(p.get("photo", ""))
        if c:
            lst.append((*c, "catalogue", None, None)); seen.add(c)
        op = CACHE / "openplaques" / f"{safe_name(p['id'])}.json"
        if op.exists():
            d = json.loads(op.read_text()).get("data") or {}
            for ph in d.get("photos") or []:
                c = classify_url(ph.get("thumbnail_url", ""))
                if c and c not in seen:
                    lst.append((*c, "openplaques", ph.get("shot_name"), ph.get("attribution"))); seen.add(c)
        out[p["id"]] = lst
    return out


def commons(keys):
    keys = sorted(set(keys))
    todo = [k for k in keys if not (CACHE / "commons" / f"{safe_name(k)}.json").exists()]
    print(f"commons: {len(keys)} files, {len(todo)} to fetch", flush=True)
    for i in range(0, len(todo), 40):
        batch = todo[i:i + 40]
        titles = "|".join("File:" + k for k in batch)
        url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&formatversion=2"
               "&prop=imageinfo|revisions&rvprop=content&rvslots=main&iiprop=url|size|sha1|mime|extmetadata|timestamp|user"
               "&iiurlwidth=1280&titles=" + urllib.parse.quote(titles))
        # revisions content with multiple titles is not allowed; fetch wikitext per file separately below
        url = url.replace("|revisions&rvprop=content&rvslots=main", "")
        data = json.loads(http_get(url))
        fetched = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        q = data.get("query", {})
        norm = {n["from"]: n["to"] for n in q.get("normalized", [])}
        redirects = {n["from"]: n["to"] for n in q.get("redirects", [])}
        pages = {pg["title"]: pg for pg in q.get("pages", [])}
        for k in batch:
            t = "File:" + k
            t2 = norm.get(t, t)
            t2 = redirects.get(t2, t2)
            pg = pages.get(t2, {"missing": True, "title": t2})
            path = CACHE / "commons" / f"{safe_name(k)}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"_fetched": fetched, "_url": url, "data": pg}, ensure_ascii=False))
        time.sleep(3)
        print(f"commons {min(i + 40, len(todo))}/{len(todo)}", flush=True)
    # wikitext of each file page: holds {{Open Plaques|…}}, {{Information}} and licence templates verbatim
    def wikitext(k):
        path = CACHE / "commons-wikitext" / f"{safe_name(k)}.json"
        if path.exists():
            return
        meta = json.loads((CACHE / "commons" / f"{safe_name(k)}.json").read_text())["data"]
        if meta.get("missing"):
            return
        url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&formatversion=2&prop=revisions"
               "&rvprop=content|ids|timestamp&rvslots=main&titles=" + urllib.parse.quote(meta["title"]))
        cached_json("commons-wikitext", k, url, delay=0.2)
    if WIKITEXT:
        with cf.ThreadPoolExecutor(3) as ex:
            list(ex.map(wikitext, keys))


FLICKR_PAGES = False  # photo pages (description, geotag) are fetched later for shortlisted photos
WIKITEXT = False  # file-page wikitext is fetched later, only for the shortlisted files (select_photos.py)
FLICKR_PAGE_FIELDS = re.compile(
    r'<meta (?:property|name)="(og:title|og:description|og:url|flickr_photos:by|flickr_photos:location:latitude|'
    r'flickr_photos:location:longitude)" content="([^"]*)"')


def flickr(keys):
    keys = sorted(set(keys))
    print(f"flickr: {len(keys)} photos", flush=True)

    def one(k):
        path = CACHE / "flickr" / f"{k}.json"
        if path.exists():
            return
        page = f"https://www.flickr.com/photo.gne?id={k}"
        o = cached_json("flickr-oembed", k,
                        "https://www.flickr.com/services/oembed/?format=json&url=" + urllib.parse.quote(
                            f"https://www.flickr.com/photos/x/{k}/"), delay=0.3)
        d = o.get("data") or {}
        info = {"oembed": d}
        web = d.get("web_page") or page
        if not FLICKR_PAGES:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"_fetched": o.get("_fetched"), "data": info}, ensure_ascii=False))
            return
        try:
            text = http_get(web)
            fields = {m.group(1): html.unescape(m.group(2)) for m in FLICKR_PAGE_FIELDS.finditer(text)}
            lic = re.findall(r'href="(https?://creativecommons\.org/[^"]+)"', text)
            info["page"] = {"url": web, "meta": fields, "licence_links": sorted(set(lic))[:5],
                            "all_rights_reserved": "All rights reserved" in text,
                            "date_taken": (re.search(r'"dateTaken":"?([^",}]+)', text) or [None, None])[1]}
        except Exception as e:  # noqa: BLE001
            info["page"] = {"url": web, "error": str(e)}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"_fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                    "data": info}, ensure_ascii=False))
        time.sleep(0.3)

    with cf.ThreadPoolExecutor(8) as ex:
        for i, _ in enumerate(ex.map(one, keys), 1):
            if i % 100 == 0:
                print(f"flickr {i}/{len(keys)}", flush=True)


def geograph(keys):
    keys = sorted(set(keys))
    print(f"geograph: {len(keys)} photos", flush=True)
    for k in keys:
        cached_json("geograph", k, "https://api.geograph.org.uk/api/oembed?format=json&url=" +
                    urllib.parse.quote(f"https://www.geograph.org.uk/photo/{k}"), delay=0.5)


OPEN_ATTR = re.compile(r"(CC BY(?:-SA)? \d|CC0|[Pp]ublic [Dd]omain|PDM|No known copyright)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["openplaques", "commons", "flickr", "geograph"])
    ap.add_argument("--catalogue-only", action="store_true", help="resolve only the catalogue's own photos")
    a = ap.parse_args()
    plaques = load_plaques()
    WORK.mkdir(parents=True, exist_ok=True)
    if a.only in (None, "openplaques"):
        openplaques(plaques)
    cands = candidates(plaques)
    (WORK / "candidates.json").write_text(json.dumps(cands, indent=0))
    by_host = {"commons": [], "flickr": [], "geograph": []}
    for lst in cands.values():
        for host, key, origin, _, attr in lst:
            if a.catalogue_only and origin != "catalogue":
                continue
            # Flickr: look up the catalogue photo, plus alternatives that OpenPlaques labels with a
            # licence that could allow commercial reuse. Flickr itself is then the authority.
            if host == "flickr" and origin != "catalogue" and not OPEN_ATTR.search(attr or ""):
                continue
            by_host[host].append(key)
    print({h: len(set(v)) for h, v in by_host.items()}, flush=True)
    if a.only in (None, "commons"):
        commons(by_host["commons"])
    if a.only in (None, "geograph"):
        geograph(by_host["geograph"])
    if a.only in (None, "flickr"):
        flickr(by_host["flickr"])
    print("done", flush=True)


if __name__ == "__main__":
    main()
