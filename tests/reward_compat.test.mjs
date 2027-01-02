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
import { FORMER_SETS } from '../js/themes.js';
import { evaluate as achievements, syncUnlocks } from '../js/achievements.js';
import { evaluate as quests, syncCompletions } from '../js/quests.js';
import { encodeBackup, decodeBackup } from '../js/backup.js';
import { loadWalks, walkProgress } from '../js/walks.js';
import { xpForLevel } from '../js/config.js';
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
for (const [id, ids] of Object.entries(FORMER_SETS)) {
  eq(`the former list of ${id} is the one the old site had`, [...ids].sort(), [...themesThen.find(t => t.id === id).ids].sort());
}
use(now);
check('no plaque drops a tier', now.plaques.every(p => p.fame >= then.byId.get(p.id).fame),
      now.plaques.filter(p => p.fame < then.byId.get(p.id).fame).map(p => p.title).join());
for (const t of themesThen) {
  const today = state.themes.find(x => x.id === t.id);
  check(`collection kept: ${t.name}`, !!today && (t.id === 'legends' || [...t.ids].every(id => today.ids.has(id))));
}
eq('exactly the sets whose list changed have a former list', state.themes.filter(t => {
  const was = themesThen.find(x => x.id === t.id).ids;
  return was.size !== t.ids.size || [...was].some(id => !t.ids.has(id));
}).map(t => t.id).sort(), Object.keys(FORMER_SETS).sort());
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
const L = [...FORMER_SETS.legends];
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

print('\n  a set finished before its list changed');
{
  const dated = (list, when) => { const s = save(list); list.forEach((id, i) => { s.collected[id].collectedAt = typeof when === 'function' ? when(i) : when; }); return s; };
  const earlier = (saved, id) => { state.saved = saved; store.invalidate(); return store.progress().themes.find(t => t.id === id).earlier; };
  const done = (saved, id) => { const e = earlier(saved, id); return e.found === e.total; };
  for (const [id, ids] of Object.entries(FORMER_SETS)) {
    const all = [...ids];
    eq(`${id}: everything found before is recognised`, done(dated(all, '2026-11-01T10:00:00.000Z'), id), true);
    eq(`${id}: the last one found on the day of the change too`, done(dated(all, i => (i ? '2026-11-01T10:00:00.000Z' : '2027-01-01T23:59:59.999Z')), id), true);
    eq(`${id}: one plaque short is not`, done(dated(all.slice(1), '2026-11-01T10:00:00.000Z'), id), false);
    eq(`${id}: nor the last one found the day after`, done(dated(all, i => (i ? '2026-11-01T10:00:00.000Z' : '2027-01-02T00:00:00.000Z')), id), false);
    eq(`${id}: nor somebody new who finds the old list now`, done(dated(all, '2027-03-01T10:00:00.000Z'), id), false);
    eq(`${id}: a find whose date was damaged proves nothing`, done(storage.sanitiseSave({ collected: { ...dated(all, '2026-11-01T10:00:00.000Z').collected, [all[0]]: { verified: true } } }), id), false);
    const mine = dated(all, i => (i ? '2026-11-01T10:00:00.000Z' : '2027-01-01T23:30:00.000Z'));
    state.saved = mine; store.invalidate();
    const before = read(), link = encodeBackup(mine);
    state.saved = storage.sanitiseSave(save([])); store.applyBackup(decodeBackup(link).entries);
    eq(`${id}: the same after restoring a backup on a new device`, [done(state.saved, id), lost(before, read())], [true, '']);
  }
  state.saved = save([]); store.resetProgress();
  eq('after a reset nothing is recognised', store.progress().themes.filter(t => t.earlier?.found).length, 0);
  eq('a set that never changed has no former list', store.progress().themes.filter(t => t.earlier).length, 4);
}

print('\n  the reward model of version 1, frozen 2027-01-02');
{
  eq('1,001 plaques, all different', [now.plaques.length, new Set(ids).size], [1001, 1001]);
  eq('33 Iconic, 226 Famous, 742 Standard', [3, 2].map(f => tiers(now)[f]).concat(tiers(now)[0] + tiers(now)[1]), [33, 226, 742]);
  eq('XP per find', [[3, 50], [2, 25], [1, 10], [0, 10]].every(([f, xp]) => now.plaques.filter(p => p.fame === f)
    .every(p => store.xpFor(p, false) === xp && store.xpFor(p, true) === xp + 10)), true);
  state.saved = save(ids); store.invalidate();
  eq('everything seen: 14,720 XP', store.progress().xp - 10 * store.progress().verified, 14720);
  Object.values(state.saved.collected).forEach(c => { c.verified = true; }); store.invalidate();
  const p = store.progress();
  eq('everything verified: 24,730 XP, level 30', [p.xp, p.level], [24730, 30]);
  check('  and level 31 is out of reach', xpForLevel(31) > p.xp);
  eq('everything found finishes every set, achievement and quest',
     [p.themes.every(t => t.found === t.total), achievements().every(a => a.unlocked), quests().every(q => q.done)], [true, true, true]);
  eq('the four walks', Object.fromEntries(walks.map(w => [w.slug, w.ids.join()])), {
    'bloomsbury-writers': '426,186,664,577,161,307,559,409',
    'chelsea-riverside': '287,63,505,52362,70,380,203,473',
    'mayfair-handel-to-hendrix': '6,22,297,599,4866,337,595',
    'hampstead-village': '629,231,371,165,105,474,1758,469',
  });
  const notes = Object.keys(JSON.parse(readFile('../data/iconic-notes.json'))).filter(k => !k.startsWith('_'));
  eq('16 discovery notes, each on a plaque', [notes.length, notes.every(id => now.byId.has(id))], [16, true]);
}

print('\n  the line on an Iconic card');
{
  const top = now.plaques.filter(p => p.fame >= 3);
  check('Iconic Londoners holds exactly the Iconic tier',
        state.themes.find(t => t.id === 'icons').total === top.length && top.length > 0);
}

print(`\n${failures.length ? `COMPAT FAIL ${failures.length}` : 'COMPAT PASS'} ${passed}`);
for (const f of failures) print(`  ✗ ${f}`);
