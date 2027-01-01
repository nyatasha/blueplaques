/**
 * Plaque bottom sheet (PRD §28–33).
 *
 * Collapsed it is a card over a still-usable map; expanded it carries the full
 * record. The primary action adapts to where the player is standing:
 *
 *   inside 100 m          → Collect this discovery   (verified)
 *   located but far away  → Get directions + Mark as seen
 *   no location yet       → Mark as seen, with an offer to use location
 */

import { VERIFY_RADIUS_M } from './config.js';
import { state, isCollected, collectionEntry, progress, xpFor } from './state.js';
import { distanceMetres, formatDistance, walkingMinutes, directionsUrl, directionsApp } from './geo.js';
import { esc, qs, on, delegate, fmtDate, fmtNumber } from './ui.js';
import { icon, CATEGORY_ICON } from './icons.js';
import { trackEvent } from './analytics.js';
import { curatedNote, noteFor } from './celebrate.js';
import { walksWithPlaque, walkProgress, formatWalkDistance, walkBySlug, nextToFind } from './walks.js';
import { activeWalk } from './walk-mode.js';

let sheet, actions = {}, currentId = null;

const FAME_BADGE = {
  3: `<span class="badge badge-iconic">${icon('star')} Iconic</span>`,
  2: `<span class="badge badge-famous">Famous</span>`,
};

function distanceTo(plaque) {
  return state.userPos ? distanceMetres(state.userPos, plaque) : null;
}

/** "Get directions" and "Directions" say which maps app they open. */
const dirName = plaque => `Directions to ${esc(plaque.title)}. Opens ${directionsApp()}`;

const isNearby = distance => distance !== null && distance <= VERIFY_RADIUS_M;

/** iOS app with the bundled street map: walk stops open collapsed over the map. */
export const mapFirstSheet = () => !!globalThis.LU_ENV?.mapFirstSheet;

/**
 * Hook for an app-only module (scripts/ios/shell/photos.js). The website never
 * defines LU_CARD_MEDIA, and an app build with an empty photo allowlist does not
 * bundle the module, so this adds nothing: no image, no empty frame.
 */
const cardMedia = (plaque, kind) => globalThis.LU_CARD_MEDIA?.(plaque, kind) || '';

function metaLine(plaque, distance) {
  const bits = [];
  if (plaque.roles) bits.push(esc(plaque.roles.replace(/^\w/, c => c.toUpperCase())));
  else bits.push(esc(plaque.categoryLabel));
  if (plaque.fame >= 2) bits.push(plaque.fame >= 3 ? 'Iconic' : 'Famous');
  const meta = bits.join('<span class="dotsep">·</span>');
  const dist = distance !== null
    ? `<span class="dotsep">·</span><span class="pq-dist">${formatDistance(distance)}</span>` : '';
  return meta + dist;
}

