/*
 * Once Lived Here: London: iOS bundle only, and only while scripts/ios/photos/allowlist.json
 * names at least one approved photo. build_www.py then copies this file to
 * js/photos.js with the credits filled in, and loads it before js/app.js. With an
 * empty allowlist it is not bundled and plaque cards carry no photo markup.
 *
 * Defines LU_CARD_MEDIA(plaque, kind), the hook js/plaque-sheet.js calls: 'peek' is
 * the collapsed card's thumbnail, 'full' the whole photo with its credit. A plaque
 * without an approved photo gets nothing. There is no remote source of any kind.
 */
(function () {
  var PHOTOS = /*PHOTOS*/{};
  var HOSTS = { commons: 'Wikimedia Commons', flickr: 'Flickr', geograph: 'Geograph' };
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; });
  };
  var link = function (href, text) {
    return href ? '<a href="' + esc(href) + '" target="_blank" rel="noopener">' + esc(text) + '</a>' : esc(text);
  };
  window.LU_CARD_MEDIA = function (plaque, kind) {
    var c = Object.prototype.hasOwnProperty.call(PHOTOS, plaque.id) ? PHOTOS[plaque.id] : null;
    if (!c) return '';
    var img = 'src="photos/' + esc(plaque.id) + '.webp" width="' + c.size[0] + '" height="' + c.size[1] + '" decoding="async"';
    if (kind === 'peek') return '<img class="pq-thumb" ' + img + ' alt="" onerror="this.remove()">';
    return '<figure class="pq-photo"><img class="pq-hero-full" ' + img + ' loading="lazy" alt="Photo of the plaque for '
      + esc(plaque.title) + '" onerror="this.closest(\'figure\').remove()"><figcaption class="pq-photo-credit">'
      + '<details class="pq-credit"><summary><span class="pq-credit-sum">Photo: ' + esc(c.creator) + ' · ' + esc(c.licence)
      + '</span><span class="pq-credit-more">Credit</span></summary><div class="pq-credit-body">'
      + '<p>' + (c.title ? '“' + esc(c.title) + '”' : 'Photo') + ' by ' + link(c.creatorUrl, c.creator) + '.</p>'
      + '<p>Licence: ' + link(c.licenceUrl, c.licence) + '.' + (c.notice ? ' ' + esc(c.notice) : '') + '</p>'
      + '<p>Source: ' + link(c.source, HOSTS[c.host] || 'original photo') + '.</p><p>Changes: ' + esc(c.edits) + '</p>'
      + '</div></details></figcaption></figure>';
  };
})();
