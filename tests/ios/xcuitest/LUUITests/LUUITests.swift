import XCTest

/// UI tests for the installed London Uncovered app, run by tests/ios/device_tests.py.
///
/// They drive the app already installed on the simulator by bundle id (this
/// project has no app target), with real system taps through XCUITest. All
/// expected values arrive in LU_EXPECT, which the runner reads from the data
/// bundled in the app. LU_BLOCK_PROXY and LU_NET_PROBE become the app's launch
/// arguments for the Debug-only network hook in ios/App/App/SceneDelegate.swift.
/// Each step prints "LU_UI ok|FAIL <name> <detail>" for the runner's summary.
final class LUUITests: XCTestCase {
    static let bundleID = "io.github.nyatasha.londonuncovered"

    struct Plaque: Decodable { let id: String; let title: String; let address: String; let dates: String }
    struct Walk: Decodable { let slug: String; let name: String; let stopCount: Int; let stops: [Plaque] }
    struct Search: Decodable { let query: String; let title: String; let id: String }
    struct Expect: Decodable {
        let walkCount: Int
        let walk: Walk
        let pin: Plaque
        let search: Search
        let credits: [String]
    }

    var env: [String: String] { ProcessInfo.processInfo.environment }
    var failures = 0

    override func setUp() {
        continueAfterFailure = true
    }

    // MARK: helpers

    func expectations() throws -> Expect {
        let raw = try XCTUnwrap(env["LU_EXPECT"], "LU_EXPECT not set")
        return try JSONDecoder().decode(Expect.self, from: Data(raw.utf8))
    }

    func launch() -> XCUIApplication {
        let app = XCUIApplication(bundleIdentifier: Self.bundleID)
        var args: [String] = []
        if let proxy = env["LU_BLOCK_PROXY"], !proxy.isEmpty { args += ["-LUBlockNetworkVia", proxy] }
        if let probe = env["LU_NET_PROBE"], !probe.isEmpty { args += ["-LUNetProbe", probe] }
        app.launchArguments = args
        print("LU_UI launch \(Self.bundleID) args=\(args)")
        app.launch()
        return app
    }

    @discardableResult
    func check(_ name: String, _ ok: Bool, _ detail: String = "") -> Bool {
        print("LU_UI \(ok ? "ok  " : "FAIL") \(name) \(detail)")
        if !ok { failures += 1 }
        XCTAssertTrue(ok, "\(name) \(detail)")
        return ok
    }

    func shot(_ app: XCUIApplication, _ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        print("LU_UI shot \(name)")
    }

    /// Taps once the element has stopped moving: sheets slide in and the map
    /// flies, and a tap during the animation lands on whatever was underneath.
    func tapSettled(_ el: XCUIElement, timeout: TimeInterval = 20) {
        settle(el, timeout: timeout)
        el.tap()
    }

    func settle(_ el: XCUIElement, timeout: TimeInterval = 20) {
        guard el.waitForExistence(timeout: timeout) else { return }
        var last = el.frame, stable = 0
        let until = Date().addingTimeInterval(timeout)
        while stable < 3 && Date() < until {
            usleep(250_000)
            let now = el.frame
            stable = (now == last && el.isHittable) ? stable + 1 : 0
            last = now
        }
    }

