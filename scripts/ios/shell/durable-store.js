/*
 * Once Lived Here: London: iOS bundle only. Copied to www/blueplaques/js/durable-store.js
 * by scripts/ios/build_www.py and loaded as a classic script before js/app.js.
 * The website never loads this file.
 *
 * Gives js/storage.js a durable store for the save. Inside an app the web
 * view's localStorage "must be considered transient" because iOS may reclaim
 * it when space runs low (https://capacitorjs.com/docs/guides/storage, read
 * 2026-12-09). @capacitor/preferences 8.0.1 keeps key/value strings in
 * UserDefaults ("CapacitorStorage." + key), which the OS does not reclaim and
 * which survives app updates; it is removed only with the app.
 *
 * The save is a few hundred bytes per 10 discoveries (about 75 KB if all 1,001
 * plaques were found), well inside what Preferences is meant for.
 *
 * The native bridge is injected before any page script runs, so it is already
 * there. The plugin is called through Capacitor.nativePromise, which is what a
 * bundled registerPlugin() proxy calls; the site has no bundler.
 */
(function () {
  var C = window.Capacitor;
  if (!C || typeof C.nativePromise !== 'function' ||
      !(typeof C.isPluginAvailable === 'function' && C.isPluginAvailable('Preferences'))) {
    window.LU_DURABLE_MISSING = 'Capacitor Preferences plugin not available';
    console.warn('[Once Lived Here: London] ' + window.LU_DURABLE_MISSING + '; progress is kept in localStorage only');
    return;
  }
  window.LU_DURABLE = Object.freeze({
    name: 'capacitor-preferences',
    read: function (key) {
      return C.nativePromise('Preferences', 'get', { key: key }).then(function (r) {
        return r && typeof r.value === 'string' ? r.value : null;
      });
    },
    write: function (key, value) {
      return C.nativePromise('Preferences', 'set', { key: key, value: value }).then(function () {});
    },
  });
})();
