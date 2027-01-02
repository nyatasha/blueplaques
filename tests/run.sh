#!/usr/bin/env bash
#
# Once Lived Here: London — full test run.
#
#   bash tests/run.sh
#   BASE_PATH=/blueplaques/ bash tests/run.sh   # smoke under the GitHub Pages base path
#
# 1. Logic suite  — runs the game rules in JavaScriptCore (Safari's engine).
# 2. SEO suite    — generates the static plaque pages into a temporary
#                   directory and asserts on the HTML and the sitemap.
# 3. Analytics    — reads the event adapter and every call site and asserts
#                   the two agree, and that no path can identify anyone.
# 4. Smoke suite  — drives the real app in headless Chrome and asserts on the
#                   DOM a user would actually see.
#
# All four are dependency-free: JavaScriptCore ships with macOS, and both the
# SEO suite and the DevTools client in tests/cdp.py are plain Python 3.

set -uo pipefail
cd "$(dirname "$0")/.."

PORT="${PORT:-8123}"
# The smoke suite serves the site at this path. "/" by default; GitHub Pages
# serves it at /blueplaques/, so BASE_PATH=/blueplaques/ checks every relative
# URL resolves the way production does.
BASE_PATH="/${BASE_PATH#/}"; BASE_PATH="${BASE_PATH%/}/"
JSC="/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
status=0

echo "── logic suite ──────────────────────────────────────────────"
if [ -x "$JSC" ]; then
  ( cd tests && "$JSC" --module-file=logic.test.mjs ) || status=1
else
  echo "SKIP  JavaScriptCore not found at $JSC"
fi

echo
echo "── ios baseline suite ───────────────────────────────────────"
if [ -x "$JSC" ]; then
  baseline_out="$( cd tests && "$JSC" --module-file=ios/baseline.test.mjs 2>&1 )"
  echo "$baseline_out" | grep -E '^(BASELINE|  FAIL)|Exception|Error' || true
  echo "$baseline_out" | grep -q '^BASELINE PASS' || status=1
else
  echo "SKIP  JavaScriptCore not found at $JSC"
fi

echo
echo "── ios progress suite (durable save, paste import) ──────────"
if [ -x "$JSC" ]; then
  progress_out="$( cd tests && "$JSC" --module-file=ios/progress.test.mjs 2>&1 )"
  echo "$progress_out" | grep -E '^(PROGRESS|  FAIL)|Exception|Error' || true
  echo "$progress_out" | grep -q '^PROGRESS PASS' || status=1
else
  echo "SKIP  JavaScriptCore not found at $JSC"
fi

echo
echo "── readership, tiers, and nobody losing what they earned ────"
python3 tests/popularity.test.py || status=1
if [ -x "$JSC" ]; then
  compat_out="$( cd tests && "$JSC" --module-file=reward_compat.test.mjs 2>&1 )"
  echo "$compat_out" | grep -E '^(COMPAT|  FAIL)|Exception|Error' || true
  echo "$compat_out" | grep -q '^COMPAT PASS' || status=1
else
  echo "SKIP  JavaScriptCore not found at $JSC"
fi

echo
echo "── themed collections whose list has changed ────────────────"
python3 tests/collections.test.py || status=1

echo
echo "── walks data suite ─────────────────────────────────────────"
python3 scripts/validate_walks.py || status=1
python3 scripts/validate_walks.py --self-test || status=1
python3 tests/walks.test.py || status=1

echo
echo "── following a walk, leaving it and coming back ─────────────"
python3 tests/walk_mode.test.py || status=1

echo
echo "── life dates and catalogue corrections ─────────────────────"
python3 tests/life_dates.test.py || status=1

echo
echo "── seo suite ────────────────────────────────────────────────"
python3 tests/seo.test.py || status=1

echo
echo "── privacy, support and credits pages ───────────────────────"
python3 tests/info_pages.test.py || status=1

echo
echo "── ios photo gate (no unapproved photo can enter the app) ───"
python3 tests/ios/photo_gate.test.py || status=1

echo
echo "── public name and preserved identifiers ────────────────────"
python3 tests/branding.test.py || status=1

echo
echo "── header at every text size ────────────────────────────────"
python3 tests/header.test.py || status=1

echo
echo "── analytics suite ──────────────────────────────────────────"
python3 tests/analytics.test.py || status=1

echo
echo "── smoke suite ──────────────────────────────────────────────"
started_server=0
serve_root="."
if [ "$BASE_PATH" != "/" ]; then
  # A throwaway root holding one symlink, so the repo appears at $BASE_PATH.
  serve_root="$(mktemp -d)"
  mkdir -p "$serve_root$(dirname "${BASE_PATH%/}")"
  ln -s "$PWD" "$serve_root${BASE_PATH%/}"
fi
if ! curl -sf -o /dev/null "http://localhost:$PORT${BASE_PATH}index.html"; then
  echo "starting a server on :$PORT serving the site at $BASE_PATH"
  python3 -m http.server "$PORT" --directory "$serve_root" >/dev/null 2>&1 &
  server_pid=$!
  started_server=1
  sleep 1
fi
curl -sf -o /dev/null "http://localhost:$PORT${BASE_PATH}index.html" \
  || echo "WARNING  nothing answers at http://localhost:$PORT${BASE_PATH}index.html"

if [ -d "/Applications/Google Chrome.app" ]; then
  python3 tests/cdp.py smoke "$PORT" "$BASE_PATH" || status=1
else
  echo "SKIP  Google Chrome not installed"
fi

[ "$started_server" = 1 ] && kill "$server_pid" 2>/dev/null
[ "$serve_root" != "." ] && rm -rf "$serve_root"

echo
[ "$status" = 0 ] && echo "ALL TESTS PASSED" || echo "TESTS FAILED"
exit $status
