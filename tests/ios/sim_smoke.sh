#!/usr/bin/env bash
#
# iOS simulator smoke test for the Capacitor app.
#
#   SIM_NAME="iPhone 17" bash tests/ios/sim_smoke.sh [evidence-dir]
#
# 1. Refuses to run if Xcode/simctl is missing (exit 2 = BLOCKED) or if a web
#    dev server is listening (the app must run from its bundle alone).
# 2. Builds www/ with the smoke driver, `cap sync ios`, builds the Debug app for
#    the simulator, installs it fresh and launches it with its stdout attached.
# 3. The driver (tests/ios/app_smoke.js) types "freddie mercury" into search,
#    taps the result and asserts the detail sheet shows "Freddie Mercury" and
#    that the open plaque id is 41802. Its verdict arrives on stdout as
#    "⚡️  [log] - LU_SMOKE RESULT PASS …".
# 4. Saves a simulator screenshot of the detail screen, then puts the release
#    bundle (no driver) back into the iOS project.
#
# Exit: 0 PASS · 1 FAIL · 2 BLOCKED (tooling missing).

set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT="$PWD"
OUT="${1:-docs/ios-evidence/$(date +%F)/sim-smoke}"
mkdir -p "$OUT"
BUNDLE_ID="$(python3 -c 'import json;print(json.load(open("capacitor.config.json"))["appId"])')"
DERIVED="$ROOT/build/ios-derived"
SUMMARY="$OUT/summary.txt"
: > "$SUMMARY"
say() { echo "$*" | tee -a "$SUMMARY"; }

say "sim_smoke $(date '+%F %T %Z')  commit $(git rev-parse --short HEAD)$(git diff --quiet || echo '+dirty')"
say "bundle id: $BUNDLE_ID"

# ── 1. tooling ───────────────────────────────────────────────────────────────
if ! xcrun --find xcodebuild >/dev/null 2>&1 || ! xcrun simctl help >/dev/null 2>&1; then
  say "BLOCKED: Xcode is not installed (xcode-select -p = $(xcode-select -p 2>&1)); no xcodebuild/simctl"
  exit 2
fi
say "xcode: $(xcodebuild -version | tr '\n' ' ')"

# ── 1b. no dev server ────────────────────────────────────────────────────────
if python3 -c 'import json,sys;sys.exit(0 if "url" in json.load(open("capacitor.config.json")).get("server",{}) else 1)'; then
  say "FAIL: capacitor.config.json sets server.url (live reload); the test needs the bundled app"
  exit 1
fi
listeners="$(lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1 && $9 ~ /:(8123|8000|8080|3000|4173|5173)$/ {print $1" "$2" "$9}')"
if [ -n "$listeners" ]; then
  say "FAIL: a web dev server is listening; stop it first:"; say "$listeners"
  exit 1
fi
say "dev server: none listening on :8123 :8000 :8080 :3000 :4173 :5173; server.url unset"

# ── 2. bundle + native build ─────────────────────────────────────────────────
export NVM_DIR="$HOME/.nvm"; [ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh" >/dev/null && nvm use >/dev/null
python3 scripts/ios/build_www.py --with-smoke | tee -a "$SUMMARY" || exit 1
npx cap sync ios > "$OUT/cap-sync.log" 2>&1 || { say "FAIL: cap sync (see $OUT/cap-sync.log)"; exit 1; }

UDID_LINE="$(SIM_NAME="${SIM_NAME:-}" python3 - <<'EOF'
import json, os, subprocess
want = os.environ.get("SIM_NAME") or ""
data = json.loads(subprocess.check_output(["xcrun", "simctl", "list", "devices", "available", "-j"]))
best = None
for runtime, devs in data["devices"].items():
    if ".iOS-" not in runtime:
        continue
    ver = tuple(int(x) for x in runtime.rsplit(".iOS-", 1)[1].split("-"))
    for d in devs:
        if (want and d["name"] == want) or (not want and d["name"].startswith("iPhone")):
            if best is None or ver > best[0]:
                best = (ver, d["udid"], d["name"], ".".join(map(str, ver)))
print("" if best is None else f"{best[1]}|{best[2]}|iOS {best[3]}")
EOF
)"
if [ -z "$UDID_LINE" ]; then
  say "BLOCKED: no available iPhone simulator${SIM_NAME:+ named \"$SIM_NAME\"} (install an iOS runtime in Xcode > Settings > Components)"
  exit 2
fi
IFS='|' read -r UDID SIM RUNTIME <<< "$UDID_LINE"
say "simulator: $SIM ($RUNTIME) $UDID"

xcrun simctl boot "$UDID" 2>/dev/null || true
xcrun simctl bootstatus "$UDID" -b > /dev/null || { say "FAIL: simulator did not boot"; exit 1; }

say "building (log: $OUT/xcodebuild.log)…"
if ! xcodebuild -project ios/App/App.xcodeproj -scheme App -configuration Debug \
     -destination "platform=iOS Simulator,id=$UDID" -derivedDataPath "$DERIVED" build \
     > "$OUT/xcodebuild.log" 2>&1; then
  say "FAIL: xcodebuild (last lines below)"; tail -25 "$OUT/xcodebuild.log" | tee -a "$SUMMARY"
  exit 1
fi
APP="$DERIVED/Build/Products/Debug-iphonesimulator/App.app"
say "built: $APP ($(du -sh "$APP" | cut -f1))"

# ── 3. install fresh, launch, wait for the verdict ───────────────────────────
xcrun simctl uninstall "$UDID" "$BUNDLE_ID" 2>/dev/null || true
xcrun simctl install "$UDID" "$APP" || { say "FAIL: install"; exit 1; }
CONSOLE="$OUT/app-console.log"
xcrun simctl launch --console-pty --terminate-running-process "$UDID" "$BUNDLE_ID" > "$CONSOLE" 2>&1 &
LAUNCH_PID=$!
verdict=""
for _ in $(seq 1 240); do
  verdict="$(grep -a -o 'LU_SMOKE RESULT [A-Z]*.*' "$CONSOLE" | head -1 | tr -d '\r')"
  [ -n "$verdict" ] && break
  sleep 0.5
done

# ── 4. screenshot, then clean up ─────────────────────────────────────────────
sleep 1.5
SHOT="$OUT/sim-fixture-detail.png"
xcrun simctl io "$UDID" screenshot "$SHOT" >/dev/null 2>&1 && say "screenshot: $SHOT"
xcrun simctl terminate "$UDID" "$BUNDLE_ID" 2>/dev/null || true
kill "$LAUNCH_PID" 2>/dev/null || true

grep -a 'LU_SMOKE' "$CONSOLE" | sed 's/^.*LU_SMOKE/LU_SMOKE/' | tr -d '\r' | tee -a "$SUMMARY"
python3 scripts/ios/build_www.py >/dev/null && npx cap copy ios > /dev/null 2>&1 \
  && say "restored release bundle (no smoke driver) in ios/App/App/public"

if [ -z "$verdict" ]; then
  say "FAIL: no verdict from the app within 120 s (console: $CONSOLE)"; exit 1
fi
say "verdict: $verdict"
case "$verdict" in "LU_SMOKE RESULT PASS"*) exit 0 ;; *) exit 1 ;; esac
