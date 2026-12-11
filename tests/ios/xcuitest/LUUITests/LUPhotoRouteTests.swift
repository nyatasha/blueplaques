import XCTest

/// Session 8: bundled plaque photos and the walk route overview, run by
/// tests/ios/photo_route_tests.py against the Release app on a new simulator
/// with the web view's network blocked before main() (injected test library,
/// nothing in the app). Expected values arrive in LU_PHOTO (JSON).
///
///   PH1  photos from search, the map and walk stops: the right photo (the
///        runner compares each screenshot crop with the bundled file), its
///        credit opens offline, and the previous plaque's photo never stays
///        on screen after moving to the next one.
///   WR1  walk route overview: whole route, marker 2 from the map, Next to
///        stop 3, its plaque photo, back to the walk (stop kept), zoom in,
///        Show full route, switch walk (no markers left from the last one).
///   PH2  a plaque whose photo file the runner removed from the installed
///        app: the card closes up, title, address and the action remain.
///   LY1  layout (small iPhone, larger text): overview, current and next
///        stop, Show full route reachable; a card with its photo and credit.
///
/// Each photo on screen is reported as
///   LU_UI photo <shot> id=<plaque id> frame=<x>,<y>,<w>,<h> scale=<s>
/// so the runner can crop the screenshot and match it.
extension LUUITests {
    struct PhotoCase: Decodable {
        let key: String; let id: String; let title: String; let query: String
        let address: String; let creator: String; let licence: String
    }
    struct RouteStop: Decodable { let id: String; let title: String; let address: String }
    struct RouteWalk: Decodable { let slug: String; let name: String; let stops: [RouteStop] }
    struct PhotoExpect: Decodable {
        let cases: [PhotoCase]
        let walk: RouteWalk
        let other: RouteWalk
        let missing: PhotoCase?
    }

    func photoExpect() throws -> PhotoExpect {
        let raw = try XCTUnwrap(env["LU_PHOTO"], "LU_PHOTO not set")
        return try JSONDecoder().decode(PhotoExpect.self, from: Data(raw.utf8))
    }

    func photoImage(_ web: XCUIElement, _ title: String) -> XCUIElement {
        web.images.matching(NSPredicate(format: "label BEGINSWITH %@", "Photo of the plaque for \(title)")).firstMatch
    }

    /// Screenshot plus the on-screen frame of the photo, for the runner's crop.
    func photoShot(_ app: XCUIApplication, _ web: XCUIElement, _ name: String, _ c: PhotoCase) {
        let img = photoImage(web, c.title)
        let f = img.exists ? img.frame : .zero
        let scale = app.screenshot().image.scale
        shot(app, name)
        print("LU_UI photo \(name) id=\(c.id) frame=\(Int(f.minX)),\(Int(f.minY)),\(Int(f.width)),\(Int(f.height)) scale=\(scale)")
    }

