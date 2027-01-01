#!/usr/bin/env python3
"""
Validate every route-stop reference in the curated walks.

    python3 scripts/validate_walks.py                       # repo data/
    python3 scripts/validate_walks.py --data www/blueplaques/data   # the iOS bundle
    python3 scripts/validate_walks.py --self-test           # prove it catches bad data

A walk in data/walks.json names its stops by OpenPlaques id only. At run time
js/walks.js drops a walk with any unresolved stop rather than show it short, so
a typo or an upstream deletion would make a whole walk vanish without a sound.
This check makes it loud, before anything ships:

  * slugs are well formed and unique;
  * every walk has at least two stops and no stop twice;
  * every stop id resolves to exactly one plaque in the catalogue;
  * every resolved stop has finite coordinates inside Greater London and a
    street address (the stop-by-stop card shows it when there is no map);
  * no leg between consecutive stops is longer than MAX_LEG_M, which would
    mean a stop id pointing at the wrong plaque;
  * every stop but the first carries legMetres, and it is possible for that pair
    of stops: not shorter than the straight line, nor far longer. Reordering the
    stops without re-routing them trips this;
  * every walk says where it starts and finishes, how to get there, its shape
    and what to expect.

Prints one line per walk and a summary; exit 0 only if everything resolves.
Standard library only.
"""

import argparse
import json
import math
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLUG_RE = re.compile(r"^[a-z0-9-]+$")      # same rule as js/walks.js
LONDON = (51.28, 51.70, -0.52, 0.34)       # lat min/max, lng min/max (Greater London, generous)
MAX_LEG_M = 2500
# A routed leg against the straight line between the same two stops. The slack in
# metres covers plaque coordinates that sit a house or two from the door.
LEG_SLACK_M = 45
LEG_MAX_RATIO = 1.9
TEXT_FIELDS = ("shape", "start.at", "start.near", "start.travel",
               "finish.at", "finish.near", "finish.travel")


def haversine(a, b):
    r = 6371008.8
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def validate(walks_path, geojson_path, out=print):
    with open(geojson_path, encoding="utf-8") as f:
        feats = json.load(f)["features"]
    with open(walks_path, encoding="utf-8") as f:
        walks = json.load(f).get("walks", [])

    ids = {}
    for ft in feats:
        pid = str(ft["properties"].get("id"))
        ids.setdefault(pid, []).append(ft)

    problems, refs, unresolved, seen_slugs = [], 0, 0, set()
    for w in walks:
        slug = str(w.get("slug", ""))
        bad = []
        if not SLUG_RE.match(slug):
            bad.append(f"bad slug {slug!r}")
        if slug in seen_slugs:
            bad.append("duplicate slug")
        seen_slugs.add(slug)
        stops = w.get("stops") or []
        if len(stops) < 2:
            bad.append(f"{len(stops)} stop(s); a walk needs at least 2")
        stop_ids = [str(s.get("id")) for s in stops]
        dupes = sorted({i for i in stop_ids if stop_ids.count(i) > 1})
        if dupes:
            bad.append(f"stop listed twice: {', '.join(dupes)}")
        points = []
        for n, sid in enumerate(stop_ids, 1):
            refs += 1
            hits = ids.get(sid, [])
            if len(hits) != 1:
                unresolved += 1
                bad.append(f"stop {n} id {sid}: {'not in catalogue' if not hits else f'{len(hits)} plaques share it'}")
                points.append(None)
                continue
            props = hits[0]["properties"]
            lng, lat = hits[0]["geometry"]["coordinates"][:2]
            if not (math.isfinite(lat) and math.isfinite(lng)
                    and LONDON[0] <= lat <= LONDON[1] and LONDON[2] <= lng <= LONDON[3]):
                bad.append(f"stop {n} id {sid}: coordinates {lat},{lng} outside London")
            if not str(props.get("address") or "").strip():
                bad.append(f"stop {n} id {sid} ({props.get('title')}): no address")
            points.append((lat, lng))
        for n in range(1, len(points)):
            if points[n - 1] and points[n]:
                d = haversine(points[n - 1], points[n])
                if d > MAX_LEG_M:
                    bad.append(f"leg {n}→{n + 1} is {d:.0f} m (> {MAX_LEG_M} m): wrong stop id?")
                leg = stops[n].get("legMetres")
                if not isinstance(leg, int) or not d - LEG_SLACK_M <= leg <= d * LEG_MAX_RATIO + LEG_SLACK_M:
                    bad.append(f"leg {n}→{n + 1}: legMetres {leg} does not fit {d:.0f} m in a straight line")
        if stops and "legMetres" in stops[0]:
            bad.append("the first stop has a legMetres")
        for field in TEXT_FIELDS:
            value = w
            for key in field.split("."):
                value = (value or {}).get(key)
            if not str(value or "").strip():
                bad.append(f"no {field}")
        if not w.get("goodToKnow") or not all(str(t).strip() for t in w["goodToKnow"]):
            bad.append("no goodToKnow")
        status = "ok  " if not bad else "FAIL"
        out(f"  {status} {slug}: {len(stop_ids)} stops "
            f"[{', '.join(stop_ids)}]" + ("" if not bad else " — " + "; ".join(bad)))
        problems += [f"{slug}: {b}" for b in bad]

    out(f"walks: {len(walks)} walks, {refs} stop references, {len(problems)} problem(s) "
        f"(catalogue {os.path.relpath(geojson_path, ROOT)}: {len(ids)} ids)")
    return problems, len(walks), refs, unresolved


