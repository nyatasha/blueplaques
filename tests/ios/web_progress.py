#!/usr/bin/env python3
"""
Website side of the Session 4 progress tests, in headless Chrome.

    python3 tests/ios/web_progress.py <evidence-dir>

Serves this checkout at /blueplaques/ (as GitHub Pages does) on a loopback
port chosen by the OS, then:

  A. Loads the Session 1 synthetic save (tests/ios/fixtures/progress-v1.json)
     into the website's localStorage, opens My London → "Move to another
     browser" and reads the backup link from the sheet: the website's real
     export, made through its own UI.
  B. In a clean profile: collects the fixture plaque (41802) through the
     app's collect path, opens the export link and restores it, opens it
     again and restores again, then pastes malformed text into the new
     paste field and checks nothing changes.

Writes web-reference.json: the export link and token, and `__lu.snapshot()`
after each step. The iOS runner (tests/ios/progress_tests.py) imports the
same link on the simulator and must match these snapshots.

Exit 0 when every check passes.
"""

import functools
import http.server
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from cdp import Chrome, MOCK_TILES, TILE_HOST  # noqa: E402

FIXTURE = json.load(open(os.path.join(HERE, "fixtures", "progress-v1.json")))
FIRST = "41802"
PROD = "https://nyatasha.github.io/blueplaques/"
MALFORMED = [
    ("hello", "That doesn't look like a Once Lived Here: London backup link."),
    (f"{PROD}#restore={FIXTURE['expected']['backupToken'][:-2]}",
     "This link looks incomplete or damaged. Copy the whole link again and paste it here."),
    ("lu1-", "This link looks incomplete or damaged. Copy the whole link again and paste it here."),
    (PROD, "That doesn't look like a Once Lived Here: London backup link."),
    ("lu1-zzzzzz.g0m", "None of the discoveries in this link are on this map."),
]

checks = []


def check(name, ok, detail=""):
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"  {'ok  ' if ok else 'FAIL'} {name}  {detail}", flush=True)
    return ok


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve():
    root = tempfile.mkdtemp(prefix="lu-web-")
    os.symlink(ROOT, os.path.join(root, "blueplaques"))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=root))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/blueplaques/"


SNAP = "JSON.stringify(window.__lu && __lu.snapshot ? __lu.snapshot() : null)"


def snap(c):
    return json.loads(c.evaluate(SNAP, await_promise=False) or "null")


def boot(c, url):
    c.navigate(url)
    return c.wait_for("window.__lu && document.querySelector('#boot')?.hidden === true", timeout=60)


def click(c, selector):
    return c.evaluate(f"(() => {{ const n = document.querySelector({json.dumps(selector)}); if (!n) return false; n.click(); return true; }})()",
                      await_promise=False)


def restore_from_link(c, link):
    c.navigate("about:blank")
    time.sleep(0.3)
    sep = "&" if "?" in link.split("#")[0] else "?"
    base, frag = link.split("#", 1)
    ok = boot(c, f"{base}{sep}fresh={time.time_ns()}#{frag}")
    ok = ok and c.wait_for("document.querySelector('#sheet-message')?.classList.contains('open')", timeout=20)
    text = c.evaluate("document.querySelector('#message-body')?.textContent || ''", await_promise=False)
    clicked = click(c, "#message-body [data-msg='primary']")
    c.wait_for("!document.querySelector('#sheet-message')?.classList.contains('open')", timeout=10)
    c.wait_for("document.querySelector('.toast') !== null", timeout=5)
    toast = c.evaluate("[...document.querySelectorAll('.toast')].map(t => t.textContent.replace(/\\s+/g,' ').trim()).join(' | ')",
                       await_promise=False)
    return ok and clicked, " ".join(text.split()), toast


