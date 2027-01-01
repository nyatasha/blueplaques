/**
 * iOS port — behavioural baseline.
 *
 * Pins the game behaviour the Capacitor build must preserve, using one real
 * plaque and one real walk, before any iOS work changes the code:
 *
 *   search   → correct stable plaque id
 *   route    → correct ordered stops
 *   repeat discovery → expected reward (and no second reward)
 *   persistence + backup format, via a synthetic progress fixture
 *
 * Run (from the repo root):
 *   cd tests && /System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc \
 *     --module-file=ios/baseline.test.mjs
 *
 * Exits by printing BASELINE PASS n / BASELINE FAIL n. Expected values are
 * literals taken from data/walks.json, the README walk table and an
 * independent Python computation, not from the code under test.
 */

import { rawStorage } from '../env.mjs';
import { STORAGE_KEY, XP, BASEMAP, PMTILES_BASEMAP, activeBasemap } from '../../js/config.js';
import * as storage from '../../js/storage.js';
import { loadPlaques } from '../../js/data.js';
import * as store from '../../js/state.js';
import { state } from '../../js/state.js';
import { buildSuggestions } from '../../js/search.js';
import { loadWalks, walkBySlug, walkProgress, formatWalkDistance, nextToFind } from '../../js/walks.js';
import { parseSession, WALK_KEY } from '../../js/walk-session.js';
import { directionsUrl } from '../../js/geo.js';
import { evaluate as evaluateQuests } from '../../js/quests.js';
import { syncUnlocks } from '../../js/achievements.js';
import { encodeBackup, decodeBackup, mergeBackup } from '../../js/backup.js';

let passed = 0;
const failures = [];
const check = (name, ok, detail = '', okDetail = '') => {
  if (ok) { passed++; print(`  ok  ${name}${okDetail ? ` — ${okDetail}` : ''}`); return; }
  failures.push(`${name}${detail ? ` — ${detail}` : ''}`);
  print(`  FAIL ${name}${detail ? ` — ${detail}` : ''}`);
};
// Prints expected and actual on both outcomes, so a passing log is evidence too.
const eq = (name, actual, expected) =>
  check(name, JSON.stringify(actual) === JSON.stringify(expected),
        `expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`,
        `expected ${JSON.stringify(expected)}, actual ${JSON.stringify(actual)}`);
const group = t => print(`\n  ${t}`);

const PLAQUE = { id: '41802', title: 'Freddie Mercury', fame: 3 };
const WALK = {
  slug: 'chelsea-riverside',
  ids: ['287', '63', '505', '52362', '70', '380', '203', '473'],
  names: ['Oscar Wilde', 'George Eliot', 'Algernon Charles Swinburne', 'Bob Marley',
          'Alexander Fleming', 'Elizabeth Gaskell', 'James Abbott McNeill Whistler',
          'Sylvia Pankhurst'],
  distance: '2 km',     // README walk table
  minutes: 25,          // README walk table
};

function freshSave() {
  rawStorage.clear();
  state.saved = storage.load();
  store.invalidate();
}

/* ── Catalogue ──────────────────────────────────────────────────────────── */
group('catalogue');
const dataset = await loadPlaques('data/plaques.geojson');
store.setDataset(dataset);
eq('catalogue holds 1,001 plaques', state.plaques.length, 1001);
eq('every id is unique', new Set(state.plaques.map(p => p.id)).size, 1001);
check('every id is a decimal OpenPlaques id (backup format needs numeric ids)',
      state.plaques.every(p => /^[0-9]+$/.test(p.id)));
eq('chosen plaque resolves by id', state.byId.get(PLAQUE.id)?.title, PLAQUE.title);
eq('chosen plaque is Iconic', state.byId.get(PLAQUE.id)?.fame, PLAQUE.fame);

const walks = await loadWalks(state.byId);
eq('4 walks resolve', walks.length, 4);
eq('31 walk stops in total', walks.reduce((n, w) => n + w.ids.length, 0), 31);