def self_test(data_dir):
    """Mutate a copy of the real files and check each fault is reported."""
    with open(os.path.join(data_dir, "walks.json"), encoding="utf-8") as f:
        good = json.load(f)
    geo = os.path.join(data_dir, "plaques.geojson")
    cases = {
        "unknown stop id": lambda w: w["walks"][0]["stops"][1].__setitem__("id", "999999999"),
        "duplicate stop": lambda w: w["walks"][0]["stops"].append(dict(w["walks"][0]["stops"][0])),
        "bad slug": lambda w: w["walks"][0].__setitem__("slug", "Bad Slug"),
        "single stop": lambda w: w["walks"][0].__setitem__("stops", w["walks"][0]["stops"][:1]),
        "stops swapped, legs not re-routed": lambda w: w["walks"][2]["stops"].insert(
            1, dict(w["walks"][2]["stops"].pop(3))),
        "missing leg distance": lambda w: w["walks"][1]["stops"][2].pop("legMetres"),
        "missing finish": lambda w: w["walks"][1].pop("finish"),
        "far leg (wrong id)": lambda w: w["walks"][0]["stops"][1].__setitem__("id", "41802"),
    }
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        for name, mutate in cases.items():
            w = json.loads(json.dumps(good))
            mutate(w)
            path = os.path.join(tmp, "walks.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(w, f)
            problems, *_ = validate(path, geo, out=lambda *_: None)
            caught = bool(problems)
            ok &= caught
            print(f"  {'ok  ' if caught else 'FAIL'} self-test: {name} → "
                  f"{problems[0] if problems else 'NOT DETECTED'}")
    problems, *_ = validate(os.path.join(data_dir, "walks.json"), geo, out=lambda *_: None)
    print(f"  {'ok  ' if not problems else 'FAIL'} self-test: unmodified data → {len(problems)} problem(s)")
    return ok and not problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.join(ROOT, "data"),
                    help="directory holding walks.json and plaques.geojson")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    data = os.path.abspath(args.data)
    if args.self_test:
        ok = self_test(data)
        print("WALKS SELF-TEST", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    problems, n, refs, unresolved = validate(os.path.join(data, "walks.json"),
                                             os.path.join(data, "plaques.geojson"))
    print(f"WALKS {'PASS' if not problems else 'FAIL'}: {refs - unresolved}/{refs} stop references "
          f"resolved across {n} walks, {len(problems)} problem(s)")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
