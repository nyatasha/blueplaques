#!/usr/bin/env python3
"""
Network audit — every request the app makes, per surface.

Drives the real app in headless Chrome through Map, Walks, Quest, My London
and Near you, records every network request through the DevTools Network
domain, and writes:

    <out>/requests.json   every request: phase, url, type, status, mime,
                          cache headers, initiator, failure reason
    <out>/summary.md      per-phase host table and a third-party inventory

Usage:
    python3 tests/ios/audit_requests.py http://localhost:8123/ <out-dir>
    python3 tests/ios/audit_requests.py https://nyatasha.github.io/blueplaques/ <out-dir> [--read-only]

Nothing is blocked. On localhost GoatCounter's own script declines to send
(the app only opts in with `?gc=local`). Against production every phase sends
its normal analytics events, so `--read-only` skips the one step that would
record a fake collection (the My London collect) and the Near-you phase.

Query parameters whose names look like credentials are redacted in every
output, so a key added to a URL later cannot leak into an audit file.
"""

import json
import os
import re
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from cdp import Chrome  # noqa: E402  (tests/cdp.py)

SECRET_PARAM = re.compile(r"(key|token|secret|signature|sig|auth|access)", re.I)

# One real plaque and one real walk, shared with tests/ios/baseline.test.mjs.
PLAQUE_ID = "41802"            # Freddie Mercury, 22 Gladstone Avenue, Feltham (Iconic, fame 3)
WALK_SLUG = "chelsea-riverside"


def redact(url):
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    q = [(k, "REDACTED" if SECRET_PARAM.search(k) else v)
         for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(q, safe="{}/,")))


class _Done(Exception):
    pass


class Recorder(Chrome):
    """Chrome whose `call()` keeps the events it reads past instead of dropping them."""

    def __init__(self, *a, **kw):
        self.events = []
        super().__init__(*a, **kw)

    def call(self, method, params=None, timeout=90):
        self.msg_id += 1
        mid = self.msg_id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                msg["_recv"] = time.time()
                self.events.append(msg)
        raise TimeoutError(method)