    func creditOpens(_ app: XCUIApplication, _ web: XCUIElement, _ c: PhotoCase, _ name: String) {
        let summary = web.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH %@", "Photo: \(c.creator)")).firstMatch
        if !summary.waitForExistence(timeout: 10) {
            check("\(c.key): credit line under the photo", false, "no \"Photo: \(c.creator)\"")
            return
        }
        scrollIntoView(app, summary, dx: 0.025)
        check("\(c.key): credit names \(c.creator) and \(c.licence)", summary.label.contains(c.licence), summary.label)
        summary.tap()
        let body = web.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "The links need a connection")).firstMatch
        check("\(c.key): credit opens offline", body.waitForExistence(timeout: 8))
        let lic = web.links.matching(NSPredicate(format: "label == %@", c.licence)).firstMatch
        check("\(c.key): licence link present", lic.exists, lic.exists ? lic.label : "missing")
        shot(app, name)
        summary.tap()
    }

    func expandCard(_ web: XCUIElement, _ title: String) {
        let peek = labelled(web.buttons, "==", "Expand details for \(title)")
        if peek.waitForExistence(timeout: 10) { tapSettled(peek) }
        sleep(1)
    }

    func checkPhoto(_ app: XCUIApplication, _ web: XCUIElement, _ c: PhotoCase, _ name: String, credit: Bool = true) {
        let img = photoImage(web, c.title)
        let t0 = Date()
        let shown = img.waitForExistence(timeout: 10)
        print("LU_UI metric photo_visible_s \(c.key) \(String(format: "%.2f", Date().timeIntervalSince(t0)))")
        check("\(c.key): photo of \(c.title) shown", shown, img.exists ? img.label : "none")
        if img.exists { scrollIntoView(app, img, dx: 0.025); usleep(500_000) }
        if img.exists && img.frame.minY < 0 {
            // A tall photo under the walk strip: drag back so all of it is on screen.
            let s = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45))
            s.press(forDuration: 0.05, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.7)),
                    withVelocity: .slow, thenHoldForDuration: 0.3)
        }
        photoShot(app, web, name, c)
        if credit { creditOpens(app, web, c, name + "-credit") }
    }

    func closeCard(_ web: XCUIElement) {
        let close = labelled(web.buttons, "==", "Close")
        if close.exists { tapSettled(close) }
        sleep(1)
    }

    // MARK: PH1 — photos from search, map and walk stops, offline

    func testPH1PhotosOffline() throws {
        let e = try photoExpect()
        let t0 = Date()
        let app = launchMap()
        if let t = timeToDrawnMap(app, since: t0, timeout: 180) {
            print("LU_UI metric first_drawn_map_s \(String(format: "%.2f", t))")
        }
        let web = waitBoot(app)
        // 1. Search: every named case.
        for c in e.cases {
            tapSettled(labelled(web.buttons, "==", "Map"))
            relOpen(app, web, c.query, c.title)
            expandCard(web, c.title)
            check("\(c.key): address \(c.address)", labelled(web.staticTexts, "==", c.address).waitForExistence(timeout: 8))
            checkPhoto(app, web, c, "PH1-\(c.key)")
            closeCard(web)
        }
        // 2. Map: tap a marker near the last plaque, then move to the next plaque by search;
        //    the screenshot right after the switch must not show the previous photo.
        let win = app.windows.firstMatch.frame
        let pins = web.buttons.allElementsBoundByIndex.filter {
            $0.exists && $0.frame.width < 60 && $0.frame.height < 60 && $0.frame.minY > win.height * 0.25
                && $0.frame.maxY < win.height * 0.72 && $0.frame.minX > 10 && $0.frame.maxX < win.width - 10
                && !$0.label.isEmpty && $0.isHittable }
        check("map: markers to tap", !pins.isEmpty, pins.prefix(5).map { $0.label }.joined(separator: " | "))
        if let pin = pins.first {
            let name = pin.label.replacingOccurrences(of: ", found", with: "")
            pin.tap()
            let peek = labelled(web.buttons, "==", "Expand details for \(name)")
            check("map: marker opens \(name)", peek.waitForExistence(timeout: 15))
            tapSettled(peek)
            let img = photoImage(web, name)
            check("map: \(name) card shows its photo", img.waitForExistence(timeout: 10), img.exists ? img.label : "none")
            let scale = app.screenshot().image.scale
            shot(app, "PH1-map-marker")
            let f = img.exists ? img.frame : .zero
            print("LU_UI photo PH1-map-marker title=\(name) frame=\(Int(f.minX)),\(Int(f.minY)),\(Int(f.width)),\(Int(f.height)) scale=\(scale)")
            closeCard(web)
        }
        // 3. Walk stops from the plaque sheet: Next/Previous in the card swap photos.
        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walk.name)
        check("walk card \(e.walk.name)", card.waitForExistence(timeout: 20))
        tapSettled(card)
        let s0 = e.walk.stops[0], s1 = e.walk.stops[1]
        let details = labelled(web.buttons, "==", "Plaque details: \(s0.title)")
        scrollIntoView(app, details, dx: 0.025)
        tapSettled(details)
        expandCard(web, s0.title)
        let c0 = PhotoCase(key: "walk-stop1", id: s0.id, title: s0.title, query: "", address: s0.address, creator: "", licence: "")
        let i0 = photoImage(web, s0.title)
        check("walk stop 1: \(s0.title) photo", i0.waitForExistence(timeout: 10))
        photoShot(app, web, "PH1-walk-stop1", c0)
        let next = labelled(web.buttons, "==", "Next stop: \(s1.title)")
        check("sheet Next stop", next.waitForExistence(timeout: 10))
        // Read the stop-1 photo's frame now: once Next is tapped it is (rightly) gone.
        let f0 = i0.exists ? i0.frame : .zero
        next.tap()
        // As fast as XCUITest can: the frame right after the switch.
        let c1 = PhotoCase(key: "walk-stop2", id: s1.id, title: s1.title, query: "", address: s1.address, creator: "", licence: "")
        shot(app, "PH1-walk-switch-immediate")
        print("LU_UI photo PH1-walk-switch-immediate id=\(s1.id) prev=\(s0.id) frame=\(Int(f0.minX)),\(Int(f0.minY)),\(Int(f0.width)),\(Int(f0.height)) scale=\(app.screenshot().image.scale)")
        check("sheet moved to stop 2", labelled(web.buttons, "CONTAINS[c]", "Stop 2 of \(e.walk.stops.count)").waitForExistence(timeout: 15))
        // A walk stop opens collapsed over the map (Session 7c); its full photo is one tap away.
        expandCard(web, s1.title)
        let i1 = photoImage(web, s1.title)
        check("walk stop 2: \(s1.title) photo", i1.waitForExistence(timeout: 10))
        check("walk stop 1 photo gone", !photoImage(web, s0.title).exists)
        photoShot(app, web, "PH1-walk-stop2", c1)
        closeCard(web)
        app.terminate()
        check("PH1 photos offline", failures == 0, "failures=\(failures)")
    }

    // MARK: WR1 — walk route overview

    /// The numbered circles on the route map (buttons "Stop i of n: Title"). Buttons only: the
    /// screen reader's announcement region also says "Stop 3 of 8: …" and is not a marker.
    func routePins(_ web: XCUIElement, of n: Int) -> [XCUIElement] {
        web.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Stop ' AND label CONTAINS %@", " of \(n): "))
            .allElementsBoundByIndex.filter { $0.exists }
    }

    /// How many of the route's markers sit inside the map as it is on screen now (the page may
    /// have scrolled since the map's frame was last read).
    func pinsInView(_ web: XCUIElement, _ map: XCUIElement, of n: Int) -> Int {
        let mf = map.frame
        return routePins(web, of: n).filter { mf.contains(CGPoint(x: $0.frame.midX, y: $0.frame.midY)) }.count
    }

    func testWR1WalkRoute() throws {
        let e = try photoExpect()
        let w = e.walk, n = w.stops.count
        let app = launchMap()
        let web = waitBoot(app)
        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", w.name)
        check("walk card \(w.name)", card.waitForExistence(timeout: 20))
        tapSettled(card)
        let head = labelled(web.staticTexts, "==[c]", "Stop order")
        check("overview labelled Stop order", head.waitForExistence(timeout: 15))
        let note = web.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "Lines show visit order")).firstMatch
        check("note: Lines show visit order.", note.exists)
        scrollIntoView(app, head, dx: 0.025)
        sleep(3)
        let pins = routePins(web, of: n)
        check("map shows \(n) numbered stops", pins.count == n, pins.map { $0.label }.joined(separator: " | "))
        let frame = web.otherElements.matching(NSPredicate(format: "label CONTAINS %@", "numbered stops in visit order")).firstMatch
        let mf = frame.exists ? frame.frame : .zero
        print("LU_UI route frame=\(Int(mf.minX)),\(Int(mf.minY)),\(Int(mf.width)),\(Int(mf.height))")
        let inside = pins.filter { mf.contains(CGPoint(x: $0.frame.midX, y: $0.frame.midY)) }
        check("whole route in view: start and finish markers inside the map", inside.count == n && mf.width > 0,
              "\(inside.count)/\(n) inside \(frameText(mf))")
        let fit = labelled(web.buttons, "CONTAINS", "Show full route")
        check("Show full route control", fit.exists && fit.isHittable)
        shot(app, "WR1-1-whole-route")
        // Marker 2 from the map.
        let pin2 = labelled(web.descendants(matching: .any), "BEGINSWITH", "Stop 2 of \(n): ")
        check("marker 2 present", pin2.exists, pin2.label)
        pin2.tap()
        sleep(1)
        check("map tap → card Stop 2 of \(n)", labelled(web.staticTexts, "==[c]", "Stop 2 of \(n)").waitForExistence(timeout: 8))
        check("card shows stop 2 name", labelled(web.staticTexts, "==", w.stops[1].title).exists, w.stops[1].title)
        scrollIntoView(app, head, dx: 0.025)
        sleep(1)
        shot(app, "WR1-2-stop2-selected")
        // Next → stop 3.
        let next = labelled(web.buttons, "==", "Next stop: \(w.stops[2].title)")
        scrollIntoView(app, next, dx: 0.025)
        tapSettled(next)
        check("Next → card Stop 3 of \(n)", labelled(web.staticTexts, "==[c]", "Stop 3 of \(n)").waitForExistence(timeout: 8))
        check("stop 3 address on the card", labelled(web.staticTexts, "==", w.stops[2].address).exists, w.stops[2].address)
        scrollIntoView(app, head, dx: 0.025)
        sleep(1)
        shot(app, "WR1-3-stop3-selected")
        // Zoom the route map in before leaving, to see that the view survives.
        let mapEl = frame.exists ? frame : web
        mapEl.pinch(withScale: 2.2, velocity: 1.5)
        sleep(2)
        let before = pinsInView(web, frame, of: n)
        shot(app, "WR1-4-zoomed-in")
        print("LU_UI info pins in view after zoom-in: \(before)/\(n)")
        // Stop 3's plaque photo, then back to the walk.
        let details = labelled(web.buttons, "==", "Plaque details: \(w.stops[2].title)")
        scrollIntoView(app, details, dx: 0.025)
        tapSettled(details)
        expandCard(web, w.stops[2].title)
        let c3 = PhotoCase(key: "walk-stop3", id: w.stops[2].id, title: w.stops[2].title, query: "", address: w.stops[2].address,
                           creator: "", licence: "")
        check("stop 3 photo", photoImage(web, w.stops[2].title).waitForExistence(timeout: 10))
        photoShot(app, web, "WR1-5-stop3-photo", c3)
        let back = labelled(web.buttons, "CONTAINS[c]", "Stop 3 of \(n)")
        check("plaque card offers the way back to the walk", back.exists)
        tapSettled(back)
        check("back on the walk at Stop 3 of \(n)", labelled(web.staticTexts, "==[c]", "Stop 3 of \(n)").waitForExistence(timeout: 10))
        scrollIntoView(app, head, dx: 0.025)
        sleep(2)
        let after = pinsInView(web, frame, of: n)
        check("route zoom kept after the plaque card (same markers in view)", after == before, "\(before) before, \(after) after")
        shot(app, "WR1-6-back-on-walk")
        // Show full route.
        tapSettled(fit)
        sleep(2)
        let all = pinsInView(web, frame, of: n)
        check("Show full route: every stop back in view", all == n, "\(all)/\(n)")
        shot(app, "WR1-7-full-route-again")
        // Another walk.
        let backAll = labelled(web.buttons, "CONTAINS", "All walks")
        scrollIntoView(app, backAll, dx: 0.025)
        tapSettled(backAll)
        let card2 = labelled(web.links, "CONTAINS", e.other.name)
        check("walk card \(e.other.name)", card2.waitForExistence(timeout: 15))
        tapSettled(card2)
        let head2 = labelled(web.staticTexts, "==[c]", "Stop order")
        check("other walk overview", head2.waitForExistence(timeout: 15))
        scrollIntoView(app, head2, dx: 0.025)
        sleep(3)
        let m = e.other.stops.count
        let pins2 = routePins(web, of: m)
        let old = routePins(web, of: n).filter { p in !pins2.contains { $0.label == p.label } }
        let mf2 = frame.frame
        let in2 = pins2.filter { mf2.contains(CGPoint(x: $0.frame.midX, y: $0.frame.midY)) }
        check("\(e.other.name): \(m) markers, all in view", pins2.count == m && in2.count == m, "\(pins2.count) markers, \(in2.count) in view")
        check("no markers left from \(w.name)", old.isEmpty, old.map { $0.label }.joined(separator: " | "))
        shot(app, "WR1-8-other-walk")
        app.terminate()
        check("WR1 walk route overview", failures == 0, "failures=\(failures)")
    }

    // MARK: PH2 — missing photo file

    func testPH2MissingPhoto() throws {
        let e = try photoExpect()
        let c = try XCTUnwrap(e.missing)
        let app = launchMap()
        let web = waitBoot(app)
        relOpen(app, web, c.query, c.title)
        expandCard(web, c.title)
        sleep(2)
        check("missing file: no image element", !photoImage(web, c.title).exists)
        check("missing file: no credit line", !web.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH 'Photo: '")).firstMatch.exists)
        check("missing file: title shown", labelled(web.staticTexts, "==", c.title).exists)
        check("missing file: address shown", labelled(web.staticTexts, "==", c.address).exists, c.address)
        let act = web.buttons.matching(NSPredicate(format: "label == 'Mark as seen' OR label BEGINSWITH 'Collect'")).firstMatch
        check("missing file: discovery action usable", act.exists && act.isHittable, act.exists ? act.label : "none")
        shot(app, "PH2-missing-photo")
        app.terminate()
        check("PH2 missing photo", failures == 0, "failures=\(failures)")
    }

    // MARK: LY1 — small iPhone, larger text

    func testLY1Layout() throws {
        let e = try photoExpect()
        let tag = env["LU_SHOT"] ?? "LY1"
        let w = e.walk, n = w.stops.count
        let app = launchMap()
        let web = waitBoot(app)
        tapSettled(labelled(web.buttons, "==", "Walks"))
        tapSettled(labelled(web.links, "CONTAINS", w.name))
        let head = labelled(web.staticTexts, "==[c]", "Stop order")
        check("\(tag): overview", head.waitForExistence(timeout: 15))
        scrollIntoView(app, head, dx: 0.025)
        sleep(3)
        let fit = labelled(web.buttons, "CONTAINS", "Show full route")
        check("\(tag): Show full route reachable", fit.exists && fit.isHittable, frameText(fit.frame))
        shot(app, "\(tag)-1-overview")
        let pin2 = labelled(web.descendants(matching: .any), "BEGINSWITH", "Stop 2 of \(n): ")
        if pin2.exists && pin2.isHittable { pin2.tap() } else {
            let row = labelled(web.links, "BEGINSWITH", "2")
            check("\(tag): marker 2 hittable (else list)", false, pin2.exists ? frameText(pin2.frame) : "missing")
            if row.exists { row.tap() }
        }
        let cur = labelled(web.staticTexts, "==[c]", "Stop 2 of \(n)")
        check("\(tag): current stop readable", cur.waitForExistence(timeout: 8))
        let nextLine = web.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Next:' OR label CONTAINS %@", w.stops[2].title)).firstMatch
        scrollIntoView(app, cur, dx: 0.025)
        check("\(tag): next stop named", nextLine.exists)
        let nextBtn = labelled(web.buttons, "==", "Next stop: \(w.stops[2].title)")
        scrollIntoView(app, nextBtn, dx: 0.025)
        check("\(tag): Next reachable", nextBtn.exists && nextBtn.isHittable, frameText(nextBtn.frame))
        shot(app, "\(tag)-2-current-next")
        if let c = e.cases.first {
            tapSettled(labelled(web.buttons, "==", "Map"))
            relOpen(app, web, c.query, c.title)
            expandCard(web, c.title)
            checkPhoto(app, web, c, "\(tag)-3-card")
        }
        app.terminate()
        check("\(tag) layout", failures == 0, "failures=\(failures)")
    }
}
