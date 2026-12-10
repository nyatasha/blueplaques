#!/usr/bin/env python3
"""Stage 2: licence-check, download, read and verify a photo for every plaque.

    python3 scripts/ios/photos/select_photos.py shortlist      # licence filter + order candidates
    python3 scripts/ios/photos/select_photos.py download [--depth N]   # originals + source pages for the top N
    python3 scripts/ios/photos/select_photos.py ocr            # Apple Vision text of every downloaded image
    python3 scripts/ios/photos/select_photos.py verify         # evidence + verdict per candidate, pick per plaque
    python3 scripts/ios/photos/select_photos.py sheets         # contact sheets of what still needs a human look
    python3 scripts/ios/photos/select_photos.py status         # counts

All stages are resumable (build/photos/). Human decisions live in
scripts/ios/photos/review.json and override the automatic verdicts:
  {"<plaque id>": {"<host>:<key>": {"verdict": "approve"|"reject", "note": "..."}}}

Licence policy (docs/ios-rights.md §16): the photo's own source page must show CC0, a public-domain
mark/dedication, CC BY or CC BY-SA (any version). NC, ND, all-rights-reserved, GFDL-only and anything
unclear is excluded. The OpenPlaques dataset licence (PDDL) does not cover photos.
"""

from __future__ import annotations

import concurrent.futures as cf
import hashlib
import html
import io
import json
import math
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, ORIG, ROOT, WORK, cached_json, http_get, load_plaques, safe_name  # noqa: E402

REVIEW = Path(__file__).resolve().parent / "review.json"
OCR_BIN = ROOT / "build" / "ocr"

# ── licences ──────────────────────────────────────────────────────────────────

FLICKR_LICENCES = {  # https://www.flickr.com/services/api/flickr.photos.licenses.getInfo.html (ids)
    "0": ("All Rights Reserved", None, "reject"),
    "1": ("CC BY-NC-SA 2.0", "https://creativecommons.org/licenses/by-nc-sa/2.0/", "reject"),
    "2": ("CC BY-NC 2.0", "https://creativecommons.org/licenses/by-nc/2.0/", "reject"),
    "3": ("CC BY-NC-ND 2.0", "https://creativecommons.org/licenses/by-nc-nd/2.0/", "reject"),
    "4": ("CC BY 2.0", "https://creativecommons.org/licenses/by/2.0/", "ok"),
    "5": ("CC BY-SA 2.0", "https://creativecommons.org/licenses/by-sa/2.0/", "ok"),
    "6": ("CC BY-ND 2.0", "https://creativecommons.org/licenses/by-nd/2.0/", "reject"),
    "7": ("No known copyright restrictions", "https://www.flickr.com/commons/usage/", "reject"),  # institution statement, not a licence
    "8": ("United States Government Work", "http://www.usa.gov/copyright.shtml", "ok"),
    "9": ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/", "ok"),
    "10": ("Public Domain Mark 1.0", "https://creativecommons.org/publicdomain/mark/1.0/", "ok"),
    "11": ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/", "ok"),
    "12": ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/", "ok"),
    "13": ("CC BY-ND 4.0", "https://creativecommons.org/licenses/by-nd/4.0/", "reject"),
    "14": ("CC BY-NC 4.0", "https://creativecommons.org/licenses/by-nc/4.0/", "reject"),
    "15": ("CC BY-NC-SA 4.0", "https://creativecommons.org/licenses/by-nc-sa/4.0/", "reject"),
    "16": ("CC BY-NC-ND 4.0", "https://creativecommons.org/licenses/by-nc-nd/4.0/", "reject"),
}
LIC_RANK = {"CC0": 0, "PD": 0, "BY": 1, "BY-SA": 2}


def strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def commons_licence(em: dict) -> tuple[str, str | None, str, str]:
    """(short name, url, ok|reject|unclear, family)."""
    short = (em.get("LicenseShortName") or {}).get("value", "").strip()
    code = (em.get("License") or {}).get("value", "").strip().lower()
    url = (em.get("LicenseUrl") or {}).get("value")
    s = short.upper()
    if "NC" in s.split("-") or "-NC" in s or "-ND" in s or "nc" in code.split("-") or "nd" in code.split("-"):
        return short, url, "reject", ""
    if code == "cc0" or s.startswith("CC0"):
        return short or "CC0", url or "https://creativecommons.org/publicdomain/zero/1.0/", "ok", "CC0"
    if code.startswith("pd") or s.startswith("PUBLIC DOMAIN"):
        return short or "Public domain", url, "ok", "PD"
    m = re.match(r"cc-by(-sa)?-(\d(?:\.\d)?)", code)
    if m:
        fam = "BY-SA" if m.group(1) else "BY"
        if not url:
            url = f"https://creativecommons.org/licenses/{'by-sa' if m.group(1) else 'by'}/{m.group(2)}/"
        return short, url, "ok", fam
    return short or code or "unknown", url, "unclear", ""


# ── candidates ────────────────────────────────────────────────────────────────

