/*
 * Once Lived Here: London: iOS bundle only. Copied to www/blueplaques/js/native-location.js
 * by scripts/ios/build_www.py and loaded as a classic script before js/app.js.
 * The website never loads this file.
 *
 * Gives js/location.js a native location provider (window.LU_NATIVE_LOCATION)
 * over @capacitor/geolocation 8.2.6, which asks iOS through CoreLocation
 * (ion-ios-geolocation 3.0.0): one system prompt, "while using the app" only,
 * and no background updates. Nothing here runs until the person taps something
 * that needs a location (Near you, the locate button, "verify finds"): loading
 * this file calls no plugin method, so start-up never asks.
 *
 * Order of a request:
 *   1. checkPermissions   (never prompts)
 *   2. requestPermissions (only if iOS has not asked yet; this is the prompt)
 *   3. getCurrentPosition, raced against a watchdog a few seconds longer than
 *      the plugin's own timeout, so a fix that never arrives still ends.
 * The plugin's timer starts after permission is given, and so does ours, so
 * time spent reading the prompt never counts as a timeout.
 *
 * Results: { lat, lng, accuracy }, or a rejection with one of
 *   'denied'      the person said no, or a restriction (Screen Time, MDM) applies
 *   'off'         Location Services are off for the whole device
 *   'timeout'     no fix in time (OS-PLUG-GLOC-0010, or the watchdog)
 *   'unavailable' iOS reported an error getting a fix (OS-PLUG-GLOC-0002), or anything else
 * Plugin error codes: node_modules/@capacitor/geolocation/README.md "Errors".
 *
 * The coordinates go to js/location.js, which keeps them in memory only.
 * Nothing here sends them anywhere.
 *
 * Test seam: window.__LU_TEST_LOCATION_FAULT is set only by the Debug-only
 * TestLocationHook in ios/App/App/SceneDelegate.swift (a Release build has no
 * code that sets it):
 *   'timeout'     MOCKED: after permission, the native call is skipped and the
 *                 plugin's timeout error OS-PLUG-GLOC-0010 is returned. (A real
 *                 call with a 1 ms timeout was tried first: the simulator's fix
 *                 arrived in ~50 ms and won, so it was not deterministic.)
 *   'unavailable' MOCKED: after permission, the native call is skipped and
 *                 OS-PLUG-GLOC-0002 is returned as if iOS had failed
 *   'hang'        MOCKED: the native call is skipped, so only the watchdog can end it
 * window.__luLocLog records each step (no coordinates) for that hook.
 */
(function () {
  var C = window.Capacitor;
  var log = window.__luLocLog = [];
  function note(ev, detail) {
    log.push({ t: Date.now(), ev: ev, detail: detail || '' });
  }
  if (!C || typeof C.nativePromise !== 'function' ||
      !(typeof C.isPluginAvailable === 'function' && C.isPluginAvailable('Geolocation'))) {
    window.LU_NATIVE_LOCATION_MISSING = 'Capacitor Geolocation plugin not available';
    note('missing');
    console.warn('[Once Lived Here: London] ' + window.LU_NATIVE_LOCATION_MISSING + '; using navigator.geolocation');
    return;
  }

  var WATCHDOG_EXTRA_MS = 5000;

  function call(method, options) {
    return C.nativePromise('Geolocation', method, options || {});
  }

  function codeOf(err) {
    var code = err && (err.code || (err.data && err.data.code));
    return typeof code === 'string' ? code : '';
  }

  function reasonFor(err) {
    if (typeof err === 'string') return err;
    switch (codeOf(err)) {
      case 'OS-PLUG-GLOC-0003': return 'denied';
      case 'OS-PLUG-GLOC-0008': return 'denied';   // restricted
      case 'OS-PLUG-GLOC-0007': return 'off';
      case 'OS-PLUG-GLOC-0010': return 'timeout';
      default: return 'unavailable';                // OS-PLUG-GLOC-0002 and anything unknown
    }
  }

  function permission() {
    return call('checkPermissions').then(function (r) {
      var state = r && r.location;
      note('permission', state);
      if (state === 'granted') return 'granted';
      if (state === 'denied') throw 'denied';
      note('ask');
      return call('requestPermissions', { permissions: ['location'] }).then(function (r2) {
        var answer = r2 && r2.location;
        note('answer', answer);
        if (answer !== 'granted') throw 'denied';
        return 'granted';
      });
    });
  }

  function position(options) {
    var fault = window.__LU_TEST_LOCATION_FAULT || '';
    var timeout = (options && options.timeout) || 12000;
    note('locate', fault ? 'test-fault=' + fault : 'timeout=' + timeout);
    var fix;
    if (fault === 'timeout') {
      fix = Promise.reject({ code: 'OS-PLUG-GLOC-0010', message: 'MOCKED by the Debug test hook' });
    } else if (fault === 'unavailable') {
      fix = Promise.reject({ code: 'OS-PLUG-GLOC-0002', message: 'MOCKED by the Debug test hook' });
    } else if (fault === 'hang') {
      fix = new Promise(function () {});
    } else {
      fix = call('getCurrentPosition', {
        enableHighAccuracy: !!(options && options.enableHighAccuracy),
        timeout: timeout,
        maximumAge: (options && options.maximumAge) || 0,
      });
    }
    var timer;
    var watchdog = new Promise(function (_, reject) {
      timer = setTimeout(function () { note('watchdog'); reject('timeout'); }, timeout + WATCHDOG_EXTRA_MS);
    });
    var settle = function () { clearTimeout(timer); };
    return Promise.race([fix, watchdog]).then(function (r) {
      settle();
      var c = r && r.coords;
      if (!c || typeof c.latitude !== 'number' || typeof c.longitude !== 'number') throw 'unavailable';
      note('fix', 'accuracy=' + Math.round(c.accuracy || 0));
      return { lat: c.latitude, lng: c.longitude, accuracy: c.accuracy };
    }, function (err) { settle(); throw err; });
  }

  window.LU_NATIVE_LOCATION = Object.freeze({
    name: 'capacitor-geolocation',
    getCurrentPosition: function (options) {
      note('request');
      return permission()
        .then(function () { return position(options); })
        .catch(function (err) {
          var reason = reasonFor(err);
          note('fail', reason + (codeOf(err) ? ' ' + codeOf(err) : ''));
          throw reason;
        });
    },
  });
})();
