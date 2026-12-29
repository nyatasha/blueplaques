/*
 * Once Lived Here: London: iOS bundle only. Copied to www/blueplaques/js/app-env.js by
 * scripts/ios/build_www.py and loaded as a classic script before js/app.js.
 * The website never loads this file.
 *
 * 1. LU_ENV switches the app's packaged-build options (read in js/config.js,
 *    js/analytics.js and js/install.js):
 *      basemap: 'pmtiles'  the bundled offline Greater London street map
 *                          (js/config.js PMTILES_BASEMAP; owner decision D-1,
 *                          2026-12-10; rights §15). Drawn on the device from
 *                          basemap/london.pmtiles: no tiles from any server
 *      mapFirstSheet: true a plaque's collapsed card shows its address, and a
 *                          walk stop opens collapsed with its controls, so the
 *                          streets around it stay in view (js/plaque-sheet.js)
 *      analytics: false  no GoatCounter until a privacy policy exists (rights D-4)
 *      packaged: 'ios'   no "Add to Home Screen" offer inside an app
 *      nearYouButton: true   Near you is always on the map; tapping it is what
 *                            asks for location (js/app.js onNearYou)
 *      locationInvite: false no location invitation at start-up (decision-log #53)
 *      walkRouteMap: true    a walk's screen opens with a map of all its stops,
 *                            numbered and joined in visit order (js/walk-route-map.js)
 *      publicUrl: '…'        the public site, used in every link the app hands to
 *                            somebody else (js/config.js publicBase): the app's
 *                            own capacitor:// address opens nowhere else
 *
 * 2. The bundle holds only the app shell, not the static SEO pages.
 *    The app's own links to those pages are
 *    turned into the deep links the app already understands, so a tap never
 *    lands on a missing file.
 */
window.LU_ENV = Object.freeze({ packaged: 'ios', basemap: 'pmtiles', analytics: false,
  nearYouButton: true, locationInvite: false, mapFirstSheet: true, walkRouteMap: true,
  publicUrl: 'https://nyatasha.github.io/blueplaques/' });

(function () {
  // Mirrors CATEGORIES in js/config.js: page segment "writers-literature" → app slug "writers".
  var CATEGORY_SLUGS = ['writers', 'art', 'science', 'film-theatre', 'music',
    'politics', 'architecture', 'sport', 'other'];
  var BUNDLED = { '': 1, 'index.html': 1, 'licences.html': 1, 'photo-credits.html': 1 /* only with approved photos */,
    'privacy.html': 1, 'support.html': 1 };

  function deepLink(parts) {
    if (parts[0] === 'plaques' && parts[1]) {
      var id = parts[1].split('-').pop();
      return 'index.html?plaque=' + encodeURIComponent(id);
    }
    if (parts[0] === 'walks' && parts[1]) return 'index.html?walk=' + encodeURIComponent(parts[1]);
    if (parts[0] === 'categories' && parts[1]) {
      for (var i = 0; i < CATEGORY_SLUGS.length; i++) {
        var s = CATEGORY_SLUGS[i];
        if (parts[1] === s || parts[1].indexOf(s + '-') === 0) return 'index.html?category=' + s;
      }
    }
    return null;   // walks/, blue-plaques/ and anything else: stay put
  }

  // On window, in the bubble phase, so the app's own handlers run first and
  // anything they already claimed (defaultPrevented) is left alone.
  window.addEventListener('click', function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a) return;
    var url = new URL(a.getAttribute('href'), document.baseURI);
    if (url.origin !== location.origin) return;      // external: Capacitor opens it outside the app
    var base = new URL('./', document.baseURI).pathname;
    if (url.pathname.indexOf(base) !== 0) return;
    var rest = url.pathname.slice(base.length);
    if (BUNDLED[rest]) return;
    e.preventDefault();
    var to = deepLink(rest.split('/').filter(Boolean));
    if (to) location.assign(new URL(to, document.baseURI).href);
  });
})();
