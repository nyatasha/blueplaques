#!/usr/bin/env python3
"""
In-place upgrade of the installed Release app: is a person's collection the
same after an older build is replaced by a newer one?

    python3 tests/ios/upgrade_state.py seed    <out> --udid U --app OLD.app --name "Old name"
    python3 tests/ios/upgrade_state.py upgrade <out> --udid U --app NEW.app --name "New name" --before <seed out>/state.json
    python3 tests/ios/upgrade_state.py restore <out> --udid V --app NEW.app --name "New name" --before <seed out>/state.json

seed     Installs OLD on U (which must not have the app), then with real taps:
         a location-verified find, "Mark as seen" on the walk's other stops and
         two plaques elsewhere, so finds, a finished walk, achievements, quests
         and settings all hold something. Exports the backup with Copy link.
upgrade  `simctl install` of NEW over OLD on the same device: no uninstall, no
         erase, no storage touched. The data container must keep its path, the
         stores must be equal before launch, after launch and after a second
         launch, and the screens and the exported backup must read the same.
restore  On another device V without the app: installs NEW and adds OLD's
         backup link through "Add from link"; the finds must match.

The device is the caller's: this script never creates, erases or deletes one.
UI steps: xcuitest/LUUITests/LUUpgradeTests.swift. The UI tests must be built
(LU_DERIVED_ROOT/LondonUncovered-uitests-release), or pass --build-uitests.

Exit: 0 PASS · 1 FAIL.
"""

import argparse
import hashlib
import json
import os
import plistlib
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402
import release_flow as rf  # noqa: E402
import progress_tests as pt  # noqa: E402

ROOT, BUNDLE_ID, run = dt.ROOT, dt.BUNDLE_ID, dt.run
dt.UIT_DERIVED = os.path.join(dt.DD, "LondonUncovered-uitests-release")
# On no walk used here: Freddie Mercury, Iconic in every build, and Jimi Hendrix, whose missing
# readership figure was recovered on 2027-01-01, so the same find is worth more after that update.
ELSEWHERE = ["41802", "595"]


def sim(*args):
    return run(["xcrun", "simctl", *args])


def installed(udid):
    """What iOS itself reports for the app, and where its containers are."""
    listed = sim("listapps", udid).stdout
    entries = re.findall(r'^    "?([\w.-]+)"? =     \{(.*?)^    \};', listed, re.S | re.M)
    mine = [b for b, body in entries if b == BUNDLE_ID or BUNDLE_ID.rsplit(".", 1)[1] in b.lower() or 'CFBundleExecutable = App;' in body]
    app = sim("get_app_container", udid, BUNDLE_ID, "app").stdout.strip()
    data = sim("get_app_container", udid, BUNDLE_ID, "data").stdout.strip()
    info = plistlib.load(open(os.path.join(app, "Info.plist"), "rb")) if app else {}
    return {"apps_on_device": [b for b in mine if not b.endswith(".xctrunner")],
            "app_container": app, "data_container": data,
            "data_container_created": os.stat(data).st_birthtime if data else None,
            **{k: info.get(k) for k in ("CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName", "CFBundleExecutable",
                                        "CFBundleShortVersionString", "CFBundleVersion")}}


def map_file(app):
    p = os.path.join(app, "public/blueplaques/basemap/london.pmtiles")
    return hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.exists(p) else None


def stores(rep, udid, out, label):
    prefs, local, rev = pt.stores(rep, udid, out, label)
    return {"prefs_save": (prefs or {}).get("save"), "prefs_rev": (prefs or {}).get("rev"),
            "local_save": local, "local_rev": rev}


def progress_only(ui, walk):
    """The screens' state with the walk card cut down to which walk it is and how far along. The rest of the
    card (tagline, distance, times) is release copy, which an update may change; progress it may not."""
    text = ui.get("walk", "")
    found = re.search(r"Walk complete|\d+ of \d+ stops collected", text)
    rest = {k: v for k, v in ui.items() if k not in ("totals", "level")}      # those two: rewards()
    return {**rest, "walk": [walk if walk in text else text, found.group(0) if found else "no progress shown"]}


