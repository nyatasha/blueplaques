/**
 * iOS Session 4 — progress persistence and import, in JavaScriptCore.
 *
 *   cd tests && /System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc \
 *     --module-file=ios/progress.test.mjs
 *
 * Exercises the rules the installed-app tests then check on the simulator:
 *   - the durable copy (js/storage.js useDurable) with a fake native store:
 *     first copy, migration from a localStorage-only build, eviction of
 *     localStorage, a lost native write, a damaged record, an unreadable store,
 *     reset, and write coalescing under a burst of saves;
 *   - pasting a backup link (js/backup.js parseBackupInput): the real export
 *     format, its fragment and bare token, and malformed input;
 *   - the Session 1 fixture totals after import, repeat import and a rejected
 *     paste.
 *
 * Expected values are literals from tests/ios/fixtures/progress-v1.json
 * (Session 1) and the Session 1 baseline, not from the code under test.
 * Prints PROGRESS PASS n / PROGRESS FAIL n.
 */

import { rawStorage } from '../env.mjs';
import { STORAGE_KEY, publicBase } from '../../js/config.js';
import * as storage from '../../js/storage.js';
import { loadPlaques } from '../../js/data.js';
import * as store from '../../js/state.js';
import { state } from '../../js/state.js';
import { syncUnlocks, evaluate as evaluateAchievements } from '../../js/achievements.js';
import { syncCompletions, evaluate as evaluateQuests } from '../../js/quests.js';
import { parseBackupInput, encodeBackup } from '../../js/backup.js';

