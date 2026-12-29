import XCTest

/// Offline street map (Session 7), run by tests/ios/offline_map.py against the
/// Release app on a newly created simulator, with no test hooks in the app.
///
///   M1  first launch, web view network blocked before main() →
///       overview drawn (time to first drawn map, from screenshot pixels) →
///       Walks → Chelsea Riverside → Plaque details for stop 1 (Oscar Wilde):
///       the collapsed card names the address, the map around it is at
///       walking scale → expand: Address reads "34 Tite Street, …" → sheet
///       Next / Previous switch stops → close → tap another marker on the map →
///       search the outermost (easternmost) plaque → pan and pinch into areas
///       not opened before → Near you → "Don't Allow" → the denied state.
///   M2  relaunch (permission granted by the runner, position set in an area
///       never opened) → map drawn again → Near you centres there and lists
///       the closest plaques → the street map at that position.
///
/// Street names on the map are canvas pixels, invisible to the accessibility
/// tree, so the runner reads them from the screenshots (Vision OCR,
/// tests/ios/basemap_check.py). Expected values arrive in LU_MAP. The network
/// block (LU_NETBLOCK_PROXY) is a test-only library injected at launch
/// (tests/ios/netblock/LUNetBlock.m): nothing is compiled into the app.
extension LUUITests {
    struct MapStop: Decodable { let id: String; let title: String; let address: String }
    struct MapExpect: Decodable {
        let walkName: String
        let walkStops: Int
        let first: MapStop
        let second: MapStop
        let outer: MapStop
        let outerQuery: String
    }

    func mapExpect() throws -> MapExpect {
        let raw = try XCTUnwrap(env["LU_MAP"], "LU_MAP not set")
        return try JSONDecoder().decode(MapExpect.self, from: Data(raw.utf8))
    }

    /// Launches the installed app with the injected network block (if the
    /// runner asked for one) and nothing else: no launch arguments.
    func launchMap() -> XCUIApplication {
        let app = XCUIApplication(bundleIdentifier: Self.bundleID)
        var e: [String: String] = [:]
        if let lib = env["LU_NETBLOCK_DYLIB"], !lib.isEmpty { e["DYLD_INSERT_LIBRARIES"] = lib }
        for k in ["LU_NETBLOCK_PROXY", "LU_NETBLOCK_PROBE", "LU_NETBLOCK_PROBE_DELAY"] {
            if let v = env[k], !v.isEmpty { e[k] = v }
        }
        app.launchEnvironment = e
        app.launchArguments = []
        print("LU_UI launch \(Self.bundleID) env=\(e.keys.sorted())")
        mark("launch")
        app.launch()
        return app
    }

    /// Share of the map band (25–72 % of the height, 4–80 % of the width)
    /// that is the bare map background #E8EAE6, and that is street white.
    /// Same thresholds as tests/ios/basemap_check.py.
    func mapPixels(_ app: XCUIApplication) -> (bare: Double, street: Double) {
        guard let cg = app.screenshot().image.cgImage,
              let data = cg.dataProvider?.data, let ptr = CFDataGetBytePtr(data) else { return (1, 0) }
        let w = cg.width, h = cg.height, bpr = cg.bytesPerRow, bpp = cg.bitsPerPixel / 8
        let bgra = cg.bitmapInfo.contains(.byteOrder32Little)
        var n = 0, bare = 0, street = 0
        for y in stride(from: Int(Double(h) * 0.25), to: Int(Double(h) * 0.72), by: 6) {
            for x in stride(from: Int(Double(w) * 0.04), to: Int(Double(w) * 0.80), by: 6) {
                let o = y * bpr + x * bpp
                let r = Int(ptr[o + (bgra ? 2 : 0)]), g = Int(ptr[o + 1]), b = Int(ptr[o + (bgra ? 0 : 2)])
                n += 1
                if abs(r - 232) <= 3 && abs(g - 234) <= 3 && abs(b - 230) <= 3 { bare += 1 }
                else if r >= 245 && g >= 245 && b >= 245 { street += 1 }
            }
        }
        return n == 0 ? (1, 0) : (Double(bare) / Double(n), Double(street) / Double(n))
    }

