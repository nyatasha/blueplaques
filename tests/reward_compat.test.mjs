/**
 * Nobody loses anything when readership figures are corrected.
 *
 * Plays the same collections against the catalogue as it was (commit f831fb6,
 * tests/fixtures/readership-f831fb6.json) and as it is, with the app's own
 * rules, and checks that XP, level, achievements, quests, finds and walks never
 * go down. The same again after the old save is exported and restored on a new
 * device, where no stored achievement date can help.
 *
 *   cd tests && jsc --module-file=reward_compat.test.mjs
 */

import { rawStorage } from './env.mjs';
import { loadPlaques } from '../js/data.js';
import * as store from '../js/state.js';
import { state } from '../js/state.js';
import * as storage from '../js/storage.js';
import { FORMER_LEGENDS } from '../js/themes.js';
import { evaluate as achievements, syncUnlocks } from '../js/achievements.js';
import { evaluate as quests, syncCompletions } from '../js/quests.js';
import { encodeBackup, decodeBackup } from '../js/backup.js';
import { loadWalks, walkProgress } from '../js/walks.js';
import { STORAGE_KEY } from '../js/config.js';

let passed = 0;
const failures = [];
const check = (name, ok, detail = '') => {
  if (ok) { passed++; print(`  ok  ${name}`); return; }
  failures.push(name);
  print(`  FAIL ${name}${detail ? ` — ${detail}` : ''}`);
};
const eq = (name, a, b) => check(name, JSON.stringify(a) === JSON.stringify(b),
  `expected ${JSON.stringify(b)}, got ${JSON.stringify(a)}`);

/* ── The catalogue then and now ─────────────────────────────────────────── */
const now = await loadPlaques('data/plaques.geojson');
const then = await loadPlaques('data/plaques.geojson');
const figures = JSON.parse(readFile('fixtures/readership-f831fb6.json')).views;
for (const p of then.plaques) {
  p.views = figures[p.id] || 0;
  p.fame = p.views >= 100000 ? 3 : p.views >= 10000 ? 2 : p.views >= 1000 ? 1 : 0;
}
const use = dataset => { store.setDataset(dataset); store.invalidate(); };
const tiers = d => [0, 1, 2, 3].map(f => d.plaques.filter(p => p.fame === f).length);

use(then);
eq('the old catalogue is rebuilt exactly: 685, 195, 107, 14', tiers(then), [685, 195, 107, 14]);
const themesThen = state.themes;
eq('the former legends are the old top twenty-five',
   [...themesThen.find(t => t.id === 'legends').ids].sort(), [...FORMER_LEGENDS].sort());
use(now);
check('no plaque drops a tier', now.plaques.every(p => p.fame >= then.byId.get(p.id).fame),
      now.plaques.filter(p => p.fame < then.byId.get(p.id).fame).map(p => p.title).join());
for (const t of themesThen) {
  const today = state.themes.find(x => x.id === t.id);
  check(`collection kept: ${t.name}`, !!today && (t.id === 'legends' || [...t.ids].every(id => today.ids.has(id))));
}
const walks = await loadWalks(now.byId);

/* ── Players ────────────────────────────────────────────────────────────── */
const ids = now.plaques.map(p => p.id);
const idsOf = id => [...themesThen.find(t => t.id === id).ids];
const save = list => ({
  version: 1, unlockedAchievements: {}, completedQuests: {}, settings: {},
  collected: Object.fromEntries(list.map((id, i) =>
    [id, { collectedAt: '2026-11-01T10:00:00.000Z', verified: i % 2 === 0, seq: i + 1 }])),
});
function read() {
  store.invalidate();
  const p = store.progress();
  return {
    count: p.count, verified: p.verified, xp: p.xp, level: p.level,
    badges: achievements().filter(a => a.unlocked).map(a => a.id),
    quests: quests().filter(q => q.done).map(q => q.id),
    walks: walks.map(w => walkProgress(w).found),
  };
}
/** What was lost between two readings, or ''. */
function lost(a, b) {
  const out = [];
  if (b.count !== a.count || b.verified !== a.verified) out.push('finds');
  if (b.xp < a.xp) out.push(`xp ${a.xp}→${b.xp}`);
  if (b.level < a.level) out.push('level');
  for (const k of ['badges', 'quests']) out.push(...a[k].filter(id => !b[k].includes(id)));
  if (a.walks.some((n, i) => n !== b.walks[i])) out.push('walk');
  return out.join(', ');
}
/** The same finds: on the old site, updated in place, and restored from a backup. */
function play(list) {
  use(then); state.saved = save(list);
  const before = read();
  use(now);
  const derived = read();                    // stored dates not written yet
  const link = encodeBackup(state.saved);
  state.saved = storage.sanitiseSave(save([]));
  if (link) store.applyBackup(decodeBackup(link).entries);
  return { before, after: derived, restored: read() };
}