def main():
    out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "web-progress"))
    os.makedirs(out, exist_ok=True)
    httpd, base = serve()
    print(f"web_progress  serving {ROOT} at {base}")
    ref = {"base": base, "fixture": "tests/ios/fixtures/progress-v1.json", "steps": {}}
    c = Chrome(width=390, height=844, extra_args=[f"--host-resolver-rules=MAP {TILE_HOST} ~NOTFOUND"])
    c.call("Page.addScriptToEvaluateOnNewDocument", {"source": MOCK_TILES})   # never the public tile server
    try:
        c.set_viewport(390, 844, mobile=True)
        # ── A. the website's own export of the Session 1 save ─────────────────
        boot(c, base + "index.html")
        c.evaluate(f"localStorage.setItem({json.dumps(FIXTURE['storageKey'])}, {json.dumps(json.dumps(FIXTURE['save']))})",
                   await_promise=False)
        boot(c, base + f"index.html?seed={time.time_ns()}")
        a = snap(c)
        x = FIXTURE["expected"]
        check("fixture loaded on the website: count/xp/level",
              [a["count"], a["xp"], a["level"]] == [x["count"], x["xp"], x["level"]],
              f"expected {[x['count'], x['xp'], x['level']]}, actual {[a['count'], a['xp'], a['level']]}")
        click(c, ".tab[data-tab='mylondon']")
        c.wait_for("!document.querySelector('#screen-mylondon').hidden")
        click(c, "#mylondon-body [data-seg='overview']")
        c.wait_for("!!document.querySelector('#mylondon-body [data-act=\"backup\"]')")
        click(c, "#mylondon-body [data-act='backup']")
        c.wait_for("document.querySelector('#sheet-backup')?.classList.contains('open')")
        link = c.evaluate("document.querySelector('#backup-url')?.value || ''", await_promise=False)
        c.screenshot(os.path.join(out, "web-1-export-sheet.png"))
        token = link.split("#restore=", 1)[-1]
        check("website export link read from the backup sheet", "#restore=lu1-" in link, link)
        check("export token equals the Session 1 fixture token", token == x["backupToken"],
              f"expected {x['backupToken']}, actual {token}")
        ref["export"] = {"linkAsServed": link, "token": token, "productionLink": f"{PROD}#restore={token}",
                         "note": "Same token as the live site would give; only the origin differs."}
        ref["steps"]["A_fixture"] = a

        # ── B. clean profile: first discovery, import, repeat import ──────────
        c.navigate("about:blank")
        time.sleep(0.3)
        boot(c, base + "index.html")
        c.evaluate("localStorage.clear()", await_promise=False)
        boot(c, base + f"index.html?clean={time.time_ns()}")
        check("clean website profile", snap(c)["count"] == 0)
        c.evaluate(f"__lu.collect({json.dumps(FIRST)})", await_promise=False)
        c.wait_for("__lu.progress().count === 1")
        time.sleep(0.5)
        s1 = snap(c)
        check("first discovery on the website: ids/xp/achievements/quests",
              s1["ids"] == [FIRST] and s1["xp"] == 50 and s1["achievements"] == ["first_find", "icon_spotter"]
              and s1["quests"] == ["icon_hunter"], json.dumps({k: s1[k] for k in ("ids", "xp", "achievements", "quests")}))
        c.evaluate(f"__lu.collect({json.dumps(FIRST)})", await_promise=False)
        time.sleep(0.3)
        check("duplicate collect on the website changes nothing", snap(c)["ids"] == [FIRST] and snap(c)["xp"] == 50)
        ref["steps"]["B1_first"] = s1

        ok, prompt, toast = restore_from_link(c, ref["export"]["linkAsServed"])
        s2 = snap(c)
        check("website restore from the export link", ok, f"prompt: {prompt} · toast: {toast}")
        check("after import: count/xp/level = fixture", [s2["count"], s2["xp"], s2["level"]] == [x["count"], x["xp"], x["level"]],
              f"actual {[s2['count'], s2['xp'], s2['level']]}, achievements {s2['achievements']}, quests {s2['quests']}")
        ref["steps"]["B2_import"] = s2
        ref["steps"]["B2_toast"] = toast

        ok, prompt, toast = restore_from_link(c, ref["export"]["linkAsServed"])
        s3 = snap(c)
        check("website repeat restore", ok, f"toast: {toast}")
        same = {k: s3[k] for k in ("ids", "count", "xp", "level", "achievements", "quests")} == \
               {k: s2[k] for k in ("ids", "count", "xp", "level", "achievements", "quests")}
        check("repeat import keeps totals", same and "Already up to date" in toast, f"count {s3['count']} xp {s3['xp']}")
        ref["steps"]["B3_repeat"] = s3
        ref["steps"]["B3_toast"] = toast

        # ── the paste field on the website: malformed, then the link ──────────
        click(c, "#message-body [data-msg='secondary']")
        click(c, ".tab[data-tab='mylondon']")
        c.wait_for("!document.querySelector('#screen-mylondon').hidden")
        click(c, "#mylondon-body [data-seg='overview']")
        c.wait_for("!!document.querySelector('#mylondon-body [data-act=\"backup\"]')")
        click(c, "#mylondon-body [data-act='backup']")
        c.wait_for("!!document.querySelector('#backup-paste')")
        before = json.dumps(s3, sort_keys=True)
        for text, msg in MALFORMED:
            c.evaluate(f"(() => {{ const f = document.querySelector('#backup-paste'); f.value = {json.dumps(text)}; "
                       f"document.querySelector('[data-backup=\"import\"]').click(); }})()", await_promise=False)
            time.sleep(0.2)
            shown = c.evaluate("(() => { const e = document.querySelector('#backup-paste-error'); return e && !e.hidden ? e.textContent : ''; })()",
                               await_promise=False)
            offered = c.evaluate("document.querySelector('#sheet-message')?.classList.contains('open')", await_promise=False)
            check(f"website paste refuses {text[:40]!r}", shown == msg and not offered, shown)
        check("malformed pastes leave the website profile unchanged",
              json.dumps(snap(c), sort_keys=True) == before)
        c.screenshot(os.path.join(out, "web-2-paste-refused.png"))
        c.evaluate(f"(() => {{ document.querySelector('#backup-paste').value = {json.dumps(ref['export']['productionLink'])}; "
                   "document.querySelector('[data-backup=\"import\"]').click(); })()", await_promise=False)
        c.wait_for("document.querySelector('#sheet-message')?.classList.contains('open')", timeout=10)
        prompt = " ".join((c.evaluate("document.querySelector('#message-body')?.textContent || ''", await_promise=False)).split())
        check("website paste of the production link offers 4 known finds", "Restore my 4 discoveries" in prompt, prompt)
        click(c, "#message-body [data-msg='primary']")
        time.sleep(0.5)
        s4 = snap(c)
        check("paste import on the website = link import totals",
              [s4["count"], s4["xp"], s4["achievements"]] == [s3["count"], s3["xp"], s3["achievements"]])
        ref["steps"]["B4_paste_repeat"] = s4
    finally:
        c.close()
        httpd.shutdown()

    ref["checks"] = checks
    with open(os.path.join(out, "web-reference.json"), "w") as f:
        json.dump(ref, f, indent=2, ensure_ascii=False)
    failed = [k for k in checks if not k["ok"]]
    print(f"web_progress: {'PASS' if not failed else 'FAIL'}  {len(checks) - len(failed)} pass / {len(failed)} fail / 0 skip")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
