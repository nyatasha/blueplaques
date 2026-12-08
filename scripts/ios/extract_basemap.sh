#!/usr/bin/env bash
#
# Build the offline London basemap for the iOS app from a Protomaps daily
# planet build. Output is large and gitignored.
#
#   scripts/ios/extract_basemap.sh [BUILD] [MAXZOOM] [OUT]
#
#   BUILD    daily build key, default: the newest in builds.json (e.g. 20261208)
#   MAXZOOM  highest data zoom to keep, default 15 (the planet's maximum)
#   OUT      default basemap/london.pmtiles
#
# Needs the pmtiles CLI (go install github.com/protomaps/go-pmtiles@latest,
# binary name go-pmtiles) on PATH, or PMTILES=/path/to/binary.
# Tiles: © OpenStreetMap contributors, ODbL; a Produced Work that must credit
# OpenStreetMap wherever it is shown.

set -euo pipefail
cd "$(dirname "$0")/../.."

PMTILES="${PMTILES:-$(command -v pmtiles || command -v go-pmtiles || true)}"
[ -n "$PMTILES" ] || { echo "pmtiles CLI not found (set PMTILES=)"; exit 1; }

BUILD="${1:-$(curl -fsS https://build-metadata.protomaps.dev/builds.json \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)[-1]["key"].split(".")[0])')}"
MAXZOOM="${2:-15}"
OUT="${3:-basemap/london.pmtiles}"
# Greater London. Every plaque lies inside (-0.410,51.331)–(0.130,51.654).
BBOX="-0.5103,51.2868,0.3340,51.6919"

mkdir -p "$(dirname "$OUT")"
"$PMTILES" extract "https://build.protomaps.com/${BUILD}.pmtiles" "$OUT" \
  --bbox="$BBOX" --maxzoom="$MAXZOOM" --download-threads=8
"$PMTILES" verify "$OUT"
ls -l "$OUT"
echo "build ${BUILD} · maxzoom ${MAXZOOM} · bbox ${BBOX}"
