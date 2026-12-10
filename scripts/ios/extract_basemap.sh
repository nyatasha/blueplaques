#!/usr/bin/env bash
#
# The iOS app's offline London map: reproduce it, or check the copy you have.
#
#   scripts/ios/extract_basemap.sh                # reproduce the locked file (scripts/ios/basemap.lock.json)
#   scripts/ios/extract_basemap.sh --check        # only check basemap/<locked file> against the lock
#   scripts/ios/extract_basemap.sh BUILD [MAXZOOM] # cut a NEW extract from another daily build
#
# The locked file is a Greater London extract of the official Protomaps daily
# basemap build, data to zoom 14, made with `pmtiles extract` (the workflow the
# Protomaps downloads page documents). Output goes to basemap/ (gitignored).
#
# Upstream keeps "All builds for the past week" and "The latest build for each
# patch version" (docs.protomaps.com/basemaps/downloads, read 2026-12-10), so
# the locked build URL stops working about a week after its date unless it
# turns out to be the last build of its basemap version. Then:
#   1. use a kept copy of the exact file (SHA-256 in the lock), e.g. the public
#      copy the owner publishes (lock: public_copy_url), or
#   2. cut a new extract from a current build with `BUILD` (see
#      https://build-metadata.protomaps.dev/builds.json for the list), check it
#      with scripts/ios/basemap_coverage.py and update the lock and the rights
#      record. The bytes will differ (newer OpenStreetMap data).
#
# Needs the pmtiles CLI: go install github.com/protomaps/go-pmtiles@v1.31.2
# (binary go-pmtiles) on PATH, or PMTILES=/path/to/binary.
# Map data © OpenStreetMap contributors, ODbL 1.0.

set -euo pipefail
cd "$(dirname "$0")/../.."
LOCK=scripts/ios/basemap.lock.json
lock() { python3 -c 'import json,sys; v=json.load(open(sys.argv[1])); [v:=v[k] for k in sys.argv[2].split(".")]; print(v)' "$LOCK" "$1"; }
sha() { shasum -a 256 "$1" | cut -c1-64; }

FILE="basemap/$(lock file)"
if [ "${1:-}" = "--check" ]; then
  [ -f "$FILE" ] || { echo "missing $FILE: run scripts/ios/extract_basemap.sh"; exit 1; }
  got=$(sha "$FILE"); want=$(lock sha256)
  [ "$got" = "$want" ] && { echo "OK $FILE sha256 $got"; exit 0; }
  echo "MISMATCH $FILE sha256 $got, lock says $want"; exit 1
fi

PMTILES="${PMTILES:-$(command -v pmtiles || command -v go-pmtiles || true)}"
[ -n "$PMTILES" ] || { echo "pmtiles CLI not found: go install github.com/protomaps/go-pmtiles@$(lock extract.tool_version), or set PMTILES="; exit 1; }
BBOX=$(lock bbox)

if [ $# -ge 1 ]; then                        # a new extract from another build
  BUILD="$1"; MAXZOOM="${2:-14}"
  OUT="basemap/london-${BUILD}-z${MAXZOOM}.pmtiles"
else                                         # reproduce the locked file
  BUILD=$(lock source.build); MAXZOOM=14; OUT="$FILE"
fi

mkdir -p basemap
"$PMTILES" extract "https://build.protomaps.com/${BUILD}.pmtiles" "$OUT" \
  --bbox="$BBOX" --maxzoom="$MAXZOOM" --download-threads=8
"$PMTILES" verify "$OUT"
echo "build ${BUILD} · maxzoom ${MAXZOOM} · bbox ${BBOX} · $(stat -f %z "$OUT" 2>/dev/null || stat -c %s "$OUT") bytes · sha256 $(sha "$OUT")"
if [ "$OUT" = "$FILE" ]; then
  [ "$(sha "$OUT")" = "$(lock sha256)" ] && echo "matches the lock" || { echo "does NOT match the lock"; exit 1; }
else
  echo "new extract: run scripts/ios/basemap_coverage.py $OUT, then update $LOCK and docs/ios-rights.md"
fi
