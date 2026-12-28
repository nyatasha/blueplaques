#!/usr/bin/env python3
"""
Is there a street map under the plaques on this screenshot, or only dots on grey?

    python3 tests/ios/basemap_check.py shot.png [--box x0,y0,x1,y1] [--text "Tite Street"]
                                      [--water] [--park] [--labels N] [--json out.json]

The original failure (Session 6 build on the owner's iPhone) was plaque dots on
the plain #E8EAE6 map background: a test that only finds markers, the map
container or the attribution passes on that screen. This check looks at the
pixels and text inside `--box` (fractions of the image; default: the band of
the map screen that no control covers) and passes only when it finds what a
drawn street map has and a bare background cannot:

  bare     ≤ 25 % of pixels within ±3 of the plain map background #E8EAE6
           (the style's land is #EEECE6, deliberately outside that tolerance)
  street   ≥ 2 % of pixels within ±10 of the style's street white (#FFFFFF)
  colours  ≥ 24 distinct colours (4 bits per channel)
  labels   ≥ N lines of map text read by OCR (Vision; default N = 1), letters
           required, so cluster counts do not count
  --water  ≥ 0.3 % within ±16 of the style's water (#A7C8E4)   (views with the Thames)
  --park   ≥ 0.3 % within ±12 of a park green (#D9E8D0, #C3E0B5)
  --text   that text read by OCR inside the box (a street name ON the map,
           not the address printed in the sheet, which lies outside the box)

Colours come from js/basemap-style.js. Exit 0 = street map present (PASS),
1 = not (FAIL). The OCR helper is tests/ios/ocr.swift, compiled to build/ocr.
"""

import json
import os
import subprocess
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
OCR = os.path.join(ROOT, "build", "ocr")
DEFAULT_BOX = (0.04, 0.25, 0.80, 0.72)

WATER = [(167, 200, 228)]
STREET = [(255, 255, 255)]
PARK = [(217, 232, 208), (195, 224, 181)]
BARE = [(232, 234, 230)]          # #E8EAE6: the map background with nothing drawn on it


def ocr(path):
    if not os.path.exists(OCR):
        subprocess.run(["swiftc", "-O", os.path.join(HERE, "ocr.swift"), "-o", OCR], check=True)
    out = subprocess.run([OCR, path], capture_output=True, text=True, check=True).stdout
    return json.loads(out.strip().splitlines()[-1])


def near(px, refs, tol):
    return any(abs(px[0] - r) <= tol and abs(px[1] - g) <= tol and abs(px[2] - b) <= tol for r, g, b in refs)


def analyse(path, box=DEFAULT_BOX, step=3):
    img = Image.open(path).convert("RGB")
    w, h = img.size
    x0, y0, x1, y1 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
    px = img.load()
    n = water = street = park = bare = 0
    colours = set()
    for y in range(y0, y1, step):
        for x in range(x0, x1, step):
            p = px[x, y]
            n += 1
            colours.add((p[0] >> 4, p[1] >> 4, p[2] >> 4))
            if near(p, BARE, 3):
                bare += 1
            elif near(p, STREET, 10):
                street += 1
            elif near(p, WATER, 16):
                water += 1
            elif near(p, PARK, 8):
                park += 1
    text = ocr(path)
    # Map text: inside the box, at least 3 characters, not a bare number (cluster counts).
    lines = [l for l in text["lines"]
             if x0 <= l["x"] + l["w"] / 2 <= x1 and y0 <= l["y"] + l["h"] / 2 <= y1
             and len(l["text"].strip()) >= 3 and any(c.isalpha() for c in l["text"])]
    pct = lambda v: round(100 * v / n, 2) if n else 0
    return {"image": os.path.relpath(path, ROOT) if path.startswith(ROOT) else path, "size": [w, h],
            "box_px": [x0, y0, x1, y1], "bare_background_pct": pct(bare), "street_pct": pct(street), "water_pct": pct(water), "park_pct": pct(park),
            "colours": len(colours), "map_text": [l["text"] for l in lines],
            "all_text": [l["text"] for l in text["lines"]]}


def verdict(a, want_text=None, water=False, park=False, labels=1):
    reasons = []
    if a["bare_background_pct"] > 25:
        reasons.append(f"bare #E8EAE6 background {a['bare_background_pct']}% > 25% (nothing drawn)")
    if a["street_pct"] < 2:
        reasons.append(f"street {a['street_pct']}% < 2%")
    if a["colours"] < 24:
        reasons.append(f"colours {a['colours']} < 24")
    if len(a["map_text"]) < labels:
        reasons.append(f"map labels {len(a['map_text'])} < {labels}")
    if water and a["water_pct"] < 0.3:
        reasons.append(f"water {a['water_pct']}% < 0.3%")
    if park and a["park_pct"] < 0.3:
        reasons.append(f"park {a['park_pct']}% < 0.3%")
    if want_text and not any(want_text.lower() in t.lower() for t in a["map_text"]):
        reasons.append(f"\"{want_text}\" not read on the map (map text: {a['map_text'][:12]})")
    return not reasons, reasons


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opt = lambda k: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else None
    box = tuple(float(v) for v in opt("--box").split(",")) if opt("--box") else DEFAULT_BOX
    a = analyse(os.path.abspath(args[0]), box)
    ok, reasons = verdict(a, opt("--text"), "--water" in sys.argv, "--park" in sys.argv, int(opt("--labels") or 1))
    a.update({"pass": ok, "reasons": reasons})
    if opt("--json"):
        json.dump(a, open(opt("--json"), "w"), indent=2, ensure_ascii=False)
    print(f"basemap_check {'PASS' if ok else 'FAIL'} {a['image']}: bare {a['bare_background_pct']}% street {a['street_pct']}% water {a['water_pct']}% "
          f"park {a['park_pct']}% colours {a['colours']} map-text {a['map_text'][:8]}"
          + (f"  — {'; '.join(reasons)}" if reasons else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
