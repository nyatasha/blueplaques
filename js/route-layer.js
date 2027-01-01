/**
 * A walk drawn on a Leaflet map: numbered stops joined by dashed guide lines.
 *
 * Used twice: on the small overview map of a walk's screen (js/walk-route-map.js)
 * and on the main map while a walk is followed (js/map.js). One layer per map,
 * made once; drawing another walk replaces everything the last one put there.
 *
 *   - Stops come from walk.stops, the ordered list behind every list and card,
 *     so marker N is always stop N.
 *   - The dashed line joins stop 1 → 2 → … → N. It shows visit order, not the
 *     way to walk: the project holds no verified walking-route geometry. Small
 *     arrowheads show the direction where a route doubles back.
 *   - Start and finish differ from the rest by shape and label; a found stop
 *     carries a tick, a verified one a shield; the selected stop is larger,
 *     ringed and on top. The number is always there.
 *   - Stops at (nearly) the same spot get side-by-side markers so both can be
 *     tapped. Only the drawing moves: the line keeps the true positions, and a
 *     short leader ties a moved marker to its stop.
 */

import { isCollected, collectionEntry } from './state.js';
import { icon } from './icons.js';

/** Route colour: dark navy, ≥ 8:1 against the map's streets, parks and Thames; darker than the plaque-pin blue. */
export const ROUTE_COLOUR = '#1C2556';
/** Markers closer than this on screen are nudged apart so each stays tappable. */
const MIN_GAP_PX = 33;
const SIZE = 30;
/** Where a crowded marker may go, relative to its stop: rings of places, nearest first, so it moves no further than it must. */
const NUDGES = [[[0, 0]], ...[8, 14, 20, 27, 34, 42, 52, 64].map(r => Array.from({ length: 16 }, (_, k) => k * Math.PI / 8)
  .map(a => [Math.round(r * Math.cos(a)), Math.round(r * Math.sin(a))]))];
/** Room beyond the covered edges for a whole marker and its Start or Finish tag. */
const FIT_MARGIN = { top: 46, right: 28, bottom: 34, left: 28 };
const NONE = { top: 0, right: 0, bottom: 0, left: 0 };

const isEnd = (i, n) => i === 0 ? 'start' : i === n - 1 ? 'finish' : '';
const foundState = id => !isCollected(id) ? '' : collectionEntry(id)?.verified ? 'verified' : 'found';

/** Where a Start or Finish tag may sit round its marker: [side, x, y] of its middle, tried in this order. */
const TAG_SIDES = [['top', 0, -27], ['bottom', 0, 30], ['left', -44, 0], ['right', 44, 0]];

