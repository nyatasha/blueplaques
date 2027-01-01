/**
 * Walk route overview: one small map inside a walk's screen with every stop of
 * the open walk (js/route-layer.js draws them).
 *
 * On a desktop-width window the main map is already beside the walk's screen, so
 * the route is drawn there instead and this map is never made (js/app.js).
 *
 * The Leaflet map is created once and its container is re-attached each time the
 * walk screen re-renders, so the camera survives a redraw, a trip to a plaque
 * card and back, and a change of tab. Only opening a different walk, or "Show
 * full route", refits the whole route.
 */

import { activeBasemap } from './config.js';
import { basemapLayer } from './map.js';
import { createRouteLayer } from './route-layer.js';

const DESKTOP = () => window.matchMedia('(min-width: 900px)').matches;

/** Does a walk's screen carry its own map? Not beside the main map, nor without a street map. */
export const overviewHasMap = () => !DESKTOP() && activeBasemap().kind !== 'none';

let map = null;
let baseLayers = [];     // the street map under the route; dropped while the overview is off screen
let container = null;
let route = null;
let onSelect = () => {};

function createMap() {
  container = document.createElement('div');
  container.id = 'walk-route-map';
  container.setAttribute('role', 'region');
  container.setAttribute('aria-label', 'Map of the walk with numbered stops in visit order');
  const basemap = activeBasemap();
  container.className = `walk-route-map${basemap.kind === 'pmtiles' ? ' street-map' : ''}`;
  // Leaflet needs a measurable box to build in; it is moved into the screen right after.
  container.style.cssText = 'position:absolute;left:-9999px;width:320px;height:240px';
  document.body.append(container);
  map = L.map(container, {
    zoomControl: false,
    attributionControl: true,
    maxZoom: basemap.maxZoom,
    ...(basemap.bounds ? { minZoom: basemap.minZoom, maxBounds: L.latLngBounds(basemap.bounds), maxBoundsViscosity: 1 } : {}),
    tap: true,
    scrollWheelZoom: false,                            // the wheel scrolls the page this map sits in
    zoomSnap: 0.25, // a tighter whole-route fit than whole zoom levels give
  }).setView([51.5, -0.12], 13);
  map.attributionControl.setPrefix(false);
  // basemapLayer may add its layers asynchronously; keep them so they can be released.
  map.on('layeradd', e => { if (e.layer instanceof L.GridLayer && !baseLayers.includes(e.layer)) baseLayers.push(e.layer); });
  basemapLayer(basemap, map);
  route = createRouteLayer(map, { onSelect: i => onSelect(i) });
  container.style.cssText = '';
}

export function showFullRoute() { route?.fit(); }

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
  baseLayers.forEach(l => { if (!map.hasLayer(l)) l.addTo(map); });
  map.invalidateSize({ animate: false });
  if (route.walk()?.slug !== walk.slug) { route.draw(walk); route.fit(); } else route.declutter();
  route.select(index, { pan: false });
}

export const selectStop = (index, options) => route?.select(index, options);

/**
 * The overview is off screen (another tab, the walks list, a plaque card): release the street
 * map's rendered tiles (about 20 MB of canvas at 3×) so they do not add to the main map's.
 * The map object stays, so the view the person left is the view they come back to.
 */
export function suspendRouteMap() {
  baseLayers.forEach(l => { if (map.hasLayer(l)) map.removeLayer(l); });
}

export const getRouteMap = () => map;
export const routeMapState = () => (map ? route.state() : null);
