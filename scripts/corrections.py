#!/usr/bin/env python3
"""
Whose dates are these? And which source addresses are wrong?

`life_dates` is worked out here once, stored on every feature in
data/plaques.geojson, and read from there by the website, the iPhone app and
scripts/generate_seo_pages.py. None of them parses an inscription for dates.

An inscription is a poor source for them on its own. It may name two people, or
name them in a different order from the title ("Dante Gabriel Rossetti
1828-1882 … and Algernon Charles Swinburne 1837-1909"), and a range on it may
say when someone lived in the house. The OpenPlaques dump records the birth and
death years of the lead subject, the person the entry is titled after, so:

  1. If the plaque itself gives both of those years, they are the dates.
  2. If exactly one range on the plaque shares one end with them and the other
     end is close, the two sources disagree about the same life. The plaque wins.
  3. Otherwise there are no dates. A blank is better than somebody else's life.

Every hand-set value below cites the English Heritage record it follows.
Inscriptions are transcriptions and are never changed here.

Usage:
    python3 scripts/corrections.py --csv dump.csv            # update the GeoJSON
    python3 scripts/corrections.py --csv dump.csv --check    # report, write nothing
"""

import argparse
import csv
import json
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEOJSON = os.path.join(PROJECT_ROOT, "data", "plaques.geojson")
EH = "https://www.english-heritage.org.uk/visit/blue-plaques/"

# ── Reviewed exceptions, all read on 2026-12-30 ──────────────────────────────
# id → (address, source).
ADDRESS_CORRECTIONS = {
    # The dump has "23 Downshire Hill".
    "1758": ("21 Downshire Hill", EH + "lee-miller/"),
}

# id → (dates, source, why the general rule cannot reach them).
LIFE_DATE_CORRECTIONS = {
    "7405":  ("1813–1893", EH + "john-rae/", "dump inscription mistyped, 1812"),
    "9561":  ("1854–1920", EH + "frank-matcham/", "dump inscription mistyped, 1834"),
    "58699": ("1876–1948", EH + "sophia-duleep-singh/", "dump inscription mistyped, 1940"),
    "106":   ("1737–1794", EH + "edward-gibbon/", "dump inscription mistyped, 1792"),
    "10090": ("1896–1992", EH + "kathleen-godfree/", "dump inscription mistyped, 1898"),
    "260":   ("1694–1773", EH + "philip-stanhope/", "dump inscription mistyped, 1774"),
    "12945": ("1893–1983", EH + "ida-mann/", "life dates missing from the dump inscription"),
    "422":   ("1853–1929", EH + "lillie-langtry/", "error on the plaque itself, 1852"),
    "494":   ("1869–1933", EH + "john-tweed/", "error on the plaque itself, 1863"),
}

# "c." is circa only when it stands alone: not the end of "VC 1886" or "Belloc 1870".
CIRCA = r"((?<![A-Za-z])c\.?\s*)?"
RANGE_RE = re.compile(
    r"(?<!\d)" + CIRCA + r"(1\d{3}|20[0-2]\d)\s*[–—-]\s*" + CIRCA + r"(\d{4}|\d{2})(?!\d)")
YEAR_RE = re.compile(r"(?<!\d)" + CIRCA + r"(1\d{3}|20[0-2]\d)(?!\d)")
CLOSE = 10      # years two records of one birth or death may differ by


def ranges(inscription):
    """[(birth, birth_is_circa, death, death_is_circa)] as the plaque gives them."""
    out = []
    for circa1, first, circa2, last in RANGE_RE.findall(inscription):
        out.append((first, bool(circa1), first[:2] + last if len(last) == 2 else last,
                    bool(circa2)))
    return out


def show(birth, birth_circa, death, death_circa):
    return f"{'c.' if birth_circa else ''}{birth}–{'c.' if death_circa else ''}{death}"


def life_dates(row):
    """The lead subject's dates for one dump row, or ''."""
    if row["id"].strip() in LIFE_DATE_CORRECTIONS:
        return LIFE_DATE_CORRECTIONS[row["id"].strip()][0]
    birth = (row.get("lead_subject_born_in") or "").strip()
    death = (row.get("lead_subject_died_in") or "").strip()
    if not (re.fullmatch(r"\d{4}", birth) and re.fullmatch(r"\d{4}", death)) or birth == death:
        return ""                    # unknown, or a single event such as a strike

    inscription = row.get("inscription") or ""
    given = ranges(inscription)
    for r in given:
        if (r[0], r[2]) == (birth, death):
            return show(*r)

    circa = {year: bool(c) for c, year in YEAR_RE.findall(inscription)}
    if birth in circa and death in circa:                   # "B:1795, D:1821"
        return show(birth, circa[birth], death, circa[death])

    near = {show(*r) for r in given
            if (r[0] == birth and abs(int(r[2]) - int(death)) <= CLOSE)
            or (r[2] == death and abs(int(r[0]) - int(birth)) <= CLOSE)}
    return near.pop() if len(near) == 1 else ""


def address(row):
    fixed = ADDRESS_CORRECTIONS.get(row["id"].strip())
    return fixed[0] if fixed else row.get("address", "").strip()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--csv", required=True, help="local copy of the OpenPlaques dump")
    ap.add_argument("--check", action="store_true", help="report differences, write nothing")
    args = ap.parse_args(argv)

    with open(args.csv, encoding="utf-8-sig") as f:
        rows = {r["id"].strip(): r for r in csv.DictReader(f)}
    with open(GEOJSON, encoding="utf-8") as f:
        data = json.load(f)

    changed = 0
    for feature in data["features"]:
        p = feature["properties"]
        row = rows.get(p["id"])
        if row is None or row["inscription"].strip() != p["inscription"]:
            sys.exit(f"plaque {p['id']}: not the dump this catalogue was built from")
        new = {"address": address(row), "life_dates": life_dates(row)}
        changed += any(p.get(k) != v for k, v in new.items())
        p.update(new)

    print(f"{len(data['features'])} plaques, {changed} differ from the dump rules, "
          f"{sum(bool(f['properties']['life_dates']) for f in data['features'])} with life dates")
    if args.check:
        return 1 if changed else 0
    if changed:
        with open(GEOJSON, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