function pinIcon(i, n, found, [dx, dy] = [0, 0], leader = false, side = 'top') {
  const end = isEnd(i, n);
  return L.divIcon({
    className: 'route-pin-wrap',
    html: `${leader ? `<span class="route-pin-leader" style="width:${Math.hypot(dx, dy).toFixed(0)}px;transform:rotate(${
      (Math.atan2(-dy, -dx) * 180 / Math.PI).toFixed(0)}deg)"></span>` : ''}<span class="route-pin${
      end ? ` route-pin-${end}` : ''}" data-index="${i}">${i + 1}</span>${
      found ? `<span class="route-pin-found route-pin-${found}">${icon(found === 'verified' ? 'shield' : 'check')}</span>` : ''}${
      end ? `<span class="route-pin-tag route-pin-tag-${end} tag-${side}">${end === 'start' ? 'Start' : 'Finish'}</span>` : ''}`,
    iconSize: [SIZE, SIZE],
    iconAnchor: [SIZE / 2 - dx, SIZE / 2 - dy],
  });
}

/** Arrowhead halfway along a leg, rotated to the leg's on-screen direction (Mercator keeps angles). */
function arrow(map, a, b) {
  const pa = map.project(a, 15), pb = map.project(b, 15);
  if (pa.distanceTo(pb) < 40) return null;        // too short to carry an arrow without hiding a pin
  const deg = Math.atan2(pb.y - pa.y, pb.x - pa.x) * 180 / Math.PI;
  return L.marker(map.unproject(pa.add(pb).divideBy(2), 15), {
    interactive: false, keyboard: false,
    icon: L.divIcon({ className: 'route-arrow-wrap', iconSize: [14, 14], iconAnchor: [7, 7],
      html: `<span class="route-arrow" style="transform:rotate(${deg.toFixed(1)}deg)"></span>` }),
  });
}

/**
 * @param {L.Map} map
 * @param {{onSelect: (index: number) => void, edges?: () => {top,right,bottom,left}}} options
 *   `edges` says how much of each side of the map is covered by controls and panels.
 */
export function createRouteLayer(map, { onSelect, edges = () => NONE }) {
  const group = L.layerGroup().addTo(map);
  let walk = null, markers = [], selected = -1;
  const box = map.getContainer();

  /**
   * VoiceOver (and the UI tests) read the stop's number, name and state, not just the digit.
   * The numbered circle is the button, so its focus frame is the circle; the rest is decoration.
   * Taps, Enter and Space on the circle bubble to the marker, which selects the stop.
   */
  function nameMarker(m, i) {
    const el = m.getElement();
    if (!el) return;
    el.setAttribute('role', 'presentation');
    for (const a of ['title', 'aria-label', 'tabindex']) el.removeAttribute(a);
    const n = markers.length || walk.stops.length;
    const { plaque } = walk.stops[i];
    const end = isEnd(i, n), found = foundState(plaque.id);
    const pin = el.querySelector('.route-pin');
    pin.setAttribute('role', 'button');
    pin.setAttribute('tabindex', '0');
    pin.setAttribute('aria-label', `Stop ${i + 1} of ${n}: ${plaque.title}${end ? ` (${end})` : ''}${
      found === 'verified' ? ', found and verified' : found ? ', found' : ''}`);
    pin.setAttribute('aria-current', i === selected ? 'step' : 'false');
    el.classList.toggle('selected', i === selected);
    el.querySelectorAll('.route-pin-leader, .route-pin-tag, .route-pin-found').forEach(x => x.setAttribute('aria-hidden', 'true'));
  }

  const zFor = i => i === selected ? 2000 : (markers.length - i) * 10 + (isEnd(i, markers.length) ? 500 : 0);

  /** Redraw only the markers whose look has changed: place, leader or found state. */
  function dress(m, i, nudge, leader, side) {
    const found = foundState(walk.stops[i].plaque.id);
    const look = `${nudge}|${leader}|${found}|${side}`;
    if (m._look !== look) {
      m._look = look;
      m._nudge = nudge;
      m._leader = leader;
      m.setIcon(pinIcon(i, markers.length, found, nudge, leader, side));
    }
    nameMarker(m, i);
    m.getElement()?.setAttribute('data-nudged', nudge[0] || nudge[1] ? `${nudge[0]},${nudge[1]}` : '');
  }

  /**
   * Stops that land on (nearly) the same pixels at the current zoom get their markers nudged
   * apart, in stop order. Rerun after every zoom. A leader would cross the number of any marker
   * it reaches, so it is drawn only where it stays clear of them all.
   */
  function declutter() {
    if (!markers.length) return;
    const size = map.getSize(), e = edges();
    // `side`: half a marker, or half the Start or Finish tag it carries.
    const inside = (c, side) => c.x >= e.left + side && c.y >= e.top + 18
      && c.x <= size.x - e.right - side && c.y <= size.y - e.bottom - 36;      // clear of the credit line
    const placed = [];
    const nudges = markers.map((m, i) => {
      const side = isEnd(i, markers.length) ? 25 : 18;
      const p = map.latLngToLayerPoint(m.getLatLng());
      const c = map.latLngToContainerPoint(m.getLatLng());
      // Free of the markers placed so far and, if the stop is in view, still in view.
      const gap = ([dx, dy]) => Math.min(1e3, ...placed.map(q => q.distanceTo(p.add([dx, dy]))));
      const roomiest = places => places.filter(([dx, dy]) => !inside(c, side) || inside(c.add([dx, dy]), side))
        .reduce((best, at) => (!best || gap(at) > gap(best) + 0.5 ? at : best), null);
      // The roomiest place on a ring is the one facing away from the neighbour, so a stop
      // just west of another is drawn west of it. No room for a full gap: the roomiest of all.
      const best = NUDGES.map(roomiest).filter(Boolean);
      const nudge = best.find(at => gap(at) >= MIN_GAP_PX) || roomiest(best) || NUDGES[0][0];
      placed.push(p.add(nudge));
      return nudge;
    });
    markers.forEach((m, i) => {
      const nudge = nudges[i];
      const spot = map.latLngToLayerPoint(m.getLatLng());
      const leader = Math.hypot(...nudge) > SIZE / 2 + 4 && placed.every((q, j) => j === i
        || L.LineUtil.pointToSegmentDistance(q, spot, placed[i]) >= SIZE / 2 + 2);
      // A tag never lies over another stop's number or, if it can be helped, off the side of the map.
      const clear = TAG_SIDES.filter(([, x, y]) => placed.every((q, j) => j === i
        || Math.abs(q.x - placed[i].x - x) > 34 || Math.abs(q.y - placed[i].y - y) > 24));
      const at = map.latLngToContainerPoint(m.getLatLng()).add(nudge);
      const [side] = clear.find(([, x]) => at.x + x > 24 && at.x + x < size.x - 24) || clear[0] || TAG_SIDES[0];
      dress(m, i, nudge, leader, side);
    });
  }
  map.on('zoomend', declutter);

  function clear() {
    group.clearLayers();
    walk = null; markers = []; selected = -1;
    for (const k of ['walk', 'stops', 'line', 'selected']) delete box.dataset[k];
  }

  function draw(next) {
    clear();
    walk = next;
    const n = walk.stops.length;
    const points = walk.stops.map(s => L.latLng(s.plaque.lat, s.plaque.lng));
    // A white casing under the dashes keeps them readable on dark water and parks.
    L.polyline(points, { color: '#FFFFFF', weight: 7, opacity: 0.85, interactive: false, lineJoin: 'round' }).addTo(group);
    L.polyline(points, { color: ROUTE_COLOUR, weight: 3.5, opacity: 1, interactive: false, lineJoin: 'round', lineCap: 'butt',
      dashArray: '8 7', className: 'route-line' }).addTo(group);
    for (let i = 1; i < n; i++) arrow(map, points[i - 1], points[i])?.addTo(group);
    walk.stops.forEach((stop, i) => {
      const m = L.marker(points[i], { icon: pinIcon(i, n, ''), riseOnHover: true });
      m.on('click', () => onSelect(i));
      // Leaflet gives markers no keys of their own.
      m.on('keydown', e => {
        if (e.originalEvent.key !== 'Enter' && e.originalEvent.key !== ' ') return;
        L.DomEvent.stop(e);
        onSelect(i);
      });
      m.addTo(group);
      markers.push(m);
    });
    box.dataset.walk = walk.slug;
    box.dataset.stops = String(n);
    // For the tests: the drawn order, straight from the layers.
    box.dataset.line = points.map(p => `${p.lat.toFixed(5)},${p.lng.toFixed(5)}`).join(';');
    declutter();
  }

  /** The whole walk in the part of the map nothing covers. */
  function fit() {
    if (!walk) return;
    map.invalidateSize({ animate: false });
    const e = edges(), size = map.getSize();
    // Where panels leave little map, smaller margins: a tag may be cut, a marker is not.
    const few = Math.min(1, (size.y - e.top - e.bottom) / 200);
    const m = Object.fromEntries(Object.entries(FIT_MARGIN).map(([k, v]) => [k, Math.max(20, v * few)]));
    map.fitBounds(L.latLngBounds(markers.map(x => x.getLatLng())), {
      paddingTopLeft: [e.left + m.left, e.top + m.top],
      paddingBottomRight: [e.right + m.right, e.bottom + m.bottom], maxZoom: 17, animate: false });
    declutter();
  }

  /** Is this stop's marker, where it is drawn, clear of every edge and panel? */
  function inView(i) {
    const m = markers[i], size = map.getSize(), e = edges();
    const p = map.latLngToContainerPoint(m.getLatLng()).add(m._nudge || [0, 0]);
    return p.x >= e.left + 24 && p.x <= size.x - e.right - 24 && p.y >= e.top + 40 && p.y <= size.y - e.bottom - 30;
  }

  /** Highlight stop `index`; pan (never zoom) only if its marker is out of view or covered. */
  function select(index, { pan = true } = {}) {
    if (!walk || !markers[index]) return;
    selected = index;
    box.dataset.selected = String(index);
    markers.forEach((m, i) => { nameMarker(m, i); m.setZIndexOffset(zFor(i)); });
    if (!pan || inView(index)) return;
    const size = map.getSize(), e = edges();
    const middle = L.point((e.left + size.x - e.right) / 2, (e.top + size.y - e.bottom) / 2);
    map.panBy(map.latLngToContainerPoint(markers[index].getLatLng()).subtract(middle), { animate: true });
  }

  return {
    draw, clear, fit, select, declutter, inView,
    walk: () => walk,
    state: () => ({ slug: walk?.slug ?? null, selected, zoom: map.getZoom(), center: map.getCenter(),
                    markers: markers.length, layers: group.getLayers().length }),
  };
}
