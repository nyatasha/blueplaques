#!/usr/bin/env python3
"""
Session 8: bundled plaque photos and the walk route overview in the installed
Release app (simulator), plus a check of the built app bundle itself.

    caffeinate -dis python3 tests/ios/photo_route_tests.py <evidence-dir>
        [--reuse-apps] [--keep-devices] [--skip-layout] [--skip-update] [--old-commit f5beac0]

  1. Build (as tests/ios/offline_map.py): release bundle, cap sync, Release app
     for the simulator, UI tests, test-only network block, OCR helper.
  2. BUNDLE: inside App.app/public/blueplaques, every plaque the manifest calls
     verified has photos/<id>.webp with the manifest's SHA-256, decodable by
     ImageIO (sips) with the manifest's pixel size, a credit with creator,
     licence, licence URL and source page, and the catalogue's `photo` points at
     it. Counts covered / total. Near-identical images (dHash ≤ 4) assigned to
     plaques at different addresses are listed. No remote photo URL anywhere.
  3. OFFLINE, new iPhone 17 simulator, clean install, web view network blocked
     before main() (refusing proxy + lsof): PH1 photos from search (Oscar Wilde,
     Barbara Pym, a Flickr, a Commons, a Geograph photo and a plaque on no walk),
     a map marker and walk stops (credit opens offline; the frame right after
     Next does not show the previous photo); WR1 walk route overview. Every
     photo on screen is cropped from the screenshot and compared with the
     bundled file (and with the previous plaque's file).
  4. MISSING FILE: the runner deletes one plaque's photo from the installed app;
     PH2 checks the card closes up and stays usable.
  5. LAYOUT: iPhone SE (3rd generation) at Dynamic Type accessibility-large:
     LY1 overview, current/next stop, Show full route, a card with photo + credit.
  6. UPDATE: offline_map.update_pass with the previous Release build
     (--old-commit, default f5beac0): two finds saved, this build installed over
     it, finds and XP unchanged.
Exit 0 PASS · 1 FAIL · 2 BLOCKED.
"""

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import device_tests as dt  # noqa: E402
import offline_map as om  # noqa: E402

run, stamp, BUNDLE_ID = dt.run, dt.stamp, dt.BUNDLE_ID
APP = om.APP
MANIFEST = os.path.join(ROOT, "scripts", "ios", "photos", "manifest.json")


# ── image comparison ─────────────────────────────────────────────────────────

def _grey(im, size=48):
    from PIL import Image
    return im.convert("L").resize((size, size), Image.BILINEAR)


def dhash(im):
    from PIL import Image
    g = im.convert("L").resize((9, 8), Image.BILINEAR)
    px = list(g.getdata())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


def corr(a, b):
    import statistics
    pa, pb = list(_grey(a).getdata()), list(_grey(b).getdata())
    ma, mb = statistics.fmean(pa), statistics.fmean(pb)
    num = sum((x - ma) * (y - mb) for x, y in zip(pa, pb))
    den = (sum((x - ma) ** 2 for x in pa) * sum((y - mb) ** 2 for y in pb)) ** 0.5
    return num / den if den else 0.0


def crop_contained(shot_path, frame, scale, ref):
    """The photo as drawn: object-fit: contain inside the element's frame."""
    from PIL import Image
    im = Image.open(shot_path).convert("RGB")
    x, y, w, h = (v * scale for v in frame)
    rw, rh = ref.size
    k = min(w / rw, h / rh)
    dw, dh = rw * k, rh * k
    left, top = x + (w - dw) / 2, y + (h - dh) / 2
    box = tuple(int(round(v)) for v in (left + 2, top + 2, left + dw - 2, top + dh - 2))
    box = (max(0, box[0]), max(0, box[1]), min(im.width, box[2]), min(im.height, box[3]))
    return im.crop(box)


