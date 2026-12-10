# protomaps-leaflet 5.1.0 (vendored)

`protomaps-leaflet.js` is the unmodified standalone build `dist/protomaps-leaflet.js` from the npm
package `protomaps-leaflet@5.1.0` (tarball SHA-256
`0b45b08d0e6f7d39816415dbe6821d0556e7997ec716ed0123305cc1fe5a3fd8`; file SHA-256
`26af014f7b1af308ec120b791cff76657bb9c3383633b52033e6edf9e5e4cdb5`, re-checked against the tarball
2026-12-10). Licence: BSD-3-Clause, see `LICENSE` (identical to the tarball's).

It draws vector tiles on a canvas with the system `sans-serif` font. It fetches no fonts, glyphs,
sprites or styles: the iOS app ships nothing else to draw the map.

## Packages inlined in the build

Exact versions from protomaps-leaflet's own `package-lock.json` at the 5.1.0 release commit
`a5f2c0c8888f4e95bfbda0f7bb5a85be20511eec` (the npm `gitHead`). Presence in the build checked by code
signature (e.g. rbush `_chooseSubtree`, color2k `parseToRgba`, fflate `invalid block type`).
Licence texts in `licences/`, taken from each exact npm tarball, or, where the npm package carries no
licence file, from the upstream repository at the package's own `gitHead`.

| Package | Version | Licence | Licence file source |
|---|---|---|---|
| pmtiles | 3.2.1 | BSD-3-Clause | github.com/protomaps/PMTiles @ `d7357088` (npm package has none) |
| @protomaps/basemaps | 5.0.0 | BSD-3-Clause code; CC0 visual design; MIT Mapzen/Tilezen schema notice | github.com/protomaps/basemaps @ `7caa0f50` `LICENSE.md` (npm package has none) |
| @mapbox/point-geometry | 1.1.0 | ISC | npm tarball |
| @mapbox/vector-tile | 2.0.3 | BSD-3-Clause | npm tarball (`LICENSE.txt`) |
| pbf | 4.0.1 | BSD-3-Clause | npm tarball |
| rbush | 3.0.1 | MIT | npm tarball |
| quickselect | 2.0.0 | ISC | npm tarball |
| potpack | 1.0.2 | ISC | npm tarball |
| color2k | 2.0.3 | MIT | npm tarball |
| fflate | 0.8.2 | MIT | npm tarball |

Correction (2026-12-10): the 2026-12-08 list also named `@mapbox/unitbezier`. It is a dev dependency
in the lockfile and its code (`UnitBezier`, `sampleCurveX`) is not in the build, so it is not listed.

All of these notices are reproduced on the iOS app's licences page (`scripts/ios/build_www.py`).
The website does not load this renderer.