def load_json(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def candidate_record(host, key, origin, shot, attr):
    rec = {"host": host, "key": key, "id": f"{host}:{key}", "origin": origin, "shot": shot,
           "op_attribution": html.unescape(attr) if attr else None}
    if host == "commons":
        c = load_json(CACHE / "commons" / f"{safe_name(key)}.json")
        pg = (c or {}).get("data") or {}
        if not c or pg.get("missing") or "imageinfo" not in pg:
            rec.update(status="unavailable", reason="Commons file not found")
            return rec
        ii = pg["imageinfo"][0]
        em = ii.get("extmetadata", {})
        short, url, verdict, fam = commons_licence(em)
        lat = (em.get("GPSLatitude") or {}).get("value")
        lon = (em.get("GPSLongitude") or {}).get("value")
        rec.update(
            title=pg["title"].removeprefix("File:"), source_page=ii["descriptionurl"],
            creator=strip_html((em.get("Artist") or {}).get("value", "")) or ii.get("user"),
            creator_html=(em.get("Artist") or {}).get("value", ""),
            credit_field=strip_html((em.get("Credit") or {}).get("value", "")),
            description=strip_html((em.get("ImageDescription") or {}).get("value", "")),
            categories=(em.get("Categories") or {}).get("value", ""),
            licence=short, licence_url=url, licence_verdict=verdict, licence_family=fam,
            attribution_required=(em.get("AttributionRequired") or {}).get("value"),
            restrictions=(em.get("Restrictions") or {}).get("value", ""),
            usage_terms=(em.get("UsageTerms") or {}).get("value", ""),
            date=strip_html((em.get("DateTimeOriginal") or {}).get("value", "")),
            gps=[float(lat), float(lon)] if lat and lon else None,
            image_url=ii.get("thumburl") or ii["url"], width=ii.get("width"), height=ii.get("height"),
            source_sha1=ii.get("sha1"), mime=ii.get("mime"), fetched=c.get("_fetched"), api_url=c.get("_url"),
            status="ok")
    elif host == "flickr":
        c = load_json(CACHE / "flickr" / f"{key}.json")
        if not c:
            rec.update(status="not-fetched", reason="Flickr terms not looked up (OpenPlaques lists a non-commercial licence)")
            return rec
        o = c["data"].get("oembed") or {}
        if not o or "_error" in o or not o.get("license_id") and o.get("license_id") != "0":
            rec.update(status="unavailable", reason=f"Flickr oEmbed failed: {o.get('_error')}")
            return rec
        name, url, verdict = FLICKR_LICENCES.get(str(o.get("license_id")), (o.get("license"), o.get("license_url"), "unclear"))
        fam = {"CC0 1.0": "CC0", "Public Domain Mark 1.0": "PD", "United States Government Work": "PD"}.get(
            name, "BY-SA" if "BY-SA" in name else "BY" if name.startswith("CC BY") else "")
        page = load_json(CACHE / "flickr-page" / f"{key}.json")
        meta = ((page or {}).get("data") or {}).get("meta", {})
        lat, lon = meta.get("flickr_photos:location:latitude"), meta.get("flickr_photos:location:longitude")
        rec.update(
            title=o.get("title", ""), source_page=o.get("web_page"), creator=o.get("author_name"),
            creator_url=o.get("author_url"), description=meta.get("og:description", ""),
            licence=name, licence_url=url, licence_verdict=verdict, licence_family=fam,
            oembed_licence=o.get("license"), oembed_licence_url=o.get("license_url"),
            licence_id=str(o.get("license_id")),
            gps=[float(lat), float(lon)] if lat and lon else None,
            image_url=o.get("url"), width=o.get("width"), height=o.get("height"),
            fetched=c.get("_fetched"), status="ok")
        if name != o.get("license") and verdict == "ok":
            rec["licence_note"] = f"oEmbed text '{o.get('license')}' vs id {o.get('license_id')}"
    elif host == "geograph":
        c = load_json(CACHE / "geograph" / f"{safe_name(key)}.json")
        d = (c or {}).get("data") or {}
        if not d or "_error" in (c or {}) or "error" in d:
            rec.update(status="unavailable", reason=f"Geograph oEmbed failed: {(c or {}).get('_error') or d.get('error')}")
            return rec
        lurl = (d.get("license_url") or "").replace("http://", "https://")
        ok = "creativecommons.org/licenses/by-sa/2.0" in lurl
        geo = d.get("geo") or {}
        rec.update(
            title=d.get("title", ""), source_page=d.get("web_page"), creator=d.get("author_name"),
            creator_url=d.get("author_url"), description=d.get("description", ""),
            licence="CC BY-SA 2.0" if ok else d.get("license"), licence_url=lurl or None,
            licence_verdict="ok" if ok else "unclear", licence_family="BY-SA" if ok else "",
            gps=[float(geo["lat"]), float(geo["long"])] if geo.get("lat") else None,
            image_url=d.get("url"), width=int(d.get("width") or 0), height=int(d.get("height") or 0),
            fetched=c.get("_fetched"), status="ok")
    return rec


SHOT_RANK = {"extreme close up": 0, "close up": 0, "medium close up": 1, "medium shot": 2, None: 2,
             "long shot": 3, "establishing shot": 3, "very long shot": 4}


def shortlist(plaques):
    cands = json.loads((WORK / "candidates.json").read_text())
    out = {}
    for p in plaques:
        recs = [candidate_record(*c) for c in cands[p["id"]]]
        ok = [r for r in recs if r.get("status") == "ok" and r.get("licence_verdict") == "ok"]
        cat = [r for r in ok if r["origin"] == "catalogue"]
        alt = sorted((r for r in ok if r["origin"] != "catalogue"),
                     key=lambda r: (SHOT_RANK.get(r["shot"], 2), LIC_RANK.get(r["licence_family"], 3),
                                    {"commons": 0, "geograph": 1, "flickr": 2}[r["host"]]))
        out[p["id"]] = {"all": recs, "order": [r["id"] for r in cat + alt]}
    (WORK / "shortlist.json").write_text(json.dumps(out, ensure_ascii=False))
    return out


# ── download (+ the source pages kept as evidence) ───────────────────────────

def orig_path(rec) -> Path:
    ext = ".png" if (rec.get("mime") or "").endswith("png") else ".jpg"
    return ORIG / rec["host"] / f"{safe_name(rec['key'])}{ext}"


def fetch_evidence(rec):
    if rec["host"] == "commons":
        url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&formatversion=2&prop=revisions"
               "&rvprop=content|ids|timestamp&rvslots=main&titles=" + urllib.parse.quote("File:" + rec["title"]))
        cached_json("commons-wikitext", rec["key"], url, delay=0.2)
    elif rec["host"] == "flickr":
        path = CACHE / "flickr-page" / f"{rec['key']}.json"
        if path.exists():
            return
        text = http_get(rec["source_page"])
        fields = {m.group(1): html.unescape(m.group(2)) for m in re.finditer(
            r'<meta (?:property|name)="(og:title|og:description|og:url|flickr_photos:by|'
            r'flickr_photos:location:latitude|flickr_photos:location:longitude)" content="([^"]*)"', text)}
        lic_links = sorted(set(re.findall(r'href="(https?://creativecommons\.org/[^"]+)"', text)))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"_fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                    "data": {"url": rec["source_page"], "meta": fields, "licence_links": lic_links,
                                             "all_rights_reserved_text": "All rights reserved" in text}},
                                   ensure_ascii=False))
        time.sleep(0.3)


