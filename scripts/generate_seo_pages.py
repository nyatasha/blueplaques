#!/usr/bin/env python3
"""
Generate the crawlable static layer: one page per plaque, one per category,
the client's plaque-URL map, and the sitemap.

The interactive app renders every plaque from `data/plaques.geojson` in
JavaScript, so no plaque has a URL of its own. This script gives each one a
plain HTML page at

    plaques/<slug>/index.html      →  /blueplaques/plaques/freddie-mercury-1234/

built from the same dataset, with the useful facts in the initial HTML rather
than behind a fetch. Every page links back into the app at `/?plaque=<id>`,
which the app reads on boot and opens.

Category pages live at

    categories/<slug>/index.html   →  /blueplaques/categories/writers-literature/

and list every plaque in that category, so a crawler reaching the site can walk
home → category → plaque without running any JavaScript. Plaque pages link back
up to their category and sideways to their five nearest neighbours.

Curated self-guided walks live at

    walks/<slug>/index.html        →  /blueplaques/walks/bloomsbury-writers/

with an index at walks/. Each is defined in `data/walks.json` as a name, some
prose and an ordered list of plaque ids; the stop count, distance and walking
time on the page are derived here from the coordinates, never typed. A plaque
that is a stop on a walk links up to it from its own page.

The full A–Z directory lives at

    blue-plaques/index.html        →  /blueplaques/blue-plaques/

and lists every plaque in the dataset by name (the dataset, not the whole
scheme: OpenPlaques can lag the newest English Heritage plaques), linked to its page. Search,
category and letter filtering are layered on by js/directory.js; the list
itself is complete in the initial HTML.

`data/plaque-urls.json` is written by the same run, so the app can render its
discovery lists as real links to these pages without reimplementing slugify()
in JavaScript and drifting from it.

Nothing is invented: each page carries only fields already in the dataset —
inscription, address, year erected, roles, category, source links and
coordinates. The dataset's `photo` URLs are source records only: no page embeds,
previews or describes a plaque photograph. Text is HTML-escaped and URLs are scheme-checked on the way out.

Output is committed, because GitHub Pages serves the repository as-is.

Usage:
    python3 scripts/generate_seo_pages.py            # write pages + sitemap
    python3 scripts/generate_seo_pages.py --dry-run  # report, write nothing
    python3 scripts/generate_seo_pages.py --out DIR  # write somewhere else
"""

import argparse
import collections
import html
import json
import math
import os
import re
import shutil
import sys
import unicodedata
from urllib.parse import quote, urlsplit

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
DATA = os.path.join(ROOT, "data", "plaques.geojson")
WALKS_DATA = os.path.join(ROOT, "data", "walks.json")

# The production origin and the path GitHub Pages serves this project under,
# kept as separate pieces so no URL is ever built by pasting one string that
# may end in "/" onto another that may begin with one. Everything absolute goes
# through site_path()/site_url()/site_file()/site_file_path() below; nothing
# concatenates these two by hand. Search Console discovered a plaque URL with an empty segment
# between the project prefix and `plaques/` — a doubled slash. To a crawler
# that is a separate, duplicate URL, so it has to be impossible for this
# generator to emit rather than merely absent from today's output. check_urls()
# below is the gate that keeps it that way (decision-log #42).
SITE_ORIGIN = "https://nyatasha.github.io"
SITE_PATH = "/blueplaques"
SITE_NAME = "Once Lived Here: London"
PAGES_DIR = "plaques"          # relative to the site root
CATS_DIR = "categories"        # relative to the site root
WALKS_DIR = "walks"            # relative to the site root
DIRECTORY_DIR = "blue-plaques" # relative to the site root
URL_MAP = os.path.join("data", "plaque-urls.json")
SLUG_MAX = 60                  # characters before the id suffix
NEARBY = 5                     # internal links per page
DESC_MAX = 155


def site_path(*segments):
    """Root-absolute path to a directory under the project: `/blueplaques/a/b/`.

    Segments are stripped of their own slashes before being joined on single
    ones, so a constant that carries a trailing slash and one that carries a
    leading slash can no longer meet and produce an empty path segment. Empty
    segments are dropped, so site_path() is the site root itself.

    404.html is served for arbitrary paths, so every link on it has to be
    root-absolute rather than relative; this builds those.
    """
    parts = [SITE_PATH] + list(segments)
    joined = "/".join(part for part in
                      (str(s).strip("/") for s in parts) if part)
    return f"/{joined}/" if joined else "/"


def site_file_path(*segments):
    """Root-absolute path to a file under the project, which takes no trailing
    slash: `/blueplaques/css/tokens.css`."""
    return site_path(*segments).rstrip("/")


def site_url(*segments):
    """The canonical production URL of a page, e.g. the value of its <link
    rel="canonical">. Directories keep their trailing slash."""
    return SITE_ORIGIN + site_path(*segments)


def site_file(*segments):
    """The same for a file — an image, the sitemap — which takes no trailing
    slash."""
    return site_url(*segments).rstrip("/")


SITE = site_url()              # the homepage, trailing slash included
# The project prefix without its leading slash, for the root-absolute hrefs on
# 404.html. Derived from site_path() so the two can never disagree.
PAGES_ROOT = site_path().lstrip("/")

# A walk's leg distances come from pedestrian routing and live in walks.json;
# its totals are derived from them. js/walks.js uses the same time per stop and
# js/config.js the same pace, so the app and these pages agree.
MINUTES_PER_STOP = 4
WALK_METRES_PER_MIN = 80

CATEGORY_LABELS = {
    "writers": "Writers & Literature",
    "art": "Art & Design",
    "science": "Science & Technology",
    "film-theatre": "Film & Theatre",
    "music": "Music",
    "politics": "Politics & Society",
    "architecture": "Architecture",
    "sport": "Sport",
    "other": "Other",
}

# Address tails that say nothing about where a plaque is; mirrors js/data.js.
PLACE_STOPWORDS = {"london", "greater london", "england", "uk"}


def category_slug(key):
    """`"writers"` → `"writers-literature"`.

    Derived from the canonical label rather than hard-coded, so renaming a
    category renames its URL in one place, and the URL carries the words people
    search for rather than the internal key.
    """
    return re.sub(r"[^a-z0-9]+", "-", CATEGORY_LABELS[key].lower()).strip("-")


CATEGORY_URL = {key: category_slug(key) for key in CATEGORY_LABELS}


# ── Text helpers ────────────────────────────────────────────────────────────

def esc(value):
    """Escape for both text nodes and quoted attribute values."""
    return html.escape("" if value is None else str(value), quote=True)


# Anything outside printable ASCII cannot appear in a URI at all. `%` and the
# hex digits are inside this range, so an already-encoded URL is left alone and
# nothing is ever encoded twice.
URL_MUST_ENCODE = re.compile(r"[^\x21-\x7e]")


def percent_encode(component):
    """Percent-encode the characters a URI may not carry literally.

    Photo file names in the dataset contain en-dashes and accented letters, and
    a few carry spaces. A browser guesses at those, but `og:image` and the
    JSON-LD `image`/`sameAs` values are read by crawlers that do not, so the
    URL has to leave here already valid. Reserved characters keep their meaning:
    only what is genuinely illegal is touched.
    """
    return URL_MUST_ENCODE.sub(lambda m: quote(m.group(), safe=""), component)


