/**
 * Curated self-guided walks.
 *
 * A walk is a hand-picked, ordered run of plaques that already exist in the
 * dataset. `data/walks.json` holds its slug, name, area, prose, practical
 * notes and its stops in walking order, each with the walking distance from
 * the stop before it. Those distances come from pedestrian routing done ahead
 * of time; nothing is routed at run time. The totals a visitor sees (distance,
 * walking time, time to allow) are derived from them here.
 *
 * The same derivation lives in scripts/generate_seo_pages.py, which writes the
 * crawlable half of the same walk; tests/walks.test.py asserts the two agree.
 *
 * No new persisted state: progress along a walk is simply how many of its
 * stops are in the collection.
 */

import { WALK_METRES_PER_MIN } from './config.js';
import { isCollected } from './state.js';

const SOURCE = 'data/walks.json';

/** Minutes to allow at each plaque: finding it, reading it, looking around. */
export const MINUTES_PER_STOP = 4;

/**
 * The three figures every surface shows, rounded because they are estimates:
 * distance to the nearest half kilometre, walking time to five minutes, and the
 * time to allow (walking plus the stops) up to the next quarter of an hour.
 * Shared with the page generator.
 */
export function walkEstimate(metres, stopCount) {
  const walking = metres / WALK_METRES_PER_MIN;
  return {
    km: Math.max(0.5, Math.floor(metres / 500 + 0.5) / 2),
    minutes: Math.max(5, Math.floor(walking / 5 + 0.5) * 5),
    visitMinutes: Math.ceil((walking + stopCount * MINUTES_PER_STOP) / 15) * 15,
  };
}

let walks = [];
/** Walks dropped at load and why, so a bad stop reference is visible, not silent. */
let problems = [];

/** Slugs end up in hrefs and in generated directory names — check the shape. */
const SLUG_RE = /^[a-z0-9-]+$/;

/**
 * Resolves the definitions against the loaded dataset.
 *
 * A walk whose stops cannot all be resolved is dropped rather than rendered
 * short: a five-stop walk silently missing two stops is worse than no walk.
 */
export function buildWalks(defs, byId, report = null) {
  const out = [];
  const reject = (slug, reason, ids = []) => report?.push({ slug: String(slug ?? ''), reason, ids });
  for (const def of defs || []) {
    if (!def || !SLUG_RE.test(String(def.slug || ''))) { reject(def?.slug, 'bad-slug'); continue; }
    const missing = (def.stops || []).map(stop => String(stop?.id)).filter(id => !byId.get(id));
    if (missing.length) { reject(def.slug, 'unresolved-stops', missing); continue; }
    // `leg` is the walk from the stop before; the first stop has none.
    const stops = (def.stops || []).map((stop, i) => ({
      plaque: byId.get(String(stop.id)), note: stop.note || '', leg: i ? Number(stop.legMetres) : 0 }));
    if (!stops.length) { reject(def.slug, 'no-stops'); continue; }
    const unmeasured = stops.filter((s, i) => i && !(s.leg > 0)).map(s => s.plaque.id);
    if (unmeasured.length) { reject(def.slug, 'no-leg-distance', unmeasured); continue; }
    const metres = stops.reduce((sum, s) => sum + s.leg, 0);
    out.push({
      slug: def.slug,
      name: def.name || def.slug,
      area: def.area || 'London',
      icon: def.icon || 'map',
      tagline: def.tagline || '',
      intro: def.intro || '',
      shape: def.shape || '',
      start: def.start || {},
      finish: def.finish || {},
      goodToKnow: def.goodToKnow || [],
      stops,
      ids: stops.map(s => s.plaque.id),
      metres,
      ...walkEstimate(metres, stops.length),
    });
  }
  return out;
}

/** Best-effort: a missing or malformed file costs the walks, nothing else. */
export async function loadWalks(byId) {
  try {
    // Revalidated: a cached copy from before a release would not match this code.
    const response = await fetch(SOURCE, { cache: 'no-cache' });
    if (!response.ok) throw new Error(String(response.status));
    const payload = await response.json();
    problems = [];
    walks = buildWalks(payload?.walks, byId, problems);
    if (problems.length) console.warn('walks: dropped', JSON.stringify(problems));
  } catch (err) {
    walks = [];
    problems = [{ slug: '', reason: 'load-failed', ids: [String(err?.message || err)] }];
  }
  return walks;
}

export const allWalks = () => walks;
export const walkProblems = () => problems;

/** Where a plaque sits on a walk (0-based), or -1. */
export const stopIndex = (walk, id) => (walk ? walk.ids.indexOf(String(id)) : -1);
export const walkBySlug = slug => walks.find(w => w.slug === slug) || null;

/** The walks a given plaque appears on — powers the cross-link on the sheet. */
export const walksWithPlaque = id => walks.filter(w => w.ids.includes(id));

/** Progress along a walk, read straight from the collection. */
export function walkProgress(walk) {
  const found = walk.ids.filter(id => isCollected(id)).length;
  return {
    found,
    total: walk.ids.length,
    percent: walk.ids.length ? found / walk.ids.length : 0,
    complete: found === walk.ids.length,
  };
}

/** `3 km` / `2.5 km` */
export const formatWalkDistance = walk => `${walk.km} km`;

/** `45 min` / `1 hr` / `1 hr 15 min` */
export function formatDuration(minutes) {
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return [h && `${h} hr`, (m || !h) && `${m} min`].filter(Boolean).join(' ');
}

/** The facts every surface shows, in one order: `8 plaques`, `3 km`, … */
export const walkFacts = walk => [
  `${walk.stops.length} plaques`, formatWalkDistance(walk),
  `${walk.minutes} min walking`, `Allow ${formatDuration(walk.visitMinutes)}`];

/**
 * One tap to walking directions for the whole route.
 *
 * Google Maps' universal URL takes an origin, a destination and up to eight
 * intermediate waypoints without any key, and `travelmode=walking` makes it
 * route on foot. On iOS the link opens the Google Maps app when it is
 * installed and the web map when it is not, which is the same behaviour the
 * single-plaque directions link already has (geo.js).
 */
export function routeDirectionsUrl(walk, { from = 0 } = {}) {
  const points = walk.stops.slice(from).map(s => `${s.plaque.lat},${s.plaque.lng}`);
  if (!points.length) return '';
  const origin = points[0];
  const destination = points[points.length - 1];
  const waypoints = points.slice(1, -1);
  // Built by hand rather than with URLSearchParams: the pipe between waypoints
  // is what Google's format wants literally, and encoding each part separately
  // is also what geo.js does for the single-plaque link.
  const query = [
    'api=1',
    `origin=${encodeURIComponent(origin)}`,
    `destination=${encodeURIComponent(destination)}`,
    ...(waypoints.length
      ? [`waypoints=${waypoints.map(encodeURIComponent).join('|')}`] : []),
    'travelmode=walking',
  ].join('&');
  return `https://www.google.com/maps/dir/?${query}`;
}
