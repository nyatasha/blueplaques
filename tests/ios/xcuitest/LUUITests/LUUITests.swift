import XCTest

/// UI tests for the installed Once Lived Here: London app, run by tests/ios/device_tests.py.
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
        if env["LU_PROGRESS_DUMP"] == "1" { args += ["-LUProgressDump", "YES"] }
        if let id = env["LU_PROGRESS_COLLECT"], !id.isEmpty { args += ["-LUProgressCollect", id] }
        if env["LU_LOCATION_LOG"] == "1" { args += ["-LULocationLog", "YES"] }
        if let fault = env["LU_LOCATION_FAULT"], !fault.isEmpty { args += ["-LULocationFault", fault] }
        if let delay = env["LU_NET_PROBE_DELAY"], !delay.isEmpty { args += ["-LUNetProbeDelay", delay] }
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
    /// `dx`: where across the screen to drag. The walk screen's route map pans under a drag, so the
    /// route tests drag in the page margin beside it (dx 0.025), as a person scrolling past it would.
    func scrollIntoView(_ app: XCUIApplication, _ el: XCUIElement, dx: CGFloat = 0.5) {
        // Slow drags held at the end, so the page does not fling past the
        // target (Session 6: quick flicks on a long AX3 page left the walk
        // controls above the screen after every try); shorter drags when close.
        let h = app.windows.firstMatch.frame.height
        for attempt in 0..<12 {
            let y = el.frame.minY
            if y > h * 0.08 && y < h * 0.5 { break }
            let down = y > h * 0.5
            let span = min(0.4, max(0.12, abs(y - h * 0.3) / h))
            let start = app.coordinate(withNormalizedOffset: CGVector(dx: dx, dy: down ? 0.75 : 0.35))
            let end = app.coordinate(withNormalizedOffset: CGVector(dx: dx, dy: down ? 0.75 - span : 0.35 + span))
            start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.3)
            usleep(600_000)
            print("LU_UI info scroll \(attempt + 1): \"\(el.label.prefix(40))\" y \(Int(y)) → \(Int(el.frame.minY))")
            // The page has reached its end: more drags cannot move it.
            if abs(el.frame.minY - y) < 1 && el.isHittable { break }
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
        // usable for 6 s with no invitation (it appears 4.2 s after the map
        // lands, later than that on a slow, freshly created device).
        let notNow = labelled(web.buttons, "==", "Not now")
        let until = Date().addingTimeInterval(45)
        var clear = 0
        while Date() < until && clear < 24 {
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

    /// Walks → fixture walk → "Start walk" puts its numbered stops on the map.
    /// Tap one, open its details, then check the sheet shows that plaque's name,
    /// dates and address, and that the map credits were on screen.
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

        // Every stop's marker is "Stop i of n: Title", the last one with "(finish)".
        let pin = web.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Stop ' AND label CONTAINS %@", ": \(e.pin.title)")).firstMatch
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
        let details = labelled(web.buttons, "==", "Plaque details: \(e.pin.title)")
        check("tapping the pin selects \(e.pin.title)", details.waitForExistence(timeout: 20))
        shot(app, "online-2-stop-selected")
        tapSettled(details)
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
        // With the street map (Session 7) the stop opens as a collapsed card
        // naming the plaque and its address; expand it for the full details,
        // as a person would.
        let expand = labelled(web.buttons, "==", "Expand details for \(s2.title)")
        if expand.exists {
            check("collapsed card shows the address", labelled(web.staticTexts, "==", s2.address).exists, s2.address)
            tapSettled(expand)
        }
        check("details heading is stop 2", labelled(web.staticTexts, "==", s2.title).waitForExistence(timeout: 10), s2.title)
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
        // A freshly created simulator can still be delivering keystrokes when
        // typeText returns: wait for the value, and report the value checked
        // (Session 6: the check failed, while the message, which read the
        // value again a moment later, showed the whole query).
        var typed = (field.value as? String) ?? ""
        let typedBy = Date().addingTimeInterval(5)
        while typed != e.search.query && Date() < typedBy { usleep(200_000); typed = (field.value as? String) ?? "" }
        check("typed into search", typed == e.search.query, "expected \"\(e.search.query)\", actual \"\(typed)\"")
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

    // MARK: progress (Session 4): discoveries, persistence, import, upgrade
    //
    // Run by tests/ios/progress_tests.py, one test per app launch, in the
    // order it chooses. The runner reads the numbers from the Debug progress
    // hook's file and the stores in the app container; these tests make the
    // taps a person would make and read what the screens say.

    struct Find: Decodable { let query: String; let title: String; let id: String }
    struct ProgressExpect: Decodable {
        let first: Find
        let seed: [Find]
        let link: String
        let malformed: [Malformed]
        let rapidTaps: Int
        struct Malformed: Decodable { let input: String; let error: String }
    }

    func progressExpect() throws -> ProgressExpect {
        let raw = try XCTUnwrap(env["LU_PROGRESS"], "LU_PROGRESS not set")
        return try JSONDecoder().decode(ProgressExpect.self, from: Data(raw.utf8))
    }

    /// Types into an empty field and checks it arrived. On a freshly created,
    /// slow simulator the first keystrokes can go nowhere (the field's value
    /// stays the placeholder), so it retries, as a person would tap again.
    @discardableResult
    func typeInto(_ field: XCUIElement, _ text: String, _ what: String) -> Bool {
        for attempt in 1...4 {
            tapSettled(field)
            usleep(500_000)
            field.typeText(text)
            // On a busy Mac the keystrokes arrive after typeText returns. Wait for
            // the full text: correcting a half-typed field leaves stray letters.
            let deadline = Date().addingTimeInterval(10)
            var value = ""
            repeat {
                usleep(300_000)
                value = (field.value as? String) ?? ""
            } while value != text && Date() < deadline
            if value == text { return true }
            print("LU_UI info \(what): typed attempt \(attempt) gave \"\(value.prefix(60))\"")
            if !value.isEmpty && value != field.placeholderValue {
                field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: value.count + 2))
            }
        }
        return false
    }

    /// Search → suggestion → expanded sheet for that plaque.
    func openBySearch(_ app: XCUIApplication, _ web: XCUIElement, _ f: Find) {
        let field = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        check("search field", field.waitForExistence(timeout: 10))
        tapSettled(field)
        let clear = labelled(web.buttons, "==", "Clear search")
        if let v = field.value as? String, !v.isEmpty, v != field.placeholderValue, clear.exists, clear.isHittable { clear.tap() }
        check("typed \(f.query)", typeInto(field, f.query, "search"))
        let hit = web.descendants(matching: .any)
            .matching(NSPredicate(format: "label CONTAINS %@ AND elementType != %d", f.title,
                                  XCUIElement.ElementType.textField.rawValue)).firstMatch
        check("search offers \(f.title)", hit.waitForExistence(timeout: 15))
        tapSettled(hit)
        let peek = labelled(web.buttons, "==", "Expand details for \(f.title)")
        check("sheet opens \(f.title)", peek.waitForExistence(timeout: 20))
        dismissInvite(web)
        settle(peek)
    }

    /// The location invitation can still arrive late; answer it as a person would.
    func dismissInvite(_ web: XCUIElement) {
        let notNow = labelled(web.buttons, "==", "Not now")
        if notNow.exists && notNow.isHittable {
            tapSettled(notNow)
            let gone = Date().addingTimeInterval(5)
            while notNow.exists && Date() < gone { usleep(250_000) }
            print("LU_UI info late location invitation dismissed")
        }
    }

    /// The sheet's action button, expanding the sheet only if it is not reachable.
    func actionButton(_ web: XCUIElement, _ f: Find, _ query: XCUIElement) -> XCUIElement {
        _ = query.waitForExistence(timeout: 15)
        dismissInvite(web)
        if query.exists && !query.isHittable {
            let peek = labelled(web.buttons, "==", "Expand details for \(f.title)")
            if peek.exists && peek.isHittable { tapSettled(peek) }
        }
        settle(query)
        return query
    }

    /// The text just before a label, e.g. the number above "discoveries found".
    func readBefore(_ label: String, in web: XCUIElement) -> String? {
        let all = labels(web).filter { $0.0 == .staticText && !$0.1.trimmingCharacters(in: .whitespaces).isEmpty }
        guard let i = all.firstIndex(where: { $0.1 == label }), i > 0 else { return nil }
        return all[i - 1].1
    }

    /// My London overview: what the person sees as their totals. Reports a
    /// number only when the screen really shows My London: either the totals
    /// or the empty-collection invitation. A tap that did not take (a sheet
    /// still closing) is retried.
    func readMyLondon(_ app: XCUIApplication, _ web: XCUIElement, _ shotName: String) {
        let found = labelled(web.staticTexts, "==", "discoveries found")
        let empty = labelled(web.staticTexts, "BEGINSWITH", "Open the map, find a plaque")
        var shown = false
        for attempt in 1...3 {
            // Attempt 2 uses the header counter, which also opens My London:
            // builds before Session 4 zoom the page after a search (15px
            // search field), and the zoomed tab bar can miss a tap.
            tapSettled(attempt == 2 ? labelled(web.buttons, "==", "Your discoveries — open My London")
                                    : labelled(web.buttons, "==", "My London"))
            let until = Date().addingTimeInterval(8)
            while Date() < until && !(found.exists || empty.exists) { usleep(250_000) }
            if found.exists || empty.exists { shown = true; break }
            print("LU_UI info My London not on screen after tap \(attempt)")
        }
        if !shown {
            check("My London on screen", false)
        } else if found.exists {
            let count = readBefore("discoveries found", in: web) ?? "nil"
            let xp = labelled(web.staticTexts, "ENDSWITH", " XP").label
            let level = labelled(web.staticTexts, "BEGINSWITH", "Explorer · Level").label
            print("LU_UI read count=\(count) xp=\(xp.replacingOccurrences(of: " XP", with: "")) level=\(level)")
        } else {
            print("LU_UI read count=0 xp=0 (empty state shown)")
        }
        shot(app, shotName)
    }

    /// First discovery, then a burst of taps on the same spot, then the app is
    /// killed at once: no time for anything to settle.
    func testP1FirstDiscoveryRapidTaps() throws {
        let e = try progressExpect()
        let app = launch()
        let web = waitBoot(app)
        openBySearch(app, web, e.first)
        let collect = actionButton(web, e.first, labelled(web.buttons, "==", "Mark as seen"))
        check("Mark as seen offered for \(e.first.title)", collect.exists && collect.isHittable, "frame=\(collect.frame)")
        shot(app, "p1-1-before-first-tap")
        // A fixed screen point: after the first tap the button is re-rendered
        // as "Found", so an element-anchored coordinate would have no anchor.
        let f = collect.frame
        let point = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY))
        let t0 = Date()
        for _ in 0..<e.rapidTaps { point.tap() }
        let burst = Date().timeIntervalSince(t0)
        print("LU_UI info \(e.rapidTaps) taps at \(f) in \(String(format: "%.2f", burst)) s")
        app.terminate()
        let kill = Date().timeIntervalSince(t0)
        print("LU_UI info app terminated \(String(format: "%.2f", kill)) s after the first tap")
        check("burst then terminate", app.state == .notRunning, "state=\(app.state.rawValue)")
    }

    /// After relaunch: the find is there once, the sheet offers no second
    /// collect, and tapping the disabled button changes nothing.
    func testP2RelaunchDuplicate() throws {
        let e = try progressExpect()
        let app = launch()
        let web = waitBoot(app)
        readMyLondon(app, web, "p2-1-mylondon-after-relaunch")
        tapSettled(labelled(web.buttons, "==", "Map"))
        openBySearch(app, web, e.first)
        let found = actionButton(web, e.first, web.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Found")).firstMatch)
        check("sheet shows Found for \(e.first.title)", found.exists, found.exists ? found.label : "missing")
        check("Found is disabled", found.exists && !found.isEnabled)
        check("no second Mark as seen", !labelled(web.buttons, "==", "Mark as seen").exists)
        if found.exists {
            let f = found.frame
            let point = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY))
            for _ in 0..<e.rapidTaps { point.tap() }
        }
        shot(app, "p2-2-found-sheet")
        sleep(3)                                  // let the progress hook see any change
        check("relaunch and duplicate test", failures == 0, "failures=\(failures)")
    }

    func openBackupSheet(_ app: XCUIApplication, _ web: XCUIElement) -> XCUIElement {
        tapSettled(labelled(web.buttons, "==", "My London"))
        let move = labelled(web.buttons, "CONTAINS", "Move to another device")
        check("Move to another device", move.waitForExistence(timeout: 15))
        scrollIntoView(app, move)
        tapSettled(move)
        let field = web.textViews.matching(NSPredicate(format: "label == %@", "Backup link to add")).firstMatch
        let any = field.exists ? field : web.descendants(matching: .textView).element(boundBy: web.descendants(matching: .textView).count > 1 ? 1 : 0)
        check("paste field", any.waitForExistence(timeout: 15), any.exists ? any.label : "missing")
        scrollIntoView(app, any)
        return any
    }

    func pasteAndAdd(_ web: XCUIElement, _ field: XCUIElement, _ text: String) {
        check("entered \(text.prefix(40))", typeInto(field, text, "paste field"))
        let add = labelled(web.buttons, "==", "Add from link")
        scrollIntoView(XCUIApplication(bundleIdentifier: Self.bundleID), add)
        tapSettled(add)
    }

    /// Closes the backup sheet the way a person would (it asks once, because
    /// the backup link was not copied) and opens it again with an empty field.
    func reopenBackupSheet(_ app: XCUIApplication, _ web: XCUIElement) -> XCUIElement {
        let close = web.buttons.matching(NSPredicate(format: "label == %@", "Close")).allElementsBoundByIndex.first { $0.isHittable }
        close?.tap()
        let anyway = labelled(web.buttons, "==", "Close anyway")
        if anyway.waitForExistence(timeout: 4) {
            scrollIntoView(app, anyway)
            tapSettled(anyway)
        }
        usleep(800_000)
        return openBackupSheet(app, web)
    }

    /// Imports the website's backup link: confirm, then read the toast and totals.
    func importOnce(_ shotPrefix: String, expectAdded: String) throws {
        let e = try progressExpect()
        let app = launch()
        let web = waitBoot(app)
        let field = openBackupSheet(app, web)
        pasteAndAdd(web, field, e.link)
        let restore = labelled(web.buttons, "BEGINSWITH", "Restore my")
        check("restore offered", restore.waitForExistence(timeout: 15), restore.exists ? restore.label : "missing")
        shot(app, "\(shotPrefix)-1-confirm")
        tapSettled(restore)
        let toast = labelled(web.staticTexts, "==", expectAdded)
        check("toast says \(expectAdded)", toast.waitForExistence(timeout: 10))
        shot(app, "\(shotPrefix)-2-restored")
        sleep(1)
        readMyLondon(app, web, "\(shotPrefix)-3-mylondon")
        sleep(2)
        check("import \(shotPrefix)", failures == 0, "failures=\(failures)")
    }

    func testP3ImportWebExport() throws { try importOnce("p3", expectAdded: "3 discoveries added") }
    func testP4RepeatImport() throws { try importOnce("p4", expectAdded: "Already up to date") }

    /// Malformed pastes against the populated profile: each is refused with a
    /// message, and nothing is offered or saved.
    func testP5Malformed() throws {
        let e = try progressExpect()
        let app = launch()
        let web = waitBoot(app)
        var field = openBackupSheet(app, web)
        for (i, m) in e.malformed.enumerated() {
            if i > 0 { field = reopenBackupSheet(app, web) }
            pasteAndAdd(web, field, m.input)
            let error = labelled(web.staticTexts, "==", m.error)
            check("refused \(m.input.prefix(40))", error.waitForExistence(timeout: 8), m.error)
            check("no restore offered", !labelled(web.buttons, "BEGINSWITH", "Restore my").exists)
            if i == 0 || i == e.malformed.count - 1 { shot(app, "p5-\(i + 1)-refused") }
        }
        let close = labelled(web.buttons, "==", "Close anyway")
        tapSettled(web.buttons.matching(NSPredicate(format: "label == %@", "Close")).allElementsBoundByIndex.first { $0.isHittable } ?? labelled(web.buttons, "==", "Close"))
        if close.waitForExistence(timeout: 3) { tapSettled(close) }
        readMyLondon(app, web, "p5-9-mylondon-after-malformed")
        sleep(2)
        check("malformed input test", failures == 0, "failures=\(failures)")
    }

    /// Plain launch: boot, read My London, give the hook time to record.
    func testLaunchRead() throws {
        let app = launch()
        let web = waitBoot(app)
        readMyLondon(app, web, "\(env["LU_SHOT"] ?? "launch")-mylondon")
        sleep(3)
        check("launch and read", failures == 0, "failures=\(failures)")
    }

    /// Closes the plaque sheet and waits until it has gone, retrying the tap.
    func closePlaqueSheet(_ web: XCUIElement, _ f: Find) {
        let peek = labelled(web.buttons, "==", "Expand details for \(f.title)")
        for attempt in 1...3 {
            let closes = web.buttons.matching(NSPredicate(format: "label == %@", "Close")).allElementsBoundByIndex
                .filter { $0.exists && $0.isHittable }
            // The plaque sheet's own close button sits in its header, lowest on screen.
            guard let close = closes.max(by: { $0.frame.minY < $1.frame.minY }) else { break }
            tapSettled(close)
            let until = Date().addingTimeInterval(5)
            while (peek.exists && peek.isHittable) && Date() < until { usleep(250_000) }
            if !(peek.exists && peek.isHittable) { return }
            print("LU_UI info plaque sheet still open after close tap \(attempt)")
        }
    }

    /// Old build (before the durable store): make finds the way a person would.
    func testU1SeedFinds() throws {
        let e = try progressExpect()
        let app = launch()
        let web = waitBoot(app)
        for f in e.seed {
            tapSettled(labelled(web.buttons, "==", "Map"))
            openBySearch(app, web, f)
            let collect = actionButton(web, f, labelled(web.buttons, "==", "Mark as seen"))
            check("Mark as seen offered for \(f.title)", collect.exists)
            tapSettled(collect)
            let cel = labelled(web.buttons, "==", "Added to my London")
            if cel.waitForExistence(timeout: 4) { tapSettled(cel) }
            let found = web.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Found")).firstMatch
            check("\(f.title) collected", found.waitForExistence(timeout: 10))
            closePlaqueSheet(web, f)
        }
        readMyLondon(app, web, "u1-mylondon-old-build")
        sleep(5)                                   // a person would not kill the app the same second
        check("seed finds on the old build", failures == 0, "failures=\(failures)")
    }

    /// Search caret: tap the empty search field on the map screen and take a
    /// burst of screenshots, so at least one shows the blinking caret against
    /// the field (owner report 2026-12-10: caret drawn above the field line
    /// before the first letter).
    func testS1SearchCaret() throws {
        let app = launch()
        let web = waitBoot(app)
        let field = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        check("search field", field.waitForExistence(timeout: 20))
        sleep(3)
        print("LU_UI metric search-field frame=\(field.frame)")
        tapSettled(field)
        for i in 0..<12 {
            usleep(150_000)
            shot(app, "S1-caret-\(i)")
        }
        print("LU_UI metric search-field focused frame=\(field.frame)")
        field.typeText("w")
        usleep(600_000)
        shot(app, "S1-after-letter")
    }
}