def evidence_for_picks():
    """Source-page evidence for the picked candidates only: Commons wikitext in batches of 25
    titles, Flickr photo pages one at a time; the two hosts run side by side. Resumable."""
    sl = json.loads((WORK / "shortlist.json").read_text())
    vf = json.loads((WORK / "verify.json").read_text())
    recs = {}
    for pid, v in vf.items():
        if v.get("pick"):
            r = next(x for x in sl[pid]["all"] if x["id"] == v["pick"])
            recs[r["id"]] = r
    commons = [r for r in recs.values() if r["host"] == "commons"
               and not (CACHE / "commons-wikitext" / f"{safe_name(r['key'])}.json").exists()]
    flickr = [r for r in recs.values() if r["host"] == "flickr"
              and not (CACHE / "flickr-page" / f"{r['key']}.json").exists()]
    print(f"evidence: {len(commons)} commons, {len(flickr)} flickr to fetch", flush=True)
    errs = []

    def do_commons():
        (CACHE / "commons-wikitext").mkdir(parents=True, exist_ok=True)
        for i in range(0, len(commons), 25):
            chunk = commons[i:i + 25]
            url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&formatversion=2"
                   "&redirects=1&prop=revisions&rvprop=content|ids|timestamp&rvslots=main&titles="
                   + urllib.parse.quote("|".join("File:" + r["title"] for r in chunk)))
            try:
                data = json.loads(http_get(url))
            except Exception as e:  # noqa: BLE001
                errs.append(f"commons batch {i}: {e}"); continue
            q = data.get("query", {})
            norm_map = {n["to"]: n["from"] for n in q.get("normalized", [])}
            redir = {n["to"]: n["from"] for n in q.get("redirects", [])}
            # A renamed file: the page that holds the licence is the redirect's target.
            norm_map = {to: norm_map.get(fr, fr) for to, fr in redir.items()} | norm_map
            fetched = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            pages = {norm_map.get(pg["title"], pg["title"]): pg for pg in q.get("pages", [])}
            for r in chunk:
                pg = pages.get("File:" + r["title"]) or pages.get(("File:" + r["title"]).replace("_", " "))
                if not pg:
                    errs.append(f"commons no page {r['key']}"); continue
                (CACHE / "commons-wikitext" / f"{safe_name(r['key'])}.json").write_text(json.dumps(
                    {"_fetched": fetched, "_url": url, "data": {"query": {"pages": [pg]}},
                     **({"redirected_from": "File:" + r["title"]} if pg["title"] != "File:" + r["title"].replace("_", " ")
                        and pg["title"] != "File:" + r["title"] else {})}, ensure_ascii=False))
            print(f"evidence commons {min(i + 25, len(commons))}/{len(commons)}", flush=True)
            time.sleep(2)

    def do_flickr():
        for i, r in enumerate(flickr, 1):
            try:
                fetch_evidence(r)
            except Exception as e:  # noqa: BLE001
                errs.append(f"flickr {r['key']}: {e}")
            if i % 50 == 0:
                print(f"evidence flickr {i}/{len(flickr)}", flush=True)

    with cf.ThreadPoolExecutor(2) as ex:
        list(ex.map(lambda f: f(), [do_commons, do_flickr]))
    (WORK / "evidence-errors.json").write_text(json.dumps(errs, indent=1))
    print(f"evidence done: {len(errs)} errors", flush=True)