def clean_url(url):
    """Return a valid absolute http(s) URL, or '' for anything else.

    The dataset is public and third-party, so a `javascript:` or `data:` value
    must never reach an href, a src, or a JSON-LD node.
    """
    if not url:
        return ""
    try:
        parts = urlsplit(str(url).strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return parts._replace(path=percent_encode(parts.path),
                          query=percent_encode(parts.query),
                          fragment=percent_encode(parts.fragment)).geturl()


def safe_url(url):
    """`clean_url`, escaped for a quoted attribute value."""
    return esc(clean_url(url))


def slugify(title, plaque_id):
    """`"C. L. R. James", "485"` → `"c-l-r-james-485"`.

    Stable across builds because it depends only on the title and the id, and
    collision-free because the id is always appended.
    """
    ascii_title = (unicodedata.normalize("NFKD", str(title or ""))
                   .encode("ascii", "ignore").decode("ascii"))
    base = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")
    if len(base) > SLUG_MAX:                       # cut on a word boundary
        base = base[:SLUG_MAX].rsplit("-", 1)[0].strip("-")
    ident = re.sub(r"[^a-z0-9]+", "-", str(plaque_id).lower()).strip("-")
    return f"{base}-{ident}" if base else f"plaque-{ident}"


def locality(address):
    """"165 Railton Road, Brixton, Lambeth, SE24" → "Brixton"."""
    for part in [p.strip() for p in (address or "").split(",")[1:]]:
        if (len(part) > 2 and not re.match(r"^[A-Z]{1,2}\d", part)
                and part.lower() not in PLACE_STOPWORDS):
            return part
    return ""


def truncate(text, limit=DESC_MAX):
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:—-") + "…"


def haversine(a, b):
    r = 6371000.0
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp = p2 - p1
    dl = math.radians(b["lng"] - a["lng"])
    h = (math.sin(dp / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


# ── Dataset ─────────────────────────────────────────────────────────────────

# The scheme is called the blue plaque scheme, but a quarter of its earliest
# plaques are brown terracotta, stone, bronze, black, grey, white or green.
# Naming the collection "blue plaques" is right; calling John Keats's brown
# terracotta roundel a blue plaque is not, so a page about one plaque uses the
# colour the dataset records for it.
KNOWN_COLOURS = {"blue", "brown", "black", "stone", "grey", "bronze", "white", "green"}


def plaque_noun(p):
    """"blue plaque" / "brown plaque" — what this one plaque should be called."""
    colour = p.get("colour", "")
    return f"{colour} plaque" if colour in KNOWN_COLOURS else "plaque"


def load_plaques(path=DATA):
    with open(path, encoding="utf-8") as fh:
        geojson = json.load(fh)
    features = geojson.get("features")
    if not isinstance(features, list):
        raise SystemExit(f"{path}: not a FeatureCollection")

    plaques, seen = [], set()
    for feature in features:
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            continue
        try:
            lng, lat = float(coords[0]), float(coords[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lng)):
            continue
        props = feature.get("properties") or {}
        pid = str(props.get("id") or "").strip()
        if not pid or pid in seen:            # ids are the app's identity key
            continue
        title = (props.get("title") or "").strip()
        if not title:
            continue
        seen.add(pid)
        category = props.get("category") if props.get("category") in CATEGORY_LABELS else "other"
        plaques.append({
            "id": pid,
            "title": title,
            "inscription": (props.get("inscription") or "").strip(),
            "address": (props.get("address") or "").strip(),
            "dates": props.get("life_dates") or "",   # scripts/corrections.py
            "year": str(props.get("year") or "").strip(),
            "wikipedia": (props.get("wikipedia") or "").strip(),
            "roles": (props.get("lead_roles") or "").strip(),
            "source": (props.get("openplaques_url") or "").strip(),
            "fame": int(props.get("fame") or 0),
            "colour": (props.get("colour") or "").strip().lower(),
            "category": category,
            "category_label": props.get("category_label") or CATEGORY_LABELS[category],
            "lat": lat,
            "lng": lng,
        })

    for p in plaques:
        p["slug"] = slugify(p["title"], p["id"])
        p["locality"] = locality(p["address"])
        p["category_url"] = CATEGORY_URL[p["category"]]
    return plaques


def by_category(plaques):
    """Category key → its plaques, strongest first, in CATEGORY_LABELS order.

    Empty categories are left out: a landing page listing nothing is a page
    Google should never have been offered.
    """
    groups = {key: [] for key in CATEGORY_LABELS}
    for p in plaques:
        groups[p["category"]].append(p)
    for rows in groups.values():
        rows.sort(key=lambda p: (-p["fame"], p["title"].lower()))
    return {key: rows for key, rows in groups.items() if rows}


def nearest(plaque, plaques, count=NEARBY):
    others = ((haversine(plaque, o), o) for o in plaques if o["id"] != plaque["id"])
    return [o for _, o in sorted(others, key=lambda pair: pair[0])[:count]]


# ── Page rendering ──────────────────────────────────────────────────────────

def page_title(p):
    where = f" in {p['locality']}" if p["locality"] else " in London"
    return f"{p['title']} {plaque_noun(p)}{where} — {SITE_NAME}"


def meta_description(p):
    """Inscription first — it is the one line unique to this plaque.

    Pieces are dropped whole rather than truncated mid-clause, so a description
    never trails off in the middle of an address.
    """
    parts = []
    if p["inscription"]:
        parts.append(f"\u201c{truncate(p['inscription'], 110)}\u201d")
    if p["address"]:
        parts.append(f"{plaque_noun(p).capitalize()} at {p['address']}.")
    elif not p["inscription"]:
        parts.append(f"English Heritage {plaque_noun(p)} for {p['title']} in London.")
    if p["year"]:
        parts.append(f"Erected {p['year']}.")

    while len(parts) > 1 and len(" ".join(parts)) > DESC_MAX:
        parts.pop()
    return truncate(" ".join(parts), DESC_MAX)


def structured_data(p, url):
    """Only facts already in the dataset; no prose is synthesised here."""
    node = {
        "@context": "https://schema.org",
        "@type": "Place",
        "name": f"{p['title']} {plaque_noun(p)}",
        "url": url,
        "geo": {"@type": "GeoCoordinates",
                "latitude": round(p["lat"], 5), "longitude": round(p["lng"], 5)},
    }
    if p["inscription"]:
        node["description"] = p["inscription"]
    if p["address"]:
        node["address"] = {"@type": "PostalAddress",
                           "streetAddress": p["address"], "addressLocality": "London",
                           "addressCountry": "GB"}
    sameas = [u for u in (clean_url(p["wikipedia"]), clean_url(p["source"])) if u]
    if sameas:
        node["sameAs"] = sameas
    # </script> can never appear: the payload is escaped for the script context.
    return json.dumps(node, ensure_ascii=False, indent=2).replace("<", "\\u003c")


def rows_block(p):
    rows = []
    if p["address"]:
        rows.append(("Address", esc(p["address"])))
    if p["year"]:
        rows.append(("Erected", esc(p["year"])))
    if p["roles"]:
        rows.append(("Known for", esc(p["roles"][:1].upper() + p["roles"][1:])))
    rows.append(("Category",
                 f'<a href="../../{CATS_DIR}/{esc(p["category_url"])}/">'
                 f'{esc(p["category_label"])}</a>'))
    rows.append(("Coordinates", f"{p['lat']:.5f}, {p['lng']:.5f}"))
    body = "\n".join(
        f'        <div class="sp-row"><dt>{name}</dt><dd>{value}</dd></div>'
        for name, value in rows)
    return f'      <dl class="sp-rows">\n{body}\n      </dl>'


def links_block(p):
    links = []
    wiki, source = safe_url(p["wikipedia"]), safe_url(p["source"])
    if wiki:
        links.append(f'<a class="sp-link" href="{wiki}" rel="noopener nofollow" '
                     f'target="_blank">Wikipedia</a>')
    if source:
        links.append(f'<a class="sp-link" href="{source}" rel="noopener nofollow" '
                     f'target="_blank">OpenPlaques record</a>')
    maps = ("https://www.google.com/maps/search/?api=1&query="
            f"{p['lat']:.5f},{p['lng']:.5f}")
    links.append(f'<a class="sp-link" href="{esc(maps)}" rel="noopener" '
                 f'target="_blank">Directions</a>')
    return ('      <nav class="sp-links" aria-label="Sources">\n        '
            + "\n        ".join(links) + "\n      </nav>")


def category_block(p, siblings):
    """A link up to the category page, with the size of the set behind it."""
    count = f"{siblings:,} plaques" if siblings != 1 else "1 plaque"
    return ('      <section class="sp-more">\n'
            f'        <h2>More in {esc(p["category_label"])}</h2>\n'
            f'        <p><a href="../../{CATS_DIR}/{esc(p["category_url"])}/">'
            f'Browse all {count} in {esc(p["category_label"])}</a>, or the '
            f'<a href="../../{DIRECTORY_DIR}/">full list of London blue plaques</a>.</p>\n'
            '      </section>\n')


def nearby_block(p, neighbours):
    if not neighbours:
        return ""
    items = []
    for n in neighbours:
        metres = round(haversine(p, n))
        distance = f"{metres} m" if metres < 950 else f"{metres / 1000:.1f} km"
        meta = " · ".join(filter(None, [n["locality"], distance]))
        items.append(
            f'          <li><a href="../{esc(n["slug"])}/">{esc(n["title"])}</a>'
            f'<span class="sp-near-meta">{esc(meta)}</span></li>')
    return ('      <section class="sp-near" aria-labelledby="nearby">\n'
            '        <h2 id="nearby">Plaques nearby</h2>\n'
            '        <ul>\n' + "\n".join(items) + '\n        </ul>\n'
            '      </section>\n')


def crumbs_block(p):
    """Home › Category › this plaque — the crawler's way back up the tree."""
    return ('      <nav class="sp-crumbs" aria-label="Breadcrumb">\n'
            f'        <a href="../../">{esc(SITE_NAME)}</a>\n'
            f'        <span aria-hidden="true">›</span>\n'
            f'        <a href="../../{CATS_DIR}/{esc(p["category_url"])}/">'
            f'{esc(p["category_label"])}</a>\n'
            '      </nav>\n')


def walks_block(walks):
    """The cross-link from a plaque up to the curated walks it is a stop on.

    Absent from the great majority of pages, which are on no walk — an empty
    "Walks" heading on 970 pages would be boilerplate, and boilerplate is what
    this generator exists not to write.
    """
    if not walks:
        return ""
    items = "\n".join(
        f'          <li><a href="../../{WALKS_DIR}/{esc(w["slug"])}/">{esc(w["name"])}</a>'
        f'<span class="sp-near-meta">{esc(walk_summary(w))}</span></li>'
        for w in walks)
    heading = "On this walk" if len(walks) == 1 else "On these walks"
    return ('      <section class="sp-walks" aria-labelledby="walks">\n'
            f'        <h2 id="walks">{heading}</h2>\n'
            '        <ul>\n' + items + '\n        </ul>\n'
            '      </section>\n')


# ── Shared page furniture ───────────────────────────────────────────────────
#
# Everything below is written identically onto every generated page, so it
# lives here rather than in four format strings that would drift apart.


def runtime_script(depth):
    """The one script these pages load — analytics and the Share button.

    `depth` is how many directories down from the site root the page sits, so
    the module resolves from `plaques/x/`, `categories/x/`, `walks/x/` and
    `walks/` alike. It is a module, so it is deferred by definition: the page
    is complete and readable before it runs, and complete without it.
    """
    return f'<script type="module" src="{"../" * depth}js/static-page.js"></script>'


def share_button(label="Share this page"):
    """Hidden until js/static-page.js reveals it.

    A Share button that does nothing is worse than no Share button, and these
    pages are deliberately readable with JavaScript off — so the markup ships
    inert and the runtime turns it on.
    """
    return (f'<button type="button" class="sp-share" data-track="share" hidden>'
            f'{esc(label)}</button>')


def breadcrumb_data(trail):
    """BreadcrumbList JSON-LD mirroring the crumbs the page already shows.

    Only ever built from the same trail the visible <nav> renders, so the
    structured data cannot claim a path the page does not offer. The last item
    is the page itself and carries no URL, which is what Google expects.
    """
    return json.dumps({
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name,
             **({"item": url} if url else {})}
            for i, (name, url) in enumerate(trail, start=1)
        ],
    }, ensure_ascii=False, indent=2).replace("<", "\\u003c")


def jsonld(payload):
    return ('<script type="application/ld+json">\n' + payload + '\n</script>')


def social_image_meta(alt):
    """`og:image` dimensions and alt text for the shared 1200×630 cover.

    Several scrapers (Slack and WhatsApp among them) render a preview faster,
    or at all, when the dimensions are declared; the alt text is what a screen
    reader announces on a shared card.
    """
    return (f'<meta property="og:image:width" content="1200">\n'
            f'<meta property="og:image:height" content="630">\n'
            f'<meta property="og:image:alt" content="{esc(alt)}">\n'
            f'<meta name="twitter:image:alt" content="{esc(alt)}">')


def render_page(p, neighbours, siblings, on_walks=()):
    url = site_url(PAGES_DIR, p["slug"])
    description = meta_description(p)
    og_image = esc(site_file("assets", "social", "og-cover.png"))
    image_alt = f"{SITE_NAME} — an interactive map of London's blue plaques"
    # The same trail the visible crumbs render, so the two cannot disagree.
    crumb_trail = [(SITE_NAME, SITE),
                   (p["category_label"], site_url(CATS_DIR, p["category_url"])),
                   (p["title"], None)]
    map_link = f"../../?plaque={quote(p['id'], safe='')}"
    badges = [f'<span class="sp-badge">{esc(p["category_label"])}</span>']
    if p["fame"] >= 3:
        badges.append('<span class="sp-badge sp-badge-gold">Iconic</span>')
    elif p["fame"] == 2:
        badges.append('<span class="sp-badge">Famous</span>')
    if p["year"]:
        badges.append(f'<span class="sp-badge">Erected {esc(p["year"])}</span>')

    inscription = (f'      <blockquote class="sp-inscription">{esc(p["inscription"])}'
                   f'</blockquote>\n' if p["inscription"] else "")
    subtitle = (f'      <p class="sp-dates">{esc(p["dates"])}</p>\n'
                if p["dates"] else "")

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#1456A0">
<title>{esc(page_title(p))}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(url)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:url" content="{esc(url)}">
<meta property="og:title" content="{esc(page_title(p))}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:image" content="{og_image}">
<meta property="og:locale" content="en_GB">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(page_title(p))}">
<meta name="twitter:description" content="{esc(description)}">
<meta name="twitter:image" content="{og_image}">
{social_image_meta(image_alt)}
<link rel="icon" href="../../assets/app-icons/icon-192.png" sizes="192x192">
<link rel="manifest" href="../../manifest.json">
<link rel="stylesheet" href="../../css/tokens.css">
<link rel="stylesheet" href="../../css/plaque-page.css">
<script type="application/ld+json">
{structured_data(p, url)}
</script>
{jsonld(breadcrumb_data(crumb_trail))}
{runtime_script(2)}
</head>
<body class="sp-body" data-page="plaque">
  <header class="sp-header">
    <a class="sp-brand" href="../../">
      <span class="sp-brand-disc" aria-hidden="true"></span>
      <span>{esc(SITE_NAME)}</span>
    </a>
  </header>

  <main class="sp-main">
    <article class="sp-card">
{crumbs_block(p)}      <p class="sp-eyebrow">London {plaque_noun(p)}</p>
      <h1>{esc(p['title'])}</h1>
{subtitle}      <p class="sp-badges">{''.join(badges)}</p>
{inscription}{rows_block(p)}

      <a class="sp-cta" href="{esc(map_link)}" data-track="to-app">View on interactive map</a>
      {share_button()}