    /// Seconds from `since` until the map band shows a drawn street map.
    func timeToDrawnMap(_ app: XCUIApplication, since: Date, timeout: TimeInterval = 60) -> Double? {
        let until = Date().addingTimeInterval(timeout)
        while Date() < until {
            let p = mapPixels(app)
            if p.bare < 0.25 && p.street >= 0.02 { return Date().timeIntervalSince(since) }
            usleep(200_000)
        }
        return nil
    }

    func mapDrawn(_ app: XCUIApplication, _ what: String) {
        sleep(3)                               // tiles are drawn as their ranges arrive
        let p = mapPixels(app)
        check("street map drawn: \(what)", p.bare < 0.25 && p.street >= 0.02,
              String(format: "bare background %.1f%%, street white %.1f%%", p.bare * 100, p.street * 100))
    }

    func dragMap(_ app: XCUIApplication, from: CGVector, to: CGVector) {
        let a = app.coordinate(withNormalizedOffset: from), b = app.coordinate(withNormalizedOffset: to)
        a.press(forDuration: 0.1, thenDragTo: b, withVelocity: .slow, thenHoldForDuration: 0.2)
        usleep(800_000)
    }

    func testM1OfflineFirstLaunch() throws {
        let e = try mapExpect()
        let t0 = Date()
        let app = launchMap()
        // Timed from launch, before anything else waits: screenshots every 0.2 s.
        let drawn = timeToDrawnMap(app, since: t0, timeout: 180)
        let web = waitBoot(app)
        if let t = drawn {
            check("first launch: street map drawn", true, String(format: "%.2f s after launch (screenshot pixels)", t))
            print("LU_UI metric first_drawn_map_s \(String(format: "%.2f", t))")
        } else {
            check("first launch: street map drawn", false, "bare background after 180 s")
        }
        mapDrawn(app, "London overview")
        let credit = labelled(web.links, "CONTAINS", "OpenStreetMap contributors")
        check("map credit: © OpenStreetMap contributors link", credit.exists && credit.isHittable,
              credit.exists ? "\(credit.label) \(frameText(credit.frame))" : "missing")
        check("map credit: OpenPlaques link", labelled(web.links, "CONTAINS", "OpenPlaques").exists)
        shot(app, "M1-1-overview")

        // Walks → Chelsea Riverside → stop 1 → Plaque details.
        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walkName)
        check("walk card \(e.walkName)", card.waitForExistence(timeout: 30))
        tapSettled(card)
        let stop1 = labelled(web.staticTexts, "==[c]", "Stop 1 of \(e.walkStops)")
        check("walk opens at stop 1", stop1.waitForExistence(timeout: 30))
        scrollIntoView(app, stop1, dx: 0.025)   // beside the walk route map, which pans under a drag
        let details = labelled(web.buttons, "==", "Plaque details: \(e.first.title)")
        check("Plaque details for \(e.first.title)", details.waitForExistence(timeout: 10))
        mark("open-walk-stop")
        tapSettled(details)
        let strip = labelled(web.buttons, "CONTAINS[c]", "Stop 1 of \(e.walkStops)")
        check("sheet opened as walk stop 1", strip.waitForExistence(timeout: 20))
        let peekAddr = labelled(web.staticTexts, "==", e.first.address)
        check("collapsed card shows the address", peekAddr.waitForExistence(timeout: 10), e.first.address)
        let expand = labelled(web.buttons, "==", "Expand details for \(e.first.title)")
        check("collapsed card names \(e.first.title)", expand.exists)
        let sheetTop = strip.frame.minY
        check("card leaves the upper half of the screen to the map", sheetTop > app.windows.firstMatch.frame.height * 0.5,
              "walk strip at y=\(Int(sheetTop)) of \(Int(app.windows.firstMatch.frame.height))")
        print("LU_UI metric sheet_strip_y \(Int(sheetTop)) window_h \(Int(app.windows.firstMatch.frame.height))")
        mapDrawn(app, "walk stop \(e.first.title)")
        shot(app, "M1-2-tite-street")

