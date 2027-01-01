/**
 * Walks tab — the curated self-guided walks.
 *
 * Two views inside one screen: an index of walk cards, and one walk in full.
 * Neither holds any state of its own beyond which walk is open; progress comes
 * from the collection through walkProgress(), so collecting a plaque anywhere
 * in the app moves every walk that contains it.
 */

import { allWalks, walkBySlug, walkProgress, formatWalkDistance, formatDuration,
         walkFacts, routeDirectionsUrl, MINUTES_PER_STOP } from './walks.js';
import { state, isCollected } from './state.js';
import { formatDistance } from './geo.js';
import { qs, esc, delegate, plaqueRow, opensElsewhere, fmtNumber,
         toast, announce } from './ui.js';
import { icon } from './icons.js';
import { trackEvent } from './analytics.js';
import { publicBase } from './config.js';
import { routeMapEnabled, mountRouteMap, selectStop, showFullRoute, routeOverviewHtml, suspendRouteMap } from './walk-route-map.js';

let handlers = {};
let openSlug = null;
/** The stop the stop-by-stop card shows, per walk (0-based). Not persisted. */
const stepBySlug = new Map();

// A real space after each dot, so the line can wrap between facts and a screen
// reader pauses there; each fact itself stays on one line.
const meta = walk => walkFacts(walk).map(f => `<span class="walk-meta-item">${esc(f)}</span>`)
  .join('<span class="dotsep">·</span> ');

const ESTIMATE_NOTE = `Distances and times are estimates from street-map walking routes, not measured on
  the ground. The time to allow includes about ${MINUTES_PER_STOP} minutes at each plaque; museum visits are extra.
  We have not checked the routes for step-free access.`;

/** Walks whose practical details are open, so a redraw does not close them. */
const practicalOpen = new Set();

/* ── Index ─────────────────────────────────────────────────────────────── */

function walkCard(walk) {
  const p = walkProgress(walk);
  return `
    <a class="walk-card${p.complete ? ' complete' : ''}" href="walks/${esc(walk.slug)}/"
       data-act="open-walk" data-walk="${esc(walk.slug)}">
      <span class="walk-card-top">
        <span class="collection-chip${p.complete ? ' gold' : ''}">${icon(walk.icon)}</span>
        <span class="walk-card-area">${esc(walk.area)}</span>
      </span>
      <span class="walk-card-name">${esc(walk.name)}</span>
      <span class="walk-card-tag">${esc(walk.tagline)}</span>
      <span class="walk-meta">${meta(walk)}</span>
      ${walk.start.near ? `<span class="walk-card-start">Starts near ${esc(walk.start.near)}</span>` : ''}
      ${p.found ? `
        <span class="bar${p.complete ? ' gold' : ''}"><i style="width:${(p.percent * 100).toFixed(0)}%"></i></span>
        <span class="walk-card-progress">${p.complete
          ? `${icon('check')} Walk complete`
          : `${p.found} of ${p.total} stops collected`}</span>` : ''}
      <span class="collection-go">${p.found ? 'Continue this walk' : 'See the walk'} ${icon('arrowRight')}</span>
    </a>`;
}

function renderIndex() {
  const walks = allWalks();
  qs('#walks-body').innerHTML = `
    <h1 class="screen-title">Walks</h1>
    <p class="screen-sub">${walks.length
      ? `${walks.length} curated routes through London, built from the plaques on the map.`
      : 'Walks could not be loaded. The map is unaffected.'}</p>
    ${walks.map(walkCard).join('')}
    ${walks.length ? `<p class="walk-note">${ESTIMATE_NOTE}</p>` : ''}`;
}

/* ── One walk ──────────────────────────────────────────────────────────── */

/** What the walk is and what it takes: the same block on the website and in the app. */
function walkHeader(walk) {
  return `
    <button type="button" class="walk-back" data-act="back">${icon('back')} All walks</button>

    <p class="eyebrow">${esc(walk.area)}</p>
    <h1 class="screen-title">${esc(walk.name)}</h1>
    <p class="screen-sub">${esc(walk.tagline)}</p>

    <div class="walk-facts">
      <div class="walk-fact"><b>${esc(formatWalkDistance(walk))}</b><span>${walk.stops.length} plaques</span></div>
      <div class="walk-fact"><b>${walk.minutes} min</b><span>walking</span></div>
      <div class="walk-fact"><b>${esc(formatDuration(walk.visitMinutes))}</b><span>to allow</span></div>
    </div>

    <p class="walk-intro">${esc(walk.intro)}</p>
    ${practicalBlock(walk)}`;
}