{links_block(p)}
    </article>

{walks_block(on_walks)}{nearby_block(p, neighbours)}{category_block(p, siblings)}  </main>

  <footer class="sp-footer">
    <p>Part of <a href="../../">{esc(SITE_NAME)}</a>, an interactive map of the
       English Heritage blue plaque scheme in London.</p>
    <p>Plaque data from <a href="https://openplaques.org" rel="noopener nofollow"
       target="_blank">OpenPlaques</a> (public domain). {esc(SITE_NAME)} is an
       independent project and is not affiliated with or endorsed by English Heritage.</p>
  </footer>
</body>
</html>
"""


# ── Category pages ──────────────────────────────────────────────────────────

def year_range(rows):
    """(earliest, latest) year erected among rows that record one."""
    years = sorted(int(p["year"]) for p in rows
                   if re.fullmatch(r"\d{4}", p["year"] or ""))
    return (years[0], years[-1]) if years else (None, None)


def category_intro(label, rows, total):
    """Counted facts only — no invented history, no padding.

    Every clause here is derived from the dataset, so the page says something
    true about this collection rather than restating the title in prose.
    """
    sentences = [f"{len(rows):,} of the {total:,} English Heritage blue plaques "
                 f"on this map are classified as {label}."]
    first, last = year_range(rows)
    if first and last and first != last:
        sentences.append(f"The earliest was erected in {first}, the most recent in {last}.")
    elif first:
        sentences.append(f"They were erected in {first}.")
    # Only worth saying when the areas really are repeated: in a small category
    # every locality appears once, and "most concentrated in" would be a lie.
    counts = collections.Counter(p["locality"] for p in rows if p["locality"])
    areas = [a for a, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4]
             if n > 1]
    if len(areas) >= 3:
        sentences.append("They are most concentrated in "
                         + ", ".join(areas[:-1]) + f" and {areas[-1]}.")
    sentences.append("Every name below links to that plaque's page, with its "
                     "inscription, address and location on the map.")
    return " ".join(sentences)


def category_description(label, rows):
    names = ", ".join(p["title"] for p in rows[:6])
    return truncate(f"All {len(rows):,} London blue plaques for {label}, "
                    f"including {names}.")


def category_rows_block(rows):
    items = []
    for p in rows:
        meta = " · ".join(filter(None, [
            p["dates"],
            (p["roles"][:1].upper() + p["roles"][1:]) if p["roles"] else "",
            p["address"] or p["locality"],
            f"erected {p['year']}" if p["year"] else "",
        ]))
        items.append(
            f'      <li class="cat-item">\n'
            f'        <a href="../../{PAGES_DIR}/{esc(p["slug"])}/">{esc(p["title"])}</a>\n'
            f'        <span class="cat-meta">{esc(meta)}</span>\n'
            f'      </li>')
    return '    <ul class="cat-list">\n' + "\n".join(items) + "\n    </ul>"


def category_nav_block(current, groups):
    # The whole collection leads, because it is the one set every other
    # category is a part of.
    total = sum(len(rows) for rows in groups.values())
    links = [f'      <a href="../../{DIRECTORY_DIR}/">All plaques A–Z '
             f'<span class="cat-nav-n">{total:,}</span></a>']
    links += [f'      <a href="../{esc(CATEGORY_URL[key])}/">{esc(CATEGORY_LABELS[key])} '
              f'<span class="cat-nav-n">{len(rows):,}</span></a>'
              for key, rows in groups.items() if key != current]
    return ('    <nav class="cat-nav" aria-labelledby="other-cats">\n'
            '      <h2 id="other-cats">Other collections</h2>\n'
            + "\n".join(links) + "\n    </nav>")


def category_walks_block(walks):
    """A category page's way sideways into the walks.

    Category and walk pages were previously two disconnected halves of the
    site: nothing linked one to the other, so a crawler — or a reader — landing
    on "Music" had no route to the Mayfair walk that half of it is on. This is
    the missing edge, and it is the same four links on each category page, so
    it is framed as what it is: the site's walks, not walks *in* this category.
    """
    if not walks:
        return ""
    items = "\n".join(
        f'      <a href="../../{WALKS_DIR}/{esc(w["slug"])}/">{esc(w["name"])} '
        f'<span class="cat-nav-n">{len(w["stops"])} stops</span></a>'
        for w in walks)
    return ('    <nav class="cat-nav" aria-labelledby="walks">\n'
            '      <h2 id="walks">Or follow a self-guided walk</h2>\n'
            + items + "\n    </nav>\n")


def render_category_page(key, groups, total, walks=()):
    rows = groups[key]
    label = CATEGORY_LABELS[key]
    url = site_url(CATS_DIR, CATEGORY_URL[key])
    title = f"{label} — London blue plaques — {SITE_NAME}"
    description = category_description(label, rows)
    listing = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": f"{label} blue plaques in London",
        "url": url,
        "description": description,
        "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": SITE},
    }
    payload = json.dumps(listing, ensure_ascii=False, indent=2).replace("<", "\\u003c")

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#1456A0">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(url)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:url" content="{esc(url)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:image" content="{esc(site_file('assets', 'social', 'og-cover.png'))}">
<meta property="og:locale" content="en_GB">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc(description)}">
<meta name="twitter:image" content="{esc(site_file('assets', 'social', 'og-cover.png'))}">
{social_image_meta(f"{label} blue plaques in London on {SITE_NAME}")}
<link rel="icon" href="../../assets/app-icons/icon-192.png" sizes="192x192">
<link rel="manifest" href="../../manifest.json">
<link rel="stylesheet" href="../../css/tokens.css">
<link rel="stylesheet" href="../../css/plaque-page.css">
<script type="application/ld+json">
{payload}
</script>
{jsonld(breadcrumb_data([(SITE_NAME, SITE), (label, None)]))}
{runtime_script(2)}
</head>
<body class="sp-body" data-page="category">
  <header class="sp-header">
    <a class="sp-brand" href="../../">
      <span class="sp-brand-disc" aria-hidden="true"></span>
      <span>{esc(SITE_NAME)}</span>
    </a>
  </header>

  <main class="sp-main cat-main">
    <nav class="sp-crumbs" aria-label="Breadcrumb">
      <a href="../../">{esc(SITE_NAME)}</a>
      <span aria-hidden="true">›</span>
      <span>{esc(label)}</span>
    </nav>
    <p class="sp-eyebrow">London blue plaques</p>
    <h1>{esc(label)}</h1>
    <p class="cat-intro">{esc(category_intro(label, rows, total))}</p>
    <a class="sp-cta" href="../../?category={esc(key)}" data-track="to-app">Explore
       {esc(label)} on the interactive map</a>
    {share_button()}

{category_rows_block(rows)}

{category_walks_block(walks)}
{category_nav_block(key, groups)}
  </main>

  <footer class="sp-footer">
    <p>Part of <a href="../../">{esc(SITE_NAME)}</a>, an interactive map of the
       English Heritage blue plaque scheme in London.</p>
    <p>Plaque data from <a href="https://openplaques.org" rel="noopener nofollow"
       target="_blank">OpenPlaques</a> (public domain). {esc(SITE_NAME)} is an
       independent project and is not affiliated with or endorsed by English Heritage.</p>
  </footer>
</body>
</html>
"""