/* ── Search → id ────────────────────────────────────────────────────────── */
group('search → id');
const firstPerson = q => buildSuggestions(q).find(r => r.kind === 'plaque');
eq('"freddie mercury" → 41802', firstPerson('freddie mercury')?.id, PLAQUE.id);
eq('"Freddie" (case-insensitive) → 41802', firstPerson('Freddie')?.id, PLAQUE.id);
eq('"mercury" (surname) → 41802', firstPerson('mercury')?.id, PLAQUE.id);
eq('"oscar wilde" → 287', firstPerson('oscar wilde')?.id, '287');
check('suggestion carries the static page url',
      /^plaques\/freddie-mercury-41802\/$/.test(firstPerson('freddie mercury')?.url || ''),
      firstPerson('freddie mercury')?.url);
eq('one-letter query yields nothing', buildSuggestions('f').length, 0);

/* ── Route → ordered stops ──────────────────────────────────────────────── */
group('route → ordered stops');
const walk = walkBySlug(WALK.slug);
check('walk resolves by slug', !!walk);
eq('stop ids in walking order', walk?.ids, WALK.ids);
eq('stop names in walking order', walk?.stops.map(s => s.plaque.title), WALK.names);
eq('derived distance', formatWalkDistance(walk), WALK.distance);
eq('derived walking time', walk?.minutes, WALK.minutes);
{
  for (const { plaque } of walk.stops) {
    const url = decodeURIComponent(directionsUrl(plaque));
    check(`directions to ${plaque.id} go to its own coordinates and nowhere else`,
          url.includes(`destination=${plaque.lat},${plaque.lng}&`) && !/origin|waypoints/.test(url), url);
  }
}

/* ── The walk in progress (js/walk-session.js) ──────────────────────────── */
{
  const ids = walk.ids, last = ids.length - 1;
  eq('next to find, nothing found, is the following stop', nextToFind(walk, 0), 1);
  eq('from the last stop it wraps to the first', nextToFind(walk, last), 0);
  const ok = { version: 1, walk: walk.slug, stop: ids[2] };
  eq('a saved walk reads back', parseSession(JSON.stringify(ok)).session?.stop, ids[2]);
  for (const [name, text] of Object.entries({
    'not JSON': '{"version":1,', 'an array': '[]', 'a number': '7', 'null': 'null',
    'a later version': JSON.stringify({ ...ok, version: 2 }),
    'a walk that no longer exists': JSON.stringify({ ...ok, walk: 'gone' }),
    'no walk': JSON.stringify({ version: 1, stop: ids[0] }),
  })) eq(`damaged save is dropped: ${name}`, parseSession(text).session, null);
  const moved = parseSession(JSON.stringify({ ...ok, stop: 'not-a-stop' })).session;
  eq('a stop no longer on the walk keeps the walk, at the first stop to find', moved?.stop, ids[0]);
  eq('nothing saved is not damage', parseSession(null).damaged, false);
  check('the key is its own, outside the progress save', WALK_KEY === 'londonUncovered:walk:v1' && WALK_KEY !== STORAGE_KEY);
}

/* ── Repeat discovery → expected reward ─────────────────────────────────── */
group('repeat discovery → reward');
freshSave();
{
  const first = store.collect(PLAQUE.id, false);
  eq('first collect of an Iconic plaque earns 50 XP', first?.xp, XP.iconic);
  eq('…progress shows 50 XP', store.progress().xp, 50);
  eq('…count is 1', store.progress().count, 1);
  const newlyUnlocked = syncUnlocks().map(a => a.id).sort();
  eq('…unlocks First Find and Icon Spotter', newlyUnlocked, ['first_find', 'icon_spotter']);
  check('…completes the Icon Hunter quest',
        evaluateQuests().find(q => q.id === 'icon_hunter')?.done === true);

  eq('repeat collect returns null (no reward)', store.collect(PLAQUE.id, false), null);
  eq('…XP unchanged', store.progress().xp, 50);
  eq('…count unchanged', store.progress().count, 1);
  eq('…no achievement fires twice', syncUnlocks().length, 0);

  // Observed rule, recorded rather than judged: a plaque first marked as seen
  // cannot later be upgraded to verified by collecting it again on location.
  eq('repeat collect as verified also returns null', store.collect(PLAQUE.id, true), null);
  eq('…stays unverified, XP still 50',
     [store.collectionEntry(PLAQUE.id).verified, store.progress().xp], [false, 50]);

  const entry = state.saved.collected[PLAQUE.id];
  const merged = mergeBackup(state.saved,
    [{ id: PLAQUE.id, collectedAt: entry.collectedAt, verified: false }],
    { knownIds: new Set(state.byId.keys()) });
  store.invalidate();
  eq('restoring the same find adds nothing', [merged.added, merged.updated], [0, 0]);
  eq('…XP still 50', store.progress().xp, 50);

  const verifiedWilde = store.collect('287', true);
  eq('a verified Iconic find earns 50 + 10', verifiedWilde?.xp, XP.iconic + XP.verified);
}

