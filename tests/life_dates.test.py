#!/usr/bin/env python3
"""
Life dates and reviewed catalogue corrections (scripts/corrections.py).

    python3 tests/life_dates.test.py

The dates under a name must belong to that person. Dependency-free.
"""

import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.dont_write_bytecode = True
import corrections as c             # noqa: E402
import generate_seo_pages as gen    # noqa: E402

passed = failed = 0


def eq(name, actual, expected):
    global passed, failed
    if actual == expected:
        passed += 1
        print(f"  ok  {name}")
    else:
        failed += 1
        print(f"  FAIL {name} — expected {expected!r}, got {actual!r}")


def dates(inscription, born, died, pid="0"):
    return c.life_dates({"id": pid, "inscription": inscription,
                         "lead_subject_born_in": born, "lead_subject_died_in": died})


print("\nthe rule")
eq("one person", dates("Sylvia Plath 1932-1963 poet lived here 1960-1961", "1932", "1963"), "1932–1963")
pair = "Ruth First 1925-1982 Joe Slovo 1926-1995 South African freedom fighters lived here 1966-1978"
eq("two people, second named in the title", dates(pair, "1926", "1995"), "1926–1995")
eq("two people, first named in the title", dates(pair, "1925", "1982"), "1925–1982")
eq("residence before the life dates",
   dates("on this site lived from 1854-1875 Sir Charles Lyell 1797-1875 and from 1876-1882 "
         "William Ewart Gladstone 1809-1898", "1809", "1898"), "1809–1898")
eq("residence only", dates("George Bernard Shaw lived in this house from 1887-1898", "1856", "1950"), "")
eq("born and died marked by letters", dates("John Keats poet lived in this house B:1795, D:1821.", "1795", "1821"), "1795–1821")
eq("short closing year", dates("James Henry Greathead 1844–96 engineer lived here 1885-1889", "1844", "1896"), "1844–1896")
eq("circa on both", dates("John F. Sartorius c.1775-c.1830 painter lived here 1807-1812", "1775", "1830"), "c.1775–c.1830")
eq("circa without a full stop", dates("Cetshwayo c1832-1884 King", "1832", "1884"), "c.1832–1884")
eq("VC is not circa", dates("Field Marshal Viscount Gort VC 1886-1946", "1886", "1946"), "1886–1946")
eq("a name ending in c is not circa", dates("Hilaire Belloc 1870-1953 poet", "1870", "1953"), "1870–1953")
eq("the plaque wins a small disagreement", dates("Elizabeth Bowen 1899 - 1973 writer lived here 1935 - 1952", "1889", "1973"), "1899–1973")
eq("two near ranges are ambiguous", dates("A 1851-1936 and B 1849-1936", "1850", "1936"), "")
eq("birth only", dates("Ottobah Cugoano born c.1757 lived here 1784-1791", "1757", ""), "")
eq("no years in the source", dates("Essex Street. Henry Fielding 1707-1754", "", ""), "")
eq("a single event", dates("Cato Street Conspiracy discovered here 23 February 1820", "1820", "1820"), "")
eq("no inscription", dates("", "1800", "1850"), "")

print("\nthe catalogue")
with open(os.path.join(ROOT, "data", "plaques.geojson"), encoding="utf-8") as f:
    P = {x["properties"]["id"]: x["properties"] for x in json.load(f)["features"]}
eq("1,001 unique plaques", len(P), 1001)
eq("every plaque carries the field", [i for i, p in P.items() if not isinstance(p.get("life_dates"), str)], [])
eq("and in one shape", [i for i, p in P.items()
                        if p["life_dates"] and not re.fullmatch(r"(c\.)?\d{4}–(c\.)?\d{4}", p["life_dates"])], [])
for pid, who, want in [
        ("505", "Swinburne (named after Rossetti)", "1837–1909"), ("305", "Rossetti", "1828–1882"),
        ("1758", "Lee Miller (with Penrose)", "1907–1977"), ("648", "Vita Sackville-West", "1892–1962"),
        ("39390", "John Stuart Mill", "1806–1873"), ("294", "Gladstone", "1809–1898"),
        ("258", "Edward Smith-Stanley, second of three", "1799–1869"), ("1269", "Samuel Barnett", "1844–1913"),
        ("475", "John Loudon, years listed after both names", "1783–1843"),
        ("469", "Keats", "1795–1821"), ("577", "Christina Rossetti", "1830–1894"),
        ("595", "Hendrix", "1942–1970"), ("287", "Wilde", "1854–1900"),
        ("13", "Woolf, years in the house only", ""), ("547", "Silver Studio, a firm", ""),
        ("625", "Essex Street, a street", "")]:
    eq(who, P[pid]["life_dates"], want)
for pid, (want, source, _why) in c.LIFE_DATE_CORRECTIONS.items():
    eq(f"reviewed dates for {P[pid]['title']}", (P[pid]["life_dates"], source.startswith(c.EH)), (want, True))

print("\nLee Miller and Roland Penrose")
eq("house number", P["1758"]["address"], "21 Downshire Hill")
eq("the inscription is untouched", P["1758"]["inscription"],
   "Lee Miller 1907-1977 photographer and Sir Roland Penrose 1900-1984 surrealist lived here")

print("\nevery surface reads the one field")
plaques = {p["id"]: p for p in gen.load_plaques(os.path.join(ROOT, "data", "plaques.geojson"))}
eq("the static pages", [i for i, p in plaques.items() if p["dates"] != P[i]["life_dates"]], [])
eq("the address keeps its URL", plaques["1758"]["slug"], "lee-miller-1758")
for path in ("js/data.js", "scripts/generate_seo_pages.py"):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        eq(f"{path} does not parse dates itself", bool(re.search(r"extract_?dates", f.read(), re.I)), False)
wrong = []
for pid, p in plaques.items():
    with open(os.path.join(ROOT, "plaques", p["slug"], "index.html"), encoding="utf-8") as f:
        m = re.search(r'<p class="sp-dates">(.*?)</p>', f.read())
    if (m.group(1) if m else "") != P[pid]["life_dates"]:
        wrong.append(pid)
eq("the committed plaque pages are up to date", wrong, [])

print(f"\nLIFE DATES {'PASS' if not failed else 'FAIL'} — {passed} checks" + (f", {failed} failed" if failed else ""))
sys.exit(1 if failed else 0)
