#!/usr/bin/env python3
"""
Whose dates are these? And which source addresses, transcriptions and links are wrong?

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

An inscription is a transcription. It is corrected only where a photograph of
the plaque shows the dump mistyped it. A mistake on the plaque itself stays.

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

# id → (dump text, what the plaque says, source). Each plaque was read from a
# photograph and agrees with the record cited. Wording and years follow the
# plaque; capitals and line breaks follow the dump's usual style. Applied only
# to the exact text reviewed, so a later fix in OpenPlaques is not overwritten.
INSCRIPTION_CORRECTIONS = {
    "7405": ("John Rae 1812-1893 Arctic explorer lived and died here",
             "John Rae 1813-1893 Arctic explorer lived and died here",
             EH + "john-rae/"),
    "9561": ("Frank Matcham 1834-1920 theatre architect lived here 1895-1904",
             "Frank Matcham 1854-1920 theatre architect lived here 1895-1904",
             EH + "frank-matcham/"),
    "58699": ("Princess Sophia Duleep Singh (1876-1940) suffragette lived here",
              "Princess Sophia Duleep Singh 1876-1948 suffragette lived here",
              EH + "sophia-duleep-singh/"),
    "106": ("Edward Gibbon 1737-1792 historian lived in a house on this site 1773-1783",
            "Edward Gibbon 1737-1794 historian lived in a house on this site 1773-1783",
            EH + "edward-gibbon/"),
    "10090": ("Kathleen ('Kitty') Godfree née McKane 1898-1992 Lawn Tennis Champion lived here 1936-1992",
              "Kathleen ('Kitty') Godfree née McKane 1896-1992 Lawn Tennis Champion lived here 1936-1992",
              EH + "kathleen-godfree/"),
    # The stone does not carry the family name.
    "260": ("Philip Stanhope 4th Earl of Chesterfield (1694-1774) statesman and author lived here",
            "Philip 4th Earl of Chesterfield (1694-1773) statesman and author lived here",
            EH + "philip-stanhope/"),
    "12945": ("Dame Ida Mann opthalmologist lived here 1902 - 1934",
              "Dame Ida Mann 1893 - 1983 ophthalmologist lived here 1902 - 1934",
              EH + "ida-mann/"),
}

# id → (link in the dump, the article about this subject). Each dump link leads to
# something else. Read on 2027-01-01. Applied only to the exact link reviewed.
WIKI = "https://en.wikipedia.org/wiki/"
WIKIPEDIA_CORRECTIONS = {
    # a 2014 music album
    "1644": (WIKI + "The_Tyburn_Tree_(Dark_London)", WIKI + "Tyburn"),
    # a street in Manhattan
    "625": (WIKI + "Essex_Street", WIKI + "Essex_Street,_London"),
    # lists of people with the same name
    "2509": (WIKI + "Ernest_Jones", WIKI + "Ernest_Jones_(psychoanalyst)"),
    "2897": (WIKI + "William_Nicholson_(artist)", WIKI + "William_Nicholson_(artist,_born_1872)"),
}

# id → (dates, source, why the general rule cannot reach them).
LIFE_DATE_CORRECTIONS = {
    "422":   ("1853–1929", EH + "lillie-langtry/", "error on the plaque itself, 1852"),
    "494":   ("1869–1933", EH + "john-tweed/", "error on the plaque itself, 1863"),
}

# "c." is circa only when it stands alone: not the end of "VC 1886" or "Belloc 1870".
CIRCA = r"((?<![A-Za-z])c\.?\s*)?"
RANGE_RE = re.compile(
    r"(?<!\d)" + CIRCA + r"(1\d{3}|20[0-2]\d)\s*[–—-]\s*" + CIRCA + r"(\d{4}|\d{2})(?!\d)")
YEAR_RE = re.compile(r"(?<!\d)" + CIRCA + r"(1\d{3}|20[0-2]\d)(?!\d)")
CLOSE = 10      # years two records of one birth or death may differ by


def ranges(text):
    """[(birth, birth_is_circa, death, death_is_circa)] as the plaque gives them."""
    out = []
    for circa1, first, circa2, last in RANGE_RE.findall(text):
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

    text = inscription(row)
    given = ranges(text)
    for r in given:
        if (r[0], r[2]) == (birth, death):
            return show(*r)

    circa = {year: bool(c) for c, year in YEAR_RE.findall(text)}
    if birth in circa and death in circa:                   # "B:1795, D:1821"
        return show(birth, circa[birth], death, circa[death])

    near = {show(*r) for r in given
            if (r[0] == birth and abs(int(r[2]) - int(death)) <= CLOSE)
            or (r[2] == death and abs(int(r[0]) - int(birth)) <= CLOSE)}
    return near.pop() if len(near) == 1 else ""


def address(row):
    fixed = ADDRESS_CORRECTIONS.get(row["id"].strip())
    return fixed[0] if fixed else row.get("address", "").strip()


def inscription(row):
    text = (row.get("inscription") or "").strip()
    fixed = INSCRIPTION_CORRECTIONS.get(row["id"].strip())
    return fixed[1] if fixed and text == fixed[0] else text


def wikipedia(row):
    url = (row.get("lead_subject_wikipedia") or "").strip()
    fixed = WIKIPEDIA_CORRECTIONS.get(row["id"].strip())
    return fixed[1] if fixed and url == fixed[0] else url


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
        if row is None or p["inscription"] not in (row["inscription"].strip(), inscription(row)):
            sys.exit(f"plaque {p['id']}: not the dump this catalogue was built from")
        new = {"inscription": inscription(row), "address": address(row), "life_dates": life_dates(row),
               "wikipedia": wikipedia(row)}
        changed += any(p.get(k) != v for k, v in new.items())
        if p.get("wikipedia") != new["wikipedia"]:
            p["views"] = None        # a count of the wrong article; add_fame.py fills it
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
