#!/usr/bin/env python3
"""
Themed sets finished in an older app, read on the iPhone simulator after an update and after a restore.

    python3 tests/ios/collections_upgrade.py OUT --upgrade UDID --restore UDID --apps OLD.app [MID.app ...] NEW.app

Upgrade device: OLD is installed and given, through "Add from link", every plaque of the four sets as they stood
until 1 January 2027 (js/themes.js FORMER_SETS). Each later app goes over it: no uninstall, no storage touched.
After NEW: a relaunch, then one plaque that joined the sets is found by hand. Restore device: NEW alone, same link.
The UI tests must be built already (upgrade_state.py --build-uitests, or the release build).
"""

import argparse
import json
import os
import re
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import upgrade_state as us  # noqa: E402

ROOT, dt = us.ROOT, us.dt
NAMES = {"icons": "Iconic Londoners", "legends": "London Legends", "sixties": "Swinging Sixties", "victorians": "Victorian Giants"}
BADGE = "Earlier set complete"
DAY = 20758                               # 1 November 2026, in days since 1970
NEWCOMER = ("138", "Winston Churchill")   # Iconic and a London Legend only since the figures were recovered


def b36(n):
    out = ""
    while n:
        n, r = divmod(n, 36)
        out = "0123456789abcdefghijklmnopqrstuvwxyz"[r] + out
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--upgrade", required=True)
    p.add_argument("--restore", required=True)
    p.add_argument("--apps", nargs="+", required=True)
    a = p.parse_args()
    a.out = os.path.abspath(a.out)
    os.makedirs(a.out, exist_ok=True)
    rep = dt.Report(a.out)
    with open(os.path.join(ROOT, "js/themes.js"), encoding="utf-8") as f:
        block = f.read().split("export const FORMER_SETS = {", 1)[1].split("\n};", 1)[0]
    former = {k: re.findall(r"'(\d+)'", v) for k, v in re.findall(r"(\w+): new Set\(\[(.*?)\]\)", block, re.S)}
    ids = sorted({i for v in former.values() for i in v}, key=int)
    link = "https://nyatasha.github.io/blueplaques/#restore=lu1-" + "-".join(f"{b36(int(i))}.{b36(DAY)}" for i in ids)
    up = {"seed": [{"id": NEWCOMER[0], "title": NEWCOMER[1], "query": NEWCOMER[1].lower()}], "walkName": "", "link": link,
          "added": f"{len(ids)} discoveries added", "displayName": ""}

    def put(udid, app):
        rep.check("install", f"{os.path.relpath(app, ROOT)} installed", us.sim("install", udid, app).returncode == 0)

    def read(udid, name):
        s = us.ui_state(us.uitest(rep, "testUP5Collections", udid, a.out, up, name, name, {"LU_SETS": "|".join(NAMES.values())}))
        return {k: re.sub(r"\s+", " ", s.get(f"set{i}", "")) for i, k in enumerate(NAMES)}

    def count(text):
        m = re.search(r"(\d+) ?/ ?(\d+) discovered", text)
        return [int(m.group(1)), int(m.group(2))] if m else None

    seen = {}
    try:
        *older, new = map(os.path.abspath, a.apps)
        for n, app in enumerate(older):
            put(a.upgrade, app)
            if n == 0:
                us.uitest(rep, "testUP3Import", a.upgrade, a.out, up, "old-import", "old")
            seen[f"older-{n + 1}"] = read(a.upgrade, f"older-{n + 1}")
        for k, text in seen["older-1"].items():
            rep.check("old", f"{NAMES[k]}: the old app calls it complete", count(text) == [len(former[k])] * 2 and "Complete" in text, text)
        put(a.upgrade, new)
        seen["updated"] = read(a.upgrade, "updated")
        put(a.restore, new)
        us.uitest(rep, "testUP3Import", a.restore, a.out, up, "restore-import", "restore")
        seen["restored"] = read(a.restore, "restored")
        for what in ("updated", "restored"):
            for k, text in seen[what].items():
                c, had = count(text), len(former[k])
                rep.check(what, f"{NAMES[k]}: recognised, and the count is today's",
                          bool(c) and c[0] < c[1] and BADGE in text and f"You found all {had} plaques in the earlier set." in text, text)
        seen["relaunched"] = read(a.upgrade, "relaunched")
        rep.check("updated", "reads the same after a relaunch", seen["relaunched"] == seen["updated"])
        us.uitest(rep, "testUP1Seed", a.upgrade, a.out, up, "newcomer", "newcomer")
        seen["newcomer"] = read(a.upgrade, "newcomer")
        for k in ("icons", "legends"):
            was, now = count(seen["updated"][k]), count(seen["newcomer"][k])
            rep.check("newcomer", f"{NAMES[k]}: finding {NEWCOMER[1]} adds one, the recognition stays",
                      now == [was[0] + 1, was[1]] and BADGE in seen["newcomer"][k], seen["newcomer"][k])
    except Exception as err:                # a missing screen: report it with what was gathered
        rep.check("run", "completed", False, repr(err))
    with open(os.path.join(a.out, "cards.json"), "w", encoding="utf-8") as f:
        json.dump(seen, f, indent=2, ensure_ascii=False)
    bad = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\ncollections_upgrade: {'PASS' if not bad else 'FAIL'}  {len(rep.checks) - len(bad)} pass / {len(bad)} fail  {time.strftime('%H:%M')}")
    rep.save()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
