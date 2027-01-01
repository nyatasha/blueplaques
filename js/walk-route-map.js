/**
 * Walk route overview: one small map with every stop of the open walk.
 *
 * iOS app only (LU_ENV.walkRouteMap, with the bundled street map). The website's
 * walk screen is unchanged.
 *
 *   - Stops come from walk.stops, the same ordered list that drives the
 *     itinerary and the stop-by-stop card, so marker N is always list entry N.
 *   - One straight polyline joins stop 1 → 2 → … → N in the authored order.
 *     There is no verified walking-route geometry in the project, so the line
 *     shows visit order, not streets ("Lines show visit order.").
 *   - Start and finish markers are distinct by shape and label (filled circle /
 *     filled rounded square, with a "Start" / "Finish" tag); small arrowheads on each leg show the
 *     direction where a route doubles back.
 *   - The Leaflet map is created once and its container is re-attached each
 *     time the walk screen re-renders, so the camera survives a redraw, a trip
 *     to a plaque card and back, and a change of tab. Only opening a different
 *     walk, or "Show full route", refits the whole route.
 *   - Stops at (nearly) the same spot get side-by-side markers so both can be
 *     tapped; the itinerary list selects any stop regardless.
 */

import { activeBasemap } from './config.js';
import { basemapLayer } from './map.js';

export const routeMapEnabled = () => !!globalThis.LU_ENV?.walkRouteMap && activeBasemap().kind === 'pmtiles';

/** Route colour: dark navy, ≥ 8:1 against the map's streets, parks and Thames; darker than the plaque-pin blue. */
export const ROUTE_COLOUR = '#1C2556';
/** Room for the numbered markers, the Show full route button and the credit line. */
const FIT = { paddingTopLeft: [46, 60], paddingBottomRight: [46, 40], maxZoom: 17, animate: false };
/** Markers closer than this on screen are nudged apart so each stays tappable. */
const MIN_GAP_PX = 30;
/** Where a crowded marker may go, relative to its stop, tried in this order. */
const NUDGES = [[0, 0], [32, 0], [-32, 0], [0, -32], [0, 32], [28, -28], [-28, -28], [28, 28], [-28, 28],
  [60, 0], [-60, 0], [0, -60], [0, 60]];

let map = null;
let baseLayer = null;   // the street map under the route; dropped while the overview is off screen
let container = null;
let layer = null;        // markers + line of the walk on show
let shownSlug = null;
let markers = [];
let onSelect = () => {};
let selected = -1;

function createMap() {
  container = document.createElement('div');
  container.className = 'walk-route-map street-map';
  container.id = 'walk-route-map';
  container.setAttribute('role', 'region');
  container.setAttribute('aria-label', 'Map of the walk with numbered stops in visit order');
  const basemap = activeBasemap();
  // Leaflet needs a measurable box to build in; it is moved into the screen right after.
  container.style.cssText = 'position:absolute;left:-9999px;width:320px;height:240px';
  document.body.append(container);
  map = L.map(container, {
    zoomControl: false,
    attributionControl: true,
    minZoom: basemap.minZoom,
    maxZoom: basemap.maxZoom,
    maxBounds: L.latLngBounds(basemap.bounds),
    maxBoundsViscosity: 1,
    tap: true,
    zoomSnap: 0.25,      // a tighter whole-route fit than whole zoom levels give
  }).setView([51.5, -0.12], 13);
  map.on('zoomend', declutter);
  map.attributionControl.setPrefix(false);
  // basemapLayer may add its layer asynchronously; keep a handle so it can be released.
  map.on('layeradd', e => { if (e.layer instanceof L.GridLayer) baseLayer = e.layer; });
  basemapLayer(basemap, map);
  layer = L.layerGroup().addTo(map);
  container.style.cssText = '';
}

const isEndpoint = (i, n) => i === 0 ? 'start' : i === n - 1 ? 'finish' : '';

