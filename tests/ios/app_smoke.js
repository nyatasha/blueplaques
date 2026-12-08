/*
 * On-device smoke driver for the iOS app. Not part of the release bundle: only
 * `python3 scripts/ios/build_www.py --with-smoke` copies it in, as
 * www/blueplaques/js/ios-smoke.js.
 *
 * It uses the installed app the way a person would: types the Session 1
 * fixture's name into the search field, taps the matching suggestion and opens
 * the detail sheet. Then it asserts the sheet shows that plaque's name and that
 * the open plaque is its id. The result goes to console.log, which Capacitor
 * prints to the app's stdout as "⚡️  [log] - LU_SMOKE …", and
 * tests/ios/sim_smoke.sh reads it from `simctl launch --console-pty`. The
 * expanded sheet is left on screen for the screenshot.
 *
 * The same file runs in desktop Chrome against www/ (tests/ios/bundle_smoke.py),
 * so the driver itself is tested before it reaches a simulator.
 */

const FIXTURE = { id: '41802', name: 'Freddie Mercury', query: 'freddie mercury' };  // baseline Session 1

const log = (...parts) => console.log('LU_SMOKE', ...parts);
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(fn, timeout = 20000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    try { const v = fn(); if (v) return v; } catch { /* not ready */ }
    await sleep(100);
  }
  return null;
}
const q = sel => document.querySelector(sel);

async function run() {
  const checks = [];
  const check = (name, ok, detail = '') => {
    checks.push({ name, ok: !!ok, detail });
    log(ok ? 'ok  ' : 'FAIL', name, detail);
  };

  log('start', location.href);
  check('base path is /blueplaques/', location.pathname.startsWith('/blueplaques/'), location.pathname);
  check('packaged env active', window.LU_ENV?.packaged === 'ios' && window.LU_ENV?.basemap === 'none',
        JSON.stringify(window.LU_ENV));

  const booted = await until(() => window.__lu && q('#boot')?.hidden, 40000);
  check('app booted from the bundled catalogue', booted, `${window.__lu?.state.plaques.length} plaques`);
  if (!booted) return finish(checks);

  // Type the query one character at a time, as a keyboard would.
  const input = q('#search');
  input.focus();
  input.value = '';
  for (const ch of FIXTURE.query) {
    input.value += ch;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await sleep(40);
  }
  const hit = await until(() => [...document.querySelectorAll('#suggest .sg-item[data-kind="plaque"]')]
    .find(el => el.textContent.includes(FIXTURE.name)));
  check('search offers the fixture plaque', hit, hit?.textContent.trim().replace(/\s+/g, ' '));
  if (!hit) return finish(checks);

  hit.click();
  const open = await until(() => q('#sheet-plaque').classList.contains('open'));
  check('tapping it opens the detail sheet', open);
  q('#plaque-body [data-act="expand"]')?.click();
  await sleep(600);

  const shownName = q('#plaque-body .pq-expanded .pq-name')?.textContent.trim()
                 || q('#plaque-body .pq-name')?.textContent.trim();
  check('detail sheet shows the fixture name', shownName === FIXTURE.name,
        `expected "${FIXTURE.name}", actual "${shownName}"`);
  const openId = window.__lu.state.openPlaqueId;
  check('open plaque is the fixture id', String(openId) === FIXTURE.id,
        `expected "${FIXTURE.id}", actual "${openId}"`);

  const remote = [...new Set(performance.getEntriesByType('resource')
    .map(e => new URL(e.name).host).filter(h => h && h !== location.host))];
  check('no remote resources loaded', remote.length === 0, remote.join(', ') || 'none');
  check('no tiles or photos in the page',
        !document.querySelector('.leaflet-tile, img.pq-hero, img.pq-thumb, img.recent-thumb'));
  return finish(checks);
}

function finish(checks) {
  const failed = checks.filter(c => !c.ok).length;
  const verdict = failed === 0 && checks.length > 0 ? 'PASS' : 'FAIL';
  const result = { verdict, passed: checks.length - failed, failed, checks,
                   id: window.__lu?.state.openPlaqueId ?? null, href: location.href };
  window.__luSmoke = result;
  log(`RESULT ${verdict} passed=${result.passed} failed=${failed} id=${result.id}`);
  return result;
}

run().catch(e => { log('RESULT FAIL exception', String(e && e.stack || e)); window.__luSmoke = { verdict: 'FAIL', error: String(e) }; });
