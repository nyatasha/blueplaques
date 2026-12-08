#!/usr/bin/env python3
"""
Run the iOS smoke driver (tests/ios/app_smoke.js) against the built web bundle
in headless Chrome, before any simulator is involved.

    python3 tests/ios/bundle_smoke.py [evidence-dir]

Builds www/ with the driver, serves it in-process (no background server) with
the same layout Capacitor uses (/blueplaques/index.html), waits for the
driver's verdict, saves a screenshot, then rebuilds the release bundle (no
driver). Exit 0 only on PASS. This is a desktop-Chrome check of the bundle and
the driver, not an iOS result.
"""

import functools
import http.server
import json
import os
import socketserver
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
from cdp import Chrome  # noqa: E402


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def build(*flags):
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ios", "build_www.py"), *flags], check=True)


def main(out):
    os.makedirs(out, exist_ok=True)
    build("--with-smoke")
    handler = functools.partial(Quiet, directory=os.path.join(ROOT, "www"))
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    browser = Chrome(width=390, height=844)
    try:
        browser.set_viewport(390, 844, mobile=True, scale=2)
        url = f"http://localhost:{port}/blueplaques/index.html"
        print(f"bundle_smoke: {url}")
        browser.navigate(url)
        if not browser.wait_for("!!window.__luSmoke", timeout=90):
            print("bundle_smoke: TIMED OUT waiting for the driver verdict")
            return 1
        result = browser.evaluate("window.__luSmoke", False)
        shot = os.path.join(out, "bundle-fixture-detail.png")
        browser.screenshot(shot)
        with open(os.path.join(out, "bundle-smoke.json"), "w") as f:
            json.dump(result, f, indent=2)
        for c in result.get("checks", []):
            print(f"  {'ok  ' if c['ok'] else 'FAIL'} {c['name']}  {c.get('detail', '')}")
        print(f"bundle_smoke: {result['verdict']} passed={result.get('passed')} failed={result.get('failed')} "
              f"id={result.get('id')} screenshot={shot}")
        return 0 if result["verdict"] == "PASS" else 1
    finally:
        browser.close()
        httpd.shutdown()
        build()   # leave the release bundle (no driver) in www/


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "bundle-smoke")))
