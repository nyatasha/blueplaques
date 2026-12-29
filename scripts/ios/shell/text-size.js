/*
 * Once Lived Here: London: iOS bundle only. Copied to www/blueplaques/js/text-size.js
 * by scripts/ios/build_www.py and loaded as a classic script in <head>.
 * The website never loads this file.
 *
 * Follows the iPhone's text size (Settings › Display & Brightness › Text Size,
 * and Accessibility › Larger Text). A web view ignores that setting unless the
 * page asks for it. WebKit resolves the CSS system font `-apple-system-body`
 * to the body size of the current Dynamic Type category (17 px at the default
 * "Large"), so this reads that size and scales the root font size from the
 * site's 16 px by the same ratio. Every text size in css/tokens.css is in rem,
 * so text grows; spacing, tap targets and the map are in px and stay put.
 *
 * The ratio is clamped to 0.875–1.6 (about xSmall … AX1): beyond that the
 * fixed-height tab bar and map buttons would clip their labels. Re-read when
 * the app comes back to the foreground, which is when a change made in
 * Settings arrives.
 */
(function () {
  var MIN = 0.875, MAX = 1.6, DEFAULT_BODY_PX = 17, SITE_ROOT_PX = 16;
  var root = document.documentElement;

  function bodyPx() {
    var probe = document.createElement('span');
    probe.setAttribute('aria-hidden', 'true');
    probe.style.cssText = 'position:absolute;visibility:hidden;font:-apple-system-body;';
    probe.textContent = 'x';
    root.appendChild(probe);
    var px = parseFloat(getComputedStyle(probe).fontSize);
    root.removeChild(probe);
    return px;
  }

  // Only WebKit knows the system font keywords; elsewhere (Chrome in the
  // bundle smoke test) the site's sizes are left alone.
  if (!(window.CSS && CSS.supports && CSS.supports('font', '-apple-system-body'))) return;

  function apply() {
    var px = bodyPx();
    if (!(px > 0)) return;
    var scale = Math.min(MAX, Math.max(MIN, px / DEFAULT_BODY_PX));
    root.style.fontSize = (SITE_ROOT_PX * scale).toFixed(2) + 'px';
    root.dataset.textScale = scale.toFixed(3);
    root.dataset.systemBodyPx = String(px);
  }

  apply();
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') apply();
  });
})();