# ── Walks ───────────────────────────────────────────────────────────────────
#
# A walk is a hand-picked, ordered run of plaques that already exist in the
# dataset. `data/walks.json` holds its copy, its practical notes and its stops
# in walking order, each with the routed walking distance from the stop before.
# The totals are derived here from those legs, exactly as js/walks.js does it.


def walk_estimate(metres, stop_count):
    """Mirrors walkEstimate() in js/walks.js: rounded, because it is an estimate."""
    walking = metres / WALK_METRES_PER_MIN
    return {
        "km": max(0.5, math.floor(metres / 500 + 0.5) / 2),
        "minutes": max(5, math.floor(walking / 5 + 0.5) * 5),
        "visit_minutes": math.ceil((walking + stop_count * MINUTES_PER_STOP) / 15) * 15,
    }


def duration(minutes):
    """`45 min` / `1 hr` / `1 hr 15 min` — mirrors formatDuration()."""
    h, m = divmod(minutes, 60)
    return " ".join(filter(None, [f"{h} hr" if h else "", f"{m} min" if m or not h else ""]))


def load_walks(plaques, path=WALKS_DATA):
    """Resolve the walk definitions against the dataset.

    A walk with an unresolvable stop is a hard error rather than a short walk:
    these files are hand-edited, and a typo that silently drops a stop would
    ship a route that leaves a gap in the middle of it.
    """
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)

    by_id = {p["id"]: p for p in plaques}
    walks = []
    for definition in payload.get("walks") or []:
        slug = str(definition.get("slug") or "")
        if not re.fullmatch(r"[a-z0-9-]+", slug):
            raise SystemExit(f"walks.json: bad slug {slug!r}")
        stops = []
        for stop in definition.get("stops") or []:
            plaque = by_id.get(str(stop.get("id")))
            if plaque is None:
                raise SystemExit(f"walks.json: {slug} names unknown plaque "
                                 f"{stop.get('id')!r}")
            leg = stop.get("legMetres", 0)
            if bool(stops) != (leg > 0):
                raise SystemExit(f"walks.json: {slug} stop {stop.get('id')}: every stop but the "
                                 f"first needs legMetres")
            stops.append({"plaque": plaque, "note": (stop.get("note") or "").strip(), "leg": leg})
        if len(stops) < 2:
            raise SystemExit(f"walks.json: {slug} needs at least two stops")

        metres = sum(s["leg"] for s in stops)
        walks.append({
            "slug": slug,
            "name": definition.get("name") or slug,
            "area": definition.get("area") or "London",
            "tagline": (definition.get("tagline") or "").strip(),
            "intro": (definition.get("intro") or "").strip(),
            "shape": definition["shape"],
            "start": definition["start"],
            "finish": definition["finish"],
            "good_to_know": definition["goodToKnow"],
            "stops": stops,
            "metres": metres,
            **walk_estimate(metres, len(stops)),
        })

    slugs = [w["slug"] for w in walks]
    if len(set(slugs)) != len(slugs):
        raise SystemExit("walks.json: duplicate slug")
    return walks


# Small counts read better as words in prose. Anything larger stays a numeral.
WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
         7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def spell(n):
    return WORDS.get(n, f"{n:,}")


def walk_distance(walk):
    """`3 km` / `2.5 km` — mirrors formatWalkDistance() in js/walks.js."""
    return f"{walk['km']:g} km"


def walks_by_plaque(walks):
    """Plaque id → the walks it is a stop on, for the cross-link on its page."""
    index = collections.defaultdict(list)
    for walk in walks:
        for stop in walk["stops"]:
            index[stop["plaque"]["id"]].append(walk)
    return index


def walk_summary(walk):
    """The one line of facts that appears on every surface a walk has."""
    return (f"{len(walk['stops'])} plaques · {walk_distance(walk)} · "
            f"{walk['minutes']} min walking · Allow {duration(walk['visit_minutes'])}")


def walk_description(walk):
    return truncate(f"{walk['tagline']} A self-guided London walk past "
                    f"{len(walk['stops'])} blue plaques: about {walk_distance(walk)}, "
                    f"allow {duration(walk['visit_minutes'])}.")