/**
 * Start and finish are always in view; how to get there and what to expect on
 * the way are one tap away. All of it is in walks.json, so it reads the same
 * with no connection.
 */
function practicalBlock(walk) {
  if (!walk.start.at || !walk.finish.at) return '';
  return `
    <details class="walk-practical card" data-walk="${esc(walk.slug)}"${practicalOpen.has(walk.slug) ? ' open' : ''}>
      <summary>
        <span class="walk-ends">
          <span><b>Start</b> ${esc(walk.start.at)}</span>
          <span><b>Finish</b> ${esc(walk.finish.at)}</span>
        </span>
        <span class="walk-practical-more">Getting there and what to expect ${icon('chevronR')}</span>
      </summary>
      <dl>
        <dt>Getting to the start</dt><dd>${esc(walk.start.travel)}</dd>
        <dt>Leaving from the finish</dt><dd>${esc(walk.finish.travel)}</dd>
        <dt>Route</dt><dd>${esc(walk.shape)}: it does not return to the start.</dd>
        <dt>Good to know</dt>
        ${walk.goodToKnow.map(text => `<dd>${esc(text)}</dd>`).join('')}
      </dl>
    </details>`;
}

export function walkStep(slug) {
  const walk = walkBySlug(slug);
  if (!walk) return 0;
  const i = stepBySlug.get(slug) ?? 0;
  return Math.min(Math.max(i, 0), walk.stops.length - 1);
}

export function setWalkStep(slug, index) {
  const walk = walkBySlug(slug);
  if (!walk) return 0;
  const i = Math.min(Math.max(Number(index) || 0, 0), walk.stops.length - 1);
  stepBySlug.set(slug, i);
  return i;
}

/**
 * Stop by stop: one stop at a time, with its address and the way to the next.
 *
 * Built only from the bundled catalogue and walks.json, so it reads the same
 * when the map has no tiles (on the web the tile host can fail). The address is
 * the thing a walker needs on the pavement, so it is the largest line after the
 * name and it can be selected and copied.
 */
function stepCard(walk) {
  const i = walkStep(walk.slug);
  const { plaque, note } = walk.stops[i];
  const prev = i > 0 ? walk.stops[i - 1].plaque : null;
  const next = i < walk.stops.length - 1 ? walk.stops[i + 1].plaque : null;
  const done = isCollected(plaque.id);
  return `
    <section class="walk-step card" id="walk-step" aria-labelledby="walk-step-title"
             data-stop-index="${i}" data-stop-id="${esc(plaque.id)}">
      <div class="walk-step-head">
        <span class="eyebrow" id="walk-step-count">Stop ${i + 1} of ${walk.stops.length}</span>
        ${done ? `<span class="badge badge-found">${icon('check')} Found</span>` : ''}
      </div>
      <h2 class="walk-step-name" id="walk-step-title">${esc(plaque.title)}</h2>
      ${plaque.dates ? `<p class="walk-step-dates">${esc(plaque.dates)}</p>` : ''}
      <div class="walk-step-address">
        <span class="walk-step-label">Address</span>
        <p id="walk-step-address-text">${esc(plaque.address || 'No street address recorded')}</p>
        ${plaque.address ? `<button type="button" class="btn-ghost btn-sm" data-act="copy-address"
            aria-label="Copy the address of ${esc(plaque.title)}">Copy address</button>` : ''}
      </div>
      ${note ? `<p class="walk-step-note">${esc(note)}</p>` : ''}
      <p class="walk-step-next">${next
        ? `${icon('footsteps')} <span>Next: <b>${esc(next.title)}</b>${
            next.address ? `, ${esc(next.address)}` : ''}<span class="dotsep">·</span>about ${
            esc(formatDistance(walk.stops[i + 1].leg))} on foot</span>`
        : `${icon('check')} <span>Last stop on this walk.</span>`}</p>
      <div class="walk-step-nav">
        <button type="button" class="btn btn-secondary" data-act="step-prev" ${prev ? '' : 'disabled'}
                aria-label="${prev ? `Previous stop: ${esc(prev.title)}` : 'Previous stop: none, this is the first stop'}">
          ${icon('back')} Previous</button>
        <button type="button" class="btn btn-primary" data-act="step-details" data-id="${esc(plaque.id)}"
                aria-label="Plaque details: ${esc(plaque.title)}">Plaque details</button>
        <button type="button" class="btn btn-secondary" data-act="step-next" ${next ? '' : 'disabled'}
                aria-label="${next ? `Next stop: ${esc(next.title)}` : 'Next stop: none, this is the last stop'}">
          Next ${icon('chevronR')}</button>
      </div>
    </section>`;
}

