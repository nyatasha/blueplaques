/** Geographic helpers. All maths is local — no coordinate ever leaves the device. */

import { WALK_METRES_PER_MIN } from './config.js';

const R = 6371008.8;   // mean Earth radius, metres
const rad = deg => (deg * Math.PI) / 180;

/** Great-circle distance in metres (Haversine, PRD §76). */
export function distanceMetres(a, b) {
  const dLat = rad(b.lat - a.lat);
  const dLng = rad(b.lng - a.lng);
  const lat1 = rad(a.lat);
  const lat2 = rad(b.lat);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** 180 m · 450 m · 1.2 km */
export function formatDistance(metres) {
  if (!Number.isFinite(metres)) return '';
  if (metres < 1000) return `${Math.round(metres / 10) * 10} m`;
  if (metres < 10000) return `${(metres / 1000).toFixed(1)} km`;
  return `${Math.round(metres / 1000)} km`;
}

export function walkingMinutes(metres) {
  return Math.max(1, Math.round(metres / WALK_METRES_PER_MIN));
}

/** The maps app a directions link opens: Apple Maps from the iOS app, Google Maps from the website. */
export const directionsApp = () => (globalThis.LU_ENV?.packaged ? 'Apple Maps' : 'Google Maps');

/**
 * One tap to walking directions (PRD §77), to one plaque at a time.
 *
 * Only the destination is in the link. The maps app works out the start itself,
 * so this app never passes a position on. One destination also means nothing can
 * be dropped on the way: Google supports three waypoints in a mobile browser
 * (https://developers.google.com/maps/documentation/urls/get-started, read
 * 2027-01-01), fewer than any walk has.
 *
 * `daddr`/`dirflg=w` is Apple's older form, used because the newer /directions path
 * needs iOS 18.4 and the app supports iOS 16.
 */
export function directionsUrl(plaque) {
  const destination = encodeURIComponent(`${plaque.lat},${plaque.lng}`);
  return globalThis.LU_ENV?.packaged
    ? `https://maps.apple.com/?daddr=${destination}&dirflg=w`
    : `https://www.google.com/maps/dir/?api=1&destination=${destination}&travelmode=walking`;
}
