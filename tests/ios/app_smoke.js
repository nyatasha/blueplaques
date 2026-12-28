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

// Every fetch the app makes, and whether it returned data. WKWebView keeps no
// resource-timing entries for capacitor:// files, so the map reads are counted
// here. This runs before the map renderer loads; a missed read fails the check.
const fetched = [];
const appFetch = window.fetch;
window.fetch = async function (input, init) {
  const entry = { url: new URL(input?.url ?? input, document.baseURI), ok: false };
  fetched.push(entry);
  const response = await appFetch.call(this, input, init);
  entry.ok = response.ok;
  return response;
};

async function run() {
  const checks = [];
  const check = (name, ok, detail = '') => {
    checks.push({ name, ok: !!ok, detail });
    log(ok ? 'ok  ' : 'FAIL', name, detail);
  };

  log('start', location.href);
  check('base path is /blueplaques/', location.pathname.startsWith('/blueplaques/'), location.pathname);
  check('packaged env active, bundled street map', window.LU_ENV?.packaged === 'ios'
        && window.LU_ENV?.basemap === 'pmtiles', JSON.stringify(window.LU_ENV));

  const booted = await until(() => window.__lu && q('#boot')?.hidden, 40000);
  check('app booted from the bundled catalogue', booted, `${window.__lu?.state.plaques.length} plaques`);
  if (!booted) return finish(checks);

  // The street map, not plaque dots on grey: tiles drawn from the bundled
  // file, holding the colours only map features get (js/basemap-style.js).
  const drawn = await until(() => { const e = basemapEvidence(); return e.ok ? e : null; }, 30000);
  const ev = drawn || basemapEvidence();
  check('street map drawn under the plaques (water, streets, parks)', drawn,
        `tiles=${ev.tiles} water=${ev.water}% street=${ev.street}% park=${ev.park}% colours=${ev.colours}`);
  const mapReads = fetched.filter(e => e.url.pathname.includes('/basemap/london.pmtiles'));
  check('map read from the bundled file', mapReads.some(e => e.ok)
        && mapReads.every(e => e.url.protocol === location.protocol && e.url.host === location.host), `${mapReads.length} reads`);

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

  const remote = [...new Set([...performance.getEntriesByType('resource').map(e => new URL(e.name).host),
    ...fetched.map(e => e.url.host)].filter(h => h && h !== location.host))];
  check('no remote resources loaded', remote.length === 0, remote.join(', ') || 'none');
  // The photo allowlist is empty: no image, no empty frame, no photo claim on the card.
  const sheet = q('#sheet-plaque');
  const media = [...sheet.querySelectorAll('img, picture, figure, [class*="thumb"], [class*="hero"], [class*="photo"]')];
  check('plaque card has its text and no photo or empty frame', media.length === 0
        && sheet.textContent.includes(FIXTURE.name) && !/photo/i.test(sheet.textContent), media.map(m => m.className).join(', '));
  check('catalogue holds no photo field', !window.LU_CARD_MEDIA
        && window.__lu.state.plaques.every(p => !Object.keys(p).some(k => /photo/i.test(k))));
  check('no image tiles (the map is drawn, not downloaded)', !document.querySelector('img.leaflet-tile'));
  return finish(checks);
}

/**
 * What the drawn map tiles contain. Samples every 7th pixel of each canvas
 * tile the street-map layer has drawn and counts pixels close to the style's
 * water, street and park colours, plus distinct colours. Plaque dots on the
 * plain grey background draw no canvas tiles at all, so they score 0.
 */
function basemapEvidence() {
  const tiles = [...document.querySelectorAll('canvas.leaflet-tile')].filter(c => c.width > 0);
  const near = (d, i, [r, g, b], tol) => Math.abs(d[i] - r) <= tol && Math.abs(d[i + 1] - g) <= tol && Math.abs(d[i + 2] - b) <= tol;
  let n = 0, water = 0, street = 0, park = 0;
  const colours = new Set();
  for (const c of tiles) {
    const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
    for (let i = 0; i < d.length; i += 4 * 7) {
      if (d[i + 3] < 200) continue;
      n++;
      colours.add((d[i] >> 4) << 8 | (d[i + 1] >> 4) << 4 | d[i + 2] >> 4);
      if (near(d, i, [167, 200, 228], 14)) water++;
      else if (near(d, i, [255, 255, 255], 4)) street++;
      else if (near(d, i, [217, 232, 208], 10) || near(d, i, [195, 224, 181], 10)) park++;
    }
  }
  const pct = v => (n ? Math.round(1000 * v / n) / 10 : 0);
  const e = { tiles: tiles.length, water: pct(water), street: pct(street), park: pct(park), colours: colours.size };
  e.ok = e.tiles >= 4 && e.water >= 0.3 && e.street >= 2 && e.park >= 0.3 && e.colours >= 12;
  return e;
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