        tapSettled(expand)
        _ = labelled(web.staticTexts, "==", e.first.address).waitForExistence(timeout: 10)
        let addr = readAfter("Address", in: web)
        check("plaque detail: Address", addr == e.first.address, "expected \"\(e.first.address)\", actual \"\(addr ?? "nil")\"")
        shot(app, "M1-3-detail-expanded")

        // Switch stops from the sheet.
        let next = labelled(web.buttons, "==", "Next stop: \(e.second.title)")
        check("sheet offers Next stop", next.waitForExistence(timeout: 10))
        tapSettled(next)
        check("sheet moved to stop 2", labelled(web.buttons, "CONTAINS[c]", "Stop 2 of \(e.walkStops)").waitForExistence(timeout: 20))
        check("stop 2 address on the card", labelled(web.staticTexts, "==", e.second.address).waitForExistence(timeout: 10),
              e.second.address)
        mapDrawn(app, "walk stop 2 \(e.second.title)")
        shot(app, "M1-4-stop2")
        let prev = labelled(web.buttons, "BEGINSWITH", "Previous stop")
        check("sheet offers Previous stop", prev.exists)
        tapSettled(prev)
        check("back at stop 1", labelled(web.buttons, "CONTAINS[c]", "Stop 1 of \(e.walkStops)").waitForExistence(timeout: 20))
        tapSettled(labelled(web.buttons, "==", "Close"))
        sleep(2)

        // Tap another marker on the map.
        let win = app.windows.firstMatch.frame
        let pins = web.buttons.allElementsBoundByIndex.filter {
            $0.exists && $0.frame.width < 60 && $0.frame.height < 60 && $0.frame.minY > win.height * 0.28
                && $0.frame.maxY < win.height * 0.70 && $0.frame.minX > 10 && $0.frame.maxX < win.width - 10
                && !$0.label.isEmpty && !$0.label.hasPrefix(e.first.title) && $0.isHittable }
        check("other markers on the map near the stop", !pins.isEmpty, pins.prefix(6).map { $0.label }.joined(separator: " | "))
        if let pin = pins.first {
            let name = pin.label.replacingOccurrences(of: ", found", with: "")
            mark("tap-marker")
            pin.tap()
            let peek = labelled(web.buttons, "==", "Expand details for \(name)")
            check("tapping the \(name) marker opens its card", peek.waitForExistence(timeout: 15))
            let anyAddr = web.staticTexts.allElementsBoundByIndex.contains { $0.exists && $0.label.contains(",") && $0.frame.minY > win.height * 0.55 }
            check("its card shows an address line", anyAddr)
            sleep(2)
            shot(app, "M1-5-marker-tap")
            tapSettled(labelled(web.buttons, "==", "Close"))
        }

        // The outermost plaque, far from anything opened so far.
        relOpen(app, web, e.outerQuery, e.outer.title)
        check("outer plaque card shows its address", labelled(web.staticTexts, "==", e.outer.address).waitForExistence(timeout: 10),
              e.outer.address)
        mapDrawn(app, "outermost plaque \(e.outer.title)")
        shot(app, "M1-6-outer-plaque")
        tapSettled(labelled(web.buttons, "==", "Close"))
        sleep(1)