def walk_practical_block(walk):
    """Start and finish in view, the rest in a <details>, as in js/walk-screen.js."""
    notes = "\n".join(f"          <dd>{esc(text)}</dd>" for text in walk["good_to_know"])
    return f"""      <details class="walk-practical">
        <summary>
          <span class="walk-ends">
            <span><b>Start</b> {esc(walk["start"]["at"])}</span>
            <span><b>Finish</b> {esc(walk["finish"]["at"])}</span>
          </span>
          <span class="walk-practical-more">Getting there and what to expect</span>
        </summary>
        <dl>
          <dt>Getting to the start</dt><dd>{esc(walk["start"]["travel"])}</dd>
          <dt>Leaving from the finish</dt><dd>{esc(walk["finish"]["travel"])}</dd>
          <dt>Route</dt><dd>{esc(walk["shape"])}: it does not return to the start.</dd>
          <dt>Good to know</dt>
{notes}
        </dl>
      </details>"""


def walking_url(plaque):
    """Walking directions to one plaque, from wherever the visitor is. One stop
    at a time: a mobile browser takes three waypoints and every walk has more
    (https://developers.google.com/maps/documentation/urls/get-started, read
    2027-01-01). The same link js/geo.js builds."""
    return ("https://www.google.com/maps/dir/?api=1"
            f"&destination={plaque['lat']:.5f},{plaque['lng']:.5f}&travelmode=walking")


def walk_stops_block(walk):
    """The ordered stops, as an <ol> — each an anchor to that plaque's page."""
    items = []
    for i, stop in enumerate(walk["stops"]):
        p = stop["plaque"]
        leg = ""
        if i:
            metres = stop["leg"]
            leg = (f'<span class="walk-leg">about '
                   f'{metres} m from the last stop</span>'
                   if metres < 950 else
                   f'<span class="walk-leg">about {metres / 1000:.1f} km '
                   f'from the last stop</span>')
        meta = " · ".join(filter(None, [p["dates"], p["address"]]))
        note = (f'<p class="walk-stop-note">{esc(stop["note"])}</p>'
                if stop["note"] else "")
        items.append(
            f'        <li class="walk-stop">\n'
            + (f'          {leg}\n' if leg else "")
            + f'          <h3><a href="../../{PAGES_DIR}/{esc(p["slug"])}/">'
            + f'{esc(p["title"])}</a></h3>\n'
            + f'          <p class="walk-stop-meta">{esc(meta)}</p>\n'
            + (f'          {note}\n' if note else "")
            + f'          <p class="walk-stop-dir"><a class="sp-link" href="{esc(walking_url(p))}" rel="noopener nofollow" '
            + f'target="_blank" aria-label="Directions to {esc(p["title"])} in Google Maps">Directions</a></p>\n'
            + '        </li>')
    return ('      <ol class="walk-stops">\n' + "\n".join(items) + "\n      </ol>")


def walk_structured_data(walk, url):
    """An ItemList of the stops.

    ItemList is the schema.org type that actually describes what this page is —
    an ordered list of places — and Google reads it. Each element is the plaque
    page's own URL, so the structured data and the visible list say the same
    thing. Nothing here is asserted that the page does not show.
    """
    node = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": walk["name"],
        "description": walk_description(walk),
        "url": url,
        "numberOfItems": len(walk["stops"]),
        "itemListOrder": "https://schema.org/ItemListOrderAscending",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i,
                "name": stop["plaque"]["title"],
                "url": site_url(PAGES_DIR, stop["plaque"]["slug"]),
            }
            for i, stop in enumerate(walk["stops"], start=1)
        ],
    }
    return json.dumps(node, ensure_ascii=False, indent=2).replace("<", "\\u003c")


def walk_head(title, description, url, extra="", image_alt=""):
    """The shared <head> for the walk pages. Two levels down from the root."""
    return f"""<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#1456A0">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(url)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:url" content="{esc(url)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:image" content="{esc(site_file('assets', 'social', 'og-cover.png'))}">
<meta property="og:locale" content="en_GB">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc(description)}">
<meta name="twitter:image" content="{esc(site_file('assets', 'social', 'og-cover.png'))}">
{social_image_meta(image_alt or f"{SITE_NAME} — self-guided London blue plaque walks")}
<link rel="icon" href="../../assets/app-icons/icon-192.png" sizes="192x192">
<link rel="manifest" href="../../manifest.json">
<link rel="stylesheet" href="../../css/tokens.css">
<link rel="stylesheet" href="../../css/plaque-page.css">
{extra}"""


def walk_footer():
    return f"""  <footer class="sp-footer">
    <p>Part of <a href="../../">{esc(SITE_NAME)}</a>, an interactive map of the
       English Heritage blue plaque scheme in London.</p>
    <p>Distances and times are estimates from street-map walking routes, not measured on the
       ground. The time to allow includes about {MINUTES_PER_STOP} minutes at each plaque; museum
       visits are extra. We have not checked the routes for step-free access.</p>
    <p>Plaque data from <a href="https://openplaques.org" rel="noopener nofollow"
       target="_blank">OpenPlaques</a> (public domain). {esc(SITE_NAME)} is an
       independent project and is not affiliated with or endorsed by English Heritage.</p>
  </footer>"""


def render_walk_page(walk, others):
    url = site_url(WALKS_DIR, walk["slug"])
    title = f"{walk['name']} — a self-guided blue plaque walk — {SITE_NAME}"
    description = walk_description(walk)
    more = "\n".join(
        f'      <li><a href="../{esc(o["slug"])}/">{esc(o["name"])}</a>'
        f'<span class="sp-near-meta">{esc(o["area"])} · {esc(walk_summary(o))}</span></li>'
        for o in others)

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
{walk_head(title, description, url,
           jsonld(walk_structured_data(walk, url)) + "\n"
           + jsonld(breadcrumb_data([(SITE_NAME, SITE),
                                     ("Walks", site_url(WALKS_DIR)),
                                     (walk["name"], None)])) + "\n"
           + runtime_script(2),
           image_alt=f"{walk['name']} — a self-guided blue plaque walk in "
                     f"{walk['area']}, {len(walk['stops'])} stops")}
</head>
<body class="sp-body" data-page="walk">
  <header class="sp-header">
    <a class="sp-brand" href="../../">
      <span class="sp-brand-disc" aria-hidden="true"></span>
      <span>{esc(SITE_NAME)}</span>
    </a>
  </header>

  <main class="sp-main">
    <article class="sp-card">
      <nav class="sp-crumbs" aria-label="Breadcrumb">
        <a href="../../">{esc(SITE_NAME)}</a>
        <span aria-hidden="true">›</span>
        <a href="../">Walks</a>
      </nav>
      <p class="sp-eyebrow">{esc(walk["area"])}</p>
      <h1>{esc(walk["name"])}</h1>
      <p class="walk-tagline">{esc(walk["tagline"])}</p>
      <p class="sp-badges">
        <span class="sp-badge">{len(walk["stops"])} plaques</span>
        <span class="sp-badge">{esc(walk_distance(walk))}</span>
        <span class="sp-badge">{walk["minutes"]} min walking</span>
        <span class="sp-badge">Allow {esc(duration(walk["visit_minutes"]))}</span>
      </p>
      <p class="walk-intro">{esc(walk["intro"])}</p>
{walk_practical_block(walk)}

      <a class="sp-cta" href="../../?walk={esc(walk["slug"])}" data-track="to-app">Follow this
         walk on the map</a>
      {share_button("Share this walk")}
      <p class="walk-links">
        <a class="sp-link" href="{esc(walking_url(walk["stops"][0]["plaque"]))}" rel="noopener nofollow"
           target="_blank">Directions to the start in Google Maps</a>
      </p>
    </article>

    <section class="sp-route" aria-labelledby="route">
      <h2 id="route">The route</h2>
{walk_stops_block(walk)}
    </section>

    <section class="sp-more">
      <h2>Other walks</h2>
      <ul class="walk-others">
{more}
      </ul>
      <p><a href="../">All self-guided walks</a> · <a href="../../">Explore the whole map</a></p>
    </section>
  </main>