def download(depth: int, ids=None, evidence: bool = False):
    """Images first (parallel, image hosts); then, with --evidence, the source pages (one at a time)."""
    sl = json.loads((WORK / "shortlist.json").read_text())
    jobs = []
    for pid, s in sl.items():
        if ids and pid not in ids:
            continue
        recs = {r["id"]: r for r in s["all"]}
        for cid in s["order"][:depth]:
            jobs.append(recs[cid])

    def one(rec):
        path = orig_path(rec)
        try:
            if not path.exists():
                data = http_get(rec["image_url"], binary=True, tries=3)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            return None
        except Exception as e:  # noqa: BLE001
            return f"{rec['id']}: {e}"

    errs = []
    with cf.ThreadPoolExecutor(6) as ex:
        for i, err in enumerate(ex.map(one, jobs), 1):
            if err:
                errs.append(err)
            if i % 100 == 0:
                print(f"download {i}/{len(jobs)} errors={len(errs)}", flush=True)
    if evidence:
        for i, rec in enumerate(jobs, 1):
            try:
                fetch_evidence(rec)
            except Exception as e:  # noqa: BLE001
                errs.append(f"evidence {rec['id']}: {e}")
            if i % 100 == 0:
                print(f"evidence {i}/{len(jobs)}", flush=True)
    (WORK / "download-errors.json").write_text(json.dumps(errs, indent=1))
    print(f"download done: {len(jobs)} jobs, {len(errs)} errors", flush=True)


# ── OCR (Apple Vision, tests/ios/ocr.swift) ──────────────────────────────────

def ocr(workers: int = 4):
    if not OCR_BIN.exists():
        subprocess.run(["swiftc", "-O", str(ROOT / "tests" / "ios" / "ocr.swift"), "-o", str(OCR_BIN)], check=True)
    out_dir = WORK / "ocr"
    out_dir.mkdir(parents=True, exist_ok=True)
    todo = [p for p in sorted(ORIG.rglob("*")) if p.is_file()
            and not (out_dir / f"{p.parent.name}__{p.stem}.json").exists()]
    print(f"ocr: {len(todo)} images, {workers} workers", flush=True)

    def batch_run(batch):
        r = subprocess.run([str(OCR_BIN), *map(str, batch)], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            p = Path(d["image"])
            (out_dir / f"{p.parent.name}__{p.stem}.json").write_text(json.dumps(d, ensure_ascii=False))
        return len(batch)

    batches = [todo[i:i + 10] for i in range(0, len(todo), 10)]
    done = 0
    with cf.ThreadPoolExecutor(workers) as ex:
        for n in ex.map(batch_run, batches):
            done += n
            if done % 100 < 10:
                print(f"ocr {done}/{len(todo)}", flush=True)


# ── verification ─────────────────────────────────────────────────────────────

STOP = set("""lived here the and in of a an was were born died this house at on who from his her he she their
for to by with lived worked work stayed site stood once also had has is it as near later years which famous
first wrote founded""".split())
SUFFIX = {"street": "st", "st": "st", "road": "rd", "rd": "rd", "square": "sq", "sq": "sq", "place": "pl",
          "pl": "pl", "gardens": "gdns", "gdns": "gdns", "terrace": "ter", "ter": "ter", "avenue": "ave",
          "ave": "ave", "lane": "ln", "walk": "walk", "crescent": "cres", "cres": "cres", "hill": "hill",
          "row": "row", "grove": "grove", "court": "ct", "park": "park", "villas": "villas", "mews": "mews",
          "gate": "gate", "parade": "parade", "close": "close", "way": "way", "green": "green", "rise": "rise",
          "vale": "vale", "drive": "drive", "embankment": "embankment", "yard": "yard", "buildings": "buildings"}


def norm(s: str) -> str:
    import unicodedata
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(ch))
    s = s.lower().replace("–", "-").replace("—", "-").replace("’", "'").replace("&", " and ")
    s = re.sub(r"[_]+", " ", s)
    return re.sub(r"[^a-z0-9'\- ]+", " ", s)


def words(s: str) -> list[str]:
    return [w.strip("'-") for w in re.split(r"[\s\-]+", norm(s)) if w.strip("'-")]


