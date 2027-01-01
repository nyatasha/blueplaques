import XCTest

/// Plaque cards without photos and the walk route overview, run by
/// tests/ios/walk_route_tests.py against the Release app on a new simulator
/// with the web view's network blocked before main() (injected test library,
/// nothing in the app). Expected values arrive in LU_ROUTE (JSON).
///
///   NP1  plaque cards from search, a map marker and walk stops: name, address
///        and the discovery action are there; no image and no credit line.
///   WR1  walk route overview: whole route, marker 2 from the map, Next to
///        stop 3, its plaque card, back to the walk (stop kept), zoom in,
///        Show full route, switch walk (no markers left from the last one).
///   WR2  every curated walk: its card on the list, introduction, start and
///        finish, practical details, stop numbers in order, last stop.
///   LY1  layout (small iPhone, larger text): overview, current and next
///        stop, Show full route reachable; a plaque card.
extension LUUITests {
    struct CardCase: Decodable {
        let key: String; let id: String; let title: String; let query: String; let address: String
    }
    struct RouteStop: Decodable { let id: String; let title: String; let address: String }
    struct RouteWalk: Decodable { let slug: String; let name: String; let stops: [RouteStop] }
    struct RouteExpect: Decodable {
        let cases: [CardCase]
        let walk: RouteWalk
        let other: RouteWalk
        let all: [WalkFacts]
    }
    /// What a visitor is told about one walk, from the bundled walks.json.
    struct WalkFacts: Decodable {
        let name: String; let facts: [String]; let near: String; let intro: String
        let start: String; let finish: String; let practical: [String]; let stops: [RouteStop]
    }

    func routeExpect() throws -> RouteExpect {
        let raw = try XCTUnwrap(env["LU_ROUTE"], "LU_ROUTE not set")
        return try JSONDecoder().decode(RouteExpect.self, from: Data(raw.utf8))
    }

    func expandCard(_ web: XCUIElement, _ title: String) {
        let peek = labelled(web.buttons, "==", "Expand details for \(title)")
        if peek.waitForExistence(timeout: 10) { tapSettled(peek) }
        sleep(1)
    }

