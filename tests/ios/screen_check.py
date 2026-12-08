#!/usr/bin/env python3
"""
Does a simulator screenshot show content, or a blank screen?

    python3 tests/ios/screen_check.py shot.png      # prints "colours=N", exit 0 if content

Used by tests/ios/sim_smoke.sh. On an Intel Mac the simulator's display can
trail the web view by several seconds, so a screenshot taken as soon as the
smoke driver reports PASS can still be an unpainted white page. The script
keeps taking screenshots until this check passes and two in a row match.

Method: `sips` (built into macOS) scales the PNG to 60x130 as an uncompressed
BMP. The pixels below the status bar are quantised to 32 levels per channel
and the distinct colours counted. A blank page has 1–2; a rendered app screen
has dozens.
"""

import os
import struct
import subprocess
import sys
import tempfile

MIN_COLOURS = 8


def colours(png):
    with tempfile.TemporaryDirectory() as tmp:
        bmp = os.path.join(tmp, "s.bmp")
        subprocess.run(["sips", "-z", "130", "60", "-s", "format", "bmp", png, "--out", bmp],
                       check=True, capture_output=True)
        data = open(bmp, "rb").read()
    offset, = struct.unpack_from("<I", data, 10)
    width, height = struct.unpack_from("<ii", data, 18)
    bpp, = struct.unpack_from("<H", data, 28)
    step = bpp // 8
    row = (width * step + 3) & ~3
    rows = abs(height)
    seen = set()
    for y in range(rows):
        # BMP rows run bottom-up when height > 0; skip the top 12% (status bar).
        top_index = rows - 1 - y if height > 0 else y
        if top_index < rows * 0.12:
            continue
        base = offset + y * row
        for x in range(width):
            b, g, r = data[base + x * step: base + x * step + 3]
            seen.add((r >> 3, g >> 3, b >> 3))
    return len(seen)


if __name__ == "__main__":
    n = colours(sys.argv[1])
    print(f"colours={n}")
    sys.exit(0 if n >= MIN_COLOURS else 1)
