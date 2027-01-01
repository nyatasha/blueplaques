/**
 * Which stop is selected on each walk, and the walk in progress.
 *
 * The selected stop of a walk is one value shared by every surface: the walk's
 * screen, the active walk view, the plaque card and both maps. Only the walk in
 * progress is saved, as a walk slug and a plaque id, under its own key. It is a
 * bookmark: no position, no history, no progress. What has been found stays in
 * the collection (js/storage.js), which this file never writes.
 *
 *   londonUncovered:walk:v1    { version, walk, stop, again? }  (localStorage;
 *                              in the iOS app also native Preferences, which wins)
 *   londonUncovered:walk:open  sessionStorage: this tab was in walk mode, so a
 *                              page refresh returns to it. Opening the site or
 *                              the app afresh never does.
 *
 * `again` marks a walk started when every stop was already found; any other
 * walk in progress ends by itself once it is complete.
 */

import { walkBySlug, walkProgress, stopIndex, nextToFind } from './walks.js';

export const WALK_KEY = 'londonUncovered:walk:v1';
const OPEN_KEY = 'londonUncovered:walk:open';
const VERSION = 1;

let current = null;       // { walk: slug, stop: plaque id, again }
let durable = null;
/** Selected stop (0-based) of each walk looked at since launch. */
const steps = new Map();

/* ── Storage ───────────────────────────────────────────────────────────── */

const attempt = fn => { try { return fn(); } catch { return null; } };

/** A stored value as a usable session, or null. `damaged` tells the caller to drop it. */
export function parseSession(text) {
  if (!text) return { session: null, damaged: false };
  const raw = attempt(() => JSON.parse(text));
  const walk = raw && raw.version === VERSION && typeof raw.walk === 'string' ? walkBySlug(raw.walk) : null;
  if (!walk) return { session: null, damaged: true };
  let index = stopIndex(walk, raw.stop);
  if (index < 0) index = Math.max(nextToFind(walk, -1), 0);     // the stop has left the walk
  return { session: { walk: walk.slug, stop: walk.ids[index], again: raw.again === true }, damaged: false };
}

function persist() {
  const text = current
    ? JSON.stringify({ version: VERSION, walk: current.walk, stop: current.stop, ...(current.again ? { again: true } : {}) })
    : '';
  attempt(() => (text ? localStorage.setItem(WALK_KEY, text) : localStorage.removeItem(WALK_KEY)));
  // The native store has no delete; an empty value means "no walk in progress".
  Promise.resolve().then(() => durable?.write(WALK_KEY, text)).catch(() => {});
}

/** Call once the walks are loaded. The app passes its native store. */
export async function loadSession(backend = null) {
  durable = backend;
  let text = attempt(() => localStorage.getItem(WALK_KEY));
  if (durable) {
    const kept = await Promise.resolve().then(() => durable.read(WALK_KEY)).catch(() => null);
    if (typeof kept === 'string') text = kept;
  }
  const { session, damaged } = parseSession(text);
  current = session;
  if (damaged) persist();
  tidySession();
  return current;
}

/* ── The walk in progress ──────────────────────────────────────────────── */

export const savedWalk = () => current;

export function beginSession(slug) {
  const walk = walkBySlug(slug);
  if (!walk) return;
  current = { walk: slug, stop: walk.ids[walkStep(slug)],
              again: walkProgress(walk).complete };
  persist();
}

/** Forget the walk in progress. Discoveries are not touched. */
export function endSession() {
  if (current) steps.delete(current.walk);
  current = null;
  persist();
}

/** A walk in progress is over once its last stop is found, unless it was begun complete. */
export function tidySession() {
  const walk = current && walkBySlug(current.walk);
  if (!walk || current.again || !walkProgress(walk).complete) return false;
  current = null;
  persist();
  return true;
}

export const markOpen = open => attempt(() => (open
  ? sessionStorage.setItem(OPEN_KEY, '1') : sessionStorage.removeItem(OPEN_KEY)));
export const wasOpen = () => attempt(() => sessionStorage.getItem(OPEN_KEY)) === '1';

/* ── Selected stops ────────────────────────────────────────────────────── */

/** Where a walk would begin: its saved stop, else the first one not found, else stop 1. */
function startingStep(walk) {
  if (current?.walk === walk.slug) return Math.max(stopIndex(walk, current.stop), 0);
  return Math.max(nextToFind(walk, -1), 0);
}

export function walkStep(slug) {
  const walk = walkBySlug(slug);
  if (!walk) return 0;
  return Math.min(Math.max(steps.get(slug) ?? startingStep(walk), 0), walk.stops.length - 1);
}

export function setWalkStep(slug, index) {
  const walk = walkBySlug(slug);
  if (!walk) return 0;
  const i = Math.min(Math.max(Number(index) || 0, 0), walk.stops.length - 1);
  steps.set(slug, i);
  if (current?.walk === slug && current.stop !== walk.ids[i]) {
    current.stop = walk.ids[i];
    persist();
  }
  return i;
}

/** Back to the list of walks: next time the walk opens where it makes sense by then. */
export function releaseStep(slug) { steps.delete(slug); }
