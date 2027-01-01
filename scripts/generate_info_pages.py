#!/usr/bin/env python3
"""
Write the iOS app's privacy and support pages.

Both are bundled by scripts/ios/build_www.py and readable offline:
    privacy.html         support.html
Every statement describes the code as built. What the pages say about plaque
photos follows scripts/ios/photos/allowlist.json: while it is empty they do not
mention any. Change the code's data flows and this text must change with them
(tests/info_pages.test.py pins the main facts).

    python3 scripts/generate_info_pages.py            # write the website's pages, if they are switched on
    python3 scripts/generate_info_pages.py --check    # fail if the committed website pages are not as they should be

The website has no such pages: "website_pages" in scripts/info_pages.json is
false, and their wording is not in this repository. To add them, put the
approved wording in scripts/info_pages_website.py as `pages(cfg)`, returning
{"privacy/index.html": html, "support/index.html": html,
"attribution/index.html": html}, set "website_pages" to true, run this script
and link the pages from About. tests/info_pages.test.py then checks them.

The developer's public name and contact address come from scripts/info_pages.json.
While they are unset the pages carry no made-up contact: they point to the
public issue tracker, and this script and build_www.py print a warning.
"""

import html
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "scripts", "info_pages.json")
PHOTO_ALLOWLIST = os.path.join(ROOT, "scripts", "ios", "photos", "allowlist.json")
SITE = "https://nyatasha.github.io/blueplaques/"
WEBSITE_SLUGS = ("privacy", "support", "attribution")
ISSUES = "https://github.com/nyatasha/blueplaques/issues"


def config():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def missing(cfg=None):
    """Names of the owner-supplied fields still unset."""
    cfg = cfg or config()
    return [k for k in ("developer_name", "contact_email") if not cfg.get(k)]


def out(url, label):
    return f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">{label}</a>'


def contact_html(cfg):
    parts = []
    if cfg.get("contact_email"):
        mail = html.escape(cfg["contact_email"], quote=True)
        parts.append(f'<p>Email <a href="mailto:{mail}">{mail}</a>.</p>')
    parts.append(f"<p>{'You can also' if parts else 'You can'} report a problem on the project's public issue tracker, "
                 f"{out(ISSUES, 'github.com/nyatasha/blueplaques/issues')}. Anything you write there is public, so "
                 "please leave out personal details and backup links.</p>")
    return "\n".join(parts)


def who(cfg):
    name = cfg.get("developer_name")
    return (f"{html.escape(name)}, an independent developer in the United Kingdom"
            if name else "an independent developer in the United Kingdom")


# ── The iPhone app ───────────────────────────────────────────────────────────

APP_POLICY = """
<h2>In short</h2>
<p>The app collects no data about you. It has no account, no advertising, no analytics and no tracking, and it
makes no internet requests of its own. The street map is stored inside the app.</p>

<h2>Location</h2>
<p>The app asks for your location only when you tap Near you, the locate button or &ldquo;Use my location to verify
finds&rdquo;, and only while you are using it. Your position is used on your iPhone to sort plaques by distance, to
show where you are on the map and to mark a find as verified when you are within 100 metres of the plaque. The app
does not save your position and does not send it to us or to anyone else. Your saved find records only that it was
verified, and the date.</p>
<p>If you say no, search, walks and lists all still work. You can change your answer in Settings &rsaquo; Privacy
&amp; Security &rsaquo; Location Services &rsaquo; Once Lived Here. Your iPhone itself works out where you are; Apple explains
how in {apple_location}.</p>

<h2>What is saved on your iPhone</h2>
<p>Your discoveries (plaque numbers, dates and whether each was verified), your XP and achievements, the walk
you are on and its current stop, and a few app settings are saved on your iPhone only. We cannot see them. Deleting the app deletes them, and &ldquo;Reset my
progress&rdquo; in About clears them. If you back up your iPhone, for example to iCloud, Apple may include them in that
backup.</p>

<h2>Things you choose to share</h2>
<p>You can share a picture of your progress, a walk, or a backup link. Nothing is sent until you pick where it goes in
the iPhone's share sheet. A backup link holds only plaque numbers, dates and whether each find was verified; anyone who
has the link can load that collection. If you choose Save Image, iOS asks for permission to add the picture to Photos.
The app cannot see your other photos.</p>

<h2>Links that leave the app</h2>
<p>Links such as Wikipedia, Apple Maps directions, OpenPlaques and licences open in your browser or
another app when you tap them. Those services then have their own privacy policies. A directions link contains the
plaque's location, not yours.</p>

<h2>Apple</h2>
<p>Apple handles your download under its own privacy policy. If you have agreed to share analytics with app
developers in your iPhone's settings, Apple may give us crash reports and usage totals that do not identify you.</p>
"""

APP_CHILDREN = """
<h2>Children</h2>
<p>The app and the website are for a general audience, and do not knowingly collect personal information from anyone,
including children.</p>
"""

RIGHTS = """
<h2>Your rights</h2>
<p>Under UK data protection law you can ask for a copy of personal data held about you, and ask for it to be corrected
or deleted, or object to its use. We hold none from the app, and nothing from the website that we could link to you.
If you write to us, we keep your message only as long as we need it to help you. You can complain to the Information
Commissioner's Office at {ico}.</p>
"""

