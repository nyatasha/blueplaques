/**
 * Plaque photo credits for the iOS app's bundled photos (LU_ENV.photos === 'bundled').
 *
 * The app ships one licence-checked photo per plaque at photos/<id>.webp; the
 * bundled catalogue's `photo` field already points there (scripts/ios/build_www.py).
 * Who took each photo, its title, licence and source page are in
 * data/photo-credits.json, generated from scripts/ios/photos/manifest.json and
 * fetched the first time a card is opened, so the map's start-up does not pay
 * for it. Everything needed to read a credit is in the app; only the source
 * and licence links need a connection, and they open in Safari.
 *
 * The website hotlinks its photos and has no credits file: nothing here runs there.
 */

const SOURCE = 'data/photo-credits.json';
let credits = null;
let loading = null;

export const bundledPhotos = () => globalThis.LU_ENV?.photos === 'bundled';

export function loadCredits() {
  if (!bundledPhotos()) return Promise.resolve(null);
  loading ||= fetch(SOURCE)
    .then(r => (r.ok ? r.json() : null))
    .catch(() => null)
    .then(data => { credits = data?.photos || null; return credits; });
  return loading;
}

export const creditFor = id => credits?.[id] || null;
export const creditsLoaded = () => credits !== null;

const HOST_NAME = { commons: 'Wikimedia Commons', flickr: 'Flickr', geograph: 'Geograph' };

/**
 * The credit under a bundled photo: a one-line summary that opens to the full
 * attribution (title, creator, licence with its link, source page, changes).
 */
export function creditHtml(id, esc) {
  const c = creditFor(id);
  if (!c) return '';
  const link = (href, text) => href
    ? `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(text)}</a>` : esc(text);
  return `
    <details class="pq-credit" data-photo-credit="${esc(id)}">
      <summary><span class="pq-credit-sum">Photo: ${esc(c.creator)} · ${esc(c.licence)}</span>
        <span class="pq-credit-more">Credit</span></summary>
      <div class="pq-credit-body">
        <p>${c.title ? `“${esc(c.title)}”` : 'Photo'} by ${link(c.creatorUrl, c.creator)}.</p>
        <p>Licence: ${link(c.licenceUrl, c.licence)}.${c.notice ? ` ${esc(c.notice)}` : ''}</p>
        <p>Source: ${link(c.source, HOST_NAME[c.host] || c.host)}.</p>
        <p>Changes: ${esc(c.edits)}</p>
        <p class="pq-credit-offline">The links need a connection; this credit does not.</p>
      </div>
    </details>`;
}