def run(base, out_dir, read_only=False):
    os.makedirs(out_dir, exist_ok=True)
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(base))
    b = Recorder(width=390, height=844)
    phases = []           # (name, start wall time)
    notes = {}

    def phase(name):
        b.call("Runtime.evaluate", {"expression": "0"})     # drain pending events
        phases.append((name, time.time()))

    def settle(seconds=2.5):
        time.sleep(seconds)
        b.call("Runtime.evaluate", {"expression": "0"})

    try:
        b.set_viewport(390, 844, mobile=True, scale=3)
        b.call("Network.enable", {"maxTotalBufferSize": 50_000_000})
        b.call("Network.setCacheDisabled", {"cacheDisabled": True})

        phase("map:boot")
        b.navigate(base)
        notes["booted"] = b.wait_for("!!window.__lu && document.getElementById('boot').hidden", 90)
        notes["tiles_at_boot"] = b.wait_for(
            "document.querySelectorAll('.leaflet-tile-loaded').length > 8", 40)
        notes["markers"] = b.evaluate("__lu.state.plaques.length", False)
        settle(3)

        phase("map:zoom-17-over-native")
        b.evaluate(f"(() => {{ const p = __lu.state.byId.get('{PLAQUE_ID}');"
                   f" __lu.map().setView([p.lat, p.lng], 17, {{animate:false}}); }})()", False)
        settle(4)

        phase("map:plaque-sheet")
        b.evaluate(f"__lu.open('{PLAQUE_ID}')", False)
        notes["sheet_title"] = b.evaluate(
            "new Promise(r => setTimeout(() => r((document.querySelector('#sheet-plaque h2, .pq-title')"
            " || {}).textContent || ''), 1500))")
        b.evaluate("document.querySelector('#sheet-plaque [data-act=expand], .sheet-grip')?.click()", False)
        settle(4)

        phase("walks")
        b.evaluate("document.querySelector('.tab[data-tab=walks]').click()", False)
        settle(1.5)
        b.evaluate(f"document.querySelector('[data-act=open-walk][data-walk={WALK_SLUG}]')?.click()", False)
        settle(1.5)
        b.evaluate("document.querySelector('#screen-walks [data-act=start], [data-act=start]')?.click()", False)
        settle(4)

        phase("quest")
        b.evaluate("document.querySelector('.tab[data-tab=quest]').click()", False)
        settle(2)

        phase("mylondon")
        if not read_only:
            b.evaluate(f"__lu.collect('{PLAQUE_ID}', false)", False)
        b.evaluate("document.querySelector('.tab[data-tab=mylondon]').click()", False)
        settle(3)

        phase("near-you")
        if read_only:
            phase("end")
            notes["read_only"] = True
            raise _Done
        p = b.evaluate(f"(() => {{ const p = __lu.state.byId.get('{PLAQUE_ID}');"
                       " return [p.lat, p.lng]; })()", False)
        b.grant_geolocation(origin, p[0] + 0.0004, p[1], 15)
        b.evaluate("document.querySelector('.tab[data-tab=map]').click()", False)
        b.evaluate("document.getElementById('locate').click()", False)
        notes["nearby_button"] = b.wait_for("!document.getElementById('nearby').hidden", 20)
        b.evaluate("document.getElementById('nearby').click()", False)
        settle(2)
        b.evaluate("document.getElementById('nearby-close')?.click();"
                   "document.getElementById('find-next')?.click()", False)
        settle(5)

        phase("end")
        settle(1)
        notes["console_events"] = b.evaluate("__lu.events().map(e => e.path)", False)
    except _Done:
        pass
    finally:
        b.close()

    # ── Fold events into one row per request ───────────────────────────────
    reqs = {}
    for ev in b.events:
        m, p = ev["method"], ev.get("params", {})
        rid = p.get("requestId")
        if m == "Network.requestWillBeSent":
            when = p.get("wallTime") or ev["_recv"]
            name = next((n for n, t in reversed(phases) if t <= when), phases[0][0])
            init = p.get("initiator", {})
            stack = (init.get("stack") or {}).get("callFrames") or []
            reqs[rid] = {
                "phase": name,
                "url": redact(p["request"]["url"]),
                "method": p["request"]["method"],
                "type": p.get("type"),
                "initiator": init.get("url") or (stack[0]["url"] if stack else init.get("type")),
            }
        elif m == "Network.responseReceived" and rid in reqs:
            r = p["response"]
            h = {k.lower(): v for k, v in r.get("headers", {}).items()}
            reqs[rid].update({
                "status": r.get("status"),
                "mime": r.get("mimeType"),
                "cache_control": h.get("cache-control"),
                "access_control_allow_origin": h.get("access-control-allow-origin"),
                "remote": r.get("remoteIPAddress"),
            })
        elif m == "Network.loadingFailed" and rid in reqs:
            reqs[rid]["failure"] = (f"blocked:{p['blockedReason']}" if p.get("blockedReason")
                                    else p.get("errorText"))

    rows = [r for r in reqs.values() if not r["url"].startswith("data:")]
    with open(os.path.join(out_dir, "requests.json"), "w") as f:
        json.dump({"base": base, "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "notes": notes, "requests": rows}, f, indent=1)

    # ── Human summary ──────────────────────────────────────────────────────
    host = lambda u: urllib.parse.urlsplit(u).netloc
    first_party = host(base)
    lines = [f"# Network audit — {base}", "",
             f"Captured {time.strftime('%Y-%m-%d %H:%M %Z')} · headless Chrome · 390×844 @3x · cache disabled",
             f"Read-only (no collect, no Near you): {read_only}", "",
             "## Notes", "", "```", json.dumps(notes, indent=1), "```", "",
             "## Requests by phase and host", "",
             "| Phase | Host | Requests | Statuses | Types |", "|---|---|---|---|---|"]
    by = {}
    for r in rows:
        k = (r["phase"], host(r["url"]))
        e = by.setdefault(k, {"n": 0, "status": set(), "type": set()})
        e["n"] += 1
        e["status"].add(str(r.get("status") or r.get("failure")))
        e["type"].add(str(r.get("type")))
    order = [n for n, _ in phases]
    for (ph, h), e in sorted(by.items(), key=lambda kv: (order.index(kv[0][0]), kv[0][1])):
        lines.append(f"| {ph} | {h}{' (first party)' if h == first_party else ''} | {e['n']} | "
                     f"{', '.join(sorted(e['status']))} | {', '.join(sorted(e['type']))} |")
    lines += ["", "## Third-party URL patterns", "",
              "| Host | Example URL (redacted) | Count | Cache-Control |", "|---|---|---|---|"]
    tp = {}
    for r in rows:
        h = host(r["url"])
        if h == first_party:
            continue
        e = tp.setdefault(h, {"n": 0, "ex": r["url"], "cc": r.get("cache_control")})
        e["n"] += 1
    for h, e in sorted(tp.items(), key=lambda kv: -kv[1]["n"]):
        lines.append(f"| {h} | `{e['ex'][:140]}` | {e['n']} | {e['cc']} |")
    with open(os.path.join(out_dir, "summary.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if notes.get("booted") else 1


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(run(args[0], args[1], read_only="--read-only" in sys.argv))