def compare_photos(rep, out, ui, app_pub, group):
    """Match each 'LU_UI photo' screenshot crop against the bundled file."""
    from PIL import Image
    results = []
    for l in ui:
        m = re.search(r"LU_UI photo (\S+) (?:id=(\d+)|title=(.+?)) (?:prev=(\d+) )?frame=(-?\d+),(-?\d+),(\d+),(\d+) scale=([\d.]+)", l)
        if not m:
            continue
        name, pid, title, prev = m.group(1), m.group(2), m.group(3), m.group(4)
        frame = tuple(int(m.group(i)) for i in range(5, 9))
        scale = float(m.group(9))
        shot = os.path.join(out, f"{name}.png")
        if not os.path.exists(shot) or frame[2] == 0:
            rep.check(group, f"photo on screen matches the bundled file: {name}", False, "no screenshot or no image frame")
            continue
        if not pid and title:
            geo = json.load(open(os.path.join(app_pub, "data", "plaques.geojson")))
            pid = next((str(f["properties"]["id"]) for f in geo["features"] if f["properties"]["title"] == title), None)
        ref = Image.open(os.path.join(app_pub, "photos", f"{pid}.webp")).convert("RGB")
        crop = crop_contained(shot, frame, scale, ref)
        crop.save(os.path.join(out, f"{name}-crop.png"))
        c_ref = corr(crop, ref)
        d_ref = bin(dhash(crop) ^ dhash(ref)).count("1")
        row = {"shot": name, "id": pid, "corr": round(c_ref, 3), "dhash": d_ref}
        if prev:
            pref = Image.open(os.path.join(app_pub, "photos", f"{prev}.webp")).convert("RGB")
            pcrop = crop_contained(shot, frame, scale, pref)
            row["corr_prev"] = round(corr(pcrop, pref), 3)
            row["dhash_prev"] = bin(dhash(pcrop) ^ dhash(pref)).count("1")
            rep.check(group, f"{name}: the previous plaque's photo ({prev}) is not on screen right after Next",
                      row["corr_prev"] < 0.6, f"corr with previous photo {row['corr_prev']} (dHash {row['dhash_prev']})")
        else:
            rep.check(group, f"photo on screen is plaque {pid}'s bundled photo: {name}", c_ref >= 0.85 and d_ref <= 12,
                      f"corr {c_ref:.3f}, dHash distance {d_ref}")
        results.append(row)
    return results


# ── the built bundle ─────────────────────────────────────────────────────────