    /// An open, expanded card: its text and action are there, and nothing stands in for a photo.
    func checkCard(_ app: XCUIApplication, _ web: XCUIElement, _ c: CardCase, _ name: String) {
        check("\(c.key): title shown", labelled(web.staticTexts, "==", c.title).waitForExistence(timeout: 8))
        check("\(c.key): address \(c.address)", labelled(web.staticTexts, "==", c.address).waitForExistence(timeout: 8))
        let images = web.images.allElementsBoundByIndex.filter { $0.exists && $0.frame.width >= 40 && $0.frame.height >= 40 }
        check("\(c.key): no image on the card", images.isEmpty, images.map { "\($0.label) \(frameText($0.frame))" }.joined(separator: " | "))
        check("\(c.key): no photo or credit text", !web.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH 'Photo'")).firstMatch.exists)
        let act = web.buttons.matching(NSPredicate(format: "label == 'Mark as seen' OR label BEGINSWITH 'Collect'")).firstMatch
        check("\(c.key): discovery action usable", act.exists && act.isHittable, act.exists ? act.label : "none")
        shot(app, name)
    }

    func closeCard(_ web: XCUIElement) {
        let close = labelled(web.buttons, "==", "Close")
        if close.exists { tapSettled(close) }
        sleep(1)
    }

    // MARK: NP1 — plaque cards from search, map and walk stops, offline

    func testNP1CardsWithoutPhotos() throws {
        let e = try routeExpect()
        let t0 = Date()
        let app = launchMap()
        if let t = timeToDrawnMap(app, since: t0, timeout: 180) {
            print("LU_UI metric first_drawn_map_s \(String(format: "%.2f", t))")
        }
        let web = waitBoot(app)
        for c in e.cases {
            tapSettled(labelled(web.buttons, "==", "Map"))
            relOpen(app, web, c.query, c.title)
            expandCard(web, c.title)
            checkCard(app, web, c, "NP1-\(c.key)")
            closeCard(web)
        }
        let win = app.windows.firstMatch.frame
        let pins = web.buttons.allElementsBoundByIndex.filter {
            $0.exists && $0.frame.width < 60 && $0.frame.height < 60 && $0.frame.minY > win.height * 0.25
                && $0.frame.maxY < win.height * 0.72 && $0.frame.minX > 10 && $0.frame.maxX < win.width - 10
                && !$0.label.isEmpty && $0.isHittable }
        check("map: markers to tap", !pins.isEmpty, pins.prefix(5).map { $0.label }.joined(separator: " | "))
        if let pin = pins.first {
            let name = pin.label.replacingOccurrences(of: ", found", with: "")
            pin.tap()
            check("map: marker opens \(name)", labelled(web.buttons, "==", "Expand details for \(name)").waitForExistence(timeout: 15))
            shot(app, "NP1-map-marker")
            closeCard(web)
        }
        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walk.name)
        check("walk card \(e.walk.name)", card.waitForExistence(timeout: 20))
        tapSettled(card)
        let s0 = e.walk.stops[0], s1 = e.walk.stops[1]
        let details = labelled(web.buttons, "==", "Plaque details: \(s0.title)")
        scrollIntoView(app, details, dx: 0.025)
        tapSettled(details)
        let next = labelled(web.buttons, "==", "Next stop: \(s1.title)")
        check("sheet Next stop", next.waitForExistence(timeout: 10))
        next.tap()
        check("sheet moved to stop 2", labelled(web.buttons, "CONTAINS[c]", "Stop 2 of \(e.walk.stops.count)").waitForExistence(timeout: 15))
        expandCard(web, s1.title)
        checkCard(app, web, CardCase(key: "walk-stop2", id: s1.id, title: s1.title, query: "", address: s1.address), "NP1-walk-stop2")
        closeCard(web)
        app.terminate()
        check("NP1 cards without photos", failures == 0, "failures=\(failures)")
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
        let e = try routeExpect()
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
        // Stop 3's plaque card, then back to the walk.
        let details = labelled(web.buttons, "==", "Plaque details: \(w.stops[2].title)")
        scrollIntoView(app, details, dx: 0.025)
        tapSettled(details)
        expandCard(web, w.stops[2].title)
        let s3 = w.stops[2]
        checkCard(app, web, CardCase(key: "walk-stop3", id: s3.id, title: s3.title, query: "", address: s3.address), "WR1-5-stop3-card")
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

    // MARK: WR2 — what each walk tells a visitor

    func testWR2EveryWalk() throws {
        let e = try routeExpect()
        let tag = env["LU_SHOT"] ?? "WR2"
        let app = launchMap()
        let web = waitBoot(app)
        let text = { (t: String) in web.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", t)).firstMatch }
        tapSettled(labelled(web.buttons, "==", "Walks"))
        for w in e.all {
            let n = w.stops.count
            let card = labelled(web.links, "CONTAINS", w.name)
            check("\(w.name): card", card.waitForExistence(timeout: 20))
            check("\(w.name): card has the facts and the start", (w.facts + ["Starts near \(w.near)"]).allSatisfy { card.label.contains($0) }, card.label)
            scrollIntoView(app, card, dx: 0.025)
            shot(app, "\(tag)-\(w.name)-1-card")
            tapSettled(card)
            check("\(w.name): introduction", text(String(w.intro.prefix(60))).waitForExistence(timeout: 10))
            shot(app, "\(tag)-\(w.name)-2-top")
            // iOS reads the whole summary row as one button.
            let more = labelled(web.buttons, "CONTAINS", "Getting there and what to expect")
            check("\(w.name): start and finish before opening the details", more.waitForExistence(timeout: 8)
                && more.label.contains("Start \(w.start)") && more.label.contains("Finish \(w.finish)"), more.exists ? more.label : "no row")
            check("\(w.name): details closed at first", !text(String(w.practical[0].prefix(40))).exists)
            scrollIntoView(app, more, dx: 0.025)
            tapSettled(more)
            check("\(w.name): practical details", text(String(w.practical[0].prefix(40))).waitForExistence(timeout: 8)
                && w.practical.allSatisfy { text(String($0.prefix(40))).exists })
            shot(app, "\(tag)-\(w.name)-3-details")
            let pins = routePins(web, of: n).map { $0.label }
            check("\(w.name): map numbers follow the walk", w.stops.enumerated().allSatisfy { i, s in
                pins.contains { $0.hasPrefix("Stop \(i + 1) of \(n): \(s.title)") } } && pins.count == n, pins.joined(separator: " | "))
            check("\(w.name): opens at stop 1", labelled(web.buttons, "==", "Plaque details: \(w.stops[0].title)").exists)
            check("\(w.name): stop 2 is next", labelled(web.buttons, "==", "Next stop: \(w.stops[1].title)").exists)
            let head = labelled(web.staticTexts, "==[c]", "Stop order")
            scrollIntoView(app, head, dx: 0.025)
            sleep(3)
            shot(app, "\(tag)-\(w.name)-4-map")
            let back = labelled(web.buttons, "CONTAINS", "All walks")
            scrollIntoView(app, back, dx: 0.025)
            tapSettled(back)
        }
        app.terminate()
        check("\(tag) every walk", failures == 0, "failures=\(failures)")
    }

    // MARK: LY1 — small iPhone, larger text

    func testLY1Layout() throws {
        let e = try routeExpect()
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
            checkCard(app, web, c, "\(tag)-3-card")
        }
        app.terminate()
        check("\(tag) layout", failures == 0, "failures=\(failures)")
    }
}
