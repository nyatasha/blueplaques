#!/usr/bin/env python3
"""Stage 3: encode the verified photo of every plaque and write the manifest.

    python3 scripts/ios/photos/build_photos.py            # photos/<id>.webp + manifest.json
    python3 scripts/ios/photos/build_photos.py --check    # files on disk match the manifest
    python3 scripts/ios/photos/build_photos.py --evidence docs/ios-evidence/2026-12-10/photos/sources

Input: build/photos/verify.json (select_photos.py verify) + the downloaded originals.
Output: photos/<id>.webp (gitignored, like basemap/) and scripts/ios/photos/manifest.json
(committed: per plaque the source, creator, title, licence, licence URL, notice, edits,
verification evidence, date checked, and the SHA-256 of the shipped file).

Encoding (chosen from the sample in docs/ios-handoff.md, Session 8): long edge ENCODE["max_px"],
WebP quality ENCODE["quality"], method 6, EXIF orientation applied, all metadata removed,
sRGB. Never cropped. Deterministic for a given Pillow/libwebp version.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE, MANIFEST, OUT_DIR, ROOT, WORK, load_plaques, safe_name  # noqa: E402
from select_photos import orig_path  # noqa: E402

ENCODE = {"format": "webp", "max_px": 640, "quality": 55, "method": 6}

HOST_NAME = {"commons": "Wikimedia Commons", "flickr": "Flickr", "geograph": "Geograph"}


def edits_text():
    return (f"Scaled down to at most {ENCODE['max_px']} px on the long edge and saved as WebP "
            f"(quality {ENCODE['quality']}) for the app; not cropped; embedded metadata removed.")


def notice_for(rec):
    fam = rec.get("licence_family")
    if fam == "BY-SA":
        return "Our scaled copy is offered under the same licence."
    if fam in ("CC0", "PD"):
        return "No credit is required; given anyway."
    return ""


def encode(src: Path, dst: Path):
    from PIL import Image, ImageOps
    im = Image.open(src)
    im = ImageOps.exif_transpose(im)
    if im.mode not in ("RGB",):
        im = im.convert("RGB")
    im.thumbnail((ENCODE["max_px"], ENCODE["max_px"]), Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, "WEBP", quality=ENCODE["quality"], method=ENCODE["method"], exact=False)
    return im.size


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build():
    plaques = load_plaques()
    v = json.loads((WORK / "verify.json").read_text())
    sl = json.loads((WORK / "shortlist.json").read_text())
    old = json.loads(MANIFEST.read_text())["photos"] if MANIFEST.exists() else {}
    photos = {}
    for p in plaques:
        pid = p["id"]
        r = v[pid]
        if not r["pick"]:
            photos[pid] = {"status": "unresolved", "title_of_plaque": p["title"], "address": p["address"],
                           "reason": unresolved_reason(r, sl[pid]),
                           "catalogue_photo": p.get("photo") or ""}
            continue
        rec = next(x for x in sl[pid]["all"] if x["id"] == r["pick"])
        ev = next(e for e in r["evals"] if e["id"] == r["pick"])
        dst = OUT_DIR / f"{pid}.webp"
        prev = old.get(pid)
        if not (prev and prev.get("candidate") == rec["id"] and prev.get("encode") == ENCODE and dst.exists()
                and sha256(dst) == prev.get("sha256")):
            size = encode(orig_path(rec), dst)
        else:
            size = prev["size"]
        photos[pid] = {
            "status": "verified",
            "origin": "catalogue" if rec["origin"] == "catalogue" else "replacement",
            "candidate": rec["id"], "host": rec["host"], "source_id": rec["key"],
            "source_page": rec["source_page"], "image_url": rec["image_url"],
            "title": display_title(rec), "creator": rec.get("creator") or "",
            "creator_url": rec.get("creator_url") or commons_user_url(rec),
            "licence": rec["licence"], "licence_url": rec["licence_url"], "licence_family": rec["licence_family"],
            "licence_evidence": licence_evidence(rec),
            "notice": notice_for(rec), "edits": edits_text(),
            "verification": {"verdict": ev["verdict"], "why": ev["why"],
                             **{k: ev.get(k) for k in ("ocr_name", "ocr_insc", "src_name", "src_insc",
                                                       "src_street", "src_number", "geo_m", "op_match", "namesakes")}},
            "checked": rec.get("fetched"),
            "source_sha1": rec.get("source_sha1"),
            "original_size": [rec.get("width"), rec.get("height")],
            "file": f"photos/{pid}.webp", "sha256": sha256(dst), "bytes": dst.stat().st_size,
            "size": list(size), "encode": ENCODE,
        }
    man = {
        "_comment": "One licence-checked, verified photo per plaque for the iOS app (docs/ios-rights.md §16). "
                    "Generated by scripts/ios/photos/build_photos.py from build/photos/verify.json; "
                    "human review decisions are in review.json. The image files are in photos/ (gitignored).",
        "checked": time.strftime("%Y-%m-%d"),
        "policy": "Accepted: CC0, public domain (mark or dedication), CC BY, CC BY-SA (any version), as stated "
                  "on the photo's own source page. Excluded: NC, ND, all rights reserved, GFDL-only, unclear.",
        "encode": ENCODE,
        "counts": counts(photos),
        "photos": photos,
    }
    MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(man["counts"], indent=1))


def display_title(rec):
    import re
    t = (rec.get("title") or "").strip()
    if rec["host"] == "commons":
        # The file page's own name (a renamed file's old title only redirects there).
        t = urllib.parse.unquote(rec["source_page"].rsplit("/File:", 1)[-1])
        t = re.sub(r"\.(jpe?g|png|tiff?|webp|gif)$", "", t, flags=re.I).replace("_", " ")
    return t


def commons_user_url(rec):
    if rec["host"] != "commons":
        return ""
    import re
    m = re.search(r'href="(//commons\.wikimedia\.org/wiki/User:[^"]+)"', rec.get("creator_html") or "")
    if m:
        return "https:" + m.group(1)
    m = re.search(r'href="(https?://[^"]+)"', rec.get("creator_html") or "")
    return m.group(1) if m else ""


def licence_evidence(rec):
    if rec["host"] == "commons":
        return {"api": rec.get("api_url"), "LicenseShortName": rec["licence"], "UsageTerms": rec.get("usage_terms"),
                "AttributionRequired": rec.get("attribution_required"), "Restrictions": rec.get("restrictions"),
                "cache": f"build/photos/cache/commons/{safe_name(rec['key'])}.json"}
    if rec["host"] == "flickr":
        return {"oembed_license": rec.get("oembed_licence"), "oembed_license_url": rec.get("oembed_licence_url"),
                "license_id": rec.get("licence_id"), "cache": f"build/photos/cache/flickr/{rec['key']}.json"}
    return {"oembed_license": rec["licence"], "license_url": rec["licence_url"],
            "cache": f"build/photos/cache/geograph/{rec['key']}.json"}


def unresolved_reason(r, s):
    if not s["order"]:
        bad = [f"{x['id']}: {x.get('licence') or x.get('reason') or x.get('status')}" for x in s["all"]]
        return "no candidate with a licence that allows commercial reuse: " + "; ".join(bad[:6])
    return "no candidate verified: " + "; ".join(f"{e['id']}: {e.get('why', 'not downloaded')}" for e in r["evals"][:4])


def counts(photos):
    from collections import Counter
    c = Counter(e["status"] for e in photos.values())
    o = Counter(e.get("origin") for e in photos.values() if e["status"] == "verified")
    h = Counter(e.get("host") for e in photos.values() if e["status"] == "verified")
    return {"total": len(photos), "verified": c["verified"], "unresolved": c["unresolved"],
            "original_retained": o["catalogue"], "replacement": o["replacement"], "by_host": dict(h),
            "bytes": sum(e.get("bytes", 0) for e in photos.values())}


def check():
    man = json.loads(MANIFEST.read_text())
    bad = []
    for pid, e in man["photos"].items():
        if e["status"] != "verified":
            continue
        f = ROOT / e["file"]
        if not f.exists() or sha256(f) != e["sha256"]:
            bad.append(pid)
    print(f"photos check: {man['counts']['verified']} verified, {len(bad)} missing/different {bad[:10]}")
    sys.exit(1 if bad else 0)


def evidence(dest: Path):
    """Copy the source-page records used for every shipped photo (licence terms as fetched)."""
    man = json.loads(MANIFEST.read_text())
    n = 0
    for pid, e in man["photos"].items():
        if e["status"] != "verified":
            continue
        kinds = {"commons": ["commons", "commons-wikitext"], "flickr": ["flickr", "flickr-oembed", "flickr-page"],
                 "geograph": ["geograph"]}[e["host"]]
        for k in kinds:
            src = CACHE / k / f"{safe_name(e['source_id'])}.json"
            if src.exists():
                (dest / k).mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest / k / src.name)
                n += 1
    print(f"evidence: {n} source records copied to {dest}")


if __name__ == "__main__":
    if "--check" in sys.argv:
        check()
    elif "--evidence" in sys.argv:
        evidence(Path(sys.argv[sys.argv.index("--evidence") + 1]))
    else:
        build()