def bundle_check(rep, out):
    from PIL import Image
    pub = os.path.join(APP, "public", "blueplaques")
    man = json.load(open(MANIFEST))
    geo = json.load(open(os.path.join(pub, "data", "plaques.geojson")))
    credits = json.load(open(os.path.join(pub, "data", "photo-credits.json")))["photos"]
    feats = {str(f["properties"]["id"]): f["properties"] for f in geo["features"]}
    total = len(feats)
    covered, problems, hashes = [], [], {}
    for pid, props in feats.items():
        e = man["photos"].get(pid)
        if not e or e["status"] != "verified":
            if props.get("photo"):
                problems.append(f"{pid}: catalogue has a photo but the manifest has no verified entry")
            continue
        f = os.path.join(pub, "photos", f"{pid}.webp")
        if props.get("photo") != f"photos/{pid}.webp":
            problems.append(f"{pid}: catalogue photo field {props.get('photo')!r}")
            continue
        if not os.path.exists(f):
            problems.append(f"{pid}: file missing from the app")
            continue
        if hashlib.sha256(open(f, "rb").read()).hexdigest() != e["sha256"]:
            problems.append(f"{pid}: SHA-256 differs from the manifest")
            continue
        try:
            im = Image.open(f)
            im.load()
            if list(im.size) != e["size"] or list(props.get("photo_size") or []) != e["size"]:
                problems.append(f"{pid}: size {im.size} vs manifest {e['size']} / catalogue {props.get('photo_size')}")
                continue
            hashes[pid] = dhash(im.convert("RGB"))
        except Exception as ex:  # noqa: BLE001
            problems.append(f"{pid}: not decodable ({ex})")
            continue
        c = credits.get(pid)
        if not c or not all(c.get(k) for k in ("creator", "licence", "licenceUrl", "source", "edits")):
            problems.append(f"{pid}: credit incomplete {c}")
            continue
        if c["licence"] != e["licence"] or c["source"] != e["source_page"]:
            problems.append(f"{pid}: credit differs from the manifest")
            continue
        covered.append(pid)
    # ImageIO (the decoder iOS uses) on every file, in batches.
    files = [os.path.join(pub, "photos", f"{pid}.webp") for pid in covered]
    bad_io = []
    for i in range(0, len(files), 200):
        r = run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", *files[i:i + 200]])
        blocks = re.split(r"\n(?=/)", r.stdout.strip())
        for b in blocks:
            if "pixelWidth" not in b:
                bad_io.append(b.split("\n")[0])
    extra = sorted(set(os.listdir(os.path.join(pub, "photos"))) - {f"{p}.webp" for p in covered})
    rep.check("bundle", f"verified photos in the built app: {len(covered)} / {total} catalogue entries",
              len(covered) == total and not problems,
              f"{len(problems)} problem(s): {problems[:8]}")
    rep.check("bundle", "every bundled photo decodes with ImageIO (sips)", not bad_io and len(files) == len(covered),
              f"{len(files)} files, failures {bad_io[:5]}")
    rep.check("bundle", "no photo file without a verified manifest entry", not extra, f"{extra[:5]}")
    # Near-duplicates assigned to different addresses.
    ids = sorted(hashes)
    dup = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if bin(hashes[a] ^ hashes[b]).count("1") <= 4 and feats[a]["address"] != feats[b]["address"]:
                dup.append((a, b, feats[a]["title"], feats[b]["title"], feats[a]["address"], feats[b]["address"]))
    json.dump(dup, open(os.path.join(out, "near-duplicates.json"), "w"), indent=1, ensure_ascii=False)
    rep.say(f"  near-identical photos on different addresses (dHash ≤ 4): {len(dup)} pair(s) → near-duplicates.json")
    for d in dup[:20]:
        rep.say(f"    {d}")
    # No remote photo host in data or markup.
    remote = []
    for d, _, names in os.walk(pub):
        for n in names:
            if n.endswith((".json", ".html")):
                t = open(os.path.join(d, n), encoding="utf-8").read()
                for h in ("staticflickr.com", "Special:FilePath", "upload.wikimedia.org", "thumb.wikimedia.org",
                          "s0.geograph.org.uk", "geograph.org.uk/geophotos", "geograph.org.uk/photos/"):
                    if h in t:
                        remote.append(f"{n}: {h}")
    rep.check("bundle", "no remote photo URL in the bundled data or pages", not remote, f"{remote[:5]}")
    size = sum(os.path.getsize(f) for f in files)
    rep.say(f"  photo assets in the app: {len(files)} files, {size / 1e6:.1f} MB ({size} B)")
    return {"covered": len(covered), "total": total, "problems": problems, "photo_bytes": size, "duplicates": dup}


# ── expectations ─────────────────────────────────────────────────────────────

def expectations():
    pub = os.path.join(ROOT, "www", "blueplaques")
    geo = json.load(open(os.path.join(pub, "data", "plaques.geojson")))
    credits = json.load(open(os.path.join(pub, "data", "photo-credits.json")))["photos"]
    walks = json.load(open(os.path.join(pub, "data", "walks.json")))["walks"]
    by = {str(f["properties"]["id"]): f["properties"] for f in geo["features"]}
    on_walk = {str(s["id"]) for w in walks for s in w["stops"]}
    titles = {}
    for p in by.values():
        titles.setdefault(p["title"].lower(), []).append(str(p["id"]))

    def case(key, pid):
        p, c = by[pid], credits[pid]
        return {"key": key, "id": pid, "title": p["title"], "query": p["title"].lower(), "address": p["address"],
                "creator": c["creator"], "licence": c["licence"]}

    def pick(host, exclude):
        # A unique title (so search lands on it), not on a walk, with a bundled photo from `host`.
        for pid, c in sorted(credits.items(), key=lambda kv: -by[kv[0]].get("views", 0)):
            t = by[pid]["title"]
            if c["host"] == host and pid not in on_walk and pid not in exclude and len(titles[t.lower()]) == 1 \
                    and re.fullmatch(r"[A-Za-z .'-]+", t) and len(t) < 30:
                return pid
        return None

    cases = [case("oscar-wilde", "287"), case("barbara-pym", "75918")]
    used = {"287", "75918"}
    for host in ("flickr", "commons", "geograph"):
        pid = pick(host, used)
        if pid:
            cases.append(case(f"{host}", pid))
            used.add(pid)
    walk = next(w for w in walks if w["slug"] == "chelsea-riverside")
    other = next(w for w in walks if w["slug"] == "mayfair-handel-to-hendrix")
    stops = lambda w: [{"id": str(s["id"]), "title": by[str(s["id"])]["title"], "address": by[str(s["id"])]["address"]}
                       for s in w["stops"]]
    missing_id = pick("commons", used)
    return {"cases": cases, "off_walk": [c["key"] for c in cases if c["id"] not in on_walk],
            "walk": {"slug": walk["slug"], "name": walk["name"], "stops": stops(walk)},
            "other": {"slug": other["slug"], "name": other["name"], "stops": stops(other)},
            "missing": case("missing-file", missing_id)}