        // Pan and pinch into areas not opened before.
        mark("pan-start")
        for _ in 0..<3 { dragMap(app, from: CGVector(dx: 0.75, dy: 0.45), to: CGVector(dx: 0.2, dy: 0.6)) }
        mapDrawn(app, "after panning east")
        shot(app, "M1-7-panned")
        web.pinch(withScale: 0.35, velocity: -1.5)
        sleep(1)
        dragMap(app, from: CGVector(dx: 0.3, dy: 0.35), to: CGVector(dx: 0.7, dy: 0.6))
        mapDrawn(app, "after zooming out and panning")
        shot(app, "M1-8-zoomed-out")
        for _ in 0..<2 { dragMap(app, from: CGVector(dx: 0.2, dy: 0.6), to: CGVector(dx: 0.8, dy: 0.4)) }
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45)).doubleTap()
        sleep(1)
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45)).doubleTap()
        mapDrawn(app, "after zooming in elsewhere")
        mark("pan-end")
        shot(app, "M1-9-zoomed-in-elsewhere")

        // Near you, permission refused.
        if let alert = tapNearYou(web, wait: 15) {
            screen("M1-10-location-alert")
            answer(alert, "Don’t Allow")
        } else {
            check("iOS asks for location after Near you", false, "no alert within 15 s")
        }
        let denied = labelled(web.staticTexts, "==", "Location is off for Once Lived Here: London")
        check("denied: Near you explains", denied.waitForExistence(timeout: 20))
        screen("M1-11-near-you-denied")
        tapSettled(labelled(web.buttons, "==", "Close"))
        mapDrawn(app, "after location was refused")
        shot(app, "M1-12-map-after-denied")

        sleep(1)
        mark("terminate")
        app.terminate()
        check("M1 offline first launch", failures == 0, "failures=\(failures)")
    }

    func testM2RelaunchNearYou() throws {
        let t0 = Date()
        let app = launchMap()
        let drawn = timeToDrawnMap(app, since: t0)
        let web = waitBoot(app)
        if let t = drawn {
            check("relaunch: street map drawn", true, String(format: "%.2f s after launch", t))
            print("LU_UI metric relaunch_drawn_map_s \(String(format: "%.2f", t))")
        } else {
            check("relaunch: street map drawn", false, "bare background after 60 s")
        }
        shot(app, "M2-1-relaunch")
        if let alert = tapNearYou(web, wait: 5) {
            print("LU_UI info unexpected alert on relaunch: answering Allow")
            answer(alert, "Allow While Using App")
        }
        let heading = labelled(web.staticTexts, "==[c]", "Closest still to find")
        check("allowed: Near you lists the closest plaques", heading.waitForExistence(timeout: 30))
        let rows = linksAfter("Closest still to find", in: web, count: 3)
        check("allowed: three rows with distances", rows.count == 3, rows.joined(separator: " | "))
        screen("M2-2-near-you-allowed")
        tapSettled(labelled(web.buttons, "==", "Close"))
        mapDrawn(app, "centred on the simulated position")
        shot(app, "M2-3-map-at-position")
        app.terminate()
        check("M2 relaunch and Near you", failures == 0, "failures=\(failures)")
    }

    /// Update test, old build: save the finds in LU_PROGRESS.seed with real
    /// taps ("Mark as seen"), opening each through the search suggestion row
    /// with relOpen, which clears the field on every try (a new simulator
    /// sometimes doubles a keystroke). Works on the Session 6 build and this one.
    func testU3SeedFindsOldBuild() throws {
        let e = try progressExpect()
        let app = launch()
        let web = waitBoot(app)
        for f in e.seed {
            tapSettled(labelled(web.buttons, "==", "Map"))
            relOpen(app, web, f.query, f.title)
            let seen = actionButton(web, f, labelled(web.buttons, "==", "Mark as seen"))
            check("Mark as seen offered for \(f.title)", seen.exists)
            tapSettled(seen)
            let cel = labelled(web.buttons, "==", "Added to my London")
            if cel.waitForExistence(timeout: 4) { tapSettled(cel) }
            let found = web.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Found")).firstMatch
            check("\(f.title) collected", found.waitForExistence(timeout: 10))
            closePlaqueSheet(web, f)
        }
        readMyLondon(app, web, "U3-mylondon-old-build")
        sleep(5)
        app.terminate()
        check("seed finds on the old build", failures == 0, "failures=\(failures)")
    }

    /// Negative control: launch, wait, screenshot. The runner deletes the map
    /// file from the installed app first, so the screenshot must FAIL the
    /// basemap check. It reports only whether the street-map pixels appeared.
    func testM3ScreenOnly() throws {
        let app = launchMap()
        _ = waitBoot(app)
        sleep(10)
        let p = mapPixels(app)
        print("LU_UI metric bare_pct \(String(format: "%.1f", p.bare * 100)) street_pct \(String(format: "%.1f", p.street * 100))")
        shot(app, "M3-1-no-basemap-file")
        app.terminate()
    }
}