def near(a: str, wordset: set[str]) -> bool:
    if a in wordset:
        return True
    if len(a) < 5:
        return False
    for w in wordset:
        if abs(len(w) - len(a)) <= 1 and edit1(a, w):
            return True
    return False


def edit1(a, b):
    if a == b:
        return True
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) > len(b):
        a, b = b, a
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return True
    return False


def address_parts(address: str):
    first = (address or "").split(",")[0]
    m = re.match(r"\s*((?:\d+[a-z]?)(?:\s*[-–&]\s*\d+[a-z]?)?)\s+(.*)", first.lower())
    number, street = (m.group(1), m.group(2)) if m else (None, first.lower())
    sw = words(street)
    core = [w for w in sw if w not in SUFFIX and w not in ("the", "of")]
    suffix = next((SUFFIX[w] for w in reversed(sw) if w in SUFFIX), None)
    return number, core, suffix


def dist_m(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    x = (lo2 - lo1) * math.cos((la1 + la2) / 2)
    return 6371000 * math.hypot(x, la2 - la1)


def verify(plaques):
    sl = json.loads((WORK / "shortlist.json").read_text())
    review = json.loads(REVIEW.read_text()) if REVIEW.exists() else {}
    by_title = {}
    for p in plaques:
        by_title.setdefault(norm(p["title"]).strip(), []).append(p["id"])
    surname_index = {}
    for p in plaques:
        ws = [w for w in words(p["title"]) if len(w) > 2 and w not in ("and", "the", "sir", "dame", "lord", "lady")]
        for w in ws[-1:]:
            surname_index.setdefault(w, []).append(p["id"])
    pl_by_id = {p["id"]: p for p in plaques}
    result = {}
    for p in plaques:
        s = sl[p["id"]]
        recs = {r["id"]: r for r in s["all"]}
        title_ws = [w for w in words(p["title"]) if w not in STOP and w not in ("and",)]
        insc_ws = [w for w in words(p["inscription"]) if w not in STOP and len(w) > 1]
        # The name as the plaque writes it ("F. E. Smith", not "Frederick Edwin Smith").
        name_ws = [w for w in title_ws if w in insc_ws]
        titled_differently = not name_ws          # "Henry John Temple" on a "Lord Palmerston" plaque
        name_ws = name_ws or title_ws
        distinct = [w for w in dict.fromkeys(insc_ws) if w not in name_ws]
        number, core, suffix = address_parts(p["address"])
        ws_last = [w for w in name_ws if len(w) > 2][-1:] or name_ws[-1:]
        namesakes = sorted(set(sum((surname_index.get(w, []) for w in ws_last), [])) - {p["id"]})
        namesakes = [i for i in namesakes if set(name_ws) <= set(words(pl_by_id[i]["title"])) or
                     set(words(pl_by_id[i]["title"])) - {"sir", "dame"} <= set(name_ws)]
        evals = []
        for cid in s["order"]:
            r = recs[cid]
            ev = {"id": cid}
            o = load_json(WORK / "ocr" / f"{r['host']}__{orig_path(r).stem}.json")
            have_img = orig_path(r).exists()
            ev["downloaded"] = have_img
            if not have_img:
                evals.append(ev)
                continue
            ocr_text = " ".join(l["text"] for l in (o or {}).get("lines", []))
            ow = set(words(ocr_text))
            src = " ".join([r.get("title", ""), r.get("description", ""), r.get("categories", "")])
            sw = set(words(src))
            ev["ocr_chars"] = len(ocr_text)
            ev["ocr_name"] = round(sum(near(w, ow) for w in name_ws) / max(1, len(name_ws)), 2)
            ev["ocr_insc"] = round(sum(near(w, ow) for w in distinct) / max(1, len(distinct)), 2)
            ev["src_name"] = round(sum(near(w, sw) for w in name_ws) / max(1, len(name_ws)), 2)
            ev["src_insc"] = round(sum(near(w, sw) for w in distinct) / max(1, len(distinct)), 2)
            srcn = " " + " ".join(words(src)) + " "
            ev["src_street"] = bool(core) and all(near(w, sw) for w in core)
            ev["src_number"] = bool(number) and bool(re.search(rf"(?<![0-9]){re.escape(number.split('-')[0].split('&')[0].strip())}(?![0-9])", srcn))
            ev["geo_m"] = round(dist_m(r["gps"], (p["lat"], p["lon"]))) if r.get("gps") else None
            wt = load_json(CACHE / "commons-wikitext" / f"{safe_name(r['key'])}.json") if r["host"] == "commons" else None
            text = json.dumps(wt or {})
            opids = set(re.findall(r"[Oo]pen [Pp]laques\s*\|\s*(?:(?:plaque)?id\s*=\s*)?(\d+)", text)) | \
                set(re.findall(r"openplaques\.org/plaques/(\d+)", text))
            ev["op_ids"] = sorted(opids)
            ev["op_match"] = p["id"] in opids
            ev["op_conflict"] = bool(opids) and p["id"] not in opids
            loc = ev["src_street"] or ev["op_match"] or (ev["geo_m"] is not None and ev["geo_m"] <= 150)
            ev["namesakes"] = namesakes
            ocr_ok = (ev["ocr_insc"] >= 0.6 and ev["ocr_name"] >= 0.5) or \
                (titled_differently and len(distinct) >= 3 and ev["ocr_insc"] >= 0.75)
            src_ok = (ev["src_name"] >= 0.5 or ev["op_match"]) and (ev["src_insc"] >= 0.6 or ev["src_street"] or ev["op_match"])
            far = ev["geo_m"] is not None and ev["geo_m"] > 600
            if ev["op_conflict"]:
                v, why = "review", f"Commons page names Open Plaques id(s) {ev['op_ids']}, not {p['id']}"
            elif far and not ev["op_match"] and not (ocr_ok and ev["src_street"] and ev["src_number"]):
                v, why = "review", f"geotag {ev['geo_m']} m from the plaque"
            elif ocr_ok and (not namesakes or loc or ev["src_insc"] >= 0.6 and not ev["op_conflict"]):
                v, why = "verified", "plaque text read in the image matches the inscription" + (
                    "; location matches" if loc else "")
            elif ocr_ok:
                v, why = "review", f"inscription read, but the same person has other plaques {namesakes} and no address/geo evidence"
            elif src_ok and loc and (not namesakes or ev["src_street"] or ev["op_match"]):
                v, why = "verified-text", "source title/description names the subject and the address (image text not read: building view?)"
            else:
                v, why = "review", "not enough evidence from image text or source description"
            hv = review.get(p["id"], {}).get(cid)
            if hv:
                v, why = ("approved" if hv["verdict"] == "approve" else "rejected"), "human review: " + hv.get("note", "")
            ev["verdict"], ev["why"] = v, why
            evals.append(ev)
        pick = next((e for e in evals if e.get("verdict") in ("verified", "approved")), None) or \
            next((e for e in evals if e.get("verdict") == "verified-text"), None)
        result[p["id"]] = {"pick": pick["id"] if pick else None, "pick_verdict": pick and pick["verdict"],
                           "evals": evals, "order": s["order"]}
    (WORK / "verify.json").write_text(json.dumps(result, ensure_ascii=False, indent=0))
    return result


# ── contact sheets for the human look ────────────────────────────────────────

def sheets(which: str = "review", sample: int = 0):
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    v = json.loads((WORK / "verify.json").read_text())
    sl = json.loads((WORK / "shortlist.json").read_text())
    pl = {p["id"]: p for p in load_plaques()}
    items = []
    for pid, r in v.items():
        recs = {x["id"]: x for x in sl[pid]["all"]}
        if which == "review":
            # the best not-yet-verified candidate of every plaque with no verified pick
            if r["pick_verdict"] in ("verified", "approved"):
                continue
            cand = next((e for e in r["evals"] if e.get("downloaded") and e.get("verdict") not in ("rejected",)), None)
            if cand:
                items.append((pid, recs[cand["id"]], cand))
        elif which == "text":
            if r["pick_verdict"] == "verified-text":
                e = next(e for e in r["evals"] if e["id"] == r["pick"])
                items.append((pid, recs[r["pick"]], e))
        elif which == "picked":
            if r["pick"]:
                e = next(e for e in r["evals"] if e["id"] == r["pick"])
                items.append((pid, recs[r["pick"]], e))
    if sample:
        import random
        random.Random(20261210).shuffle(items)
        items = items[:sample]
    out = WORK / "sheets" / which
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.jpg"):
        f.unlink()
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 15)
    bold = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 16)
    cols, cw, ch, th = 4, 380, 300, 92
    per = 12
    index = []
    for n in range(0, len(items), per):
        chunk = items[n:n + per]
        rows = math.ceil(len(chunk) / cols)
        sheet = Image.new("RGB", (cols * cw, rows * (ch + th)), "white")
        d = ImageDraw.Draw(sheet)
        for i, (pid, rec, ev) in enumerate(chunk):
            x, y = (i % cols) * cw, (i // cols) * (ch + th)
            try:
                im = ImageOps.exif_transpose(Image.open(orig_path(rec))).convert("RGB")
                im.thumbnail((cw - 8, ch - 8))
                sheet.paste(im, (x + (cw - im.width) // 2, y + 4))
            except Exception as e:  # noqa: BLE001
                d.text((x + 10, y + 10), f"cannot open: {e}", fill="red", font=font)
            p = pl[pid]
            d.text((x + 6, y + ch), f"#{n + i + 1} id {pid} · {rec['host']}", fill="#C2185B", font=bold)
            d.text((x + 6, y + ch + 19), p["title"][:42], fill="black", font=bold)
            d.text((x + 6, y + ch + 39), p["address"][:48], fill="black", font=font)
            d.text((x + 6, y + ch + 57), (p["inscription"] or "")[:50], fill="#444", font=font)
            d.text((x + 6, y + ch + 74), (rec.get("title") or "")[:50], fill="#1456A0", font=font)
            index.append({"n": n + i + 1, "plaque": pid, "candidate": rec["id"], "why": ev.get("why")})
        sheet.save(out / f"sheet-{n // per + 1:03d}.jpg", quality=80)
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=0))
    print(f"sheets: {len(items)} items in {math.ceil(len(items) / per)} sheets → {out}")


def status():
    v = json.loads((WORK / "verify.json").read_text())
    from collections import Counter
    c = Counter(r["pick_verdict"] for r in v.values())
    orig = sum(1 for r in v.values() if r["pick"] and r["order"] and r["pick"] == r["order"][0] and
               any(e["id"] == r["pick"] for e in r["evals"]))
    print(dict(c), "total", len(v))


def main():
    stage = sys.argv[1] if len(sys.argv) > 1 else "status"
    plaques = load_plaques()
    if stage == "shortlist":
        s = shortlist(plaques)
        from collections import Counter
        print("plaques with ≥1 licence-ok candidate:", sum(1 for x in s.values() if x["order"]), "/", len(s))
        print("catalogue photo licence-ok:", sum(1 for x in s.values() if x["order"] and
                                                 any(r["id"] == x["order"][0] and r["origin"] == "catalogue" for r in x["all"])))
        print(Counter((r["host"], r.get("licence_verdict"), r.get("status")) for x in s.values() for r in x["all"]
                      if r["origin"] == "catalogue"))
    elif stage == "download":
        depth = int(sys.argv[sys.argv.index("--depth") + 1]) if "--depth" in sys.argv else 2
        ids = set(sys.argv[sys.argv.index("--ids") + 1].split(",")) if "--ids" in sys.argv else None
        download(depth, ids, evidence="--evidence" in sys.argv)
    elif stage == "evidence":
        evidence_for_picks()
    elif stage == "ocr":
        ocr()
    elif stage == "verify":
        verify(plaques)
        status()
    elif stage == "sheets":
        which = sys.argv[2] if len(sys.argv) > 2 else "review"
        sample = int(sys.argv[3]) if len(sys.argv) > 3 else 0
        sheets(which, sample)
    else:
        status()


if __name__ == "__main__":
    main()