def due(app, save):
    """[finds, XP, level] the rules give for a save, from the catalogue inside that very app. An update may
    correct a plaque's tier, and XP is worked out from the tier, so the two apps need not agree."""
    data = json.load(open(os.path.join(app, "public/blueplaques/data/plaques.geojson"), encoding="utf-8"))
    fame = {str(f["properties"]["id"]): f["properties"].get("fame") or 0 for f in data["features"]}
    _, rule = rf.rules()
    xp = sum((rule["iconic"] if fame[i] >= 3 else rule["famous"] if fame[i] == 2 else rule["standard"])
             + (rule["verified"] if c["verified"] else 0) for i, c in save["collected"].items())
    level = 1
    while 25 * (level + 1) ** 2 + 25 * (level + 1) - 50 <= xp:
        level += 1
    return [len(save["collected"]), xp, level]


def shown(ui):
    return [int(n.replace(",", "")) for k in ("totals", "level") for n in re.findall(r"\d[\d,]*", ui.get(k, ""))]


def rewards(rep, group, what, ui, app, save, before):
    now, old = due(app, save), before["due"]
    rep.check(group, f"{what}: finds, XP and level on screen are what the rules give", shown(ui) == now,
              f"shown {shown(ui)}, due {now}")
    rep.check(group, f"{what}: none of them lower than in the older app", all(n >= o for n, o in zip(now, old)), f"{old} → {now}")


def ui_state(lines):
    return {l.split()[2]: l.split(" ", 3)[3].strip() for l in lines if l.startswith("LU_UI state ")}


def expect(name, link="", added=""):
    e, position, _ = rf.expectations()
    data = os.path.join(ROOT, "www/blueplaques/data")
    by = {str(f["properties"]["id"]): f["properties"]
          for f in json.load(open(os.path.join(data, "plaques.geojson")))["features"]}
    walk = next(w for w in json.load(open(os.path.join(data, "walks.json")))["walks"] if w["slug"] == rf.WALK)
    ids = [str(s["id"]) for s in walk["stops"]][1:] + [i for i in ELSEWHERE if i not in {str(s["id"]) for s in walk["stops"]}]
    up = {"seed": [{"id": i, "title": by[i]["title"], "query": by[i]["title"].lower()} for i in ids],
          "walkName": walk["name"], "link": link, "added": added, "displayName": name}
    return e, position, up


def uitest(rep, test, udid, out, up, shot, group, extra=None):
    ok, ui, _ = dt.run_uitest(test, udid, out, {"LU_UPGRADE": json.dumps(up), "LU_SHOT": shot, **(extra or {})}, rep, group)
    sim("terminate", udid, BUNDLE_ID)
    return ui


def read(rep, udid, out, up, shot, group):
    s = ui_state(uitest(rep, "testUP2Read", udid, out, up, shot, group))
    s["copied_link"] = sim("pbpaste", udid).stdout.strip()
    return s


def seed(rep, a):
    e, (lat, lng), up = expect(a.name)
    if not rep.check("seed", "app not on the device yet", BUNDLE_ID not in sim("listapps", a.udid).stdout):
        return
    r = sim("install", a.udid, a.app)
    rep.check("seed", "old build installed", r.returncode == 0, a.app)
    sim("privacy", a.udid, "reset", "location", BUNDLE_ID)
    sim("location", a.udid, "set", f"{lat},{lng}")
    dt.run_uitest("testR1FirstWalkAndDiscovery", a.udid, a.out, {"LU_RELEASE": json.dumps(e)}, rep, "seed")
    uitest(rep, "testUP1Seed", a.udid, a.out, up, "seed", "seed")
    ui = read(rep, a.udid, a.out, up, "old", "seed")
    st = stores(rep, a.udid, a.out, "old")
    uitest(rep, "testUP4SystemName", a.udid, a.out, up, "old", "seed")
    save = st["prefs_save"] or {}
    want = sorted([e["first"]["id"]] + [f["id"] for f in up["seed"]], key=int)
    rep.check("seed", "the store holds exactly the finds made", pt.ids_of(save) == want, f"{pt.ids_of(save)}")
    rep.check("seed", "one verified find, the walk's first stop",
              [i for i, c in save.get("collected", {}).items() if c["verified"]] == [e["first"]["id"]])
    rep.check("seed", "finished walk, achievements and settings are set",
              bool(save.get("settings", {}).get("finishedWalks")) and bool(save.get("unlockedAchievements")),
              json.dumps({k: save.get(k) for k in ("settings", "unlockedAchievements", "completedQuests")}))
    rep.check("seed", "Copy link gives the link on screen", ui.get("backup") and ui["copied_link"] == ui["backup"], ui["copied_link"])
    was = due(a.app, save)
    rep.check("seed", "finds, XP and level on screen are what the old app's rules give", shown(ui) == was, f"shown {shown(ui)}, due {was}")
    info = installed(a.udid)
    rep.say(json.dumps(info, indent=2))
    json.dump({"udid": a.udid, "due": was, "installed": info, "ui": ui, "stores": st, "map_sha256": map_file(info["app_container"])},
              open(os.path.join(a.out, "state.json"), "w"), indent=2, ensure_ascii=False)
    open(os.path.join(a.out, "backup-link.txt"), "w").write(ui["copied_link"] + "\n")


