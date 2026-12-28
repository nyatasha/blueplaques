#!/usr/bin/env python3
"""
Does the bundled London basemap actually cover every plaque and walk stop?

    python3 scripts/ios/basemap_coverage.py basemap/london-<build>-z14.pmtiles [--data data] [--json out.json]

Reads the archive's own tile directory (PMTiles spec v3: header, root and leaf
directories; no third-party code) and checks, for every plaque in
data/plaques.geojson and every stop in data/walks.json:

  1. point coverage: the tile holding the point exists at every zoom from the
     archive's min zoom to its max zoom;
  2. view coverage: every max-zoom tile under a phone screen centred on the
     point is present, at the app's walking zoom (16, the zoom a plaque opens
     at) and at zoom 15. The data zoom is 14, so these tiles are drawn
     over-zoomed; a missing one would be a blank square in the view.
     Screen: 440 x 956 CSS px (iPhone 17 Pro Max, the largest supported
     portrait screen);
  3. the map limits the app sets (js/config.js PMTILES_BASEMAP.bounds) lie
     inside the area the archive covers at every zoom the app allows, so the
     camera cannot be dragged to an undrawn edge.

It also lists the outermost records and their distance to the archive bounds.
Exit 0 when every check passes, 1 otherwise.
"""

import gzip
import json
import math
import os
import re
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCREEN = (440, 956)


def varint(buf, pos):
    out, shift = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        out |= (b & 0x7F) << shift
        if b < 0x80:
            return out, pos
        shift += 7


def read_header(f):
    f.seek(0)
    h = f.read(127)
    if h[:7] != b"PMTiles" or h[7] != 3:
        raise SystemExit("not a PMTiles v3 archive")
    u = lambda o: struct.unpack_from("<Q", h, o)[0]
    i = lambda o: struct.unpack_from("<i", h, o)[0] / 1e7
    return {
        "root": (u(8), u(16)), "leaf": (u(40), u(48)), "data": (u(56), u(64)),
        "addressed": u(72), "entries": u(80), "contents": u(88),
        "internal_compression": h[97], "min_zoom": h[100], "max_zoom": h[101],
        "bounds": (i(102), i(106), i(110), i(114)),
    }


def decode_dir(raw, compression):
    if compression == 2:
        raw = gzip.decompress(raw)
    elif compression != 1:
        raise SystemExit(f"internal compression {compression} not supported")
    n, p = varint(raw, 0)
    ids, runs, lens, offs = [], [], [], []
    last = 0
    for _ in range(n):
        d, p = varint(raw, p)
        last += d
        ids.append(last)
    for _ in range(n):
        v, p = varint(raw, p)
        runs.append(v)
    for _ in range(n):
        v, p = varint(raw, p)
        lens.append(v)
    for k in range(n):
        v, p = varint(raw, p)
        offs.append(offs[k - 1] + lens[k - 1] if v == 0 and k > 0 else v - 1)
    return list(zip(ids, runs, offs, lens))


def all_tile_ids(path):
    """Every addressed tile id in the archive (run lengths expanded)."""
    with open(path, "rb") as f:
        h = read_header(f)
        out = set()

        def walk(offset, length):
            f.seek(offset)
            for tid, run, off, ln in decode_dir(f.read(length), h["internal_compression"]):
                if run == 0:
                    walk(h["leaf"][0] + off, ln)
                else:
                    out.update(range(tid, tid + run))
        walk(*h["root"])
    return h, out


def zxy_to_id(z, x, y):
    acc = ((1 << (2 * z)) - 1) // 3
    n = 1 << z
    d, s = 0, n // 2
    while s > 0:
        rx = 1 if x & s else 0
        ry = 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        s //= 2
    return acc + d


def world_px(lng, lat, z):
    """Web Mercator pixel position at zoom z (256 px tiles)."""
    scale = 256 * (1 << z)
    x = (lng + 180) / 360 * scale
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * scale
    return x, y


def tile_of(lng, lat, z):
    x, y = world_px(lng, lat, z)
    return int(x // 256), int(y // 256)


def view_tiles(lng, lat, view_zoom, data_zoom):
    """Data-zoom tiles under a SCREEN-sized view centred on (lng, lat)."""
    cx, cy = world_px(lng, lat, view_zoom)
    f = 2 ** (view_zoom - data_zoom)
    x0, x1 = (cx - SCREEN[0] / 2) / f / 256, (cx + SCREEN[0] / 2) / f / 256
    y0, y1 = (cy - SCREEN[1] / 2) / f / 256, (cy + SCREEN[1] / 2) / f / 256
    return [(data_zoom, x, y) for x in range(int(x0), int(x1) + 1) for y in range(int(y0), int(y1) + 1)]


def metres(a_lng, a_lat, b_lng, b_lat):
    r = 6371008.8
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    h = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b_lng - a_lng) / 2) ** 2)
    return 2 * r * math.asin(min(1, math.sqrt(h)))


