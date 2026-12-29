/**
 * Once Lived Here: London — shared constants.
 *
 * Nothing here is derived from the dataset at build time: totals, category
 * counts and percentages are all computed at runtime from the loaded GeoJSON
 * (PRD §73–74), so the app adapts automatically when the data is refreshed.
 */

export const STORAGE_KEY = 'londonUncovered:v0';
export const SCHEMA_VERSION = 1;

/** Metres. A discovery collected inside this radius counts as verified. */
export const VERIFY_RADIUS_M = 100;

/**
 * Metres. The map moves to the person's position only when a plaque is at
 * least this close. Farther away (another city, App Review in California) the
 * map stays on the plaques: there is nothing to show where they are, and the
 * iOS app's bundled map covers Greater London only.
 */
export const CENTRE_ON_USER_MAX_M = 25000;

/**
 * ── TEST OVERRIDE ────────────────────────────────────────────────────────
 * Verified collection normally requires standing within VERIFY_RADIUS_M of the
 * plaque, which makes that path awkward to exercise from a desk. Loading the
 * app with `?verify=anywhere` (or calling `__lu.verifyAnywhere(true)` in the
 * console) lifts the proximity check so any discovery can be collected as
 * verified.
 *
 * It is off unless explicitly switched on, it is never persisted, and while it
 * is active the sheet says so — so a test find cannot be mistaken for a real
 * one. Remove the query parameter to get normal behaviour back.
 * ─────────────────────────────────────────────────────────────────────────
 */
export const VERIFY_ANYWHERE_PARAM = 'verify';
export const VERIFY_ANYWHERE_VALUE = 'anywhere';

/**
 * Deep link from a generated static plaque page: `/?plaque=<id>` opens that
 * discovery on the map as soon as the dataset is ready. An unknown id is
 * ignored and the app boots normally.
 */
export const PLAQUE_PARAM = 'plaque';

/**
 * Deep link from a generated static walk page: `/?walk=<slug>` opens that walk
 * on the map, filtered to its stops, as soon as the dataset and the walk
 * definitions are ready. An unknown slug is ignored and the app boots normally.
 */
export const WALK_PARAM = 'walk';

/**
 * Deep link from a generated static category page: `/?category=<slug>` opens
 * the map filtered to that category. The slug is the app's own — `writers`,
 * not the page's URL segment `writers-literature` — so the app never has to
 * know how the generator spells its directory names. An unknown slug is
 * ignored and the app boots normally.
 */
export const CATEGORY_PARAM = 'category';

/** Reported GPS accuracy worse than this is not trusted for verification. */
export const MAX_TRUSTED_ACCURACY_M = 250;

/**
 * How long the map is left alone before offering to use location on a first
 * visit. Long enough that the map has loaded and been looked at — PRD §54 wants
 * the product usable on arrival, not gated behind a dialog.
 */
export const LOCATION_INVITE_DELAY_MS = 4200;

/**
 * Discoveries before the Home Screen offer appears. Late enough that there is
 * something worth protecting, early enough to arrive before Safari's seven-day
 * storage cap can bite.
 */
export const HOME_SCREEN_PROMPT_AFTER = 3;

/** Walking speed used for the "approx. N min" hint. */
export const WALK_METRES_PER_MIN = 80;

export const XP = {
  standard: 10,   // fame 0–1
  famous:   25,   // fame 2
  iconic:   50,   // fame 3
  verified: 10,   // bonus for a location-verified find
};

/**
 * Collection counts announced to analytics as they are crossed. Lets a simple,
 * storage-less analytics service report activation and strong activation
 * without ever aggregating per visitor. See docs/analytics-plan.md.
 */
export const MILESTONES = [1, 3, 10, 25, 50, 100];

export const FAME = {
  3: { key: 'iconic', label: 'Iconic', badge: 'badge-iconic' },
  2: { key: 'famous', label: 'Famous', badge: 'badge-famous' },
  1: { key: 'notable', label: 'Notable', badge: '' },
  0: { key: 'notable', label: 'Notable', badge: '' },
};

/**
 * Top-level categories (PRD §16). `short` is used on map chips, `label` is the
 * canonical name used everywhere else. Order is the display order.
 */
export const CATEGORIES = [
  { slug: 'writers',      short: 'Writers',       label: 'Writers & Literature' },
  { slug: 'art',          short: 'Art',           label: 'Art & Design' },
  { slug: 'science',      short: 'Science',       label: 'Science & Technology' },
  { slug: 'film-theatre', short: 'Film & Theatre',label: 'Film & Theatre' },
  { slug: 'music',        short: 'Music',         label: 'Music' },
  { slug: 'politics',     short: 'Politics',      label: 'Politics & Society' },
  { slug: 'architecture', short: 'Architecture',  label: 'Architecture' },
  { slug: 'sport',        short: 'Sport',         label: 'Sport' },
  { slug: 'other',        short: 'Other',         label: 'Other' },
];

export const CATEGORY_BY_SLUG = new Map(CATEGORIES.map(c => [c.slug, c]));

/** Categories that count toward the "Culture Collector" quest. */
export const CULTURE_CATEGORIES = ['writers', 'art', 'music', 'film-theatre'];