# ── passes ───────────────────────────────────────────────────────────────────

def offline_pass(rep, out, expect, keep):
    o = os.path.join(out, "offline")
    os.makedirs(o, exist_ok=True)
    name, udid = om.new_device(rep, "photos")
    res = {}
    try:
        if not om.install(rep, udid, APP, "Release app (clean)"):
            return res
        run(["xcrun", "simctl", "privacy", udid, "reset", "location", BUNDLE_ID])
        proxy = dt.RefusingProxy()
        since = stamp()
        watch = dt.SocketWatch(udid)
        env = {"LU_PHOTO": json.dumps(expect), "LU_NETBLOCK_DYLIB": om.DYLIB,
               "LU_NETBLOCK_PROXY": f"127.0.0.1:{proxy.port}", "LU_NETBLOCK_PROBE": om.PROBE,
               "LU_NETBLOCK_PROBE_DELAY": "8"}
        rep.say(f"\n── PH1 photos, offline from first launch ({stamp()}) ──")
        _, ui1, _ = om.uitest("testPH1PhotosOffline", udid, o, env, rep, "PH1")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        rep.say(f"\n── WR1 walk route overview, offline ({stamp()}) ──")
        _, ui2, _ = om.uitest("testWR1WalkRoute", udid, o, env, rep, "WR1")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        app_dir = run(["xcrun", "simctl", "get_app_container", udid, BUNDLE_ID, "app"]).stdout.strip()
        victim = os.path.join(app_dir, "public", "blueplaques", "photos", f"{expect['missing']['id']}.webp")
        existed = os.path.exists(victim)
        if existed:
            os.remove(victim)
        rep.check("PH2", f"photo file of plaque {expect['missing']['id']} removed from the installed app (fixture)",
                  existed and not os.path.exists(victim), victim)
        rep.say(f"\n── PH2 missing photo file ({stamp()}) ──")
        _, ui3, _ = om.uitest("testPH2MissingPhoto", udid, o, env, rep, "PH2")
        run(["xcrun", "simctl", "terminate", udid, BUNDLE_ID])
        watch.stop()
        proxy.stop()
        nb = om.netblock_log(udid, since)
        open(os.path.join(o, "netblock-log.txt"), "w").write("\n".join(nb) + "\n")
        configured = [l for l in nb if "LU_NETBLOCK proxy=127.0.0.1" in l and "before-main=yes" in l]
        rep.check("network", "block set before main() on every launch", len(configured) >= 3, f"{len(configured)} log lines")
        hosts = sorted({re.sub(r"^CONNECT (\S+?):\d+.*$", r"\1", e["request"]) for e in proxy.log})
        json.dump({"port": proxy.port, "log": proxy.log}, open(os.path.join(o, "proxy-log.json"), "w"), indent=2)
        other = [h for h in hosts if h != "www.apple.com"]
        rep.check("network", "no request for photos or anything else (only the test's probe)", not other,
                  f"{len(proxy.log)} proxied connection(s), hosts {hosts}")
        app_s, webkit_s, _ = watch.classify()
        ext = [s for s in app_s + webkit_s if s["external"]]
        json.dump({"polls": watch.polls, "app": app_s, "webkit": webkit_s}, open(os.path.join(o, "sockets.json"), "w"), indent=2)
        rep.check("network", "no non-loopback socket from the app or WebKit", not ext,
                  f"{watch.polls} lsof polls; external {[s['socket'] for s in ext] or 'none'}")
        pub = os.path.join(om.APP, "public", "blueplaques")
        res["matches"] = compare_photos(rep, o, ui1 + ui2, pub, "photo-match")
        res["first_drawn_map_s"] = om.ui_metric(ui1, "first_drawn_map_s")
        res["photo_visible_s"] = {m.group(1): float(m.group(2)) for l in ui1 + ui2
                                  for m in [re.search(r"LU_UI metric photo_visible_s (\S+) ([\d.]+)", l)] if m}
        rep.say(f"  first drawn map {res['first_drawn_map_s']} s; photo visible after expand: {res['photo_visible_s']}")
    finally:
        om.drop(rep, name, udid, keep)
    return res