def upgrade(rep, a):
    before = json.load(open(a.before))
    _, _, up = expect(a.name)
    walk = up["walkName"]
    rep.check("upgrade", "same simulator as the seed run", a.udid == before["udid"], a.udid)
    now = installed(a.udid)
    rep.check("upgrade", "the old app is still installed, with its data container", all(
        now[k] == before["installed"][k] for k in ("data_container", "data_container_created", "CFBundleDisplayName")),
        f"{now['CFBundleDisplayName']} {now['data_container']}")
    pre = stores(rep, a.udid, a.out, "before-install")
    rep.check("upgrade", "saved state is what the seed run left", pre == before["stores"])
    r = sim("install", a.udid, a.app)
    rep.check("upgrade", "new build installed OVER the old one (simctl install, no uninstall)", r.returncode == 0, a.app)
    info = installed(a.udid)
    rep.say(json.dumps(info, indent=2))
    rep.check("upgrade", "one app on the device", info["apps_on_device"] == [BUNDLE_ID], str(info["apps_on_device"]))
    for k in ("CFBundleIdentifier", "CFBundleName", "CFBundleExecutable", "CFBundleShortVersionString", "CFBundleVersion"):
        rep.check("upgrade", f"{k} unchanged", info[k] == before["installed"][k], f"{before['installed'][k]} → {info[k]}")
    rep.check("upgrade", "display name", info["CFBundleDisplayName"] == a.name,
              f"{before['installed']['CFBundleDisplayName']} → {info['CFBundleDisplayName']}")
    # iOS may move an app's data directory on an update; its creation time and contents stay.
    rep.check("upgrade", "data container is the original one (creation time)",
              info["data_container_created"] == before["installed"]["data_container_created"],
              f"{before['installed']['data_container']} → {info['data_container']}")
    after = {"installed": info, "map_sha256": map_file(info["app_container"])}
    after["stores_before_launch"] = stores(rep, a.udid, a.out, "after-install")
    rep.check("upgrade", "stores identical after the install, before launch", after["stores_before_launch"] == before["stores"])
    for n, what in ((1, "first launch"), (2, "force quit and relaunch")):
        ui = read(rep, a.udid, a.out, up, f"new{n}", "upgrade")
        st = stores(rep, a.udid, a.out, f"launch-{n}")
        after[f"ui_{n}"], after[f"stores_{n}"] = ui, st
        rep.check("upgrade", f"{what}: saved record identical", st["prefs_save"] == before["stores"]["prefs_save"]
                  and st["local_save"] == before["stores"]["local_save"],
                  f"{len(pt.ids_of(st['prefs_save']))} finds, rev {before['stores']['prefs_rev']} → {st['prefs_rev']}")
        rewards(rep, "upgrade", what, ui, a.app, st["prefs_save"], before)
        rep.check("upgrade", f"{what}: walk progress and exported backup read the same",
                  progress_only(ui, walk) == progress_only(before["ui"], walk) and "no progress shown" not in progress_only(ui, walk)["walk"],
                  json.dumps({k: [before["ui"].get(k), v] for k, v in ui.items() if v != before["ui"].get(k)}) or "")
    rep.check("upgrade", "offline map file unchanged", after["map_sha256"] == before["map_sha256"], after["map_sha256"])
    name = ui_state(uitest(rep, "testUP4SystemName", a.udid, a.out, up, "new", "upgrade"))
    rep.check("upgrade", "one icon with the name on the Home Screen", name.get("icons") == "1", str(name))
    json.dump(after, open(os.path.join(a.out, "state.json"), "w"), indent=2, ensure_ascii=False)


