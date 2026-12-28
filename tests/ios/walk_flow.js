/*
 * Walk-and-search flow driver, injected by tests/ios/outage_smoke.py into a
 * page that has already booted (the website or the iOS bundle). Defines
 * window.luWalkFlow(expect) → Promise<{verdict, checks}>.
 *
 * It taps what a person would: Walks tab → the fixture walk → reads stop 1's
 * address on the stop-by-stop card → Next → stop 2 → "Plaque details" → reads
 * the sheet → Next from the sheet → stop 3. Then a catalogue search. Every
 * expected value comes from the caller, which reads it from the shipped data.
 */
(function () {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const q = sel => document.querySelector(sel);
  async function until(fn, timeout = 15000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      try { const v = fn(); if (v) return v; } catch { /* not ready */ }
      await sleep(80);
    }
    return null;
  }
  const text = el => (el?.textContent || '').trim().replace(/\s+/g, ' ');

  window.luWalkFlow = async function (expect) {
    const checks = [];
    const check = (name, ok, detail = '') => { checks.push({ name, ok: !!ok, detail }); return !!ok; };
    const done = () => {
      const failed = checks.filter(c => !c.ok).length;
      return { verdict: failed === 0 ? 'PASS' : 'FAIL', passed: checks.length - failed, failed, checks };
    };
    const [s1, s2, s3] = expect.stops;

    q('.tab[data-tab="walks"]').click();
    const card = await until(() => q(`#walks-body [data-act="open-walk"][data-walk="${expect.walk}"]`));
    check('walks index lists every bundled walk',
          document.querySelectorAll('#walks-body .walk-card').length === expect.walkCount,
          `expected ${expect.walkCount}, actual ${document.querySelectorAll('#walks-body .walk-card').length}`);
    if (!check('fixture walk card present', card, expect.walk)) return done();
    card.click();

    const step = await until(() => q('#walk-step'));
    if (!check('stop-by-stop card shown', step)) return done();
    check('step 1 count', text(q('#walk-step-count')) === `Stop 1 of ${expect.stopCount}`, text(q('#walk-step-count')));
    check('step 1 name', text(q('#walk-step-title')) === s1.title, `expected "${s1.title}", actual "${text(q('#walk-step-title'))}"`);
    check('step 1 address', text(q('#walk-step-address-text')) === s1.address,
          `expected "${s1.address}", actual "${text(q('#walk-step-address-text'))}"`);
    check('previous disabled on stop 1', q('#walk-step [data-act="step-prev"]').disabled);
    check('route list keeps walking order',
          [...document.querySelectorAll('.walk-route [data-act="open-plaque"]')].map(n => n.dataset.id).join(',') === expect.ids.join(','));

    q('#walk-step [data-act="step-next"]').click();
    await until(() => q('#walk-step')?.dataset.stopIndex === '1');
    check('step 2 count', text(q('#walk-step-count')) === `Stop 2 of ${expect.stopCount}`, text(q('#walk-step-count')));
    check('step 2 name', text(q('#walk-step-title')) === s2.title, `expected "${s2.title}", actual "${text(q('#walk-step-title'))}"`);
    check('step 2 address', text(q('#walk-step-address-text')) === s2.address,
          `expected "${s2.address}", actual "${text(q('#walk-step-address-text'))}"`);

    q('#walk-step [data-act="step-details"]').click();
    // The website opens a stop's details expanded. The iOS app with its street
    // map (LU_ENV.mapFirstSheet) opens it collapsed, naming the address, so the
    // streets around the stop stay in view; expanding shows the same details.
    const mapFirst = !!window.LU_ENV?.mapFirstSheet;
    const want = mapFirst ? 'peek' : 'full';
    const open = await until(() => q('#sheet-plaque').classList.contains('open')
                                && q('#sheet-plaque').dataset.state === want);
    check(`plaque details open ${mapFirst ? 'collapsed over the map' : 'expanded'}`, open, q('#sheet-plaque')?.dataset.state);
    if (mapFirst) {
      const peekName = text(q('#plaque-body .pq-peek .pq-name'));
      check('collapsed card: stop 2 name', peekName === s2.title, `expected "${s2.title}", actual "${peekName}"`);
      const peekAddr = text(q('#plaque-body .pq-peek-addr'));
      check('collapsed card: stop 2 address', peekAddr === s2.address, `expected "${s2.address}", actual "${peekAddr}"`);
      check('collapsed card: walk strip says stop 2', /Stop 2 of/.test(text(q('#plaque-body .pq-walkstop-back'))));
      q('#plaque-body [data-act="expand"]').click();
      await until(() => q('#sheet-plaque').dataset.state === 'full');
    }
    const name = text(q('#plaque-body .pq-expanded .pq-name'));
    check('details: stop 2 name', name === s2.title, `expected "${s2.title}", actual "${name}"`);
    const addr = [...document.querySelectorAll('#plaque-body .pq-row')]
      .find(r => text(r.querySelector('dt')) === 'Address');
    check('details: stop 2 address', text(addr?.querySelector('dd')) === s2.address, text(addr?.querySelector('dd')));
    check('details: open id is stop 2', String(window.__lu.state.openPlaqueId) === s2.id,
          `expected ${s2.id}, actual ${window.__lu.state.openPlaqueId}`);
    check('details: walk strip says stop 2', /Stop 2 of/.test(text(q('#plaque-body .pq-walkstop-back'))),
          text(q('#plaque-body .pq-walkstop-back')));
    check('details: OpenPlaques credit link', [...document.querySelectorAll('#plaque-body a')]
      .some(a => text(a) === 'OpenPlaques' && /openplaques\.org/.test(a.href)));

    q('#plaque-body [data-act="walk-next"]').click();
    await until(() => String(window.__lu.state.openPlaqueId) === s3.id);
    check('sheet Next moves to stop 3', String(window.__lu.state.openPlaqueId) === s3.id,
          `expected ${s3.id}, actual ${window.__lu.state.openPlaqueId}`);
    q('#plaque-body [data-act="walk-prev"]').click();
    await until(() => String(window.__lu.state.openPlaqueId) === s2.id);
    check('sheet Previous returns to stop 2', String(window.__lu.state.openPlaqueId) === s2.id);
    q('#plaque-close')?.click();
    await sleep(300);

    // Catalogue search, from the bundled data.
    q('.tab[data-tab="map"]').click();
    const input = q('#search');
    input.focus();
    input.value = '';
    for (const ch of expect.search.query) {
      input.value += ch;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await sleep(30);
    }
    const hit = await until(() => [...document.querySelectorAll('#suggest .sg-item[data-kind="plaque"]')]
      .find(el => el.textContent.includes(expect.search.title)));
    check('search offers the fixture plaque', hit, text(hit));
    if (hit) {
      hit.click();
      await until(() => String(window.__lu.state.openPlaqueId) === expect.search.id);
      check('search result opens the fixture', String(window.__lu.state.openPlaqueId) === expect.search.id,
            `expected ${expect.search.id}, actual ${window.__lu.state.openPlaqueId}`);
      q('#plaque-close')?.click();
      await sleep(300);
    }

    // A category, found through the same search field.
    const c = expect.category;
    input.focus();
    input.value = '';
    for (const ch of c.query) {
      input.value += ch;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await sleep(30);
    }
    const catHit = await until(() => [...document.querySelectorAll('#suggest .sg-item[data-kind="category"]')]
      .find(el => el.textContent.includes(c.label)));
    check('search offers the category', catHit, text(catHit));
    if (catHit) {
      catHit.click();
      await until(() => window.__lu.state.filters.categories.has(c.slug));
      check('category filter applied', window.__lu.state.filters.categories.has(c.slug),
            [...window.__lu.state.filters.categories].join(','));
      const count = text(q('#map-count'));
      check('category count matches the catalogue', count.includes(String(c.count)),
            `expected ${c.count}, counter "${count}"`);
    }
    check('no walks dropped at load', (window.__lu.walkProblems?.() || []).length === 0,
          JSON.stringify(window.__lu.walkProblems?.()));
    return done();
  };
})();
