/**
 * The active walk: what a visitor sees between "Start walk" and the last stop.
 *
 * The main map shows the route and nothing else; this file draws the controls
 * round it: a slim bar with the walk's name, progress and the way out, and a
 * panel with the selected stop. On a phone the panel lies along the bottom and
 * opens into the full list; on a desktop window it fills the side panel with the
 * list always open.
 *
 * Nothing here collects a plaque or moves the walk on by itself. Every button
 * calls a handler in js/app.js, and choosing a stop is only ever a choice of
 * what to look at.
 */

import { walkProgress, nextToFind } from './walks.js';
import { walkStep } from './walk-session.js';
import { state, isCollected, collectionEntry } from './state.js';
import { distanceMetres, formatDistance, directionsUrl, directionsApp } from './geo.js';
import { noteFor, curatedNote } from './celebrate.js';
import { stopNumber } from './walk-screen.js';
import { VERIFY_RADIUS_M } from './config.js';
import { qs, esc, on, delegate } from './ui.js';
import { icon } from './icons.js';

let handlers = {};
let walk = null;
let listOpen = false;
/** The stop found a moment ago: its note stays on the panel until the visitor moves on. */
let justFound = null;

const host = () => qs('#walk-mode');

export const activeWalk = () => walk;
export const noteFind = id => { justFound = id; };

/** What the stop's main button does, in order of what the visitor needs next. */
function mainAction(i, near) {
  const { plaque } = walk.stops[i];
  if (!isCollected(plaque.id)) {
    return near
      ? { act: 'wm-collect', verified: true, label: 'Collect this discovery', name: 'check' }
      : { act: 'wm-collect', label: 'Mark as seen', name: 'check' };
  }
  const next = nextToFind(walk, i);
  if (next < 0) return { act: 'wm-finish', label: 'Finish walk', name: 'check' };
  return { act: 'wm-suggested', index: next, label: `Go to stop ${next + 1}`, name: 'footsteps',
           aria: `Go to stop ${next + 1}, the next to find: ${walk.stops[next].plaque.title}` };
}

function stateBadge(plaque) {
  if (!isCollected(plaque.id)) return '';
  return collectionEntry(plaque.id)?.verified
    ? `<span class="badge badge-verified">${icon('shield')} Found, verified</span>`
    : `<span class="badge badge-found">${icon('check')} Found</span>`;
}

function listRow(stop, i, selected, suggested) {
  const { plaque } = stop;
  return `<li><button type="button" class="wm-row${i === selected ? ' selected' : ''}${isCollected(plaque.id) ? ' done' : ''}"
      data-act="wm-pick" data-index="${i}" aria-current="${i === selected ? 'step' : 'false'}">
      ${stopNumber(plaque, i)}
      <span class="wm-row-main"><span class="wm-row-name">${esc(plaque.title)}</span>
        <span class="wm-row-sub">${esc(plaque.address || 'No street address recorded')}</span>
        ${i === suggested && i !== selected ? '<span class="wm-row-next">Next to find</span>' : ''}</span>
    </button></li>`;
}

function html() {
  const i = walkStep(walk.slug), n = walk.stops.length;
  const { plaque, note } = walk.stops[i];
  const p = walkProgress(walk);
  const distance = state.userPos ? distanceMetres(state.userPos, plaque) : null;
  const near = state.verifyAnywhere || (distance !== null && distance <= VERIFY_RADIUS_M);
  const main = mainAction(i, near);
  const prev = walk.stops[i - 1]?.plaque, next = walk.stops[i + 1]?.plaque;
  const found = isCollected(plaque.id);
  const fresh = found && justFound === plaque.id && (plaque.fame >= 3 ? noteFor(plaque) : curatedNote(plaque));
  const app = directionsApp();
  return `
    <div class="wm-bar">
      <div class="wm-bar-main">
        <h2 class="wm-title">${esc(walk.name)}</h2>
        <p class="wm-progress">${p.complete ? `${icon('check')} Walk complete` : `${p.found} of ${p.total} found`}</p>
      </div>
      <button type="button" class="btn btn-secondary wm-leave" data-act="wm-leave"
              aria-label="Leave the walk for now. Your place is saved">Leave</button>
    </div>
    <div class="wm-panel" data-open="${listOpen}" data-note="${!!fresh}">
      <div class="wm-scroll" tabindex="-1">
        <div class="wm-stop">
          <span class="wm-num${i === 0 ? ' start' : i === n - 1 ? ' finish' : ''}" aria-hidden="true">${i + 1}</span>
          <div class="wm-stop-main">
            <p class="wm-count"><span class="eyebrow">Stop ${i + 1} of ${n}</span> ${stateBadge(plaque)}</p>
            <h3 class="wm-name">${esc(plaque.title)}</h3>
            <p class="wm-addr">${esc(plaque.address || 'No street address recorded')}${
              distance !== null ? `<span class="dotsep">·</span><span class="wm-dist">${esc(formatDistance(distance))} away</span>` : ''}</p>
          </div>
          <button type="button" class="btn btn-ghost wm-details" data-act="wm-details" aria-label="Plaque details: ${esc(plaque.title)}">Details</button>
        </div>
        ${p.complete ? `<p class="walk-done">${icon('check')} <span><b>Walk complete.</b> You have found all ${n} stops.</span></p>` : ''}
        ${fresh ? `<p class="wm-note">${icon('info')} <span>${esc(fresh)}</span></p>` : ''}
        <div class="wm-more" id="wm-more">
          ${note ? `<p class="wm-story">${esc(note)}</p>` : ''}
          <ol class="wm-list" aria-label="All stops in walking order">
            ${walk.stops.map((stop, k) => listRow(stop, k, i, nextToFind(walk, i))).join('')}
          </ol>
          <p class="wm-help">Visit the stops in any order. The dashed lines show the order of the walk; they are not
            walking directions. Directions open ${app} and need a connection.</p>
          <button type="button" class="btn btn-secondary btn-block" data-act="wm-end">End walk</button>
          <p class="wm-help">Leave keeps your place for later. End walk forgets it. Your discoveries stay either way.</p>
        </div>
      </div>
      <div class="wm-foot">
        <div class="wm-acts">
          <button type="button" class="btn btn-primary" data-act="${main.act}"${main.index != null ? ` data-index="${main.index}"` : ''}${
            main.verified ? ' data-verified="1"' : ''}${main.aria ? ` aria-label="${esc(main.aria)}"` : ''}>${icon(main.name)} ${main.label}</button>
          <a class="btn btn-secondary wm-dir" href="${esc(directionsUrl(plaque))}" target="_blank" rel="noopener" data-act="wm-directions"
             aria-label="Walking directions to ${esc(plaque.title)}. Opens ${app}">${icon('navigate')}
            <span>Directions<small>in ${app}</small></span></a>
        </div>
        <div class="wm-nav">
          <button type="button" class="btn btn-secondary" data-act="wm-prev" ${prev ? '' : 'disabled'}
            aria-label="${prev ? `Previous stop: ${esc(prev.title)}` : 'Previous stop: none, this is the first stop'}">${icon('back')} Previous</button>
          <button type="button" class="btn btn-ghost wm-toggle" data-act="wm-toggle" aria-expanded="${listOpen}" aria-controls="wm-more">${listOpen ? 'Show map' : 'All stops'}</button>
          <button type="button" class="btn btn-secondary" data-act="wm-next" ${next ? '' : 'disabled'}
            aria-label="${next ? `Next stop: ${esc(next.title)}` : 'Next stop: none, this is the last stop'}">Next ${icon('chevronR')}</button>
        </div>
      </div>
    </div>`;
}

