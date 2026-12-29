import XCTest

/// Location, Near you and layout tests for the installed app, run by
/// tests/ios/location_tests.py. Real taps on the app and on the iOS
/// permission alert (SpringBoard). The runner resets location permission,
/// injects coordinates with `simctl location`, and passes expected values in
/// LU_LOC (read from the data bundled in the app). Every step prints
/// "LU_UI ok|FAIL <name> <detail>"; "LU_UI time <event> <ISO time>" lines let
/// the runner line the taps up against the app's own LU_LOC log.
extension LUUITests {
    struct LocPlaque: Decodable { let id: String; let title: String; let lat: Double; let lng: Double }
    struct LocExpect: Decodable {
        let plaque: LocPlaque          // the injected coordinates are this plaque's
        let nearest: [String]          // expected first titles in Near you, nearest first
        let search: Search
        let walkName: String
        let walkStops: Int
    }

    func locExpect() throws -> LocExpect {
        let raw = try XCTUnwrap(env["LU_LOC"], "LU_LOC not set")
        return try JSONDecoder().decode(LocExpect.self, from: Data(raw.utf8))
    }

    var springboard: XCUIApplication { XCUIApplication(bundleIdentifier: "com.apple.springboard") }

    func now() -> String {
        ISO8601DateFormatter.string(from: Date(), timeZone: TimeZone(identifier: "UTC")!,
                                    formatOptions: [.withInternetDateTime, .withFractionalSeconds])
    }

    func mark(_ event: String) { print("LU_UI time \(event) \(now())") }

    /// Whole-screen shot: XCUIApplication.screenshot() leaves out SpringBoard's alert.
    func screen(_ name: String) {
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        print("LU_UI shot \(name)")
    }

    /// Watches for `seconds`: no system alert and no in-app location invitation.
    func noPromptFor(_ seconds: Double, _ web: XCUIElement) -> (Bool, String) {
        let invite = labelled(web.staticTexts, "==", "See what is around you")
        let until = Date().addingTimeInterval(seconds)
        var polls = 0
        while Date() < until {
            polls += 1
            if springboard.alerts.count > 0 {
                return (false, "system alert \"\(springboard.alerts.firstMatch.label)\" after \(polls) polls")
            }
            if invite.exists { return (false, "in-app invitation shown") }
            usleep(500_000)
        }
        return (true, "\(polls) polls over \(Int(seconds)) s: 0 system alerts, no in-app invitation")
    }

    func nearYouButton(_ web: XCUIElement) -> XCUIElement { labelled(web.buttons, "==", "Near you") }

    /// The search suggestion for `title`: the first on-screen, tappable, wide
    /// match. A closed sheet's list can hold a row with the same name, and map
    /// pins carry the person's name too (22–44 pt wide); a suggestion row is wide.
    func suggestion(_ web: XCUIElement, _ title: String, timeout: TimeInterval = 15) -> XCUIElement? {
        let q = web.descendants(matching: .any)
            .matching(NSPredicate(format: "label CONTAINS %@ AND elementType != %d", title,
                                  XCUIElement.ElementType.textField.rawValue))
        let until = Date().addingTimeInterval(timeout)
        repeat {
            if let el = q.allElementsBoundByIndex.first(where: { $0.exists && $0.frame.width > 120 && $0.isHittable }) { return el }
            usleep(300_000)
        } while Date() < until
        return nil
    }

    /// Taps Near you and returns the location alert, if one comes within `wait`.
    func tapNearYou(_ web: XCUIElement, wait: Double) -> XCUIElement? {
        let near = nearYouButton(web)
        check("Near you button on the map", near.waitForExistence(timeout: 20) && near.isHittable,
              near.exists ? "frame=\(near.frame)" : "missing")
        settle(near)
        mark("tap-near-you")
        near.tap()
        let alert = springboard.alerts.firstMatch
        if alert.waitForExistence(timeout: wait) {
            mark("system-alert-shown")
            print("LU_UI info alert \"\(alert.label)\" buttons=\(alert.buttons.allElementsBoundByIndex.map { $0.label })")
            return alert
        }
        return nil
    }

    func answer(_ alert: XCUIElement, _ choice: String) {
        let button = alert.buttons[choice]
        check("alert offers \"\(choice)\"", button.exists, alert.buttons.allElementsBoundByIndex.map { $0.label }.joined(separator: " | "))
        mark("alert-\(choice.replacingOccurrences(of: " ", with: "-"))")
        button.tap()
        let gone = Date().addingTimeInterval(8)
        while alert.exists && Date() < gone { usleep(250_000) }
    }