/** The action row — the piece that changes with location and collection state. */
function actionsBlock(plaque, distance) {
  const collected = isCollected(plaque.id);
  const entry = collectionEntry(plaque.id);
  const testMode = state.verifyAnywhere;
  const near = testMode || isNearby(distance);

  if (collected) {
    return `
      <div class="pq-actions">
        <button type="button" class="btn btn-done" disabled>
          ${icon('check')} Found${entry?.verified ? ' · verified' : ''}
        </button>
        <a class="btn btn-secondary" href="${esc(directionsUrl(plaque))}"
           target="_blank" rel="noopener" data-act="directions" aria-label="${dirName(plaque)}">${icon('navigate')} Directions</a>
      </div>
      ${entry?.collectedAt ? `<p class="pq-verify-note">Collected ${esc(fmtDate(entry.collectedAt))}</p>` : ''}`;
  }

  if (near) {
    return `
      <div class="pq-actions">
        <button type="button" class="btn btn-primary btn-block" data-act="collect" data-verified="1" data-autofocus>
          ${icon('check')} Collect this discovery
        </button>
      </div>
      <p class="pq-verify-note">${icon('shield')} ${
        testMode
          ? 'Test mode — collecting as verified without checking your location.'
          : `You're ${esc(formatDistance(distance))} away — this find will be verified.`
      }</p>`;
  }

  if (distance !== null) {
    return `
      <div class="pq-actions">
        <a class="btn btn-primary" href="${esc(directionsUrl(plaque))}" target="_blank"
           rel="noopener" data-act="directions" aria-label="${dirName(plaque)}">${icon('navigate')} Get directions</a>
        <button type="button" class="btn btn-secondary" data-act="collect">Mark as seen</button>
      </div>
      <p class="pq-verify-note">${esc(formatDistance(distance))} away · about ${walkingMinutes(distance)} min on foot</p>`;
  }

  return `
    <div class="pq-actions">
      <button type="button" class="btn btn-primary" data-act="collect" data-autofocus>Mark as seen</button>
      <a class="btn btn-secondary" href="${esc(directionsUrl(plaque))}" target="_blank"
         rel="noopener" data-act="directions" aria-label="${dirName(plaque)}">${icon('navigate')} Directions</a>
    </div>
    <p class="pq-verify-note">
      <button type="button" class="btn-ghost btn-sm" data-act="use-location">
        ${icon('locate')} Use my location to verify finds
      </button>
    </p>`;
}

/**
 * The line kept with a found plaque. An Iconic one always has a line, in gold
 * with a star. Any other plaque has one only where a note has been written, and
 * without the gold: the note says nothing about its tier or its XP.
 */
function noteBlock(plaque) {
  if (!isCollected(plaque.id)) return '';
  if (plaque.fame >= 3) {
    return `<p class="pq-iconic-note">${icon('star')} <span>${esc(noteFor(plaque))}</span></p>`;
  }
  const note = curatedNote(plaque);
  return note ? `<p class="pq-note">${icon('info')} <span>${esc(note)}</span></p>` : '';
}

function collectionBlock(plaque) {
  const cat = progress().categories.find(c => c.slug === plaque.category);
  if (!cat || !cat.total) return '';
  return `
    <button type="button" class="pq-collection" data-act="open-category" data-cat="${esc(cat.slug)}">
      <span class="eyebrow">${esc(cat.label)}</span>
      <div class="collection-count" style="margin:4px 0 0">
        <b>${cat.found}</b> / ${fmtNumber(cat.total)} discovered
      </div>
      <div class="bar"><i style="width:${(cat.percent * 100).toFixed(1)}%"></i></div>
    </button>`;
}

/**
 * "On a walk" — the cross-link from a plaque to the curated routes it is a stop
 * on. Rendered only when there is one, so most plaques are unchanged.
 */
function walksBlock(plaque) {
  const walks = walksWithPlaque(plaque.id);
  if (!walks.length) return '';
  return `
    <div class="pq-walks">
      <span class="eyebrow">${walks.length === 1 ? 'On a walk' : 'On these walks'}</span>
      ${walks.map(walk => {
        const p = walkProgress(walk);
        return `
        <button type="button" class="pq-walk" data-act="open-walk" data-walk="${esc(walk.slug)}">
          <span class="pq-walk-main">
            <span class="pq-walk-name">${esc(walk.name)}</span>
            <span class="pq-walk-meta">${walk.stops.length} plaques<span class="dotsep">·</span>${
              esc(formatWalkDistance(walk))}<span class="dotsep">·</span>${
              p.found} collected</span>
          </span>
          ${icon('chevronR')}
        </button>`;
      }).join('')}
    </div>`;
}

/**
 * Opened as a stop on a walk: which stop it is, and the way to the stops on
 * either side. Needs no map and no photo, so a walk can be followed through
 * the plaque cards alone.
 */
function walkStopBlock(plaque) {
  const ctx = state.walkStop;
  const walk = ctx ? walkBySlug(ctx.slug) : null;
  if (!walk || walk.ids[ctx.index] !== plaque.id) return '';
  const i = ctx.index;
  const prev = i > 0 ? walk.stops[i - 1].plaque : null;
  const next = i < walk.stops.length - 1 ? walk.stops[i + 1].plaque : null;
  return `
    <nav class="pq-walkstop" aria-label="${esc(walk.name)}, stop ${i + 1} of ${walk.stops.length}">
      <button type="button" class="pq-walkstop-back" data-act="walk-back">
        ${icon('back')} <span><b>${esc(walk.name)}</b> · Stop ${i + 1} of ${walk.stops.length}</span>
      </button>
      <div class="pq-walkstop-nav">
        <button type="button" class="btn btn-secondary btn-sm" data-act="walk-prev" ${prev ? '' : 'disabled'}
                aria-label="${prev ? `Previous stop: ${esc(prev.title)}` : 'Previous stop: none, this is the first stop'}">
          ${icon('back')} Previous</button>
        <button type="button" class="btn btn-secondary btn-sm" data-act="walk-next" ${next ? '' : 'disabled'}
                aria-label="${next ? `Next stop: ${esc(next.title)}` : 'Next stop: none, this is the last stop'}">
          Next ${icon('chevronR')}</button>
      </div>
    </nav>`;
}

/** The walk's own line about this stop, which the plaque's record does not carry. */
function walkStoryBlock(plaque) {
  const walk = state.walkStop && walkBySlug(state.walkStop.slug);
  const stop = walk?.stops[state.walkStop.index];
  return stop?.plaque.id === plaque.id && stop.note ? `<p class="pq-walk-story">${esc(stop.note)}</p>` : '';
}

/** On the walk being followed, a found stop's card leads on to the next one to find. */
function continueBlock(plaque) {
  const walk = activeWalk();
  if (!walk || !isCollected(plaque.id) || !walk.ids.includes(plaque.id)) return '';
  const next = nextToFind(walk, walk.ids.indexOf(plaque.id));
  return next < 0 ? '' : `<button type="button" class="btn btn-primary btn-block pq-continue" data-act="walk-continue" data-index="${next}">
    ${icon('footsteps')} Continue to stop ${next + 1}</button>`;
}

function linksBlock(plaque) {
  const links = [];
  if (plaque.wikipedia) {
    links.push(`<a class="btn btn-secondary btn-sm" href="${esc(plaque.wikipedia)}" target="_blank"
                  rel="noopener" data-act="wikipedia">${icon('wiki')} Wikipedia</a>`);
  }
  if (plaque.source) {
    links.push(`<a class="btn btn-secondary btn-sm" href="${esc(plaque.source)}" target="_blank"
                  rel="noopener">${icon('info')} OpenPlaques</a>`);
  }
  return links.length ? `<div class="pq-actions" style="margin-top:var(--sp-3)">${links.join('')}</div>` : '';
}

function targetFlag(plaque) {
  if (state.targetId !== plaque.id) return '';
  return `<div class="pq-target-flag">${icon('target')} Your next discovery</div>`;
}

export function renderPlaqueSheet(id = currentId) {
  const plaque = state.byId.get(id);
  if (!plaque) return;
  currentId = id;
  state.openPlaqueId = id;
  const distance = distanceTo(plaque);
  const isTarget = state.targetId === plaque.id;

  // iOS app with its street map (LU_ENV.mapFirstSheet): the collapsed card
  // already says where the plaque is and carries the walk controls, so a stop
  // can open collapsed with the streets around it still in view.
  const mapFirst = mapFirstSheet();
  qs('#plaque-body').innerHTML = `
    ${targetFlag(plaque)}
    ${mapFirst ? walkStopBlock(plaque) : ''}

    <button type="button" class="pq-peek" data-act="expand" aria-label="Expand details for ${esc(plaque.title)}">
      ${cardMedia(plaque, 'peek')}
      <span class="pq-peek-main">
        <span class="pq-name">${esc(plaque.title)}</span>
        <span class="pq-meta">${metaLine(plaque, distance)}</span>
        ${isCollected(plaque.id) ? `<span class="badge badge-found">${icon('check')} Found</span>` : ''}
      </span>
    </button>
    ${mapFirst && plaque.address ? `<p class="pq-peek-addr">${esc(plaque.address)}</p>` : ''}

    <div class="pq-expanded">
      ${mapFirst ? '' : walkStopBlock(plaque)}
      ${cardMedia(plaque, 'full')}
      <h2 class="pq-name" style="font-size:var(--fs-lg);margin-bottom:var(--sp-1)">${esc(plaque.title)}</h2>
      ${plaque.dates ? `<p style="color:var(--ink-400);font-size:var(--fs-sm);margin-bottom:var(--sp-3)">${esc(plaque.dates)}</p>` : ''}
      <p style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:var(--sp-4)">
        <span class="badge badge-cat">${icon(CATEGORY_ICON[plaque.category])} ${esc(plaque.categoryLabel)}</span>
        ${FAME_BADGE[plaque.fame] || ''}
        ${isCollected(plaque.id) ? `<span class="badge badge-found">${icon('check')} Found</span>` : ''}
        ${collectionEntry(plaque.id)?.verified ? `<span class="badge badge-verified">${icon('shield')} Verified</span>` : ''}
      </p>

      ${noteBlock(plaque)}
      ${walkStoryBlock(plaque)}

      ${plaque.inscription ? `<blockquote class="pq-inscription">${esc(plaque.inscription)}</blockquote>` : ''}

      <dl class="pq-rows">
        ${plaque.address ? `<div class="pq-row"><dt>Address</dt><dd>${esc(plaque.address)}</dd></div>` : ''}
        ${plaque.year ? `<div class="pq-row"><dt>Erected</dt><dd>${esc(plaque.year)}</dd></div>` : ''}
        ${plaque.roles ? `<div class="pq-row"><dt>Known for</dt><dd>${esc(plaque.roles)}</dd></div>` : ''}
        ${!isCollected(plaque.id) ? `<div class="pq-row"><dt>Worth</dt><dd>${xpFor(plaque, state.verifyAnywhere)} XP${
            state.userPos || state.verifyAnywhere ? '' : ' · +10 XP if verified on location'}</dd></div>` : ''}
      </dl>

      ${walksBlock(plaque)}
      ${collectionBlock(plaque)}
      ${linksBlock(plaque)}
    </div>`;

  qs('#plaque-foot').innerHTML = actionsBlock(plaque, distance) + (
    isTarget && !isCollected(plaque.id)
      ? `<button type="button" class="btn btn-ghost btn-block btn-sm" data-act="choose-another"
           style="margin-top:var(--sp-2)">${icon('refresh')} Choose another</button>`
      : '') + continueBlock(plaque);
}

export function openPlaque(id, { expand = false } = {}) {
  renderPlaqueSheet(id);
  sheet.open(expand ? 'full' : 'peek');
}

/** How far down a phone screen a notice reaches over an open card; they take turns there (js/ui.js). */
const NOTICES_PX = 120;

/** Bring a just-earned note into view: expand the open card and scroll to it. */
export function revealNote() {
  sheet.setState('full');
  const body = qs('#sheet-plaque .sheet-body');
  const note = qs('.pq-note', body);
  if (!note) return;
  const at = note.getBoundingClientRect(), view = body.getBoundingClientRect();
  // A notice sits at the top of a phone screen: rest the note below it.
  const top = window.matchMedia('(min-width: 900px)').matches ? view.top + 12
    : Math.min(Math.max(view.top + 12, NOTICES_PX), Math.max(view.top + 12, view.bottom - at.height - 12));
  if (at.top < top || at.bottom > view.bottom) body.scrollTop += at.top - top;
}

export const currentPlaqueId = () => currentId;

export function initPlaqueSheet(sheetInstance, handlers) {
  sheet = sheetInstance;
  actions = handlers;

  delegate(qs('#sheet-plaque'), 'click', '[data-act]', (event, node) => {
    const plaque = state.byId.get(currentId);
    if (!plaque) return;
    switch (node.dataset.act) {
      case 'expand':        sheet.setState('full'); break;
      case 'collect':       actions.onCollect(plaque, node.dataset.verified === '1'); break;
      case 'directions':    trackEvent('directions_clicked', { fame: plaque.fame, category: plaque.category }); break;
      case 'wikipedia':     trackEvent('wikipedia_clicked', { category: plaque.category }); break;
      case 'use-location':  actions.onUseLocation(); break;
      case 'choose-another':actions.onChooseAnother(); break;
      case 'open-category': actions.onOpenCategory(node.dataset.cat); break;
      case 'open-walk':     actions.onOpenWalk(node.dataset.walk); break;
      case 'walk-prev':     actions.onWalkStep(-1); break;
      case 'walk-next':     actions.onWalkStep(1); break;
      case 'walk-back':     actions.onBackToWalk(); break;
      case 'walk-continue': actions.onContinueWalk(Number(node.dataset.index)); break;
      default: break;
    }
  });

  on(qs('#plaque-close'), 'click', () => sheet.close());
}