/** Re-draws only the card, so moving between stops keeps the scroll position. */
function renderStep(walk, { focus } = {}) {
  const card = qs('#walk-step');
  if (!card) return;
  card.outerHTML = stepCard(walk);
  qs(`#walk-step [data-act="${focus}"]:not([disabled])`)?.focus({ preventScroll: true })
    || (focus && qs('#walk-step-title')?.focus?.({ preventScroll: true }));
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // WKWebView can refuse the async clipboard; select the line instead so
    // the system Copy menu is one tap away.
    const node = qs('#walk-step-address-text');
    if (node) {
      const range = document.createRange();
      range.selectNodeContents(node);
      const sel = getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    }
    return false;
  }
}

function stopRow(walk, stop, index) {
  const { plaque, note } = stop;
  const done = isCollected(plaque.id);
  const current = routeMapEnabled() && index === walkStep(walk.slug);
  const { leg } = stop;
  return `
    ${index ? `<p class="walk-leg">${icon('footsteps')} about ${esc(formatDistance(leg))} on</p>` : ''}
    ${plaqueRow({
      href: plaque.url,
      className: `walk-stop${done ? ' done' : ''}${current ? ' selected' : ''}`,
      attrs: `data-act="open-plaque" data-id="${esc(plaque.id)}" data-index="${index}"${
        routeMapEnabled() ? ` aria-current="${current ? 'step' : 'false'}"` : ''}`,
      html: `
        <span class="walk-stop-num">${routeMapEnabled() || !done ? index + 1 : icon('check')}${
          routeMapEnabled() && done ? `<i class="walk-stop-found" aria-label="found">${icon('check')}</i>` : ''}</span>
        <span class="walk-stop-main">
          <span class="walk-stop-name">${esc(plaque.title)}</span>
          <span class="walk-stop-sub">${esc([plaque.dates, plaque.address].filter(Boolean).join(' · '))}</span>
          ${note ? `<span class="walk-stop-note">${esc(note)}</span>` : ''}
        </span>
        ${icon('chevronR')}`,
    })}`;
}

function renderWalk(walk) {
  if (routeMapEnabled()) { renderWalkWithRoute(walk); return; }
  const p = walkProgress(walk);
  qs('#walks-body').innerHTML = `
    ${walkHeader(walk)}

    <div class="walk-progress card">
      <div class="collection-count"><b>${p.found}</b> / ${fmtNumber(p.total)} stops collected</div>
      <div class="bar${p.complete ? ' gold' : ''}"><i style="width:${(p.percent * 100).toFixed(0)}%"></i></div>
      <p class="walk-progress-note">${p.complete
        ? 'You have collected every stop on this walk.'
        : 'Collect a stop from its plaque card — on location it counts as a verified find.'}</p>
    </div>

    <button type="button" class="btn btn-primary btn-block" data-act="start">
      ${icon('map')} ${p.found ? 'Show the walk on the map' : 'Start walk'}
    </button>
    <a class="btn btn-secondary btn-block" style="margin-top:var(--sp-2)"
       href="${esc(routeDirectionsUrl(walk))}" target="_blank" rel="noopener" data-act="route">
      ${icon('navigate')} Open the route in Google Maps
    </a>
    <button type="button" class="btn btn-ghost btn-block btn-sm"
            style="margin-top:var(--sp-2)" data-act="share">
      ${icon('share')} Share this walk
    </button>

    <div class="section-head"><span class="eyebrow">Stop by stop</span>
      <span class="level-xp">works without the map</span></div>
    ${stepCard(walk)}

    <div class="section-head"><span class="eyebrow">The route</span>
      <span class="level-xp">${walk.stops.length} stops</span></div>
    <ol class="walk-route" aria-label="All stops in walking order">
    ${walk.stops.map((stop, i) => `<li>${stopRow(walk, stop, i)}</li>`).join('')}
    </ol>

    <p class="walk-note">${ESTIMATE_NOTE} This walk has a
      <a href="walks/${esc(walk.slug)}/">page of its own</a> you can share or read offline.</p>`;
}