def restore(rep, a):
    before = json.load(open(a.before))
    rep.check("restore", "a different device from the upgrade test", a.udid != before["udid"], a.udid)
    if not rep.check("restore", "app not on the device yet", BUNDLE_ID not in sim("listapps", a.udid).stdout):
        return
    old = before["stores"]["prefs_save"]["collected"]
    _, _, up = expect(a.name, before["ui"]["copied_link"], f"{len(old)} discoveries added")
    walk = up["walkName"]
    rep.check("restore", "build installed", sim("install", a.udid, a.app).returncode == 0, a.app)
    uitest(rep, "testUP3Import", a.udid, a.out, up, "restore", "restore")
    ui = read(rep, a.udid, a.out, up, "restored", "restore")
    st = stores(rep, a.udid, a.out, "restored")
    # A backup carries each plaque, its day and whether it was verified; the rest is derived on arrival.
    facts = lambda c: {i: [v["collectedAt"][:10], v["verified"]] for i, v in c.items()}
    new = (st["prefs_save"] or {}).get("collected", {})
    rep.check("restore", "same plaques, days and verified flags", facts(new) == facts(old), json.dumps(facts(new)))
    # js/backup.js mergeBackup sorts by day only: finds made on one day come back in catalogue-number order, not the
    # order they were made in. It did so before the rename too. Finds from different days must stay in order.
    order = lambda c: sorted(c, key=lambda i: c[i]["seq"])
    days = lambda c: [c[i]["collectedAt"][:10] for i in order(c)]
    rep.check("restore", "same order from day to day", days(new) == days(old), str(days(new)))
    rep.say(f"  note: order within a day {'kept' if order(new) == order(old) else 'NOT kept (known, see comment)'}: "
            f"{order(old)} → {order(new)}")
    for k in ("unlockedAchievements", "completedQuests"):
        rep.check("restore", f"same {k}", sorted(st["prefs_save"][k]) == sorted(before["stores"]["prefs_save"][k]),
                  str(sorted(st["prefs_save"][k])))
    # The backup link lists finds in stored order, so compare what it carries (plaque, day, verified), not the sequence.
    link = lambda u: (u.split("lu1-")[0], sorted(u.split("lu1-")[1].split("-"))) if "lu1-" in u else u
    same = lambda u: {k: link(v) if isinstance(v, str) else v for k, v in u.items()}
    rewards(rep, "restore", "restored", ui, a.app, st["prefs_save"], before)
    rep.check("restore", "walk progress and backup contents read the same",
              same(progress_only(ui, walk)) == same(progress_only(before["ui"], walk))
              and "no progress shown" not in progress_only(ui, walk)["walk"],
              json.dumps({k: [before["ui"].get(k), v] for k, v in ui.items() if v != before["ui"].get(k)}))
    json.dump({"ui": ui, "stores": st}, open(os.path.join(a.out, "state.json"), "w"), indent=2, ensure_ascii=False)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("phase", choices=("seed", "upgrade", "restore"))
    p.add_argument("out")
    for f in ("--udid", "--app", "--name"):
        p.add_argument(f, required=True)
    p.add_argument("--before")
    p.add_argument("--build-uitests", action="store_true")
    a = p.parse_args()
    a.out, a.app = os.path.abspath(a.out), os.path.abspath(a.app)
    os.makedirs(a.out, exist_ok=True)
    rep = dt.Report(a.out)
    rep.say(f"upgrade_state {a.phase}  {dt.stamp()} {time.strftime('%Z')}  device {a.udid}  app {a.app}")
    if a.build_uitests:
        b = run(["xcodebuild", "build-for-testing", "-project", dt.UIT_PROJECT, "-scheme", "LUUITests",
                 "-destination", "generic/platform=iOS Simulator", "-derivedDataPath", dt.UIT_DERIVED], timeout=1800)
        open(os.path.join(a.out, "xcodebuild-uitests.log"), "w").write(b.stdout + b.stderr)
        if not rep.check("build", "UI tests", b.returncode == 0):
            rep.save()
            return 1
    try:
        {"seed": seed, "upgrade": upgrade, "restore": restore}[a.phase](rep, a)
    except Exception as err:                # a missing screen or store: report it with what was gathered
        rep.check(a.phase, "completed", False, repr(err))
    bad = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\nupgrade_state {a.phase}: {'PASS' if not bad else 'FAIL'}  {len(rep.checks) - len(bad)} pass / {len(bad)} fail")
    rep.save()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