{walk_footer()}
</body>
</html>
"""


def render_walks_index(walks):
    url = site_url(WALKS_DIR)
    title = f"Self-guided London blue plaque walks — {SITE_NAME}"
    description = truncate(
        f"{len(walks)} curated self-guided walks past London's blue plaques — "
        + ", ".join(w["name"] for w in walks) + ".")
    cards = "\n".join(
        f'      <li class="walk-card">\n'
        f'        <h2><a href="{esc(w["slug"])}/">{esc(w["name"])}</a></h2>\n'
        f'        <p class="walk-card-area">{esc(w["area"])}</p>\n'
        f'        <p class="walk-card-tag">{esc(w["tagline"])}</p>\n'
        f'        <p class="walk-card-meta">{esc(walk_summary(w))}</p>\n'
        f'        <p class="walk-card-start">Starts near {esc(w["start"]["near"])}</p>\n'
        f'      </li>'
        for w in walks)
    listing = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": f"Self-guided blue plaque walks in London",
        "url": url,
        "description": description,
        "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": SITE},
    }
    payload = json.dumps(listing, ensure_ascii=False, indent=2).replace("<", "\\u003c")

    head = walk_head(title, description, url,
                     jsonld(payload) + "\n"
                     + jsonld(breadcrumb_data([(SITE_NAME, SITE), ("Walks", None)]))
                     + "\n" + runtime_script(1))
    # The index sits one level down, not two. The runtime script was already
    # written at the right depth, so only the stylesheet and icon hrefs move.
    head = head.replace('href="../../', 'href="../')

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
{head}
</head>
<body class="sp-body" data-page="walks-index">
  <header class="sp-header">
    <a class="sp-brand" href="../">
      <span class="sp-brand-disc" aria-hidden="true"></span>
      <span>{esc(SITE_NAME)}</span>
    </a>
  </header>

  <main class="sp-main cat-main">
    <nav class="sp-crumbs" aria-label="Breadcrumb">
      <a href="../">{esc(SITE_NAME)}</a>
      <span aria-hidden="true">›</span>
      <span>Walks</span>
    </nav>
    <p class="sp-eyebrow">London blue plaques</p>
    <h1>Self-guided walks</h1>
    <p class="cat-intro">London's blue plaques are not spread evenly: in a few
       neighbourhoods they stand within a couple of hundred metres of one another,
       close enough to string into an afternoon. These {spell(len(walks))} walks do that.
       Each one lists its stops in walking order with the distance between them, and
       every stop links to that plaque's page and its place on the map.</p>
    <a class="sp-cta" href="../" data-track="to-app">Explore the whole map</a>
    {share_button("Share these walks")}

    <ul class="walk-cards">
{cards}
    </ul>

    <nav class="cat-nav" aria-labelledby="browse">
      <h2 id="browse">Browse another way</h2>
      <a href="../{DIRECTORY_DIR}/">All plaques A–Z</a>
      <a href="../{CATS_DIR}/writers-literature/">Writers &amp; Literature</a>
      <a href="../{CATS_DIR}/music/">Music</a>
      <a href="../{CATS_DIR}/science-technology/">Science &amp; Technology</a>
      <a href="../{CATS_DIR}/art-design/">Art &amp; Design</a>
    </nav>
  </main>

{walk_footer().replace('href="../../"', 'href="../"')}
</body>
</html>
"""


def render_404(walks, groups):
    """The page GitHub Pages serves for any path that does not exist.

    Without one the site answers a mistyped or retired plaque URL with GitHub's
    own 404, which carries no branding, no way back and no links — a dead end
    for a visitor and a dead end for a crawler that followed a stale link. This
    one is a real page of the site: it says what happened and hands back the
    map, the walks and every category.

    `noindex` because a soft 404 in the index is worse than none, and it is
    deliberately absent from the sitemap.
    """
    cats = "\n".join(
        f'      <a href="{site_path(CATS_DIR, CATEGORY_URL[key])}">'
        f'{esc(CATEGORY_LABELS[key])} <span class="cat-nav-n">{len(rows):,}</span></a>'
        for key, rows in groups.items())
    walk_links = "\n".join(
        f'      <a href="{site_path(WALKS_DIR, w["slug"])}">{esc(w["name"])} '
        f'<span class="cat-nav-n">{len(w["stops"])} stops</span></a>'
        for w in walks)
    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#1456A0">
<title>Page not found — {esc(SITE_NAME)}</title>
<meta name="robots" content="noindex">
<meta name="description" content="That page is not here. Explore London's blue plaques on the map, or browse by category or walk.">
<link rel="icon" href="{site_file_path('assets', 'app-icons', 'icon-192.png')}" sizes="192x192">
<link rel="stylesheet" href="{site_file_path('css', 'tokens.css')}">
<link rel="stylesheet" href="{site_file_path('css', 'plaque-page.css')}">
</head>
<body class="sp-body">
  <header class="sp-header">
    <a class="sp-brand" href="{site_path()}">
      <span class="sp-brand-disc" aria-hidden="true"></span>
      <span>{esc(SITE_NAME)}</span>
    </a>
  </header>

  <main class="sp-main cat-main">
    <p class="sp-eyebrow">404</p>
    <h1>That page is not here</h1>
    <p class="cat-intro">The link may be old, or mistyped. Everything else is still
       here: the map, the walks and every category are below.</p>
    <a class="sp-cta" href="{site_path()}">Explore the map</a>
    <p><a href="{site_path(DIRECTORY_DIR)}">Or browse the full list of London blue plaques</a></p>

    <nav class="cat-nav" aria-labelledby="walks-404">
      <h2 id="walks-404">Self-guided walks</h2>
{walk_links}
    </nav>

    <nav class="cat-nav" aria-labelledby="cats-404">
      <h2 id="cats-404">Browse by category</h2>
{cats}
    </nav>
  </main>

  <footer class="sp-footer">
    <p>Part of <a href="{site_path()}">{esc(SITE_NAME)}</a>, an interactive map of the
       English Heritage blue plaque scheme in London.</p>
  </footer>