function markerIcon(i, n, [dx, dy] = [0, 0], leader = false) {
  const end = isEndpoint(i, n);
  const tag = end === 'start' ? 'Start' : end === 'finish' ? 'Finish' : '';
  const size = 30;
  return L.divIcon({
    className: 'route-pin-wrap',
    // A nudged marker keeps a short leader back to its true spot on the line,
    // unless another stop's marker already covers that spot.
    html: `${leader ? `<span class="route-pin-leader" style="width:${Math.hypot(dx, dy).toFixed(0)}px;transform:rotate(${
      (Math.atan2(-dy, -dx) * 180 / Math.PI).toFixed(0)}deg)"></span>` : ''}<span class="route-pin${
      end ? ` route-pin-${end}` : ''}" data-index="${i}">${i + 1}</span>${
      tag ? `<span class="route-pin-tag route-pin-tag-${end}">${tag}</span>` : ''}`,
    iconSize: [size, size],
    iconAnchor: [size / 2 - dx, size / 2 - dy],
  });
}

/**
 * VoiceOver (and the UI tests) read the stop number and name, not just the digit. The numbered
 * circle is the button, so its focus frame is the circle; the leader line and Start/Finish tag
 * are decoration (the label already says start or finish). Taps on the circle bubble to the
 * marker, which selects the stop.
 */
function nameMarker(m) {
  const el = m.getElement();
  if (!el) return;
  el.setAttribute('role', 'presentation');
  el.removeAttribute('title');
  el.removeAttribute('aria-label');
  el.removeAttribute('tabindex');      // focus lands on the circle; Enter bubbles to Leaflet's handler
  const pin = el.querySelector('.route-pin');
  if (pin) {
    pin.setAttribute('role', 'button');
    pin.setAttribute('tabindex', '0');
    pin.setAttribute('aria-label', m._label);
  }
  el.querySelectorAll('.route-pin-leader, .route-pin-tag').forEach(x => x.setAttribute('aria-hidden', 'true'));
}

/** Arrowhead halfway along a leg, rotated to the leg's on-screen direction (Mercator keeps angles). */
function arrow(a, b) {
  const pa = map.project(a, 15), pb = map.project(b, 15);
  if (pa.distanceTo(pb) < 40) return null;        // too short to carry an arrow without hiding a pin
  const deg = Math.atan2(pb.y - pa.y, pb.x - pa.x) * 180 / Math.PI;
  const mid = map.unproject(pa.add(pb).divideBy(2), 15);
  return L.marker(mid, {
    interactive: false, keyboard: false,
    icon: L.divIcon({ className: 'route-arrow-wrap', iconSize: [14, 14], iconAnchor: [7, 7],
      html: `<span class="route-arrow" style="transform:rotate(${deg.toFixed(1)}deg)"></span>` }),
  });
}

/**
 * Stops that land on (nearly) the same pixels at the current zoom — two plaques
 * on one house, or neighbours seen from afar — get their markers nudged apart,
 * in stop order, so every number is readable and tappable. The line keeps the
 * true positions. Rerun after every zoom.
 * A leader would cross the number of any marker it reaches, so it is drawn only
 * where it stays clear of them all.
 */
function declutter() {
  if (!markers.length) return;
  const n = markers.length;
  const placed = [];
  const size = map.getSize();
  const inside = c => c.x >= 18 && c.y >= 18 && c.x <= size.x - 18 && c.y <= size.y - 36;   // clear of the credit line
  markers.forEach((m, i) => {
    const p = map.latLngToLayerPoint(m.getLatLng());
    const c = map.latLngToContainerPoint(m.getLatLng());
    // Free of the markers placed so far and, if the stop is on screen, still on screen.
    const free = ([dx, dy]) => placed.every(q => q.distanceTo(p.add([dx, dy])) >= MIN_GAP_PX)
      && (!inside(c) || inside(c.add([dx, dy])));
    const nudge = NUDGES.find(free) || NUDGES[0];
    placed.push(p.add(nudge));
    m._next = nudge;
  });
  markers.forEach((m, i) => {
    const nudge = m._next;
    const spot = map.latLngToLayerPoint(m.getLatLng());
    const leader = !!(nudge[0] || nudge[1]) && placed.every((q, j) => j === i
      || L.LineUtil.pointToSegmentDistance(q, spot, placed[i]) >= 17);      // a marker is 15 px in radius
    if (m._nudge?.[0] !== nudge[0] || m._nudge?.[1] !== nudge[1] || m._leader !== leader) {
      m._nudge = nudge;
      m._leader = leader;
      m.setIcon(markerIcon(i, n, nudge, leader));
      nameMarker(m);
      if (i === selected) markSelected();
    }
    m.getElement()?.setAttribute('data-nudged', nudge[0] || nudge[1] ? `${nudge[0]},${nudge[1]}` : '');
  });
}

function drawWalk(walk) {
  layer.clearLayers();
  markers = [];
  const n = walk.stops.length;
  const points = walk.stops.map(s => L.latLng(s.plaque.lat, s.plaque.lng));
  // A white casing under the line keeps it readable on dark water and parks.
  L.polyline(points, { color: '#FFFFFF', weight: 7, opacity: 0.9, interactive: false, lineJoin: 'round' }).addTo(layer);
  const line = L.polyline(points, { color: ROUTE_COLOUR, weight: 4, opacity: 1, interactive: false, lineJoin: 'round',
    className: 'route-line' }).addTo(layer);
  line.getElement?.()?.setAttribute('data-route', walk.slug);
  for (let i = 1; i < n; i++) arrow(points[i - 1], points[i])?.addTo(layer);
  walk.stops.forEach((stop, i) => {
    const m = L.marker(points[i], {
      icon: markerIcon(i, n),
      riseOnHover: true,
      zIndexOffset: (n - i) * 10 + (i === 0 || i === n - 1 ? 500 : 0),
    });
    m.on('click', () => onSelect(i, { from: 'map' }));
    m._label = `Stop ${i + 1} of ${n}: ${stop.plaque.title}${i === 0 ? ' (start)' : i === n - 1 ? ' (finish)' : ''}`;
    m.on('add', () => nameMarker(m));
    m.addTo(layer);
    markers.push(m);
  });
  shownSlug = walk.slug;
  selected = -1;
  container.dataset.walk = walk.slug;
  container.dataset.stops = String(n);
  // Exposed for the tests: the drawn order, straight from the layers.
  container.dataset.line = points.map(p => `${p.lat.toFixed(5)},${p.lng.toFixed(5)}`).join(';');
}

export function showFullRoute(walk) {
  if (!map || !walk) return;
  const b = L.latLngBounds(walk.stops.map(s => [s.plaque.lat, s.plaque.lng]));
  map.invalidateSize({ animate: false });
  map.fitBounds(b, FIT);
  declutter();
}

/**
 * Put the route map into `slot` for `walk`, with stop `index` selected.
 * A different walk replaces every marker and the line and fits the new route;
 * the same walk keeps whatever the person last panned or zoomed to.
 */
export function mountRouteMap(slot, walk, index, handleSelect) {
  if (!slot || !walk) return;
  onSelect = handleSelect || onSelect;
  if (!map) createMap();
  slot.replaceWith(container);
  if (baseLayer && !map.hasLayer(baseLayer)) baseLayer.addTo(map);
  map.invalidateSize({ animate: false });
  if (shownSlug !== walk.slug) {
    drawWalk(walk);
    showFullRoute(walk);
  } else declutter();
  selectStop(index, { pan: false });
}

/** Highlight stop `index`; pan (never zoom) only if its marker is out of view. */
export function selectStop(index, { pan = true } = {}) {
  if (!map) return;
  selected = index;
  markSelected();
  if (container) container.dataset.selected = String(index);
  const m = markers[index];
  if (pan && m) {
    const size = map.getSize();
    const p = map.latLngToContainerPoint(m.getLatLng());
    if (p.x < 24 || p.y < 56 || p.x > size.x - 24 || p.y > size.y - 30) map.panTo(m.getLatLng(), { animate: true });
  }
}

function markSelected() {
  const index = selected;
  markers.forEach((m, i) => {
    const el = m.getElement();
    el?.classList.toggle('selected', i === index);
    el?.querySelector('.route-pin')?.setAttribute('aria-current', i === index ? 'step' : 'false');
    m.setZIndexOffset(i === index ? 2000 : (markers.length - i) * 10 + (i === 0 || i === markers.length - 1 ? 500 : 0));
  });
}

/** The tab became visible again: Leaflet must re-measure, the camera stays. */
/**
 * The overview is off screen (another tab, the walks list, a plaque card): release the street
 * map's rendered tiles (about 20 MB of canvas at 3×) so they do not add to the main map's.
 * The map object stays, so the view the person left is the view they come back to.
 */
export function suspendRouteMap() {
  if (map && baseLayer && map.hasLayer(baseLayer)) map.removeLayer(baseLayer);
}

export function refreshRouteMap() { map?.invalidateSize({ animate: false }); }

export const getRouteMap = () => map;

export const routeMapState = () => map ? {
  slug: shownSlug, selected, zoom: map.getZoom(), center: map.getCenter(),
  markers: markers.length, layers: layer.getLayers().length,
} : null;

/** Markup of the overview section; the map itself is swapped into #walk-route-slot. */
export function routeOverviewHtml(walk, icon) {
  return `
    <section class="walk-overview" aria-labelledby="walk-overview-title">
      <div class="section-head walk-overview-head">
        <h2 class="eyebrow" id="walk-overview-title">Stop order</h2>
        <span class="level-xp">${walk.stops.length} stops</span>
      </div>
      <div class="walk-route-frame">
        <div id="walk-route-slot"></div>
        <button type="button" class="walk-route-fit" data-act="route-fit">${icon('expand')}<span>Show full route</span></button>
      </div>
      <p class="walk-route-key">
        <span class="route-key-pin route-pin-start">1</span> Start
        <span class="route-key-pin route-pin-finish">${walk.stops.length}</span> Finish
        <span class="route-key-line" aria-hidden="true"></span> Lines show visit order.
      </p>
    </section>`;
}
