/**
 * Versioned localStorage persistence (PRD §37–38).
 *
 * Only facts are stored — which plaques were collected, when, and whether the
 * find was location-verified. Everything derivable (XP, level, percentages,
 * category and quest progress) is recomputed at runtime so saved state can
 * never disagree with the dataset.
 *
 * Every read is defensive: missing, malformed, truncated or future-schema data
 * degrades to an empty-but-valid save rather than throwing.
 */

import { STORAGE_KEY, SCHEMA_VERSION } from './config.js';

function emptySave() {
  return {
    version: SCHEMA_VERSION,
    collected: {},
    unlockedAchievements: {},
    completedQuests: {},
    settings: {},
  };
}

function isPlainObject(v) {
  return !!v && typeof v === 'object' && !Array.isArray(v);
}

/** Keep only entries that match the expected shape; drop anything else. */
function sanitiseCollected(raw) {
  const out = {};
  if (!isPlainObject(raw)) return out;
  for (const [id, entry] of Object.entries(raw)) {
    if (typeof id !== 'string' || !id) continue;
    if (!isPlainObject(entry)) continue;
    const collectedAt = typeof entry.collectedAt === 'string' ? entry.collectedAt
                                                              : new Date(0).toISOString();
    // `seq` orders finds made in the same second. Object key order cannot do
    // this job: numeric-looking plaque ids iterate numerically, not by
    // insertion, so without it "most recent" would be arbitrary.
    const seq = Number.isFinite(entry.seq) ? entry.seq : 0;
    out[id] = { collectedAt, verified: entry.verified === true, seq };
  }
  return out;
}

function sanitiseDates(raw) {
  const out = {};
  if (!isPlainObject(raw)) return out;
  for (const [key, value] of Object.entries(raw)) {
    if (typeof key === 'string' && typeof value === 'string') out[key] = value;
  }
  return out;
}

let available = null;

/** Feature-detect once; Safari private mode and locked-down browsers throw. */
export function storageAvailable() {
  if (available !== null) return available;
  try {
    const probe = `${STORAGE_KEY}:probe`;
    window.localStorage.setItem(probe, '1');
    window.localStorage.removeItem(probe);
    available = true;
  } catch {
    available = false;
  }
  return available;
}

/**
 * The website's save rules, applied to anything parsed from storage: keep the
 * parts this version recognises, drop the rest. Null when it is not a save.
 */
export function sanitiseSave(parsed) {
  if (!isPlainObject(parsed)) return null;
  // A save written by a newer version of the app may contain fields we do not
  // understand. Read the parts we do recognise and leave the rest alone.
  return {
    version: SCHEMA_VERSION,
    collected: sanitiseCollected(parsed.collected),
    unlockedAchievements: sanitiseDates(parsed.unlockedAchievements),
    completedQuests: sanitiseDates(parsed.completedQuests),
    settings: isPlainObject(parsed.settings) ? parsed.settings : {},
  };
}

/** The raw localStorage save, parsed, or null when absent or unreadable. */
function readLocal() {
  if (!storageAvailable()) return null;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;                            // corrupt JSON — start clean
  }
}

export function load() {
  return sanitiseSave(readLocal()) || emptySave();
}

export function save(data) {
  const json = JSON.stringify(data);
  let ok = false;
  if (storageAvailable()) {
    try {
      window.localStorage.setItem(STORAGE_KEY, json);
      ok = true;
    } catch {
      /* quota exceeded — keep running */
    }
  }
  if (durable) {
    rev += 1;
    writeLocalRev();
    queueDurable(json);
    ok = true;
  }
  return ok;
}

/** Safe reset, exposed on window.__lu rather than as a prominent UI button. */
export function reset() {
  try { window.localStorage.removeItem(STORAGE_KEY); } catch { /* ignore */ }
  const empty = emptySave();
  // A reset is a newer revision of the save, not an absence of one, so the
  // durable copy cannot bring the old collection back at the next launch.
  if (durable) {
    rev += 1;
    writeLocalRev();
    queueDurable(JSON.stringify(empty));
  }
  return empty;
}

/* ── Durable copy (packaged app only) ───────────────────────────────────────
 *
 * Inside an iOS app the web view's localStorage "must be considered transient":
 * the OS may reclaim it when the device runs low on space
 * (https://capacitorjs.com/docs/guides/storage, read 2026-12-09). The app
 * shell (scripts/ios/shell/durable-store.js) supplies a backend over the
 * native Preferences plugin (UserDefaults), and every save is mirrored there.
 *
 * localStorage keeps the website's exact save, byte for byte, under the same
 * key. The durable copy wraps that same save in a record with a revision
 * number; localStorage keeps its revision under STORAGE_KEY + ':rev'. At
 * launch the newer revision wins (the durable copy on a tie), and the winner
 * is written back to the other store. Nothing is merged, so a reset or an
 * undo cannot be resurrected by the other copy.
 *
 * The website never installs a backend, so none of this runs there.
 */

