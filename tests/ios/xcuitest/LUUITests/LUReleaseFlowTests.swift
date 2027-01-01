import XCTest

/// Release review (Session 6): one person's first walk in the installed app,
/// end to end, under the real discovery rules (no test mode, no hooks), run by
/// tests/ios/release_flow.py against a Release (or Debug) build.
///
///   R1  launch → search → plaque (no location: "Mark as seen" only) → walk,
///       stop by stop → Plaque details → "Use my location to verify finds" →
///       iOS alert → Allow → "Collect this discovery" (inside 100 m, verified)
///       → Iconic card shows the XP the rules give → the next stop (outside
///       100 m) offers only "Mark as seen" → My London totals → terminate.
///   R2  relaunch → My London totals unchanged → the plaque shows
///       "Found · verified" and its collected date.
///   R3  outbound links leave the app, Wikipedia for Safari and Directions for Apple Maps, and
///       the app keeps its place.
///
/// Expected values arrive in LU_RELEASE, computed by the runner from the data
/// bundled in the app and the XP rules in js/config.js. The runner sets the
/// simulated position to the first stop's coordinates and resets location
/// permission before R1.
extension LUUITests {
    struct RelStop: Decodable { let id: String; let title: String; let address: String; let query: String }
    struct RelExpect: Decodable {
        let first: RelStop           // walk stop 1, where the simulated position is
        let second: RelStop          // walk stop 2, outside the verify radius
        let secondMetres: Int
        let walkName: String
        let walkStops: Int
        let xp: Int                  // XP for the verified find
        let count: Int
        let radius: Int
    }

    func relExpect() throws -> RelExpect {
        let raw = try XCTUnwrap(env["LU_RELEASE"], "LU_RELEASE not set")
        return try JSONDecoder().decode(RelExpect.self, from: Data(raw.utf8))
    }

    /// The totals My London shows, read off the screen.
    func myLondonTotals(_ app: XCUIApplication, _ web: XCUIElement, _ shotName: String) -> (String, String) {
        let found = labelled(web.staticTexts, "==", "discoveries found")
        for attempt in 1...3 {
            tapSettled(attempt == 2 ? labelled(web.buttons, "==", "Your discoveries — open My London")
                                    : labelled(web.buttons, "==", "My London"))
            if found.waitForExistence(timeout: 8) { break }
            print("LU_UI info My London not on screen after tap \(attempt)")
        }
        let count = found.exists ? (readBefore("discoveries found", in: web) ?? "nil") : "not shown"
        let xpEl = labelled(web.staticTexts, "ENDSWITH", " XP")
        let xp = xpEl.exists ? xpEl.label : "not shown"
        print("LU_UI read count=\(count) xp=\(xp)")
        shot(app, shotName)
        return (count, xp)
    }