/**
 * iOS app: the walk's introduction, then the route map (numbered stops, one
 * line in visit order), the selected stop's card and the numbered itinerary;
 * the actions follow. Marker N, card "Stop N" and list entry N are
 * always the same stop, because all three read walk.stops and walkStep().
 */
function renderWalkWithRoute(walk) {
  const p = walkProgress(walk);
  qs('#walks-body').innerHTML = `
    ${walkHeader(walk)}

    ${routeOverviewHtml(walk, icon)}
    ${stepCard(walk)}

    <div class="section-head"><span class="eyebrow">The route</span>
      <span class="level-xp">${walk.stops.length} stops</span></div>
    <ol class="walk-route" aria-label="All stops in walking order">
    ${walk.stops.map((stop, i) => `<li>${stopRow(walk, stop, i)}</li>`).join('')}
    </ol>

    <div class="walk-progress card">
      <div class="collection-count"><b>${p.found}</b> / ${fmtNumber(p.total)} stops collected</div>
      <div class="bar${p.complete ? ' gold' : ''}"><i style="width:${(p.percent * 100).toFixed(0)}%"></i></div>
      <p class="walk-progress-note">${p.complete
        ? 'You have collected every stop on this walk.'
        : 'Collect a stop from its plaque card — on location it counts as a verified find.'}</p>
    </div>

    <button type="button" class="btn btn-primary btn-block" data-act="start">
      ${icon('map')} ${p.found ? 'Show the walk on the map' : 'Start walk'}
    </button>
    <a class="btn btn-secondary btn-block" style="margin-top:var(--sp-2)"
       href="${esc(routeDirectionsUrl(walk))}" target="_blank" rel="noopener" data-act="route">
      ${icon('navigate')} Open the route in Google Maps
    </a>

    <p class="walk-note">Lines on the map join the stops in visit order; they do not follow streets.
      ${ESTIMATE_NOTE}</p>`;
  mountRouteMap(qs('#walk-route-slot'), walk, walkStep(walk.slug), (i, { from } = {}) => chooseStop(walk, i, { from }));
}

/** Select stop `i` of the open walk everywhere at once: marker, card and list entry. */
function chooseStop(walk, i, { from, focus } = {}) {
  const index = setWalkStep(walk.slug, i);
  renderStep(walk, { focus });
  document.querySelectorAll('#walks-body .walk-route .walk-stop').forEach(row => {
    const on = Number(row.dataset.index) === index;
    row.classList.toggle('selected', on);
    row.setAttribute('aria-current', on ? 'step' : 'false');
  });
  selectStop(index, { pan: from !== 'map' });
  const stop = walk.stops[index].plaque;
  announce(`Stop ${index + 1} of ${walk.stops.length}: ${stop.title}, ${stop.address || 'no address recorded'}.`);
  return index;
}

/* ── Sharing ───────────────────────────────────────────────────────────── */

/**
 * Shares the walk's *own page*, not the app.
 *
 * The app URL says nothing to someone who has never opened it — a bare link to
 * a map is not an invitation. The static walk page is the artefact worth
 * passing on: it names the walk, its area, its stop count, its distance and
 * every stop, and it renders in a chat preview because it carries the metadata
 * to do so. So the share text restates the same facts the page's own
 * description carries, and the link goes to the page.
 */
async function shareWalk(walk) {
  if (!walk) return;
  trackEvent('walk_shared', { walk: walk.slug });
  const url = new URL(`walks/${walk.slug}/`, publicBase()).href;
  const title = `${walk.name} — a self-guided London blue plaque walk`;
  const text = `${walk.name}: a self-guided walk past ${walk.stops.length} blue plaques in `
    + `${walk.area}. About ${formatWalkDistance(walk)}, ${walk.minutes} min walking; allow ${formatDuration(walk.visitMinutes)}.`;
  try {
    if (navigator.share) await navigator.share({ title, text, url });
    else {
      await navigator.clipboard.writeText(`${text} ${url}`);
      toast({ eyebrow: 'Copied', title: 'Walk link copied', iconName: 'check', gold: false });
    }
  } catch { /* dismissed, or the clipboard was refused — neither is an error */ }
}