</body>
</html>
"""


# ── The A–Z directory ───────────────────────────────────────────────────────
#
# One page listing every plaque by name, for people (and searches) asking for
# "a list of London blue plaques" rather than a map. The whole list is in the
# initial HTML — every name an anchor to its plaque page — so it is complete
# without JavaScript. js/directory.js, imported by js/static-page.js on this
# page only, filters the rows already in the DOM; it loads no data of its own.
#
# Order is by the name as the dataset records it, which for people is first
# name first. Sorting by surname would need a rule for "de", "von", "the
# Younger" and the organisations among the titles, and a rule that is right
# most of the time is a list that is wrong in places nobody checks, so the
# page says how it is ordered and search covers surnames.

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def fold(text):
    """Lowercase ASCII for sorting and bucketing: "Émile Zola" → "emile zola"."""
    return (unicodedata.normalize("NFKD", str(text or ""))
            .encode("ascii", "ignore").decode("ascii").lower())


def directory_key(p):
    # Address breaks ties, so the two William Wilberforce plaques have a stable
    # order; the id makes it total.
    name = re.sub(r"^[^a-z0-9]+", "", fold(p["title"]))
    return (name, fold(p["address"]), p["id"])


def directory_letter(p):
    """The A–Z bucket a plaque sits under; anything else goes under "#"."""
    first = directory_key(p)[0][:1].upper()
    return first if first in LETTERS else "#"


def by_letter(plaques):
    """Letter → plaques in directory order, A–Z then "#" if anything is in it."""
    groups = collections.OrderedDict((letter, []) for letter in LETTERS + "#")
    for p in sorted(plaques, key=directory_key):
        groups[directory_letter(p)].append(p)
    if not groups["#"]:
        del groups["#"]
    return groups


def letter_id(letter):
    return "letter-" + ("other" if letter == "#" else letter.lower())


def directory_title(total):
    return f"London Blue Plaques List — {total:,} Plaques A–Z — {SITE_NAME}"


def directory_description(total):
    # "In our dataset", not "all": OpenPlaques lags the scheme, so the newest
    # English Heritage plaques may not be in it yet.
    return truncate(f"Browse {total:,} London blue plaques in our dataset, A–Z. "
                    "Search by name or street, filter by category, and find each "
                    "plaque on the map.")


def directory_item(p):
    """One compact row: name, category · address, and a link onto the map.

    `data-c` carries the category key so the client can filter without
    parsing the label. The map link's accessible name includes the plaque's
    name, so a screen reader's links list is not 1,001 identical "Show on map"s.
    It is `nofollow` because it is the homepage with a query string — the
    plaque page linked beside it is the URL that should be crawled.
    """
    meta = " · ".join(filter(None, [p["category_label"], p["address"] or p["locality"]]))
    dates = f' <span class="dir-dates">{esc(p["dates"])}</span>' if p["dates"] else ""
    return (f'        <li data-c="{esc(p["category"])}">'
            f'<a class="dir-name" href="../{PAGES_DIR}/{esc(p["slug"])}/">{esc(p["title"])}</a>'
            f'{dates}'
            f'<span class="dir-meta">{esc(meta)}</span>'
            f'<a class="dir-map" href="../?plaque={quote(p["id"], safe="")}" rel="nofollow">'
            f'Show on map<span class="sp-vh">: {esc(p["title"])}</span></a></li>')


def render_directory_page(plaques, groups, walks=()):
    total = len(plaques)
    letters = by_letter(plaques)
    url = site_url(DIRECTORY_DIR)
    title = directory_title(total)
    description = directory_description(total)
    listing = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "London blue plaques list",
        "url": url,
        "description": description,
        "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": SITE},
    }
    payload = json.dumps(listing, ensure_ascii=False, indent=2).replace("<", "\\u003c")

    az = ['      <a href="#directory" class="dir-az-all" aria-current="true">All</a>']
    for letter in LETTERS + ("#" if "#" in letters else ""):
        rows = letters.get(letter)
        az.append(f'      <a href="#{letter_id(letter)}">{esc(letter)}</a>' if rows else
                  f'      <span class="dir-az-off" aria-disabled="true">{esc(letter)}</span>')

    sections = "\n".join(
        f'    <section class="dir-letter" id="{letter_id(letter)}">\n'
        f'      <h2>{esc(letter)}</h2>\n'
        '      <ul class="dir-list">\n'
        + "\n".join(directory_item(p) for p in rows)
        + '\n      </ul>\n    </section>'
        for letter, rows in letters.items() if rows)

    options = "\n".join(
        f'          <option value="{esc(key)}">{esc(CATEGORY_LABELS[key])} ({len(rows):,})</option>'
        for key, rows in groups.items())
    cats = "\n".join(
        f'      <a href="../{CATS_DIR}/{esc(CATEGORY_URL[key])}/">{esc(CATEGORY_LABELS[key])} '
        f'<span class="cat-nav-n">{len(rows):,}</span></a>'
        for key, rows in groups.items())
    walk_line = (f'    <p class="dir-walks">Prefer a route? Follow one of the '
                 f'<a href="../{WALKS_DIR}/">self-guided blue plaque walks</a>.</p>\n'
                 if walks else "")

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#1456A0">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(url)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:url" content="{esc(url)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:image" content="{esc(site_file('assets', 'social', 'og-cover.png'))}">
<meta property="og:locale" content="en_GB">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc(description)}">
<meta name="twitter:image" content="{esc(site_file('assets', 'social', 'og-cover.png'))}">
{social_image_meta(f"An A–Z list of London blue plaques on {SITE_NAME}")}
<link rel="icon" href="../assets/app-icons/icon-192.png" sizes="192x192">
<link rel="manifest" href="../manifest.json">
<link rel="stylesheet" href="../css/tokens.css">
<link rel="stylesheet" href="../css/plaque-page.css">
{jsonld(payload)}
{jsonld(breadcrumb_data([(SITE_NAME, SITE), ("London blue plaques list", None)]))}
{runtime_script(1)}
</head>
<body class="sp-body" data-page="directory">
  <header class="sp-header">
    <a class="sp-brand" href="../">
      <span class="sp-brand-disc" aria-hidden="true"></span>
      <span>{esc(SITE_NAME)}</span>
    </a>
  </header>

  <main class="sp-main cat-main dir-main">
    <nav class="sp-crumbs" aria-label="Breadcrumb">
      <a href="../">{esc(SITE_NAME)}</a>
      <span aria-hidden="true">›</span>
      <span>London blue plaques list</span>
    </nav>
    <p class="sp-eyebrow">A–Z directory</p>
    <h1>London Blue Plaques List</h1>
    <p class="cat-intro">Explore the {total:,} London blue plaques in our dataset.
       Search by name, browse A–Z, filter by category, or open a plaque on the
       <a href="../" data-track="to-app">interactive map</a>.</p>
    <p class="dir-coverage">This directory includes every plaque in our dataset,
       which covers the English Heritage scheme. Newer plaques may be missing.</p>

    <div class="dir-tools" id="directory">
      <!-- Revealed by js/directory.js: without JavaScript there is nothing for
           these controls to drive, and the A–Z links below still work. -->
      <form class="dir-controls" role="search" hidden>
        <div class="dir-field dir-field-q">
          <label for="dir-q">Search by name or address</label>
          <input id="dir-q" type="search" autocomplete="off" autocapitalize="off"
                 spellcheck="false" enterkeyhint="search"
                 placeholder="e.g. Dickens or Doughty Street">
        </div>
        <div class="dir-field">
          <label for="dir-cat">Category</label>
          <select id="dir-cat">
          <option value="">All categories ({total:,})</option>
{options}
          </select>
        </div>
      </form>

      <nav class="dir-az" aria-label="Browse A to Z">
{chr(10).join(az)}
      </nav>
      <p class="dir-hint">Listed by the name on the plaque, so Charles Dickens is under C.
         Search finds surnames and streets too.</p>

      <div class="dir-status">
        <p class="dir-count" id="dir-count" role="status">{total:,} plaques</p>
        <button type="button" class="dir-clear" data-clear hidden>Clear filters</button>
      </div>
    </div>

    <div class="dir-empty" id="dir-empty" hidden>
      <p><strong>No plaques match.</strong> Try a surname, a street name, or fewer filters.</p>
      <button type="button" class="dir-clear" data-clear>Clear filters</button>
    </div>

{sections}

    <nav class="cat-nav" aria-labelledby="by-category">
      <h2 id="by-category">Browse by category</h2>
{cats}
    </nav>
{walk_line}    {share_button("Share this list")}
  </main>

  <footer class="sp-footer">
    <p>Part of <a href="../">{esc(SITE_NAME)}</a>, an interactive map of the
       English Heritage blue plaque scheme in London.</p>
    <p>Plaque data from <a href="https://openplaques.org" rel="noopener nofollow"
       target="_blank">OpenPlaques</a> (public domain). {esc(SITE_NAME)} is an
       independent project and is not affiliated with or endorsed by English Heritage.</p>
  </footer>
</body>
</html>
"""


def render_sitemap(plaques, groups, walks=()):
    """Homepage, the A–Z directory, the walks, every category, every plaque.

    Ordered home → directory → walk → category → plaque so the file mirrors the
    link graph. Each
    URL is the page's own canonical, and duplicates are dropped rather than
    trusted not to occur.

    No `lastmod`: nothing in the pipeline records when a plaque's facts last
    changed, and an invented date is worse than none. No `priority` or
    `changefreq` either — Google ignores both.
    """
    ordered = ([site_url(), site_url(DIRECTORY_DIR)]
               + ([site_url(WALKS_DIR)] if walks else [])
               + [site_url(WALKS_DIR, w["slug"]) for w in walks]
               + [site_url(CATS_DIR, CATEGORY_URL[key]) for key in groups]
               + [site_url(PAGES_DIR, p["slug"]) for p in plaques])
    seen, urls = set(), []
    for u in ordered:
        if u not in seen:
            seen.add(u)
            urls.append(u)
    body = "\n".join(f"  <url><loc>{esc(u)}</loc></url>" for u in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{body}\n</urlset>\n")


# ── Generated counts in index.html ──────────────────────────────────────────
# The plaque count used to be typed by hand into the meta description, the
# JSON-LD and the <noscript> block, so a dataset change quietly made all three
# wrong (decision-log #26). Each is now a region delimited by HTML comments and
# rewritten here from the dataset. The markers are comments, so index.html at
# rest is still a valid page that can be served directly.

INDEX = "index.html"

INDEX_REGIONS = {
    "count": '{n}',

    "twitter-description":
        '  <meta name="twitter:description" content="Explore {n} English Heritage '
        'blue plaques in London. Find discoveries near you and collect the stories '
        'you uncover.">',

    "noscript-intro":
        '    <p>An interactive map of {n} English Heritage blue plaques in London. '
        'JavaScript is required to view the map.</p>',
}


def jsonld_region(count, subjects):
    """The WebApplication + Dataset block. Two counts, one source of truth."""
    payload = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": SITE_NAME,
        "alternateName": "London Blue Plaques Map",
        "url": SITE,
        "description": (
            f"Interactive map of {count} English Heritage blue plaques in London. "
            "Explore by category, find blue plaques near you and collect the "
            "discoveries you make."
        ),
        "applicationCategory": "TravelApplication",
        "operatingSystem": "Any",
        "browserRequirements": "Requires JavaScript",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "GBP"},
        "about": {
            "@type": "Dataset",
            "name": "English Heritage Blue Plaques London",
            "description": (
                f"{count} English Heritage blue plaques in London with locations, "
                "inscriptions, erected dates, categories and Wikipedia links. "
                f"Subjects include {subjects} and hundreds more."
            ),
            "spatialCoverage": {"@type": "Place", "name": "London",
                                "addressCountry": "GB"},
            "license": "https://opendatacommons.org/licenses/pddl/",
            "isBasedOn": {"@type": "WebSite", "name": "OpenPlaques",
                          "url": "https://openplaques.org"},
        },
    }
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    body = "\n".join("  " + line for line in body.split("\n"))
    return ('  <script type="application/ld+json">\n'
            f"{body}\n"
            "  </script>")