LINKS = {
    "apple_location": out("https://support.apple.com/en-us/102515", "Location Services &amp; Privacy"),
    "ico": out("https://ico.org.uk/make-a-complaint/", "ico.org.uk"),
}


def policy_intro(cfg):
    return (f"<p>Last updated {html.escape(cfg['updated'])}.</p>\n"
            f"<p>Once Lived Here: London is made by {who(cfg)} (&ldquo;we&rdquo; and &ldquo;us&rdquo; below).</p>")


SUPPORT = """
<h2>Common questions</h2>
<h3>Near you does not show my position</h3>
<p>Open Settings &rsaquo; Privacy &amp; Security &rsaquo; Location Services &rsaquo; Once Lived Here and choose
&ldquo;While Using the App&rdquo;. Turn on Precise Location if you want finds to be verified. The map covers Greater
London only.</p>
<h3>Why does a plaque offer only &ldquo;Mark as seen&rdquo;?</h3>
<p>A find is verified when your iPhone places you within 100 metres of the plaque. Farther away, or without location,
you can still mark it as seen.</p>
<h3>Does the app work offline?</h3>
<p>Yes. The map, plaques and walks are inside the app. Only links to other sites, such as Wikipedia and
directions in Apple Maps, need a connection.</p>
<h3>How do I move my collection to a new iPhone?</h3>
<p>In My London, tap Move to another device, copy the link and send it to yourself. On the new iPhone, open My London, choose
&ldquo;Bring a collection here&rdquo; and paste the link. Do this before you delete the app: deleting it deletes your
collection.</p>
<h3>A plaque is missing or wrong</h3>
<p>Plaque details come from a December 2025 copy of {openplaques}, so newer plaques may be missing. You can correct the
record there, and tell us so that we can fix the app.</p>
<h3>Is this an English Heritage app?</h3>
<p>No. Once Lived Here: London is an independent project and is not affiliated with or endorsed by English Heritage. For
questions about the plaque scheme itself, please contact English Heritage.</p>
""".replace("{openplaques}", out("https://openplaques.org", "OpenPlaques"))

SUPPORT_PHOTOS = """
<h3>I took one of the photos</h3>
<p>Every photo in the app is credited on its card and in Photo credits. If a credit is wrong or you want a photo taken
out, contact us and we will change it in the next update.</p>
"""


def app_photos():
    """The plaque photos approved for the app (none today)."""
    with open(PHOTO_ALLOWLIST, encoding="utf-8") as f:
        return list(json.load(f)["photos"].values())


def support_body():
    return SUPPORT + (SUPPORT_PHOTOS if app_photos() else "")


# ── Page shells ──────────────────────────────────────────────────────────────

def app_page(title, body):
    return f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title} — Once Lived Here: London</title>
<script src="js/text-size.js"></script>
<style>body{{font:1rem/1.5 -apple-system,system-ui,sans-serif;margin:0;padding:max(16px,env(safe-area-inset-top)) 16px 32px;color:#14202B;overflow-wrap:anywhere}}
h1{{font-size:1.6rem}}h2{{font-size:1.15rem;margin-top:28px}}h3{{font-size:1rem;margin:20px 0 4px}}h3+p{{margin-top:0}}
a{{color:#1456A0}}.back{{display:inline-block;padding:10px 0}}</style></head><body>
<a class="back" href="index.html">← Back to the app</a>
<h1>{title}</h1>
{body}
</body></html>
"""


def fill(text):
    for key, value in LINKS.items():
        text = text.replace("{" + key + "}", value)
    return text


def web_pages(cfg=None):
    """The website's own pages: none unless they are switched on (see the top of this file)."""
    cfg = cfg or config()
    if not cfg["website_pages"]:
        return {}
    import info_pages_website
    return info_pages_website.pages(cfg)


def app_pages(cfg=None):
    cfg = cfg or config()
    contact = "<h2>Contact</h2>\n" + contact_html(cfg)
    return {
        "privacy.html": app_page(
            "Privacy policy", policy_intro(cfg) + fill(APP_POLICY) + APP_CHILDREN + fill(RIGHTS) + contact),
        "support.html": app_page("Support", contact + support_body()),
    }


def main(argv):
    pages = web_pages()
    stale = [f"{s}/ (website pages are switched off)" for s in WEBSITE_SLUGS
             if not pages and os.path.exists(os.path.join(ROOT, s))]
    for rel, text in pages.items():
        path = os.path.join(ROOT, rel)
        if "--check" in argv:
            if not os.path.exists(path) or open(path, encoding="utf-8").read() != text:
                stale.append(rel)
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {rel}")
    if not pages:
        print("website pages are switched off (scripts/info_pages.json): nothing to write")
    for field in missing():
        print(f"WARNING scripts/info_pages.json {field} is not set: set it before publishing or submitting the app")
    if stale:
        sys.exit("stale: " + ", ".join(stale) + ("" if not pages else " (run scripts/generate_info_pages.py)"))


if __name__ == "__main__":
    main(sys.argv[1:])