/* ── Shell ─────────────────────────────────────────────────────────────── */

export function renderWalks() {
  const walk = openSlug ? walkBySlug(openSlug) : null;
  if (walk) renderWalk(walk);
  else renderIndex();
}

export function showWalk(slug) {
  openSlug = walkBySlug(slug) ? slug : null;
  if (!openSlug) suspendRouteMap();      // back to the list of walks
  if (openSlug) trackEvent('walk_opened', { walk: openSlug });
  renderWalks();
  qs('#screen-walks')?.scrollTo({ top: 0 });
}

export const currentWalkSlug = () => openSlug;

export function initWalkScreen(handlerMap) {
  handlers = handlerMap;
  const root = qs('#walks-body');

  // `toggle` does not bubble, hence the capture phase.
  root.addEventListener('toggle', event => {
    const slug = event.target.dataset?.walk;
    if (slug) practicalOpen[event.target.open ? 'add' : 'delete'](slug);
  }, true);

  delegate(root, 'click', '[data-act]', (event, node) => {
    switch (node.dataset.act) {
      // Both rows below are real anchors to the static pages. A plain click is
      // the in-app navigation; a modifier-click is left to the browser.
      case 'open-walk':
        if (opensElsewhere(event)) return;
        event.preventDefault();
        showWalk(node.dataset.walk);
        break;
      case 'open-plaque':
        if (opensElsewhere(event)) return;
        event.preventDefault();
        if (openSlug && node.dataset.index != null && routeMapEnabled()) {
          // With the route overview a list entry selects its stop: the marker
          // lights up and the card above shows its name and address.
          const walk = walkBySlug(openSlug);
          chooseStop(walk, Number(node.dataset.index), { from: 'list' });
          qs('.walk-overview')?.scrollIntoView({ block: 'start', behavior: 'smooth' });
        } else if (openSlug && node.dataset.index != null) {
          const i = setWalkStep(openSlug, node.dataset.index);
          handlers.onOpenPlaque(node.dataset.id, { walk: openSlug, index: i });
        } else handlers.onOpenPlaque(node.dataset.id);
        break;
      case 'step-prev':
      case 'step-next': {
        const walk = walkBySlug(openSlug);
        if (!walk) break;
        const delta = node.dataset.act === 'step-next' ? 1 : -1;
        if (routeMapEnabled()) {
          chooseStop(walk, walkStep(openSlug) + delta, { from: 'nav', focus: node.dataset.act });
          break;
        }
        setWalkStep(openSlug, walkStep(openSlug) + delta);
        renderStep(walk, { focus: node.dataset.act });
        const i = walkStep(openSlug);
        announce(`Stop ${i + 1} of ${walk.stops.length}: ${walk.stops[i].plaque.title}, ${
          walk.stops[i].plaque.address || 'no address recorded'}.`);
        break;
      }
      case 'step-details': {
        const i = walkStep(openSlug);
        handlers.onOpenPlaque(node.dataset.id, { walk: openSlug, index: i, expand: true });
        break;
      }
      case 'copy-address': {
        const walk = walkBySlug(openSlug);
        const address = walk?.stops[walkStep(openSlug)]?.plaque.address;
        if (!address) break;
        copyText(address).then(ok => toast(ok
          ? { eyebrow: 'Copied', title: 'Address copied', iconName: 'check', gold: false }
          : { eyebrow: 'Address selected', title: 'Tap Copy to copy it', iconName: 'info', gold: false }));
        break;
      }
      case 'route-fit': showFullRoute(walkBySlug(openSlug)); break;
      case 'back':   showWalk(null); break;
      case 'start':  handlers.onStartWalk(walkBySlug(openSlug)); break;
      case 'route':  trackEvent('walk_directions', { walk: openSlug }); break;
      case 'share':  shareWalk(walkBySlug(openSlug)); break;
      default: break;
    }
  });
}