/* ── Persistence fixture ────────────────────────────────────────────────── */
group('synthetic progress fixture');
{
  const fixture = JSON.parse(readFile('ios/fixtures/progress-v1.json'));
  eq('fixture targets the live storage key', fixture.storageKey, STORAGE_KEY);
  rawStorage.clear();
  rawStorage.set(STORAGE_KEY, JSON.stringify(fixture.save));
  state.saved = storage.load();
  store.invalidate();
  const p = store.progress();
  const x = fixture.expected;
  eq('count ignores the id missing from the dataset', p.count, x.count);
  eq('xp', p.xp, x.xp);
  eq('level', p.level, x.level);
  eq('verified', p.verified, x.verified);
  eq('iconic', p.iconic, x.iconic);
  eq('famous', p.famous, x.famous);
  for (const [id, xp] of Object.entries(x.xpBreakdown)) {
    eq(`xp for ${id}`, store.xpFor(state.byId.get(id), state.saved.collected[id].verified), xp);
  }
  eq('unknown top-level field is not carried into the loaded save',
     Object.hasOwn(state.saved, 'futureField'), false);
  eq('walk progress is derived from the collection',
     walkProgress(walkBySlug(WALK.slug)).found, x.chelseaRiversideFound);

  const token = encodeBackup(state.saved);
  eq('backup token (export format lu1)', token, x.backupToken);
  const decoded = decodeBackup(token);
  eq('token decodes to 5 entries', decoded?.entries.length, 5);

  // Restore into an empty save, as a second device would.
  const target = { version: 1, collected: {}, unlockedAchievements: {}, completedQuests: {}, settings: {} };
  const result = mergeBackup(target, decoded.entries, { knownIds: new Set(state.byId.keys()) });
  eq('restore adds the 4 known finds and drops the unknown id', [result.added, result.total], [4, 4]);
  eq('restore keeps day resolution and verified flags',
     Object.fromEntries(Object.entries(target.collected).map(([id, e]) => [id, [e.collectedAt.slice(0, 10), e.verified]])),
     { '287': ['2026-11-01', true], '63': ['2026-11-01', false],
       '505': ['2026-11-02', true], '41802': ['2026-11-03', false] });
}

/* ── Basemap: website tiles never reach a packaged app ──────────────────── */
group('basemap');
{
  const withEnv = env => { globalThis.LU_ENV = env; const b = activeBasemap(); delete globalThis.LU_ENV; return b; };
  check('website: OpenStreetMap tiles', withEnv(undefined) === BASEMAP
        && BASEMAP.url === 'https://tile.openstreetmap.org/{z}/{x}/{y}.png');
  check('app: the bundled offline map', withEnv({ packaged: 'ios', basemap: 'pmtiles' }) === PMTILES_BASEMAP);
  for (const basemap of [undefined, 'none', 'osm', 'raster', '']) {
    eq(`app with basemap ${JSON.stringify(basemap)}: no tile server`, withEnv({ packaged: 'ios', basemap }).url ?? null, null);
  }
}

print(`\n${failures.length ? `BASELINE FAIL ${failures.length}` : 'BASELINE PASS'} ${passed}`);
for (const f of failures) print(`  ✗ ${f}`);