let passed = 0;
const failures = [];
const check = (name, ok, detail = '') => {
  if (ok) { passed++; print(`  ok  ${name}${detail ? ` — ${detail}` : ''}`); return; }
  failures.push(`${name}${detail ? ` — ${detail}` : ''}`);
  print(`  FAIL ${name}${detail ? ` — ${detail}` : ''}`);
};
const eq = (name, actual, expected) => {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  check(name, ok, ok ? `expected ${JSON.stringify(expected)}, actual ${JSON.stringify(actual)}`
                     : `expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
};
const group = t => print(`\n  ${t}`);

const fixture = JSON.parse(readFile('ios/fixtures/progress-v1.json'));
const X = fixture.expected;
const NOW = Date.UTC(2026, 11, 9, 12);     // 2026-12-09, the day of this session
const LINK = `https://nyatasha.github.io/blueplaques/#restore=${X.backupToken}`;
const REV_KEY = `${STORAGE_KEY}:rev`;

/** A stand-in for the native Preferences plugin. */
function fakeNative({ failRead = false, failWrites = 0, delay = false } = {}) {
  const kv = new Map();
  const log = [];
  let writesToFail = failWrites;
  return {
    kv, log,
    name: 'fake',
    async read(key) {
      if (failRead) throw new Error('bridge down');
      return kv.has(key) ? kv.get(key) : null;
    },
    async write(key, value) {
      if (delay) await null;
      if (writesToFail > 0) { writesToFail--; throw new Error('write lost'); }
      log.push(key);
      kv.set(key, value);
    },
  };
}

const settle = async () => { for (let i = 0; i < 20; i++) await null; await storage.flushDurable(); };
const durableRecord = native => JSON.parse(native.kv.get(STORAGE_KEY));

/* ── Catalogue ──────────────────────────────────────────────────────────── */
const dataset = await loadPlaques('data/plaques.geojson');
store.setDataset(dataset);
eq('catalogue holds 1,001 plaques', state.plaques.length, 1001);

/*
 * The durable layer keeps module state (the installed backend), so each
 * scenario below that needs a fresh install re-imports storage.js with a
 * query string — a separate module instance with no backend.
 */
let n = 0;
async function freshStorage() {
  return import(`../../js/storage.js?scenario=${++n}`);
}

/* ── Durable copy ───────────────────────────────────────────────────────── */
group('durable copy: first launch of the app, nothing saved anywhere');
{
  rawStorage.clear();
  const s = await freshStorage();
  const native = fakeNative();
  const { save, source } = await s.useDurable(native);
  eq('source', source, 'empty');
  eq('empty save', Object.keys(save.collected).length, 0);
  save.collected['41802'] = { collectedAt: '2026-12-09T10:00:00.000Z', verified: false, seq: 1 };
  s.save(save);
  await settle();
  const rec = durableRecord(native);
  eq('a save is mirrored with format and revision', [rec.format, rec.rev], ['lu-durable-1', 1]);
  eq('the mirrored save is the website save, unchanged',
     JSON.stringify(rec.save), rawStorage.get(STORAGE_KEY));
  eq('localStorage keeps its own revision', rawStorage.get(REV_KEY), '1');
}

group('durable copy: upgrade from a build that only used localStorage');
{
  rawStorage.clear();
  rawStorage.set(STORAGE_KEY, JSON.stringify(fixture.save));     // Session 1 fixture, no rev key
  const s = await freshStorage();
  const native = fakeNative();
  const { save, source } = await s.useDurable(native);
  await settle();
  eq('source', source, 'local (first durable copy)');
  eq('every saved id kept (sanitised by the website rules)',
     Object.keys(save.collected).sort(), ['287', '41802', '505', '63', '99999999']);
  check('the durable copy now exists', native.kv.has(STORAGE_KEY));
  eq('…holding the same five finds', Object.keys(durableRecord(native).save.collected).length, 5);
}

group('durable copy: iOS reclaimed localStorage');
{
  rawStorage.clear();
  const s1 = await freshStorage();
  const native = fakeNative();
  const first = await s1.useDurable(native);
  first.save.collected['63'] = { collectedAt: '2026-11-01T10:05:00.000Z', verified: false, seq: 1 };
  s1.save(first.save);
  await settle();
  rawStorage.clear();                                            // eviction
  const s2 = await freshStorage();
  const { save, source } = await s2.useDurable(native);
  eq('source', source, 'durable');
  eq('the find survives', Object.keys(save.collected), ['63']);
  eq('…and is written back to localStorage',
     Object.keys(JSON.parse(rawStorage.get(STORAGE_KEY)).collected), ['63']);
}

group('durable copy: a native write was lost, localStorage is newer');
{
  rawStorage.clear();
  const s1 = await freshStorage();
  const native = fakeNative();
  const a = await s1.useDurable(native);
  a.save.collected['63'] = { collectedAt: '2026-11-01T10:05:00.000Z', verified: false, seq: 1 };
  s1.save(a.save);
  await settle();
  native.kv.set(STORAGE_KEY, JSON.stringify({ format: 'lu-durable-1', rev: 0,
    savedAt: 'x', save: { version: 1, collected: {} } }));      // stale native copy
  const s2 = await freshStorage();
  const { save, source } = await s2.useDurable(native);
  await settle();
  eq('source', source, 'local (newer revision)');
  eq('the newer save wins', Object.keys(save.collected), ['63']);
  eq('…and repairs the native copy', Object.keys(durableRecord(native).save.collected), ['63']);
}

group('durable copy: reset is a newer revision, not resurrected');
{
  rawStorage.clear();
  const s1 = await freshStorage();
  const native = fakeNative();
  const a = await s1.useDurable(native);
  a.save.collected['63'] = { collectedAt: '2026-11-01T10:05:00.000Z', verified: false, seq: 1 };
  s1.save(a.save);
  s1.reset();
  await settle();
  const s2 = await freshStorage();
  const { save } = await s2.useDurable(native);
  eq('after reset and relaunch the collection is empty', Object.keys(save.collected).length, 0);
}

group('durable copy: damaged native record');
{
  rawStorage.clear();
  rawStorage.set(STORAGE_KEY, JSON.stringify(fixture.save));
  const s = await freshStorage();
  const native = fakeNative();
  native.kv.set(STORAGE_KEY, '{"format":"lu-durable-1","rev":');  // truncated
  const { save, source } = await s.useDurable(native);
  await settle();
  check('local save used, damage noted', /^local .*damaged durable copy set aside$/.test(source), source);
  eq('nothing lost', Object.keys(save.collected).length, 5);
  eq('the damaged text is set aside', native.kv.get(`${STORAGE_KEY}:corrupt`), '{"format":"lu-durable-1","rev":');
  eq('and replaced by a good record', durableRecord(native).format, 'lu-durable-1');
}

group('durable copy: native store unreadable');
{
  rawStorage.clear();
  const s = await freshStorage();
  const native = fakeNative({ failRead: true });
  native.kv.set(STORAGE_KEY, 'precious');
  const { source } = await s.useDurable(native);
  s.save({ version: 1, collected: {}, unlockedAchievements: {}, completedQuests: {}, settings: {} });
  await settle();
  eq('source', source, 'local (durable unreadable)');
  eq('no write can overwrite the copy it could not read', native.kv.get(STORAGE_KEY), 'precious');
  eq('status says why', s.durableStatus().disabled, 'read-failed');
}

group('durable copy: a burst of saves is coalesced, newest last');
{
  rawStorage.clear();
  const s = await freshStorage();
  const native = fakeNative({ delay: true });
  const { save } = await s.useDurable(native);
  for (let i = 0; i < 25; i++) {
    save.settings.burst = i;
    s.save(save);
  }
  await settle();
  check('fewer native writes than saves', native.log.length < 25, `${native.log.length} writes for 25 saves`);
  eq('the last write carries the last save', durableRecord(native).save.settings.burst, 24);
  eq('…at the last revision', durableRecord(native).rev, 25);
}

/* ── First discovery, rapid repeats (game rules, through state.js) ──────── */
group('first discovery and rapid repeats (Session 1 baseline values)');
{
  rawStorage.clear();
  const native = fakeNative();
  await store.useDurableStore(native);
  const results = [];
  for (let i = 0; i < 10; i++) results.push(store.collect('41802', false));
  syncUnlocks(); syncCompletions();
  await storage.flushDurable();
  eq('one reward out of ten calls', results.filter(Boolean).length, 1);
  eq('first reward is 50 XP', results[0]?.xp, 50);
  eq('XP 50, count 1', [store.progress().xp, store.progress().count], [50, 1]);
  eq('achievements', evaluateAchievements().filter(a => a.unlocked).map(a => a.id).sort(),
     ['first_find', 'icon_spotter']);
  eq('quests', evaluateQuests().filter(q => q.done).map(q => q.id), ['icon_hunter']);
  eq('durable copy holds exactly that one find',
     Object.keys(durableRecord(native).save.collected), ['41802']);
}

/* ── Pasting a backup link ──────────────────────────────────────────────── */
group('pasted backup link');
{
  const ids = r => r.ok ? r.entries.map(e => e.id) : r.reason;
  const all = ['287', '63', '505', '41802', '99999999'];
  eq('the full link the website gives', ids(parseBackupInput(LINK, NOW)), all);
  eq('with surrounding whitespace and a newline', ids(parseBackupInput(`  \n${LINK}\n `, NOW)), all);
  eq('the fragment only', ids(parseBackupInput(`restore=${X.backupToken}`, NOW)), all);
  eq('the bare token', ids(parseBackupInput(X.backupToken, NOW)), all);
  eq('a localhost link (same format)', ids(parseBackupInput(`http://localhost:8123/#restore=${X.backupToken}`, NOW)), all);
  eq('percent-encoded by a mail app', ids(parseBackupInput(LINK.replace(/-/g, '%2D'), NOW)), all);
  eq('verified flags kept', parseBackupInput(LINK, NOW).entries.map(e => e.verified), [true, false, true, false, false]);

  const bad = {
    '': 'empty',
    '   ': 'empty',
    'hello': 'not-a-backup',
    'https://nyatasha.github.io/blueplaques/': 'not-a-backup',
    'lu2-7z.g0m': 'not-a-backup',
    'lu1-': 'damaged',
    'lu1': 'not-a-backup',
    'https://x/#restore=': 'not-a-backup',
    'https://x/#restore=garbage': 'not-a-backup',
    'lu1-7z.g0m.1-1r.g': 'damaged',               // cut short mid-entry: day "g" is 1970
    'lu1-7z.g0m.1-1r': 'damaged',                 // cut short before the dot
    'lu1-7z.g0m.2': 'damaged',                    // unknown flag
    'lu1-7Z.G0M': 'damaged',                      // case changed by an autocorrect
    'lu1-7z.zzzz': 'damaged',                     // date far in the future
    'lu1-7z.g0m.1-1r.g0m-e1.g0n.1-w96.g0o-1njchr.g0p<script>': 'damaged',
    '{"collected":{"287":{}}}': 'not-a-backup',
  };
  for (const [input, reason] of Object.entries(bad)) {
    eq(`rejects ${JSON.stringify(input).slice(0, 48)}`, parseBackupInput(input, NOW).reason, reason);
  }
}

/* ── Import onto a populated profile, as the app does it ────────────────── */
group('import the web export onto the first-discovery profile');
{
  // Continues from the first-discovery profile above: { 41802 }.
  const before = JSON.stringify(state.saved);
  for (const input of ['lu1-7z.g0m.1-1r.g', 'hello', '', 'lu1-zzzzzz.g0m']) {
    const r = parseBackupInput(input, NOW);
    const known = r.ok ? r.entries.filter(e => state.byId.has(e.id)) : [];
    if (known.length) store.applyBackup(known);         // the app applies only known finds
  }
  eq('malformed and unknown-only pastes change nothing', JSON.stringify(state.saved), before);

  const parsed = parseBackupInput(LINK, NOW);
  const known = parsed.entries.filter(e => state.byId.has(e.id));
  eq('known entries offered', known.length, 4);
  const r1 = store.applyBackup(known);
  syncUnlocks(); syncCompletions();
  const p = store.progress();
  eq('first import: added 3 (41802 was already here)', [r1.added, r1.total], [3, 4]);
  eq('count / xp / level match the Session 1 fixture', [p.count, p.xp, p.level], [X.count, X.xp, X.level]);
  eq('verified / iconic / famous match', [p.verified, p.iconic, p.famous], [X.verified, X.iconic, X.famous]);
  eq('41802 keeps the earlier web date (website merge rule)',
     state.saved.collected['41802'].collectedAt.slice(0, 10), '2026-11-03');
  const ach = evaluateAchievements().filter(a => a.unlocked).map(a => a.id).sort();
  const quests = evaluateQuests().filter(q => q.done).map(q => q.id).sort();
  print(`    achievements after import: ${ach.join(', ')} · quests: ${quests.join(', ')}`);

  const r2 = store.applyBackup(parseBackupInput(LINK, NOW).entries.filter(e => state.byId.has(e.id)));
  eq('repeat import adds and updates nothing', [r2.added, r2.updated, r2.total], [0, 0, 4]);
  eq('…totals unchanged', [store.progress().count, store.progress().xp], [X.count, X.xp]);
  eq('…achievements unchanged', evaluateAchievements().filter(a => a.unlocked).map(a => a.id).sort(), ach);
  eq('no achievement newly unlocked by the repeat', syncUnlocks().length, 0);
  await storage.flushDurable();
  eq('durable copy holds the 4 finds', Object.keys(JSON.parse(rawStorage.get(STORAGE_KEY)).collected).sort(),
     ['287', '41802', '505', '63']);
  eq('export after import round-trips to the same 4 ids',
     parseBackupInput(encodeBackup(state.saved), NOW).entries.map(e => e.id).sort(), ['287', '41802', '505', '63']);
}

{
  // The whole link is checked in the installed app (LUReleaseFlowTests R6); JavaScriptCore has no URL class.
  group('links handed to other people use the public site (iOS release review)');
  const before = globalThis.location, env = globalThis.LU_ENV;
  globalThis.location = { href: 'http://localhost/?plaque=1', search: '' };
  globalThis.LU_ENV = undefined;
  eq('website: links keep the page address', publicBase(), 'http://localhost/?plaque=1');
  globalThis.location = { href: 'capacitor://localhost/blueplaques/index.html', search: '' };
  globalThis.LU_ENV = { publicUrl: 'https://nyatasha.github.io/blueplaques/' };
  eq('app: links use the public site', publicBase(), 'https://nyatasha.github.io/blueplaques/');
  globalThis.location = before;
  globalThis.LU_ENV = env;
}

print(`\n${failures.length ? `PROGRESS FAIL ${failures.length}` : 'PROGRESS PASS'} ${passed}`);
for (const f of failures) print(`  ✗ ${f}`);