    /// Drags the page up, as a thumb would, until `el` sits in the top half
    /// of the screen, so what the test reads is also what is on screen.
    func scrollIntoView(_ app: XCUIApplication, _ el: XCUIElement) {
        let h = app.windows.firstMatch.frame.height
        for _ in 0..<12 {
            let y = el.frame.minY
            if y > h * 0.08 && y < h * 0.5 { break }
            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: y > h * 0.5 ? 0.75 : 0.35))
            let end = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: y > h * 0.5 ? 0.35 : 0.75))
            start.press(forDuration: 0.05, thenDragTo: end)
            usleep(600_000)
        }
        print("LU_UI info \"\(el.label)\" on screen at y=\(Int(el.frame.minY)) of \(Int(h))")
    }

    func labelled(_ query: XCUIElementQuery, _ op: String, _ text: String) -> XCUIElement {
        query.matching(NSPredicate(format: "label \(op) %@", text)).firstMatch
    }

    /// Labels of the web view's accessibility tree in document order.
    func labels(_ web: XCUIElement) -> [(XCUIElement.ElementType, String)] {
        guard let snap = try? web.snapshot() else { return [] }
        var out: [(XCUIElement.ElementType, String)] = []
        func walk(_ s: XCUIElementSnapshot) {
            out.append((s.elementType, s.label))
            s.children.forEach(walk)
        }
        walk(snap)
        return out
    }

    /// The first text after a label such as "Address": what a person reads
    /// under that heading. Found from the tree, not from the expected value.
    func readAfter(_ heading: String, in web: XCUIElement) -> String? {
        let all = labels(web).filter { $0.0 == .staticText && !$0.1.trimmingCharacters(in: .whitespaces).isEmpty }
        guard let i = all.firstIndex(where: { $0.1.caseInsensitiveCompare(heading) == .orderedSame }),
              i + 1 < all.count else { return nil }
        return all[i + 1].1.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func waitBoot(_ app: XCUIApplication) -> XCUIElement {
        let web = app.webViews.firstMatch
        check("web view exists", web.waitForExistence(timeout: 90))
        let walksTab = labelled(web.buttons, "==", "Walks")
        check("app booted (Walks tab present)", walksTab.waitForExistence(timeout: 90))
        // A fresh install shows the location invitation over the tab bar a
        // moment after boot (js/app.js maybeInviteLocation). Wait for it, and
        // dismiss it as a person would; go on once the tab bar has been
        // usable for 3 s with no invitation.
        let notNow = labelled(web.buttons, "==", "Not now")
        let until = Date().addingTimeInterval(45)
        var clear = 0
        while Date() < until && clear < 12 {
            if notNow.exists {
                tapSettled(notNow)
                let gone = Date().addingTimeInterval(5)
                while notNow.exists && Date() < gone { usleep(250_000) }
                print("LU_UI info location invitation \(notNow.exists ? "still open" : "dismissed") after \"Not now\"")
                clear = 0
            } else {
                clear = walksTab.isHittable ? clear + 1 : 0
                usleep(250_000)
            }
        }
        check("tab bar usable", walksTab.isHittable)
        return web
    }

    // MARK: online: a real pin

    /// Walks → fixture walk → "Start walk" puts its stops on the map as real
    /// pins. Tap one pin, then check the sheet shows that plaque's name, dates
    /// and address, and that the map credits were on screen.
    func testOnlinePinTap() throws {
        let e = try expectations()
        let app = launch()
        let web = waitBoot(app)

        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walk.name)
        check("walk card present", card.waitForExistence(timeout: 30), e.walk.name)
        tapSettled(card)
        let start = labelled(web.buttons, "CONTAINS", "Start walk")
        check("Start walk button", start.waitForExistence(timeout: 30))
        tapSettled(start)

        let pin = labelled(web.buttons, "==", e.pin.title)
        check("pin for \(e.pin.title) on the map", pin.waitForExistence(timeout: 30))
        let deadline = Date().addingTimeInterval(20)
        while !pin.isHittable && Date() < deadline { usleep(250_000) }
        check("pin is hittable (not clustered or off screen)", pin.isHittable, "frame=\(pin.frame)")

        let window = app.windows.firstMatch.frame
        for credit in e.credits {
            let visible = web.links.matching(NSPredicate(format: "label == %@", credit)).allElementsBoundByIndex
                .filter { $0.exists && window.contains($0.frame) && $0.frame.height > 0
                          && $0.frame.minY > window.height * 0.6 }
            check("map credit \"\(credit)\" visible on the map at the tap", !visible.isEmpty,
                  visible.first.map { "frame=\($0.frame)" } ?? "not on screen")
        }
        settle(pin)
        shot(app, "online-1-walk-pins-and-credits")
        pin.tap()
        print("LU_UI info tapped pin \"\(e.pin.title)\" at \(pin.frame)")
        let peek = labelled(web.buttons, "==", "Expand details for \(e.pin.title)")
        check("tapping the pin opens \(e.pin.title)", peek.waitForExistence(timeout: 20))
        shot(app, "online-2-sheet-peek")
        tapSettled(peek)
        let addressText = labelled(web.staticTexts, "==", e.pin.address)
        _ = addressText.waitForExistence(timeout: 15)
        let address = readAfter("Address", in: web)
        check("detail address", address == e.pin.address, "expected \"\(e.pin.address)\", actual \"\(address ?? "nil")\"")
        check("detail dates", labelled(web.staticTexts, "==", e.pin.dates).exists, e.pin.dates)
        let sheetCredit = web.links.matching(NSPredicate(format: "label == %@", "OpenPlaques")).allElementsBoundByIndex
            .filter { $0.exists && $0.frame.minY < window.height * 0.95 && $0.frame.minY > window.height * 0.1 }
        print("LU_UI info OpenPlaques links in tree after expand: \(sheetCredit.map { "\($0.frame)" })")
        shot(app, "online-3-sheet-details")
        check("online pin test", failures == 0, "failures=\(failures)")
    }

    // MARK: offline: walk stop by stop, details, search

    func testOfflineWalkAndSearch() throws {
        let e = try expectations()
        check("network block requested", !(env["LU_BLOCK_PROXY"] ?? "").isEmpty, env["LU_BLOCK_PROXY"] ?? "missing")
        let app = launch()
        let web = waitBoot(app)
        let s1 = e.walk.stops[0], s2 = e.walk.stops[1]

        tapSettled(labelled(web.buttons, "==", "Walks"))
        let intro = labelled(web.staticTexts, "BEGINSWITH", "\(e.walkCount) curated routes")
        check("walks index offers every bundled walk", intro.waitForExistence(timeout: 30), "\(e.walkCount) walks")
        let card = labelled(web.links, "CONTAINS", e.walk.name)
        check("fixture walk card", card.waitForExistence(timeout: 30), e.walk.name)
        tapSettled(card)

        // The eyebrow is uppercased by CSS, and WebKit exposes it that way.
        let count1 = labelled(web.staticTexts, "==[c]", "Stop 1 of \(e.walk.stopCount)")
        check("stop-by-stop card at stop 1", count1.waitForExistence(timeout: 30))
        scrollIntoView(app, count1)
        check("stop 1 name", labelled(web.staticTexts, "==", s1.title).exists, s1.title)
        let a1 = readAfter("Address", in: web)
        check("stop 1 address read from the card", a1 == s1.address, "expected \"\(s1.address)\", actual \"\(a1 ?? "nil")\"")
        shot(app, "offline-1-stop1-address")

        let next = labelled(web.buttons, "BEGINSWITH", "Next stop:")
        check("Next button names stop 2", next.exists && next.label == "Next stop: \(s2.title)", next.exists ? next.label : "missing")
        tapSettled(next)
        let count2 = labelled(web.staticTexts, "==[c]", "Stop 2 of \(e.walk.stopCount)")
        check("advanced to stop 2", count2.waitForExistence(timeout: 15))
        check("stop 2 name", labelled(web.staticTexts, "==", s2.title).exists, s2.title)
        let a2 = readAfter("Address", in: web)
        check("stop 2 address read from the card", a2 == s2.address, "expected \"\(s2.address)\", actual \"\(a2 ?? "nil")\"")
        shot(app, "offline-2-stop2")

        let details = labelled(web.buttons, "==", "Plaque details: \(s2.title)")
        check("Plaque details button for stop 2", details.exists)
        tapSettled(details)
        // The sheet opens expanded; its walk strip is a button naming the walk
        // and the stop ("Chelsea Riverside · Stop 2 of 8"). The walk screen is
        // hidden by then, so nothing else carries that label.
        let strip = labelled(web.buttons, "CONTAINS[c]", "Stop 2 of \(e.walk.stopCount)")
        check("details sheet opened at stop 2 of the walk", strip.waitForExistence(timeout: 20),
              strip.exists ? strip.label : "missing")
        check("details heading is stop 2", labelled(web.staticTexts, "==", s2.title).exists, s2.title)
        let sheetNext = labelled(web.buttons, "BEGINSWITH", "Next stop:")
        check("sheet offers the next stop", sheetNext.exists, sheetNext.exists ? sheetNext.label : "missing")
        _ = labelled(web.staticTexts, "==", s2.address).waitForExistence(timeout: 10)
        let da = readAfter("Address", in: web)
        check("details address", da == s2.address, "expected \"\(s2.address)\", actual \"\(da ?? "nil")\"")
        check("details dates", labelled(web.staticTexts, "==", s2.dates).exists, s2.dates)
        shot(app, "offline-3-stop2-details")

        // Offline search from the bundled catalogue.
        tapSettled(labelled(web.buttons, "==", "Close"))
        let field = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        check("search field", field.waitForExistence(timeout: 10))
        tapSettled(field)
        field.typeText(e.search.query)
        // Suggestions are role="option" rows; match them whatever element
        // type WebKit gives them. Case-sensitive, so the typed lowercase query
        // in the field does not match.
        check("typed into search", (field.value as? String) == e.search.query, "\(field.value ?? "nil")")
        let hit = web.descendants(matching: .any)
            .matching(NSPredicate(format: "label CONTAINS %@ AND elementType != %d", e.search.title,
                                  XCUIElement.ElementType.textField.rawValue)).firstMatch
        check("search offers \(e.search.title)", hit.waitForExistence(timeout: 15), hit.exists ? "\(hit.elementType.rawValue) \(hit.label)" : "missing")
        shot(app, "offline-4-search-suggestions")
        tapSettled(hit)
        let searchPeek = labelled(web.buttons, "==", "Expand details for \(e.search.title)")
        check("search result opens \(e.search.title)", searchPeek.waitForExistence(timeout: 20))
        shot(app, "offline-5-search-result")
        check("offline walk and search test", failures == 0, "failures=\(failures)")
    }
}