    /// Search → the suggestion row → the plaque's sheet. Clears the field on
    /// every try and waits for the keystrokes to land before judging (a new
    /// simulator delivers them late), and taps the wide suggestion row, not a
    /// map pin with the same name (Session 6 first run: both went wrong).
    func relOpen(_ app: XCUIApplication, _ web: XCUIElement, _ query: String, _ title: String) {
        let field = web.searchFields.firstMatch.exists ? web.searchFields.firstMatch : web.textFields.firstMatch
        check("search field", field.waitForExistence(timeout: 10))
        var typed = ""
        for attempt in 1...4 {
            let clear = labelled(web.buttons, "==", "Clear search")
            if clear.exists && clear.isHittable { clear.tap(); usleep(400_000) }
            tapSettled(field)
            usleep(500_000)
            field.typeText(query)
            var last = "", stableSince = Date()
            let until = Date().addingTimeInterval(8)
            repeat {
                typed = (field.value as? String) ?? ""
                if typed != last { last = typed; stableSince = Date() }
                if typed == query { break }
                usleep(250_000)
            } while Date() < until && Date().timeIntervalSince(stableSince) < 1.5
            if typed == query { break }
            print("LU_UI info search attempt \(attempt) settled on \"\(typed)\"")
        }
        check("typed \(query)", typed == query, "actual \"\(typed)\"")
        // A suggestion row is wide and one row high. After a find, the pin is
        // labelled "<name>, found" and its frame can be 121 × 555 pt (Session 6
        // rerun), which suggestion()'s width test alone lets through.
        let rows = web.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH %@ AND elementType != %d", title,
                                  XCUIElement.ElementType.textField.rawValue))
        var hit: XCUIElement?
        let by = Date().addingTimeInterval(15)
        repeat {
            hit = rows.allElementsBoundByIndex.first { $0.exists && $0.frame.width > 200 && $0.frame.height < 120
                                                       && !$0.label.hasSuffix(", found") && $0.isHittable }
            if hit == nil { usleep(300_000) }
        } while hit == nil && Date() < by
        check("search offers \(title) (suggestion row)", hit != nil, hit.map { "\($0.label) \(frameText($0.frame))" } ?? "none hittable")
        if let hit { tapSettled(hit) }
        let peek = labelled(web.buttons, "==", "Expand details for \(title)")
        check("sheet opens \(title)", peek.waitForExistence(timeout: 20))
        settle(peek)
    }

    func testR1FirstWalkAndDiscovery() throws {
        let e = try relExpect()
        mark("launch")
        let app = launch()
        let web = waitBoot(app)
        let (quiet, detail) = noPromptFor(8, web)
        check("no location prompt at start-up", quiet, detail)
        shot(app, "R1-1-launch")

        // Search → plaque. No position yet, so the rules allow only "Mark as seen".
        relOpen(app, web, e.first.query, e.first.title)
        tapSettled(labelled(web.buttons, "==", "Expand details for \(e.first.title)"))
        _ = labelled(web.staticTexts, "==", e.first.address).waitForExistence(timeout: 10)
        let addr = readAfter("Address", in: web)
        check("search → plaque address", addr == e.first.address, "expected \"\(e.first.address)\", actual \"\(addr ?? "nil")\"")
        check("no position: offers Mark as seen", labelled(web.buttons, "==", "Mark as seen").exists)
        check("no position: no verified collect offered", !labelled(web.buttons, "CONTAINS", "Collect this discovery").exists)
        check("no position: offers to use location", labelled(web.buttons, "CONTAINS", "Use my location to verify finds").exists)
        shot(app, "R1-2-search-plaque-no-location")
        tapSettled(labelled(web.buttons, "==", "Close"))

        // Walk, stop by stop.
        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walkName)
        check("walk card \(e.walkName)", card.waitForExistence(timeout: 30))
        tapSettled(card)
        let stop1 = labelled(web.staticTexts, "==[c]", "Stop 1 of \(e.walkStops)")
        check("walk opens at stop 1", stop1.waitForExistence(timeout: 30))
        scrollIntoView(app, stop1, dx: 0.025)   // beside the walk route map, which pans under a drag
        let a1 = readAfter("Address", in: web)
        check("stop 1 is \(e.first.title)", labelled(web.staticTexts, "==", e.first.title).exists && a1 == e.first.address,
              "address \"\(a1 ?? "nil")\"")
        let next = labelled(web.buttons, "==", "Next stop: \(e.second.title)")
        check("Next names stop 2", next.exists)
        tapSettled(next)
        check("advanced to stop 2", labelled(web.staticTexts, "==[c]", "Stop 2 of \(e.walkStops)").waitForExistence(timeout: 15))
        let prev = labelled(web.buttons, "BEGINSWITH", "Previous stop")
        check("Previous stop button", prev.exists, prev.exists ? prev.label : "missing")
        tapSettled(prev)
        check("back at stop 1", stop1.waitForExistence(timeout: 15))
        shot(app, "R1-3-walk-stop1")
        let details = labelled(web.buttons, "==", "Plaque details: \(e.first.title)")
        check("Plaque details for stop 1", details.exists)
        tapSettled(details)
        let strip = labelled(web.buttons, "CONTAINS[c]", "Stop 1 of \(e.walkStops)")
        check("sheet opened as walk stop 1", strip.waitForExistence(timeout: 20), strip.exists ? strip.label : "missing")

        // Record the discovery under the real rules: ask for location from the sheet.
        let use = actionButton(web, Find(query: e.first.query, title: e.first.title, id: e.first.id),
                               labelled(web.buttons, "CONTAINS", "Use my location to verify finds"))
        check("sheet offers Use my location", use.exists && use.isHittable)
        mark("tap-use-location")
        use.tap()
        let alert = springboard.alerts.firstMatch
        if alert.waitForExistence(timeout: 15) {
            check("iOS asks for location after the tap", true, alert.label)
            screen("R1-4-system-alert")
            answer(alert, "Allow While Using App")
        } else {
            check("iOS asks for location after the tap", false, "no alert within 15 s")
        }
        let collect = labelled(web.buttons, "CONTAINS", "Collect this discovery")
        check("inside \(e.radius) m: Collect this discovery offered", collect.waitForExistence(timeout: 30))
        let note = labelled(web.staticTexts, "BEGINSWITH", "You're ")
        check("sheet says the find will be verified", note.exists && note.label.hasSuffix("this find will be verified."),
              note.exists ? note.label : "missing")
        shot(app, "R1-5-collect-offered")
        let btn = actionButton(web, Find(query: e.first.query, title: e.first.title, id: e.first.id), collect)
        mark("tap-collect")
        btn.tap()
        let done = labelled(web.buttons, "==", "Added to my London")
        check("Iconic card shown", done.waitForExistence(timeout: 15))
        let xpCard = labelled(web.staticTexts, "==", "+\(e.xp) XP")
        check("card shows the XP the rules give", xpCard.exists,
              "expected \"+\(e.xp) XP\", actual \(labelled(web.staticTexts, "BEGINSWITH", "+").exists ? labelled(web.staticTexts, "BEGINSWITH", "+").label : "none")")
        shot(app, "R1-6-iconic-card")
        tapSettled(done)
        let found = labelled(web.buttons, "CONTAINS", "Found · verified")
        check("sheet now shows Found · verified", found.waitForExistence(timeout: 15))

        // Stop 2 is outside the radius: only "Mark as seen".
        let sheetNext = labelled(web.buttons, "==", "Next stop: \(e.second.title)")
        check("sheet offers the next stop", sheetNext.waitForExistence(timeout: 10))
        tapSettled(sheetNext)
        let strip2 = labelled(web.buttons, "CONTAINS[c]", "Stop 2 of \(e.walkStops)")
        check("sheet moved to stop 2", strip2.waitForExistence(timeout: 20))
        let seen = actionButton(web, Find(query: e.second.query, title: e.second.title, id: e.second.id),
                                labelled(web.buttons, "==", "Mark as seen"))
        check("outside \(e.radius) m (\(e.secondMetres) m): offers Mark as seen", seen.exists)
        check("outside \(e.radius) m: no verified collect offered", !labelled(web.buttons, "CONTAINS", "Collect this discovery").exists)
        shot(app, "R1-7-stop2-outside-radius")
        tapSettled(labelled(web.buttons, "==", "Close"))

        let (count, xp) = myLondonTotals(app, web, "R1-8-mylondon")
        check("My London count", count == String(e.count), "expected \(e.count), actual \(count)")
        check("My London XP", xp == "\(e.xp) XP", "expected \"\(e.xp) XP\", actual \"\(xp)\"")

        sleep(2)
        mark("terminate")
        app.terminate()
        check("app terminated", app.wait(for: .notRunning, timeout: 10), "state=\(app.state.rawValue)")
        check("R1 first walk and discovery", failures == 0, "failures=\(failures)")
    }

    func testR2RelaunchProgress() throws {
        let e = try relExpect()
        mark("relaunch")
        let app = launch()
        let web = waitBoot(app)
        let (count, xp) = myLondonTotals(app, web, "R2-1-mylondon-after-relaunch")
        check("after relaunch: count", count == String(e.count), "expected \(e.count), actual \(count)")
        check("after relaunch: XP", xp == "\(e.xp) XP", "expected \"\(e.xp) XP\", actual \"\(xp)\"")
        tapSettled(labelled(web.buttons, "==", "Map"))
        relOpen(app, web, e.first.query, e.first.title)
        let found = actionButton(web, Find(query: e.first.query, title: e.first.title, id: e.first.id),
                                 labelled(web.buttons, "CONTAINS", "Found · verified"))
        check("after relaunch: \(e.first.title) Found · verified", found.exists)
        check("after relaunch: collected date shown", labelled(web.staticTexts, "BEGINSWITH", "Collected ").exists)
        check("after relaunch: no second collect offered", !labelled(web.buttons, "CONTAINS", "Collect this discovery").exists
              && !labelled(web.buttons, "==", "Mark as seen").exists)
        shot(app, "R2-2-plaque-after-relaunch")
        check("R2 relaunch progress", failures == 0, "failures=\(failures)")
    }

    /// Everything the app hands to somebody else: the picture reaches the iOS
    /// share sheet and Photos without a crash (NSPhotoLibraryAddUsageDescription),
    /// and links name the public site, not capacitor://localhost.
    func testR6ShareSaveBackup() throws {
        let app = launch()
        let web = waitBoot(app)
        _ = myLondonTotals(app, web, "R6-0-mylondon")
        let share = labelled(web.buttons, "CONTAINS", "Share your London")
        _ = share.waitForExistence(timeout: 10)
        scrollIntoView(app, share)
        tapSettled(share)
        let image = labelled(web.buttons, "CONTAINS", "Share this image")
        check("no Add to Home Screen inside an app", !labelled(web.buttons, "CONTAINS", "Add to Home Screen").exists)
        check("share card offered", image.waitForExistence(timeout: 15))
        check("no Save image button the app cannot honour", !labelled(web.buttons, "==", "Save image").exists)
        shot(app, "R6-1-share-card")
        tapSettled(image)
        let save = app.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Save Image")).firstMatch
        let offered = save.waitForExistence(timeout: 20)
        screen("R6-2-ios-share-sheet")
        check("iOS share sheet offers Save Image", offered)
        if offered {
            save.tap()
            let alert = springboard.alerts.firstMatch
            if alert.waitForExistence(timeout: 8) {
                check("Photos permission explains itself", alert.staticTexts.allElementsBoundByIndex
                    .contains { $0.label.contains("share picture") }, alert.label)
                screen("R6-3-photos-permission")
                alert.buttons.element(boundBy: alert.buttons.count - 1).tap()
            }
            sleep(3)
            check("app still running after Save Image", app.state == .runningForeground, "state=\(app.state.rawValue)")
        }
        tapSettled(labelled(web.buttons, "==", "Close"))
        let backup = labelled(web.buttons, "CONTAINS", "Move to another device")
        _ = backup.waitForExistence(timeout: 10)
        scrollIntoView(app, backup)
        tapSettled(backup)
        let field = web.textViews.firstMatch
        _ = field.waitForExistence(timeout: 15)
        let link = (field.value as? String) ?? ""
        check("backup link opens on the public site", link.hasPrefix("https://nyatasha.github.io/blueplaques/#restore=lu1-"), link)
        shot(app, "R6-4-backup-link")
        check("R6 sharing and saving", failures == 0, "failures=\(failures)")
    }

    func testR3OutboundLinks() throws {
        let e = try relExpect()
        let app = launch()
        let web = waitBoot(app)
        let safari = XCUIApplication(bundleIdentifier: "com.apple.mobilesafari")
        let maps = XCUIApplication(bundleIdentifier: "com.apple.Maps")
        for (label, op, other, name) in [("Wikipedia", "==", safari, "Safari"), ("Directions", "CONTAINS", maps, "Apple Maps")] {
            relOpen(app, web, e.first.query, e.first.title)
            // The links row is in the sheet body: expand the sheet, then bring
            // the link up as a thumb would (Session 6: not hittable at peek).
            let peek = labelled(web.buttons, "==", "Expand details for \(e.first.title)")
            if peek.exists && peek.isHittable { tapSettled(peek) }
            let link = labelled(web.links, op, label)
            _ = link.waitForExistence(timeout: 10)
            if link.exists && !link.isHittable { scrollIntoView(app, link) }
            // Without a photo the links row can rest behind the fixed action bar,
            // where XCTest still reports it hittable: bring it clear of the bar.
            let bar = web.buttons.matching(NSPredicate(format: "label == 'Mark as seen' OR label BEGINSWITH 'Found' OR label BEGINSWITH 'Collect this'")).firstMatch
            if op == "==" && bar.exists {
                if link.frame.maxY > bar.frame.minY { scrollIntoView(app, link) }
                check("\(label) link scrolls clear of the action bar", link.frame.maxY <= bar.frame.minY,
                      "link \(frameText(link.frame)) bar \(frameText(bar.frame))")
            }
            settle(link)
            check("\(label) link in the sheet", link.exists && link.isHittable,
                  link.exists ? "\(link.label) \(frameText(link.frame)) hittable=\(link.isHittable)" : "missing")
            link.tap()
            let left = other.wait(for: .runningForeground, timeout: 20)
            check("\(label) opens in \(name), outside the app", left, "\(name) state=\(other.state.rawValue)")
            screen("R3-\(label)-outside")
            app.activate()
            check("\(label): back in the app, still on the plaque",
                  app.wait(for: .runningForeground, timeout: 10) &&
                  labelled(web.staticTexts, "==", e.first.title).waitForExistence(timeout: 10))
            shot(app, "R3-\(label)-back-in-app")
            tapSettled(labelled(web.buttons, "==", "Close"))
        }
        check("R3 outbound links", failures == 0, "failures=\(failures)")
    }

    /// About tells the truth about the app, the licences page carries every
    /// shipped notice, and the app stays in the portrait layout it was tested in.
    func testR4AboutLicencesOrientation() throws {
        let app = launch()
        let web = waitBoot(app)
        tapSettled(labelled(web.buttons, "==", "About Once Lived Here: London"))
        let privacy = labelled(web.staticTexts, "BEGINSWITH", "This app makes no network requests of its own")
        check("About: app privacy wording", privacy.waitForExistence(timeout: 15), privacy.exists ? String(privacy.label.prefix(80)) : "missing")
        check("About: no browser wording", !labelled(web.staticTexts, "CONTAINS", "browser's local storage").exists)
        check("About: no link to the A–Z page the app lacks", !labelled(web.links, "CONTAINS", "full list of London blue plaques").exists)
        // Since Session 7 the page also carries the street map's data licence.
        let lic = labelled(web.links, "==", "Map data and open-source licences")
        scrollIntoView(app, lic)
        shot(app, "R4-1-about")
        tapSettled(lic)
        let heading = labelled(web.staticTexts, "==", "Map data and open-source licences")
        check("licences page opens inside the app", heading.waitForExistence(timeout: 15))
        check("licences: Map data section", labelled(web.staticTexts, "==", "Map data").exists)
        check("licences: OpenStreetMap credit link", labelled(web.links, "CONTAINS", "OpenStreetMap").exists)
        for name in ["Leaflet 1.9.4", "Capacitor iOS", "Capacitor Geolocation", "ion-ios-geolocation", "Capacitor Cordova bridge",
                     "protomaps-leaflet", "pmtiles"] {
            check("licences: \(name)", labelled(web.staticTexts, "BEGINSWITH", name).exists)
        }
        check("licences: Apache License 2.0 text", labelled(web.staticTexts, "CONTAINS", "Version 2.0, January 2004").exists)
        shot(app, "R4-2-licences")
        // The full ODbL text, offline: open its disclosure and read a clause.
        let odbl = web.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH %@", "Open Database License (ODbL) 1.0, full text")).firstMatch
        check("licences: ODbL full text offered", odbl.waitForExistence(timeout: 10))
        if odbl.exists {
            scrollIntoView(app, odbl)
            tapSettled(odbl)
            let clause = labelled(web.staticTexts, "CONTAINS", "Notice for using output")
            check("licences: ODbL text readable (§4.3)", clause.waitForExistence(timeout: 10))
            shot(app, "R4-2b-odbl-text")
        }
        tapSettled(labelled(web.links, "CONTAINS", "Back to the app"))
        check("back to the app", labelled(web.buttons, "==", "Walks").waitForExistence(timeout: 30))

        // Privacy policy and support, inside the app (guidelines 5.1.1(i), 1.5).
        for (link, title, line) in [("Privacy policy", "Privacy policy", "The app collects no data about you."),
                                    ("Support", "Support", "Common questions")] {
            tapSettled(labelled(web.buttons, "==", "About Once Lived Here: London"))
            let a = labelled(web.links, "==", link)
            _ = a.waitForExistence(timeout: 10)
            scrollIntoView(app, a)
            tapSettled(a)
            check("\(title) page opens inside the app", labelled(web.staticTexts, "CONTAINS", line).waitForExistence(timeout: 15))
            shot(app, "R4-\(title.prefix(7))-page")
            tapSettled(labelled(web.links, "CONTAINS", "Back to the app"))
            check("\(title): back to the app", labelled(web.buttons, "==", "Walks").waitForExistence(timeout: 30))
        }

        let before = app.windows.firstMatch.frame
        XCUIDevice.shared.orientation = .landscapeLeft
        sleep(3)
        let after = app.windows.firstMatch.frame
        screen("R4-3-device-turned-landscape")
        check("app stays portrait when the phone turns", after.width < after.height,
              "window \(Int(before.width))×\(Int(before.height)) → \(Int(after.width))×\(Int(after.height))")
        XCUIDevice.shared.orientation = .portrait
        sleep(1)
        check("R4 about, licences, orientation", failures == 0, "failures=\(failures)")
    }

    /// A reviewer far from London (the runner moves the simulated position to
    /// Cupertino; permission was granted in R1): Near you lists the closest
    /// plaques in km, says how far they are, and the map keeps its plaques.
    func testR5FarAway() throws {
        let app = launch()
        let web = waitBoot(app)
        let near = nearYouButton(web)
        check("Near you on the map", near.waitForExistence(timeout: 20))
        tapSettled(near)
        let alert = springboard.alerts.firstMatch
        if alert.waitForExistence(timeout: 5) {
            print("LU_UI info location not yet granted on this device: answering the alert")
            answer(alert, "Allow While Using App")
        }
        let note = labelled(web.staticTexts, "BEGINSWITH", "The nearest plaque is")
        check("says how far the nearest plaque is", note.waitForExistence(timeout: 20), note.exists ? note.label : "missing")
        let heading = labelled(web.staticTexts, "==[c]", "Closest still to find")
        check("Near you lists the closest plaques", heading.waitForExistence(timeout: 20))
        let rows = linksAfter("Closest still to find", in: web, count: 3)
        check("rows show distances in km", rows.count == 3 && rows.allSatisfy { $0.contains("km") }, rows.joined(separator: " | "))
        screen("R5-1-near-you-far-away")
        tapSettled(labelled(web.buttons, "==", "Close"))
        sleep(2)
        let window = app.windows.firstMatch.frame
        let pins = web.buttons.allElementsBoundByIndex.filter {
            $0.exists && $0.frame.width < 60 && $0.frame.height < 60 && $0.frame.minY > window.height * 0.25
                && $0.frame.maxY < window.height * 0.75 && window.contains($0.frame) }
        check("map still shows plaques after Near you", pins.count > 3, "\(pins.count) small buttons (pins/clusters) in the map area")
        screen("R5-2-map-after-near-you")
        check("R5 far away", failures == 0, "failures=\(failures)")
    }
}