# Named in the JSON-LD dataset description. Hand-picked for recognisability, not
# derived — fame ranking would reshuffle the sentence on every refresh.
JSONLD_SUBJECTS = ("Freddie Mercury, John Lennon, Charles Darwin, Florence "
                   "Nightingale, Karl Marx, Oscar Wilde, Alan Turing, Charles "
                   "Dickens, Virginia Woolf, Jimi Hendrix")


def replace_region(text, name, body):
    """Swap the content between <!--gen:name--> and <!--/gen:name-->."""
    open_tag, close_tag = f"<!--gen:{name}-->", f"<!--/gen:{name}-->"
    start, end = text.find(open_tag), text.find(close_tag)
    if start < 0 or end < 0 or end < start:
        raise SystemExit(f"index.html has no <!--gen:{name}--> region")
    inner = text[start + len(open_tag):end]
    if inner.startswith("\n"):
        # A region on its own lines: keep the newlines and whatever indentation
        # the closing marker sits at, so rewriting does not reflow the file.
        indent = inner[inner.rfind("\n") + 1:]
        body = f"\n{body}\n{indent}"
    return text[:start + len(open_tag)] + body + text[end:]


def walk_links_region(walks):
    """The About panel's list of walk pages, as real anchors."""
    items = "\n".join(
        f'          <li><a href="{WALKS_DIR}/{esc(w["slug"])}/">{esc(w["name"])}</a></li>'
        for w in walks)
    return ('        <ul class="about-walks">\n' + items + "\n        </ul>")


def noscript_walks_region(walks):
    links = ",\n      ".join(
        f'<a href="{WALKS_DIR}/{esc(w["slug"])}/">{esc(w["name"])}</a>' for w in walks)
    return ('    <p>Follow a self-guided walk:\n      ' + links
            + f'.\n      <a href="{WALKS_DIR}/">All walks</a>.</p>')


def update_index(out_root, plaques, walks=()):
    """Rewrite every generated count in index.html.

    Returns the path written, or None when the target root has no index.html —
    which is the case when the generator writes into a scratch directory under
    test. `main()` insists on it for a real build.
    """
    path = os.path.join(out_root, INDEX)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        text = fh.read()

    count = f"{len(plaques):,}"
    for name, template in INDEX_REGIONS.items():
        text = replace_region(text, name, template.format(n=count))
    text = replace_region(text, "jsonld", jsonld_region(count, JSONLD_SUBJECTS))
    if walks:
        text = replace_region(text, "walk-links", walk_links_region(walks))
        text = replace_region(text, "noscript-walks", noscript_walks_region(walks))

    check_urls(INDEX, text)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


# ── Entry point ─────────────────────────────────────────────────────────────

# An absolute URL whose path contains an empty segment, or a root-absolute
# href/src that does. `//` is legal only right after the scheme, and a
# protocol-relative href="//host/..." is not something this generator writes,
# so either shape is a bug.
ABSOLUTE_URL_RE = re.compile(r'''https?://[^\s"'<>()]+''')
ROOTED_REF_RE = re.compile(r"(?:href|src)=\"(/[^\"]*)\"")


def malformed_urls(text):
    """Every URL in `text` that carries a doubled slash in its path."""
    bad = set()
    for url in ABSOLUTE_URL_RE.findall(text):
        if "//" in url.split("://", 1)[1]:
            bad.add(url)
    bad.update(ref for ref in ROOTED_REF_RE.findall(text) if "//" in ref)
    return sorted(bad)


def check_urls(name, text):
    """Refuse to write a page or sitemap carrying a malformed URL.

    This is the build-time gate, not a cleanup pass: nothing is rewritten, the
    run fails. A silent `.replace("//", "/")` here would also eat `https://`
    and would hide whichever concatenation reintroduced the bug.
    """
    bad = malformed_urls(text)
    if bad:
        raise SystemExit(
            f"{name}: {len(bad)} malformed URL(s) with an empty path segment — "
            + ", ".join(bad[:5]) + (" …" if len(bad) > 5 else ""))
    return text


def write(path, text):
    rel = os.path.relpath(path, ROOT)
    check_urls(path if rel.startswith("..") else rel, text)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def render_url_map(plaques):
    """The id → page mapping the app uses to render its lists as real links.

    Written by the same run that writes the pages, so the hrefs in the app can
    never point at a slug this generator did not produce.
    """
    return json.dumps({
        "base": f"{PAGES_DIR}/",
        "slugs": {p["id"]: p["slug"] for p in plaques},
    }, ensure_ascii=False, indent=0, sort_keys=True) + "\n"


def generate(out_root, plaques, clean=True, walks=None):
    """Write the plaque, category and walk pages, the URL map and the sitemap."""
    groups = by_category(plaques)
    if walks is None:
        walks = load_walks(plaques)
    on_walk = walks_by_plaque(walks)
    pages_root = os.path.join(out_root, PAGES_DIR)
    cats_root = os.path.join(out_root, CATS_DIR)
    walks_root = os.path.join(out_root, WALKS_DIR)
    directory_root = os.path.join(out_root, DIRECTORY_DIR)
    if clean:
        # Stale directories would otherwise outlive plaques, categories and
        # walks dropped from the data and stay in the index.
        for root in (pages_root, cats_root, walks_root, directory_root):
            if os.path.isdir(root):
                shutil.rmtree(root)
    os.makedirs(pages_root, exist_ok=True)
    os.makedirs(cats_root, exist_ok=True)

    for p in plaques:
        write(os.path.join(pages_root, p["slug"], "index.html"),
              render_page(p, nearest(p, plaques), len(groups[p["category"]]),
                          on_walk.get(p["id"], ())))

    for key in groups:
        write(os.path.join(cats_root, CATEGORY_URL[key], "index.html"),
              render_category_page(key, groups, len(plaques), walks))

    if walks:
        os.makedirs(walks_root, exist_ok=True)
        write(os.path.join(walks_root, "index.html"), render_walks_index(walks))
        for walk in walks:
            others = [w for w in walks if w["slug"] != walk["slug"]]
            write(os.path.join(walks_root, walk["slug"], "index.html"),
                  render_walk_page(walk, others))

    write(os.path.join(directory_root, "index.html"),
          render_directory_page(plaques, groups, walks))

    write(os.path.join(out_root, URL_MAP), render_url_map(plaques))
    write(os.path.join(out_root, "404.html"), render_404(walks, groups))
    write(os.path.join(out_root, "sitemap.xml"), render_sitemap(plaques, groups, walks))
    indexed = update_index(out_root, plaques, walks)
    return len(plaques), len(groups), len(walks), indexed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--out", default=ROOT, help="site root to write into")
    ap.add_argument("--dry-run", action="store_true", help="report, write nothing")
    args = ap.parse_args(argv)

    plaques = load_plaques()
    walks = load_walks(plaques)
    slugs = {p["slug"] for p in plaques}
    if len(slugs) != len(plaques):
        raise SystemExit("slug collision — refusing to overwrite pages")

    if args.dry_run:
        groups = by_category(plaques)
        print(f"{len(plaques)} plaques → {len(slugs)} pages under {PAGES_DIR}/ "
              f"and {len(groups)} under {CATS_DIR}/ (nothing written)")
        for key, rows in groups.items():
            print(f"  {CATS_DIR}/{CATEGORY_URL[key]}/  ({len(rows)})")
        for walk in walks:
            print(f"  {WALKS_DIR}/{walk['slug']}/  ({walk_summary(walk)})")
        return 0

    count, categories, walk_count, indexed = generate(args.out, plaques, walks=walks)
    print(f"wrote {count} plaque pages under {os.path.join(args.out, PAGES_DIR)}")
    print(f"wrote {categories} category pages under {os.path.join(args.out, CATS_DIR)}")
    print(f"wrote {URL_MAP}")
    print(f"wrote {walk_count} walk pages under {os.path.join(args.out, WALKS_DIR)}")
    print(f"wrote the A–Z directory at {os.path.join(args.out, DIRECTORY_DIR)}/ ({count:,} plaques)")
    print("wrote 404.html")
    print(f"wrote sitemap.xml with "
          f"{count + categories + walk_count + (1 if walk_count else 0) + 2} URLs")
    if indexed:
        print(f"wrote the generated counts in {INDEX} ({count:,})")
    elif os.path.abspath(args.out) == os.path.abspath(ROOT):
        raise SystemExit(f"{INDEX} is missing from {args.out} — counts not written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