    /// Rows of a list in reading order after a heading, as (type, label).
    func linksAfter(_ heading: String, in web: XCUIElement, count: Int) -> [String] {
        let all = labels(web)
        guard let i = all.firstIndex(where: { $0.0 == .staticText && $0.1.caseInsensitiveCompare(heading) == .orderedSame })
        else { return [] }
        return Array(all[(i + 1)...].filter { $0.0 == .link }.map { $0.1 }.prefix(count))
    }

    /// The browse-by-hand state of the Near you sheet, and that it works.
    func checkBrowseFallback(_ app: XCUIApplication, _ web: XCUIElement, title: String, retry: Bool, prefix: String) throws {
        let e = try locExpect()
        let heading = labelled(web.staticTexts, "==", title)
        check("Near you explains: \(title)", heading.waitForExistence(timeout: 30))
        check("offers Search plaques", labelled(web.buttons, "==", "Search plaques").exists)
        check("offers Browse walks", labelled(web.buttons, "==", "Browse walks").exists)
        check(retry ? "offers Try again" : "no Try again (iOS will not ask twice)",
              labelled(web.buttons, "==", "Try again").exists == retry)
        let best = linksAfter("Best known", in: web, count: 3)
        check("lists plaques to browse without a location", best.count == 3, best.joined(separator: " | "))
        screen("\(prefix)-browse-fallback")

        // Manual browsing: search finds the fixture plaque.
        tapSettled(labelled(web.buttons, "==", "Search plaques"))
        let field = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        check("search field", field.waitForExistence(timeout: 10))
        check("typed \(e.search.query)", typeInto(field, e.search.query, "search"))
        let hit = suggestion(web, e.search.title)
        check("search offers \(e.search.title) without a location", hit != nil, hit.map { "\($0.label) \(frameText($0.frame))" } ?? "none hittable")
        if let hit { tapSettled(hit) }
        let peek = labelled(web.buttons, "==", "Expand details for \(e.search.title)")
        check("search opens \(e.search.title)", peek.waitForExistence(timeout: 20))
        screen("\(prefix)-search-works")
        tapSettled(labelled(web.buttons, "==", "Close"))

        // Manual browsing: walks open stop by stop.
        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walkName)
        check("walk card \(e.walkName) without a location", card.waitForExistence(timeout: 20))
        tapSettled(card)
        let stop1 = labelled(web.staticTexts, "==[c]", "Stop 1 of \(e.walkStops)")
        check("walk opens at stop 1", stop1.waitForExistence(timeout: 20))
        screen("\(prefix)-walk-works")
        tapSettled(labelled(web.buttons, "==", "Map"))
    }

    // MARK: L1 start-up, then Allow

    /// Fresh install, permission reset, coordinates injected. Start-up must not
    /// ask; the first tap on Near you must; Allow must list the plaque at those
    /// coordinates first.
    func testL1StartupThenAllow() throws {
        let e = try locExpect()
        mark("launch")
        let app = launch()
        let web = waitBoot(app)
        mark("booted")
        let (quiet, detail) = noPromptFor(Double(env["LU_STARTUP_WATCH_S"] ?? "15") ?? 15, web)
        check("no location prompt at start-up", quiet, detail)
        screen("L1-1-startup-no-prompt")

        guard let alert = tapNearYou(web, wait: 15) else {
            check("system location alert follows the tap on Near you", false, "no alert within 15 s")
            return
        }
        check("system location alert follows the tap on Near you", true, alert.label)
        screen("L1-2-system-alert-after-tap")
        answer(alert, "Allow While Using App")

        let heading = labelled(web.staticTexts, "==[c]", "Closest still to find")
        check("Near you opens with the closest plaques", heading.waitForExistence(timeout: 30))
        let rows = linksAfter("Closest still to find", in: web, count: e.nearest.count)
        print("LU_UI info near-you rows \(rows)")
        check("first Near you row is the plaque at the injected location",
              rows.first?.contains(e.nearest[0]) == true,
              "expected \"\(e.nearest[0])\" first, actual \"\(rows.first ?? "nil")\"")
        let order = zip(rows, e.nearest).allSatisfy { $0.0.contains($0.1) }
        check("next rows in expected distance order", order && rows.count == e.nearest.count,
              "expected \(e.nearest), actual \(rows)")
        screen("L1-3-near-you-result")

        let first = labelled(web.links, "CONTAINS", e.nearest[0])
        tapSettled(first)
        let peek = labelled(web.buttons, "==", "Expand details for \(e.nearest[0])")
        check("tapping the row opens \(e.nearest[0])", peek.waitForExistence(timeout: 20))
        screen("L1-4-plaque-opened")
        // Let the hook's 0.25 s poll record the last steps before the app goes.
        sleep(UInt32(env["LU_LINGER_S"] ?? "") ?? 2)
        check("L1 start-up then allow", failures == 0, "failures=\(failures)")
    }

    // MARK: L2 Don't Allow

    func testL2Deny() throws {
        mark("launch")
        let app = launch()
        let web = waitBoot(app)
        let (quiet, detail) = noPromptFor(8, web)
        check("no location prompt at start-up", quiet, detail)
        guard let alert = tapNearYou(web, wait: 15) else {
            check("system location alert follows the tap on Near you", false, "no alert within 15 s")
            return
        }
        check("system location alert follows the tap on Near you", true, alert.label)
        screen("L2-1-system-alert-after-tap")
        answer(alert, "Don’t Allow")
        try checkBrowseFallback(app, web, title: "Location is off for Once Lived Here: London", retry: false, prefix: "L2-2")

        // A second tap must not ask again; it explains and offers browsing.
        if let again = tapNearYou(web, wait: 5) {
            check("second tap does not ask again", false, "alert \"\(again.label)\"")
        } else {
            check("second tap does not ask again", true, "no system alert within 5 s")
        }
        check("second tap shows the browse sheet again",
              labelled(web.staticTexts, "==", "Location is off for Once Lived Here: London").waitForExistence(timeout: 10))
        screen("L2-3-second-tap")
        sleep(2)
        check("L2 deny", failures == 0, "failures=\(failures)")
    }

    // MARK: L3 no fix: timeout or unavailable

    /// LU_LOCATION_FAULT selects the path (see js/native-location.js); with no
    /// fault, LU_EXPECT_TITLE lists the titles a real failure may show.
    func testL3NoFix() throws {
        let titles = (env["LU_EXPECT_TITLE"] ?? "").split(separator: "|").map(String.init)
        mark("launch")
        let app = launch()
        let web = waitBoot(app)
        if let alert = tapNearYou(web, wait: 6) {
            print("LU_UI info permission alert shown; answering Allow While Using App")
            answer(alert, "Allow While Using App")
        }
        let t0 = Date()
        var shown: String?
        let until = Date().addingTimeInterval(Double(env["LU_NOFIX_WAIT_S"] ?? "40") ?? 40)
        while shown == nil && Date() < until {
            shown = titles.first { labelled(web.staticTexts, "==", $0).exists }
            if shown == nil { usleep(250_000) }
        }
        mark("fallback-shown")
        check("Near you reports no fix", shown != nil,
              "\(shown ?? "none of \(titles)") after \(String(format: "%.1f", Date().timeIntervalSince(t0))) s")
        let closest = labelled(web.staticTexts, "==[c]", "Closest still to find")
        check("no nearby list without a position", !closest.exists)
        if let title = shown {
            try checkBrowseFallback(app, web, title: title, retry: true, prefix: "L3-\(env["LU_CASE"] ?? "nofix")")
        }
        sleep(2)
        check("L3 no fix", failures == 0, "failures=\(failures)")
    }

    // MARK: L4 layout: credits, larger text, keyboard, walk controls

    func frameText(_ r: CGRect) -> String { "(\(Int(r.minX)),\(Int(r.minY)) \(Int(r.width))×\(Int(r.height)))" }

    /// The header with a saved collection of LU_FINDS plaques, at the text size the runner has set.
    func testL5Header() throws {
        let tag = env["LU_CASE"] ?? "header", finds = env["LU_FINDS"] ?? "0"
        let app = launch()
        let web = waitBoot(app)
        let win = app.windows.firstMatch.frame
        let search = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        let find = labelled(web.buttons, "CONTAINS", "Find my next discovery")
        let parts: [(String, XCUIElement)] = [
            ("product name", labelled(web.staticTexts, "==", "Once Lived Here: London")),
            ("counter", labelled(web.buttons, "CONTAINS", "Your discoveries")),
            ("About", labelled(web.buttons, "==", "About Once Lived Here: London")),
            ("search field", search),
            ("Filters", labelled(web.buttons, "BEGINSWITH", "Filters")),
            ("first category", labelled(web.descendants(matching: .any), "==", "All")),   // a pressed button is not a .button
            ("Near you", nearYouButton(web)),
            ("Find my next discovery", find)]
        for (name, e) in parts {
            check("\(name) on screen", e.exists && win.contains(e.frame), e.exists ? frameText(e.frame) : "missing")
            if name != "product name" { check("\(name) can be tapped", e.exists && e.isHittable) }
        }
        for (i, a) in parts.enumerated() {
            for b in parts[(i + 1)...] where a.1.exists && b.1.exists {
                let cross = a.1.frame.intersection(b.1.frame)
                check("\(a.0) clear of \(b.0)", cross.isNull || cross.width < 1 || cross.height < 1,
                      "\(frameText(a.1.frame)) vs \(frameText(b.1.frame))")
            }
        }
        print("LU_UI metric \(tag) name=\(frameText(parts[0].1.frame)) counter=\(frameText(parts[1].1.frame))")
        screen("L5-\(tag)")
        parts[1].1.tap()
        // An empty collection has no total to show; it offers to bring one over instead.
        let landed = finds == "0" ? labelled(web.buttons, "CONTAINS", "Bring a collection here")
                                  : labelled(web.staticTexts, "==", finds)
        check("the counter opens My London with \(finds) discoveries", landed.waitForExistence(timeout: 8))
        XCTAssertEqual(failures, 0)
    }

    func testL4Layout() throws {
        let e = try locExpect()
        let tag = env["LU_CASE"] ?? "layout"
        var app = launch()
        var web = waitBoot(app)
        let win = app.windows.firstMatch.frame
        let tabbar = labelled(web.buttons, "==", "Walks")
        let tabTop = tabbar.frame.minY
        print("LU_UI metric \(tag) window=\(frameText(win)) tab-walks=\(frameText(tabbar.frame))")

        // Map credits: on screen, above the tab bar, and not covered.
        for credit in ["© OpenStreetMap contributors", "Protomaps", "OpenPlaques"] {   // app map credits since Session 7
            let link = web.links.matching(NSPredicate(format: "label == %@", credit)).allElementsBoundByIndex
                .first { $0.exists && $0.frame.height > 0 && win.contains($0.frame) }
            let ok = link.map { $0.isHittable && $0.frame.maxY <= tabTop + 1 } ?? false
            check("map credit \"\(credit)\" visible, above the tab bar and not covered", ok,
                  link.map { "frame=\(frameText($0.frame)) hittable=\($0.isHittable) tabTop=\(Int(tabTop))" } ?? "not on screen")
        }
        let near = nearYouButton(web)
        check("Near you button on screen and tappable", near.exists && near.isHittable && win.contains(near.frame),
              near.exists ? frameText(near.frame) : "missing")
        let find = labelled(web.buttons, "CONTAINS", "Find my next discovery")
        print("LU_UI metric \(tag) near-you=\(frameText(near.frame)) find-next=\(frameText(find.frame))")
        if near.exists && find.exists {
            check("Near you does not overlap Find my next discovery", !near.frame.intersects(find.frame),
                  "\(frameText(near.frame)) vs \(frameText(find.frame))")
        }
        // The product name wraps on a narrow phone; at large text sizes it must stay clear of the search field.
        let brand = labelled(web.staticTexts, "==", "Once Lived Here: London")
        print("LU_UI metric \(tag) brand=\(brand.exists ? frameText(brand.frame) : "missing")")
        let search = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        check("product name in the header, clear of the search field", brand.exists && brand.frame.maxY <= search.frame.minY,
              brand.exists ? "\(frameText(brand.frame)) vs \(frameText(search.frame))" : "missing")
        screen("L4-\(tag)-1-map")

        // Keyboard: the search field and its first suggestion stay above it.
        let field = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        check("typed \(e.search.query)", typeInto(field, e.search.query, "search"))
        let kb = app.keyboards.firstMatch
        check("keyboard shown", kb.waitForExistence(timeout: 5))
        let hit = suggestion(web, e.search.title, timeout: 10)
        check("search field above the keyboard", field.frame.maxY <= kb.frame.minY,
              "field \(frameText(field.frame)) keyboard \(frameText(kb.frame))")
        check("first suggestion above the keyboard", hit.map { $0.frame.maxY <= kb.frame.minY } ?? false,
              "suggestion \(hit.map { frameText($0.frame) } ?? "missing") keyboard \(frameText(kb.frame))")
        screen("L4-\(tag)-2-search-keyboard")
        let clear = labelled(web.buttons, "==", "Clear search")
        if clear.exists && clear.isHittable { clear.tap() }
        if kb.exists, app.keyboards.buttons["Done"].exists { app.keyboards.buttons["Done"].tap() }

        // Keyboard: the backup paste field and its button in My London.
        // Leaving search can open the single match's sheet; close it first.
        for _ in 0..<2 {
            let close = labelled(web.buttons, "==", "Close")
            if close.exists && close.isHittable { tapSettled(close); usleep(800_000) }
        }
        // A fresh install has no finds: My London offers "Bring a collection here"
        // (with finds the same sheet is behind "Move to another device").
        let move = labelled(web.buttons, "CONTAINS", "Bring a collection here")
        for attempt in 1...3 where !move.exists {
            tapSettled(attempt == 2 ? labelled(web.buttons, "==", "Your discoveries — open My London")
                                    : labelled(web.buttons, "==", "My London"))
            _ = move.waitForExistence(timeout: 8)
        }
        check("My London offers the import with no finds", move.exists)
        scrollIntoView(app, move)
        tapSettled(move)
        let paste = web.textViews.firstMatch
        check("backup paste field", paste.waitForExistence(timeout: 15))
        scrollIntoView(app, paste)
        tapSettled(paste)
        check("keyboard shown for the paste field", kb.waitForExistence(timeout: 5))
        usleep(1_200_000)
        let add = labelled(web.buttons, "==", "Add from link")
        check("paste field above the keyboard", paste.frame.maxY <= kb.frame.minY,
              "field \(frameText(paste.frame)) keyboard \(frameText(kb.frame))")
        let addVisible = add.exists && add.frame.maxY <= kb.frame.minY && add.isHittable
        check("\"Add from link\" reachable with the keyboard up", addVisible,
              "button \(add.exists ? frameText(add.frame) : "missing") keyboard \(frameText(kb.frame)) hittable=\(add.isHittable)")
        screen("L4-\(tag)-3-paste-keyboard")
        // Walk controls: stop card buttons reachable above the tab bar. Start
        // from a fresh launch: a new device's keyboard can be showing iOS's
        // one-time "slide to type" panel, which has no Done key to dismiss.
        app.terminate()
        app = launch()
        web = waitBoot(app)
        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walkName)
        check("walk card", card.waitForExistence(timeout: 20))
        tapSettled(card)
        let stop1 = labelled(web.staticTexts, "==[c]", "Stop 1 of \(e.walkStops)")
        check("stop card", stop1.waitForExistence(timeout: 20))
        let next = labelled(web.buttons, "BEGINSWITH", "Next stop:")
        let details = labelled(web.buttons, "BEGINSWITH", "Plaque details:")
        scrollIntoView(app, next, dx: 0.025)   // beside the walk route map, which pans under a drag
        settle(next)
        let tabNow = labelled(web.buttons, "==", "Walks").frame.minY
        for (name, el) in [("Next", next), ("Plaque details", details)] {
            check("walk control \"\(name)\" wholly on screen, tappable, above the tab bar",
                  el.exists && el.isHittable && el.frame.maxY <= tabNow + 1 && win.contains(el.frame),
                  el.exists ? "\(frameText(el.frame)) tabTop=\(Int(tabNow))" : "missing")
        }
        print("LU_UI metric \(tag) walk-next=\(frameText(next.frame)) walk-details=\(frameText(details.frame))")
        screen("L4-\(tag)-4-walk-stop1")
        tapSettled(next)
        let stop2 = labelled(web.staticTexts, "==[c]", "Stop 2 of \(e.walkStops)")
        check("Next moves to stop 2", stop2.waitForExistence(timeout: 15))
        let prev = labelled(web.buttons, "BEGINSWITH", "Previous stop:")
        scrollIntoView(app, prev, dx: 0.025)   // beside the walk route map, which pans under a drag
        settle(prev)
        check("walk control \"Previous\" wholly on screen, tappable, above the tab bar",
              prev.exists && prev.isHittable && win.contains(prev.frame)
                && prev.frame.maxY <= labelled(web.buttons, "==", "Walks").frame.minY + 1,
              prev.exists ? frameText(prev.frame) : "missing")
        screen("L4-\(tag)-5-walk-stop2")
        check("L4 layout \(tag)", failures == 0, "failures=\(failures)")
    }
}