export const DURABLE_FORMAT = 'lu-durable-1';
export const REV_KEY = `${STORAGE_KEY}:rev`;
const CORRUPT_KEY = `${STORAGE_KEY}:corrupt`;

let durable = null;     // { name, read(key) → Promise<string|null>, write(key, text) → Promise }
let rev = 0;
let pending = null;     // the newest record waiting to be written
let inFlight = null;
const status = {
  backend: null, source: null, rev: 0, writes: 0, failures: 0,
  lastError: null, disabled: null, localRev: null, durableRev: null,
};

function readLocalRev() {
  try {
    const n = Number(window.localStorage.getItem(REV_KEY));
    return Number.isInteger(n) && n > 0 ? n : 0;
  } catch {
    return 0;
  }
}

function writeLocalRev() {
  try { window.localStorage.setItem(REV_KEY, String(rev)); } catch { /* ignore */ }
}

function record(json) {
  return `{"format":"${DURABLE_FORMAT}","rev":${rev},"savedAt":"${new Date().toISOString()}","save":${json}}`;
}

/** Writes are serialised and coalesced: only the newest pending record is sent. */
function queueDurable(json) {
  if (!durable || status.disabled) return;
  pending = record(json);
  if (!inFlight) pump();
}

function pump() {
  const text = pending;
  pending = null;
  inFlight = Promise.resolve()
    .then(() => durable.write(STORAGE_KEY, text))
    .then(() => { status.writes++; status.rev = rev; },
          err => { status.failures++; status.lastError = String(err && err.message || err); })
    .finally(() => { inFlight = null; if (pending !== null && !status.disabled) pump(); });
}

/** Resolves once every queued durable write has settled. */
export function flushDurable() {
  return inFlight ? inFlight.then(flushDurable) : Promise.resolve();
}

/** A durable record, validated, or null. */
export function parseDurable(text) {
  if (typeof text !== 'string' || !text) return null;
  let parsed;
  try { parsed = JSON.parse(text); } catch { return null; }
  if (!isPlainObject(parsed) || parsed.format !== DURABLE_FORMAT) return null;
  if (!Number.isInteger(parsed.rev) || parsed.rev < 0) return null;
  const save = sanitiseSave(parsed.save);
  return save ? { rev: parsed.rev, save } : null;
}

export const hasDurable = () => !!durable;
export const durableStatus = () => ({ ...status, rev, pending: pending !== null || !!inFlight });

/**
 * Installs the backend and decides which copy of the save is current.
 * Returns the save to use and where it came from.
 */
export async function useDurable(backend) {
  durable = backend;
  status.backend = backend.name || 'durable';
  const local = readLocal();
  const localSave = sanitiseSave(local);
  const localRev = readLocalRev();

  let raw = null;
  try {
    raw = await backend.read(STORAGE_KEY);
  } catch (err) {
    // The native store could not be read. Writing now could overwrite a good
    // durable copy with whatever survived in localStorage, so leave it alone
    // for this session and run from localStorage.
    status.disabled = 'read-failed';
    status.lastError = String(err && err.message || err);
    status.source = 'local (durable unreadable)';
    rev = localRev;
    return { save: localSave || emptySave(), source: status.source };
  }

  const stored = parseDurable(raw);
  status.localRev = localSave ? localRev : null;
  status.durableRev = stored ? stored.rev : null;

  let save, source;
  if (stored && (!localSave || stored.rev >= localRev)) {
    save = stored.save; rev = stored.rev; source = 'durable';
  } else if (localSave) {
    save = localSave; rev = Math.max(localRev, stored ? stored.rev : 0);
    source = stored ? 'local (newer revision)' : 'local (first durable copy)';
  } else {
    save = emptySave(); rev = 0; source = 'empty';
  }
  if (raw && !stored) {
    // Unreadable durable record: keep it aside rather than lose it silently.
    try { await backend.write(CORRUPT_KEY, raw); } catch { /* best effort */ }
    source += ' · damaged durable copy set aside';
  }
  status.source = source;

  // Bring both stores to the chosen revision.
  const json = JSON.stringify(save);
  try {
    if (!localSave || source === 'durable') window.localStorage.setItem(STORAGE_KEY, json);
  } catch { /* ignore */ }
  writeLocalRev();
  if (!stored || stored.rev !== rev) queueDurable(json);
  status.rev = rev;
  return { save, source };
}
