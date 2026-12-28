#!/usr/bin/env python3
"""Render the App Store icon from app-icon.svg: 1024 x 1024 PNG, sRGB, no alpha.

Usage: python3 scripts/ios/icon/render_icon.py
Needs rsvg-convert (librsvg) and Pillow. Writes the single universal icon that
ios/App/App/Assets.xcassets/AppIcon.appiconset/Contents.json names.
"""
import pathlib, subprocess, sys, tempfile
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[3]
SVG = ROOT / "scripts/ios/icon/app-icon.svg"
OUT = ROOT / "ios/App/App/Assets.xcassets/AppIcon.appiconset/AppIcon-512@2x.png"

with tempfile.TemporaryDirectory() as tmp:
    raw = pathlib.Path(tmp) / "icon.png"
    subprocess.run(["rsvg-convert", "-w", "1024", "-h", "1024", "-o", str(raw), str(SVG)], check=True)
    img = Image.open(raw).convert("RGBA")
    if img.size != (1024, 1024):
        sys.exit(f"unexpected size {img.size}")
    if img.getextrema()[3][0] < 255:
        sys.exit("artwork is not fully opaque: the App Store icon must have no transparency")
    img.convert("RGB").save(OUT, "PNG", optimize=True)
print(OUT.relative_to(ROOT))