/** Large text on a small phone: the map needs its share more than the panel does. */
function fitText() {
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  host().dataset.tight = String(window.innerHeight < rem * 28);
}

/** Show `next` as the active walk, redraw it, or with null take the view away. */
export function renderWalkMode(next) {
  const el = host();
  if (next?.slug !== walk?.slug) { listOpen = false; justFound = null; }
  walk = next || null;
  document.body.dataset.walkMode = walk ? 'on' : 'off';
  el.hidden = !walk;
  if (!walk) { el.innerHTML = ''; return; }
  fitText();      // before anything measures the panel
  const held = el.contains(document.activeElement) ? document.activeElement : null;
  const scrolled = qs('.wm-scroll', el)?.scrollTop || 0;
  el.innerHTML = html();
  if (listOpen) qs('.wm-scroll', el).scrollTop = scrolled;
  if (held) {
    const same = held.dataset.index != null && held.dataset.act === 'wm-pick' ? `[data-index="${held.dataset.index}"]` : '';
    (qs(`[data-act="${held.dataset.act}"]${same}:not([disabled])`, el) || qs('.wm-acts .btn', el)).focus({ preventScroll: true });
  }
}

function setListOpen(open) {
  listOpen = open;
  renderWalkMode(walk);
  if (open) qs('.wm-row.selected', host())?.scrollIntoView({ block: 'nearest' });
  else qs('.wm-scroll', host()).scrollTop = 0;
}

export function initWalkMode(handlerMap) {
  handlers = handlerMap;
  const el = host();
  delegate(el, 'click', '[data-act]', (_e, node) => {
    if (!walk) return;
    const i = walkStep(walk.slug);
    const go = to => { justFound = null; handlers.onChoose(to); };
    switch (node.dataset.act) {
      case 'wm-prev':       go(i - 1); break;
      case 'wm-next':       go(i + 1); break;
      case 'wm-suggested':  go(Number(node.dataset.index)); break;
      case 'wm-pick':
        // On a phone the list covers the map: close it, so the chosen marker is seen.
        listOpen = false;
        go(Number(node.dataset.index));
        break;
      case 'wm-toggle':     setListOpen(!listOpen); break;
      case 'wm-collect':    handlers.onCollect(walk.stops[i].plaque, node.dataset.verified === '1'); break;
      case 'wm-details':    handlers.onDetails(i); break;
      case 'wm-directions': handlers.onDirections(walk); break;
      case 'wm-leave':      handlers.onLeave(); break;
      case 'wm-end':        handlers.onEnd(); break;
      case 'wm-finish':     handlers.onFinish(); break;
      default: break;
    }
  });
  on(el, 'keydown', e => { if (e.key === 'Escape' && listOpen) setListOpen(false); });
  on(window, 'resize', fitText);
  fitText();
  // Map buttons, credit line and toasts stand clear of the bar and the panel, whatever their height.
  const size = new ResizeObserver(() => {
    fitText();
    const h = sel => `${qs(sel, el)?.offsetHeight || 0}px`;
    document.documentElement.style.setProperty('--wm-panel-h', h('.wm-panel'));
    document.documentElement.style.setProperty('--wm-bar-h', h('.wm-bar'));
  });
  new MutationObserver(() => {
    size.disconnect();
    el.querySelectorAll('.wm-bar, .wm-panel').forEach(x => size.observe(x));
  }).observe(el, { childList: true });
}