export const DISTANCE_FILTERS = [
  { key: 'all',  label: 'Anywhere', metres: Infinity },
  { key: '500',  label: '< 500 m',  metres: 500 },
  { key: '1000', label: '< 1 km',   metres: 1000 },
  { key: '2000', label: '< 2 km',   metres: 2000 },
];

/** Recommendation weighting (PRD §24). */
export const RECOMMEND = {
  distanceWeight: 0.60,
  fameWeight:     0.25,
  contextWeight:  0.15,
  idealRadiusM:   2000,   // beyond this the distance score is 0
  fallbackRadiusM: 12000, // widened search when nothing is close
};

/** Map view */
export const MAP_START = { center: [51.5074, -0.1278], zoom: 12 };
export const LABEL_MIN_ZOOM = 15;

/**
 * ── BASEMAP CONFIGURATION POINT ──────────────────────────────────────────
 * OpenStreetMap's standard tiles: no key and no account, under the policy at
 * https://operations.osmfoundation.org/policies/tiles/. It asks for this exact
 * URL, a visible linked credit on the map, the browser's normal Referer and
 * caching, and no bulk, prefetched or offline downloads. It is a best-effort
 * service that can be withdrawn, so the provider is only ever named here, in
 * the preconnect hint and in the About copy (index.html).
 * ─────────────────────────────────────────────────────────────────────────
 */
export const BASEMAP = {
  url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
  labels: null,          // place names are part of the tiles
  subdomains: '',
  maxNativeZoom: 19,
  maxZoom: 18,
  // Kept to one line so it never collides with the map controls.
  attribution:
    '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a> · ' +
    '<a href="https://openplaques.org" target="_blank" rel="noopener">OpenPlaques</a>',
};

/**
 * The iOS app's offline street map: a Greater London extract of the official
 * Protomaps basemap build (OpenStreetMap data, ODbL), bundled in the app as one
 * PMTiles file and drawn on the device by the vendored protomaps-leaflet. No
 * key, no tile server, no network. The file is built by
 * scripts/ios/extract_basemap.sh, pinned by scripts/ios/basemap.lock.json and
 * kept out of git; scripts/ios/build_www.py copies it into the app bundle.
 * The website never uses this (it keeps BASEMAP).
 *
 * `maxNativeZoom` is the extract's highest data zoom (14); closer zooms draw
 * the same vectors larger. `bounds` are the extract's own bounds, and
 * `minZoom` is the lowest zoom at which a phone screen held inside them is
 * fully covered by tiles (scripts/ios/basemap_coverage.py checks both), so
 * the map cannot be dragged or zoomed out to an undrawn edge.
 * `flavor: 'quiet-streets'` selects js/basemap-style.js.
 */
export const PMTILES_BASEMAP = {
  kind: 'pmtiles',
  url: 'basemap/london.pmtiles',
  renderer: 'vendor/protomaps-leaflet/protomaps-leaflet.js',
  flavor: 'quiet-streets',
  maxNativeZoom: 14,
  minZoom: 11,
  maxZoom: 18,
  bounds: [[51.2868, -0.5103], [51.6919, 0.3340]],
  // OSMF attribution guidelines: "© OpenStreetMap contributors" in a map
  // corner, linked to openstreetmap.org/copyright (which names the ODbL).
  // Protomaps asks for, but does not require, a credit.
  attribution:
    '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">&copy; OpenStreetMap contributors</a> · ' +
    '<a href="https://protomaps.com" target="_blank" rel="noopener">Protomaps</a> · ' +
    '<a href="https://openplaques.org" target="_blank" rel="noopener">OpenPlaques</a>',
};

/**
 * No basemap: plaques on a plain background, credit "OpenPlaques" only. The
 * fallback inside a packaged app. Search, the list views and walks do not
 * depend on tiles.
 */
export const NO_BASEMAP = {
  kind: 'none',
  maxZoom: 18,
  attribution: '<a href="https://openplaques.org" target="_blank" rel="noopener">OpenPlaques</a>',
};

/**
 * The basemap actually used. The website always gets BASEMAP. The iOS bundle
 * sets `window.LU_ENV` from a classic script that loads before the app
 * (js/app-env.js, copied by scripts/ios/build_www.py) and gets its bundled map.
 * A packaged app never gets BASEMAP, whatever its settings say: the website's
 * tile server is not an offline source and not a fallback for the app.
 */
export function activeBasemap() {
  const env = globalThis.LU_ENV;
  if (env?.basemap === 'pmtiles') return PMTILES_BASEMAP;
  if (env?.packaged || env?.basemap === 'none') return NO_BASEMAP;
  return BASEMAP;
}

/**
 * The address to put in anything handed to somebody else: shared links, walk
 * links, backup links. On the website that is the page's own address. Inside
 * the iOS app the page lives at capacitor://localhost/…, which opens nowhere
 * else, so the packaged build names the public site in `LU_ENV.publicUrl`.
 */
export function publicBase() {
  return globalThis.LU_ENV?.publicUrl || location.href;
}

/**
 * XP required to reach a level: 25n² + 25n − 50.
 * Level 1 = 0 XP, 2 = 100, 3 = 250, 4 = 450, 5 = 700 … (PRD §36)
 */
export function xpForLevel(level) {
  return 25 * level * level + 25 * level - 50;
}

export function levelFromXp(xp) {
  return Math.max(1, Math.floor((-1 + Math.sqrt(9 + (4 * xp) / 25)) / 2));
}