def layout_pass(rep, out, expect, keep, size="accessibility-large"):
    o = os.path.join(out, "layout")
    os.makedirs(o, exist_ok=True)
    # Create the small iPhone from its device type (no SE simulator needs to exist beforehand).
    _, _, runtime, _ = dt.find_device(dt.SIM_NAME)
    devtype = "com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation"
    if devtype not in run(["xcrun", "simctl", "list", "devicetypes"]).stdout:
        rep.check("layout", "iPhone SE (3rd generation) device type installed", False)
        return
    dev = f"LU-photos-SE-{datetime.datetime.now():%H%M%S}"
    udid = run(["xcrun", "simctl", "create", dev, devtype, runtime]).stdout.strip()
    try:
        rep.check("layout", f"{dev} booted", dt.boot(udid), udid)
        om.install(rep, udid, APP, "Release app", "layout")
        r = run(["xcrun", "simctl", "ui", udid, "content_size", size])
        got = run(["xcrun", "simctl", "ui", udid, "content_size"]).stdout.strip()
        rep.check("layout", f"Dynamic Type {size}", r.returncode == 0 and got == size, f"reads back {got}")
        _, ui, _ = om.uitest("testLY1Layout", udid, o, {"LU_PHOTO": json.dumps(expect), "LU_SHOT": "LY1-SE-AXL"},
                             rep, "LY1")
        compare_photos(rep, o, ui, os.path.join(APP, "public", "blueplaques"), "LY1-photo")
    finally:
        om.drop(rep, dev, udid, keep)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.join(ROOT, "build", "photo-route"))
    keep, reuse = "--keep-devices" in sys.argv, "--reuse-apps" in sys.argv
    commit = sys.argv[sys.argv.index("--old-commit") + 1] if "--old-commit" in sys.argv else "f5beac0"
    os.makedirs(out, exist_ok=True)
    rep = dt.Report(out)
    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=ROOT).stdout.strip()
    rep.say(f"photo_route_tests Release  {stamp()} {time.strftime('%Z')}  commit {head}{'+dirty' if dirty else ''}")
    if run(["xcrun", "--find", "xcodebuild"]).returncode:
        rep.say("BLOCKED: no Xcode")
        rep.save()
        return 2
    if not om.build(rep, out, reuse):
        rep.save()
        return 1
    size = om.inspect_app(rep, out)
    result = {"size": size, "bundle": bundle_check(rep, out)}
    expect = expectations()
    json.dump(expect, open(os.path.join(out, "expectations.json"), "w"), indent=2, ensure_ascii=False)
    rep.say(f"expectations: {json.dumps(expect, ensure_ascii=False)[:600]}…")
    if "--skip-offline" not in sys.argv:
        result["offline"] = offline_pass(rep, out, expect, keep)
    if "--skip-layout" not in sys.argv:
        layout_pass(rep, out, expect, keep)
    if "--skip-update" not in sys.argv:
        om.update_pass(rep, out, commit, keep)
    json.dump(result, open(os.path.join(out, "result.json"), "w"), indent=2, ensure_ascii=False, default=str)
    failed = [c for c in rep.checks if not c["ok"]]
    rep.say(f"\nphoto_route_tests: {'PASS' if not failed else 'FAIL'}  {len(rep.checks) - len(failed)} pass / "
            f"{len(failed)} fail / 0 skip")
    for c in failed:
        rep.say(f"  FAIL [{c['group']}] {c['name']}  {c.get('detail', '')}")
    rep.save()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