print('\n  representative players');
for (const [name, list] of [
  ['no progress', []],
  ['a few discoveries', ids.slice(0, 7)],
  ['one Iconic discovery', ['287']],
  ['all 14 former Iconic plaques', idsOf('icons')],
  ['all 25 former legends', idsOf('legends')],
  ['every walk finished', [...new Set(walks.flatMap(w => w.ids))]],
  ['Swinging Sixties finished', idsOf('sixties')],
  ['everything discovered', ids],
]) {
  const r = play(list);
  eq(`${name}: nothing lost on updating`, lost(r.before, r.after), '');
  eq(`${name}: nothing lost restoring an old backup`, lost(r.before, r.restored), '');
}

print('\n  hard cases');
/** Runs many collections and reports the first loss. */
function sweep(name, lists) {
  let bad = '';
  for (const list of lists) {
    const r = play(list);
    bad = lost(r.before, r.after) || lost(r.before, r.restored);
    if (bad) { bad = `${list}: ${bad}`; break; }
  }
  check(`${name} (${lists.length})`, !bad, bad);
}
const L = [...FORMER_LEGENDS];
const triples = [];
for (let a = 0; a < 25; a++) for (let b = a + 1; b < 25; b++) for (let c = b + 1; c < 25; c += 3) triples.push([L[a], L[b], L[c]]);
sweep('Set Collector earned with three former legends', triples);
let seed = 7;
const rnd = n => { seed = (seed * 48271) % 2147483647; return seed % n; };
const pick = (from, n) => { const s = new Set(); while (s.size < n) s.add(from[rnd(from.length)]); return [...s]; };
sweep('Set Completist earned with fifteen former legends', Array.from({ length: 150 }, () => pick(L, 15)));
sweep('small collections mixing legends and others',
      Array.from({ length: 400 }, () => [...new Set([...pick(L, 1 + rnd(3)), ...pick(ids, rnd(4))])]));
sweep('collections of every size', Array.from({ length: 60 }, () => pick(ids, 1 + rnd(400))));

print('\n  rewards are given once');
use(then);
state.saved = save(idsOf('icons'));
syncUnlocks(); syncCompletions();
const dated = { ...state.saved.unlockedAchievements };
rawStorage.set(STORAGE_KEY, JSON.stringify(state.saved));
use(now);
state.saved = storage.load();
store.invalidate();
const fresh = syncUnlocks().map(a => a.id);
check('updating reports no achievement a second time', fresh.every(id => !dated[id]), fresh.join());
check('earlier dates are kept', Object.entries(dated).every(([k, v]) => state.saved.unlockedAchievements[k] === v));
eq('and the next start reports none', syncUnlocks().length, 0);
eq('a plaque already found cannot be collected again', store.collect('287', true), null);
const xp = store.progress().xp;
store.applyBackup(decodeBackup(encodeBackup(state.saved)).entries);
eq('restoring your own backup adds no XP', store.progress().xp, xp);
const promoted = now.plaques.find(p => p.fame >= 2 && then.byId.get(p.id).views === 0 && !store.isCollected(p.id));
if (promoted) {
  const gained = store.collect(promoted.id, false).xp;
  eq('a new find earns what its tier says, and the total moves by exactly that', store.progress().xp - xp, gained);
  eq('  the same as anyone who had already found it', gained, store.xpFor(promoted, false));
} else check('a recovered plaque is famous or iconic', false);

print('\n  the line on an Iconic card');
{
  const top = now.plaques.filter(p => p.fame >= 3);
  check('Iconic Londoners holds exactly the Iconic tier',
        state.themes.find(t => t.id === 'icons').total === top.length && top.length > 0);
}

print(`\n${failures.length ? `COMPAT FAIL ${failures.length}` : 'COMPAT PASS'} ${passed}`);
for (const f of failures) print(`  ✗ ${f}`);