def app_limits():
    """bounds and minZoom from PMTILES_BASEMAP in js/config.js."""
    src = open(os.path.join(ROOT, "js", "config.js"), encoding="utf-8").read()
    block = re.search(r"export const PMTILES_BASEMAP = \{(.*?)\n\};", src, re.S).group(1)
    b = re.search(r"bounds:\s*\[\[([-\d.]+),\s*([-\d.]+)\],\s*\[([-\d.]+),\s*([-\d.]+)\]\]", block)
    mz = re.search(r"minZoom:\s*(\d+)", block)
    if not b or not mz:
        return None
    s, w, n, e = map(float, b.groups())
    return {"south": s, "west": w, "north": n, "east": e, "minZoom": int(mz.group(1))}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    path = args[0]
    data = os.path.join(ROOT, "data")
    if "--data" in sys.argv:
        data = sys.argv[sys.argv.index("--data") + 1]
    out_json = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None

    h, ids = all_tile_ids(path)
    zmin, zmax = h["min_zoom"], h["max_zoom"]
    w, s, e, n = h["bounds"]
    print(f"archive {os.path.basename(path)}: {len(ids)} tiles (header says {h['addressed']}), "
          f"z{zmin}–{zmax}, bounds W {w} S {s} E {e} N {n}")
    per_zoom = {}
    for z in range(zmin, zmax + 1):
        lo, hi = zxy_to_id(z, 0, 0), ((1 << (2 * (z + 1))) - 1) // 3
        per_zoom[z] = sum(1 for t in ids if lo <= t < hi)
    print("tiles per zoom: " + ", ".join(f"z{z} {c}" for z, c in per_zoom.items()))

    feats = json.load(open(os.path.join(data, "plaques.geojson"), encoding="utf-8"))["features"]
    walks = json.load(open(os.path.join(data, "walks.json"), encoding="utf-8"))["walks"]
    by_id = {str(f["properties"]["id"]): f for f in feats}
    points = [("plaque", str(f["properties"]["id"]), f["properties"]["title"], *f["geometry"]["coordinates"])
              for f in feats]
    for wk in walks:
        for st in wk["stops"]:
            f = by_id.get(str(st["id"]))
            if f:
                points.append((f"walk:{wk['slug']}", str(st["id"]), f["properties"]["title"],
                               *f["geometry"]["coordinates"]))

    problems = []
    for kind, pid, title, lng, lat in points:
        for z in range(zmin, zmax + 1):
            if zxy_to_id(z, *tile_of(lng, lat, z)) not in ids:
                problems.append(f"{kind} {pid} {title}: no z{z} tile at its position")
        for vz in (15, 16):
            missing = [t for t in view_tiles(lng, lat, vz, zmax) if zxy_to_id(*t) not in ids]
            if missing:
                problems.append(f"{kind} {pid} {title}: z{vz} view needs {len(missing)} absent z{zmax} tile(s) {missing[:3]}")

    plaques = [p for p in points if p[0] == "plaque"]
    edge = {
        "west": min(plaques, key=lambda p: p[3]), "east": max(plaques, key=lambda p: p[3]),
        "south": min(plaques, key=lambda p: p[4]), "north": max(plaques, key=lambda p: p[4]),
    }
    outer = {}
    for side, p in edge.items():
        lng, lat = p[3], p[4]
        gap = {"west": metres(lng, lat, w, lat), "east": metres(lng, lat, e, lat),
               "south": metres(lng, lat, lng, s), "north": metres(lng, lat, lng, n)}[side]
        outer[side] = {"id": p[1], "title": p[2], "lng": lng, "lat": lat, "to_archive_edge_m": round(gap)}
        print(f"outermost {side:5}: {p[1]} {p[2]} ({lat:.5f}, {lng:.5f}) → {gap / 1000:.1f} km inside the archive bounds")

    limits = app_limits()
    if limits:
        for z in range(limits["minZoom"], zmax + 1):
            x0, y0 = tile_of(limits["west"], limits["north"], z)
            x1, y1 = tile_of(limits["east"], limits["south"], z)
            gaps = [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1) if zxy_to_id(z, x, y) not in ids]
            if gaps:
                problems.append(f"app limits: z{z} has {len(gaps)} absent tile(s) inside the map bounds {gaps[:3]}")
        print(f"app map limits (js/config.js): {limits} — every tile inside them present at z{limits['minZoom']}–{zmax}: "
              f"{'yes' if not any(p.startswith('app limits') for p in problems) else 'NO'}")
    else:
        problems.append("PMTILES_BASEMAP bounds/minZoom not found in js/config.js")

    n_plaques = len(plaques)
    n_stops = len(points) - n_plaques
    print(f"checked {n_plaques} plaques and {n_stops} walk stops at z{zmin}–{zmax} (point) and "
          f"z15/z16 views of {SCREEN[0]}x{SCREEN[1]} px")
    for p in problems[:40]:
        print("  FAIL", p)
    print(f"basemap_coverage: {'PASS' if not problems else 'FAIL'}  {len(problems)} problem(s)")
    if out_json:
        json.dump({"archive": os.path.basename(path), "tiles": len(ids), "per_zoom": per_zoom,
                   "bounds": h["bounds"], "plaques": n_plaques, "walk_stops": n_stops,
                   "outermost": outer, "app_limits": limits, "problems": problems},
                  open(out_json, "w"), indent=2, ensure_ascii=False)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
