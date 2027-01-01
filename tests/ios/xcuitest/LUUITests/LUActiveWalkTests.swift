import XCTest

/// Following a walk in the installed Release app, run by
/// tests/ios/active_walk_tests.py. Expected values arrive in LU_ROUTE (JSON),
/// as for LUWalkRouteTests.
///
///   AW1  one walk from start to force quit to resume: marker, list and buttons
///        choose the stop; a find moves progress and nothing else; details and
///        back; Leave, Continue walk, End walk.
///   AW2  every walk: start, all stops listed, switching, and one walked to its
///        finish and begun again. Never a location prompt, never "verified".
///   AW3  Directions leaves for Apple Maps; coming back finds the same stop.
///   AW4  layout: controls reachable and clear of each other, map left to see.
///   AW5  a damaged saved walk: the app opens, offers no walk, keeps its finds.
extension LUUITests {
    func walkButton(_ web: XCUIElement, _ op: String, _ text: String) -> XCUIElement { labelled(web.buttons, op, text) }

    /// The stop the panel shows, and its marker lit on the map.
    func checkStop(_ web: XCUIElement, _ w: [RouteStop], _ i: Int, _ step: String) {
        let n = w.count
        check("\(step): panel says Stop \(i + 1) of \(n)", labelled(web.staticTexts, "==[c]", "Stop \(i + 1) of \(n)").waitForExistence(timeout: 10))
        check("\(step): \(w[i].title), \(w[i].address)", labelled(web.staticTexts, "==", w[i].title).exists
              && web.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", w[i].address)).firstMatch.exists)
        check("\(step): Directions name the stop and Apple Maps",
              labelled(web.links, "==", "Walking directions to \(w[i].title). Opens Apple Maps").exists)
    }

    func openWalkPage(_ app: XCUIApplication, _ web: XCUIElement, _ name: String) {
        tapSettled(walkButton(web, "==", "Walks"))
        let back = walkButton(web, "CONTAINS", "All walks")
        if back.exists {
            scrollIntoView(app, back, dx: 0.025)
            tapSettled(back)
        }
        let card = labelled(web.links, "CONTAINS", name)
        check("walk card \(name)", card.waitForExistence(timeout: 20))
        scrollIntoView(app, card, dx: 0.025)
        tapSettled(card)
    }

    func startWalk(_ app: XCUIApplication, _ web: XCUIElement, _ name: String, _ label: String = "Start walk") {
        openWalkPage(app, web, name)
        let start = walkButton(web, "CONTAINS", label)
        check("\(name): \(label)", start.waitForExistence(timeout: 15), start.exists ? start.label : "missing")
        scrollIntoView(app, start, dx: 0.025)
        tapSettled(start)
        check("\(name): the active walk is open", walkButton(web, "BEGINSWITH", "Leave the walk").waitForExistence(timeout: 15))
        sleep(2)
    }

    /// Marks the shown stop as seen, passing an Iconic plaque's own moment if there is one.
    func markSeen(_ web: XCUIElement) {
        tapSettled(walkButton(web, "==", "Mark as seen"))
        let done = web.buttons.matching(NSPredicate(format: "label == 'Added to my London'")).firstMatch
        if done.waitForExistence(timeout: 2) { tapSettled(done) }
        sleep(1)
    }

    func noLocationAlert(_ step: String) {
        check("\(step): no location question", !XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch.exists)
    }

    // MARK: AW1

    func testAW1FollowLeaveResume() throws {
        let e = try routeExpect()
        let w = e.other.stops, n = w.count, name = e.other.name
        var app = launchMap()
        var web = waitBoot(app)
        check("no walk to continue on a first launch", !walkButton(web, "CONTAINS", "Continue walk").exists)
        openWalkPage(app, web, name)
        sleep(2)
        shot(app, "AW1-01-walk-page")
        startWalk(app, web, name)
        checkStop(web, w, 0, "start")
        check("0 of \(n) found", labelled(web.staticTexts, "==", "0 of \(n) found").exists)
        let pins = routePins(web, of: n)
        check("\(n) numbered stops on the map", pins.count == n, pins.map { $0.label }.joined(separator: " | "))
        let panelTop = labelled(web.staticTexts, "==[c]", "Stop 1 of \(n)").frame.minY
        check("every stop above the panel", pins.allSatisfy { $0.frame.midY < panelTop && $0.frame.minY > 0 },
              pins.map { frameText($0.frame) }.joined(separator: " "))
        mapDrawn(app, "the street map is drawn under the route")
        shot(app, "AW1-02-started")

        let pin3 = walkButton(web, "BEGINSWITH", "Stop 3 of \(n): ")
        tapSettled(pin3)
        checkStop(web, w, 2, "marker 3")
        shot(app, "AW1-03-marker-3")
        tapSettled(walkButton(web, "==", "Next stop: \(w[3].title)"))
        checkStop(web, w, 3, "Next")
        tapSettled(walkButton(web, "==", "Previous stop: \(w[2].title)"))
        checkStop(web, w, 2, "Previous")
        check("looking round finds nothing", labelled(web.staticTexts, "==", "0 of \(n) found").exists)
        tapSettled(walkButton(web, "==", "All stops"))
        sleep(1)
        shot(app, "AW1-04-all-stops")
        // The two neighbours at the end of the walk.
        let last = web.buttons.matching(NSPredicate(format: "label BEGINSWITH %@ AND label CONTAINS %@", "\(n)", w[n - 1].title)).firstMatch
        scrollIntoView(app, last)
        tapSettled(last)
        checkStop(web, w, n - 1, "list")
        sleep(1)
        shot(app, "AW1-05-last-two-stops")
        let a = walkButton(web, "BEGINSWITH", "Stop \(n - 1) of \(n): "), b = walkButton(web, "BEGINSWITH", "Stop \(n) of \(n): ")
        check("the two neighbours have a marker each", a.exists && b.exists && hypot(a.frame.midX - b.frame.midX, a.frame.midY - b.frame.midY) > 30,
              "\(frameText(a.frame)) \(frameText(b.frame))")

        // Find stop 1, go on, skip 2, find 3.
        tapSettled(walkButton(web, "BEGINSWITH", "Stop 1 of \(n): "))
        markSeen(web)
        check("1 of \(n) found", labelled(web.staticTexts, "==", "1 of \(n) found").waitForExistence(timeout: 8))
        check("marker 1 says found", walkButton(web, "==", "Stop 1 of \(n): \(w[0].title) (start), found").exists)
        checkStop(web, w, 0, "still at the stop just found")
        shot(app, "AW1-06-found")
        let go = walkButton(web, "BEGINSWITH", "Go to stop 2")
        check("Go to stop 2 offered", go.exists)
        tapSettled(go)
        checkStop(web, w, 1, "continue")
        tapSettled(walkButton(web, "==", "Next stop: \(w[2].title)"))
        markSeen(web)
        check("2 of \(n) found", labelled(web.staticTexts, "==", "2 of \(n) found").waitForExistence(timeout: 8))
        check("the skipped stop is not found", walkButton(web, "==", "Stop 2 of \(n): \(w[1].title)").exists)

        // Details, and back to the walk.
        tapSettled(walkButton(web, "==", "Plaque details: \(w[2].title)"))
        sleep(1)
        shot(app, "AW1-07-details")
        closeCard(web)
        checkStop(web, w, 2, "details closed")
        noLocationAlert("AW1")
        shot(app, "AW1-08-partly-done")

        // Force quit.
        app.terminate()
        sleep(1)
        app = launchMap()
        web = waitBoot(app)
        let resume = walkButton(web, "BEGINSWITH", "Continue walk")
        check("after a force quit: Continue walk, stop 3", resume.waitForExistence(timeout: 15) && resume.label.contains("stop 3 of \(n)"),
              resume.exists ? resume.label : "missing")
        check("walk mode does not open by itself", !walkButton(web, "BEGINSWITH", "Leave the walk").exists)
        shot(app, "AW1-09-continue-offered")
        tapSettled(resume)
        checkStop(web, w, 2, "resumed")
        check("finds kept", labelled(web.staticTexts, "==", "2 of \(n) found").exists)
        sleep(2)
        shot(app, "AW1-10-resumed")

        // Leave keeps the place; End walk forgets it.
        tapSettled(walkButton(web, "BEGINSWITH", "Leave the walk"))
        check("left: Continue walk is there", resume.waitForExistence(timeout: 10))
        check("left: no route markers", routePins(web, of: n).isEmpty)
        tapSettled(resume)
        tapSettled(walkButton(web, "==", "All stops"))
        let end = walkButton(web, "==", "End walk")
        scrollIntoView(app, end)
        tapSettled(end)
        sleep(1)
        check("ended: nothing to continue", !resume.exists)
        app.terminate()
        app = launchMap()
        web = waitBoot(app)
        sleep(2)
        check("ended, and after a force quit: still nothing to continue", !walkButton(web, "CONTAINS", "Continue walk").exists)
        app.terminate()
        check("AW1 follow, leave, resume", failures == 0, "failures=\(failures)")
    }

    // MARK: AW2

    func testAW2EveryWalk() throws {
        let e = try routeExpect()
        let app = launchMap()
        let web = waitBoot(app)
        for w in e.all {
            let n = w.stops.count
            startWalk(app, web, w.name)
            checkStop(web, w.stops, 0, w.name)
            check("\(w.name): only its own \(n) markers", routePins(web, of: n).map { $0.label }.filter { l in
                w.stops.enumerated().contains { l.hasPrefix("Stop \($0.offset + 1) of \(n): \($0.element.title)") } }.count == n
                && web.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Stop ' AND label CONTAINS ' of '")).count == n)
            for i in 1..<n {
                tapSettled(walkButton(web, "==", "Next stop: \(w.stops[i].title)"))
                check("\(w.name): Next to stop \(i + 1)", labelled(web.staticTexts, "==[c]", "Stop \(i + 1) of \(n)").waitForExistence(timeout: 8))
            }
            sleep(1)
            shot(app, "AW2-\(w.name)-last-stop")
        }
        // The last one to its finish, found out of order from the far end.
        guard let w = e.all.last else { return }
        let n = w.stops.count
        for i in stride(from: n - 1, through: 0, by: -1) {
            markSeen(web)
            check("\(w.name): \(n - i) found", labelled(web.staticTexts, "==", i == 0 ? "Walk complete" : "\(n - i) of \(n) found").waitForExistence(timeout: 8))
            if i > 0 { tapSettled(walkButton(web, "==", "Previous stop: \(w.stops[i - 1].title)")) }
        }
        check("nothing is called verified", !web.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS[c] 'verified' AND label BEGINSWITH 'Stop '")).firstMatch.exists)
        noLocationAlert("AW2")
        shot(app, "AW2-complete")
        tapSettled(walkButton(web, "==", "Finish walk"))
        let again = walkButton(web, "==", "Walk it again")
        check("finished: the walk's page says so", again.waitForExistence(timeout: 10) && web.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Walk complete'")).firstMatch.exists)
        sleep(1)
        shot(app, "AW2-finished-page")
        tapSettled(again)
        checkStop(web, w.stops, 0, "again")
        // Force quit at once: the walk just begun must already be safe.
        app.terminate()
        let reopened = launchMap()
        let page = waitBoot(reopened)
        let resume = walkButton(page, "CONTAINS", "Continue walk")
        check("force quit straight after starting: the walk is offered again", resume.waitForExistence(timeout: 10)
              && resume.label.contains(w.name) && resume.label.contains("stop 1 of \(n)"), resume.exists ? resume.label : "no button")
        reopened.terminate()
        check("AW2 every walk", failures == 0, "failures=\(failures)")
    }

    // MARK: AW3

    func testAW3DirectionsAndBack() throws {
        let e = try routeExpect()
        let w = e.other.stops
        let app = launchMap()
        let web = waitBoot(app)
        let maps = XCUIApplication(bundleIdentifier: "com.apple.Maps")
        startWalk(app, web, e.other.name)
        tapSettled(walkButton(web, "==", "Next stop: \(w[1].title)"))
        tapSettled(labelled(web.links, "BEGINSWITH", "Walking directions to"))
        check("Directions opens Apple Maps", maps.wait(for: .runningForeground, timeout: 30), "state=\(maps.state.rawValue)")
        // Apple Maps' own first-run questions. Location is Maps' to ask for; the simulator is placed in Mayfair.
        let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        for _ in 0..<8 {
            sleep(2)
            let alert = springboard.alerts.firstMatch
            if alert.exists {
                let no = alert.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Allow While' OR label BEGINSWITH 'Don' OR label BEGINSWITH 'Not'")).firstMatch
                print("LU_UI info Maps asks: \(alert.label)")
                if no.exists { no.tap() } else { alert.buttons.firstMatch.tap() }
                continue
            }
            let on = maps.buttons.matching(NSPredicate(format: "label IN {'Continue', 'Not Now', 'OK', 'Done'}")).firstMatch
            if on.exists && on.isHittable { on.tap() }
        }
        screen("AW3-1-apple-maps")
        let seen = maps.descendants(matching: .any).allElementsBoundByIndex.prefix(400).map { $0.label }.filter { !$0.isEmpty }
        print("LU_UI info Maps shows: \(seen.prefix(60).joined(separator: " | "))")
        app.activate()
        check("back in the app", app.wait(for: .runningForeground, timeout: 15))
        checkStop(web, w, 1, "back from Maps")
        shot(app, "AW3-2-back")
        app.terminate()
        check("AW3 directions and back", failures == 0, "failures=\(failures)")
    }

    // MARK: AW4

    func testAW4Layout() throws {
        let e = try routeExpect()
        let tag = env["LU_SHOT"] ?? "AW4"
        let w = e.other.stops, n = w.count
        let app = launchMap()
        let web = waitBoot(app)
        startWalk(app, web, e.other.name)
        let screenFrame = app.windows.firstMatch.frame
        let controls = [walkButton(web, "BEGINSWITH", "Leave the walk"), walkButton(web, "==", "Mark as seen"),
                        labelled(web.links, "BEGINSWITH", "Walking directions to"), walkButton(web, "==", "All stops"),
                        walkButton(web, "BEGINSWITH", "Next stop: "), walkButton(web, "BEGINSWITH", "Plaque details: ")]
        for c in controls {
            // iOS gives a link the frame of its words, not of the button drawn round them; the button's
            // own size is measured by tests/walk_mode.test.py on this same bundle.
            let least: CGFloat = c.elementType == .link ? 20 : 43
            check("\(tag): \(c.label.prefix(30)) full size and on screen", c.exists && c.isHittable && c.frame.height >= least && c.frame.width >= 43
                  && screenFrame.contains(c.frame), frameText(c.frame))
        }
        for (i, a) in controls.enumerated() { for b in controls.dropFirst(i + 1) where a.frame.insetBy(dx: 1, dy: 1).intersects(b.frame) {
            check("\(tag): \(a.label) clear of \(b.label)", false, "\(frameText(a.frame)) \(frameText(b.frame))") } }
        let top = controls[0].frame.maxY, panel = labelled(web.staticTexts, "==[c]", "Stop 1 of \(n)").frame.minY
        check("\(tag): map left between bar and panel", panel - top > 110, "\(Int(panel - top)) pt")
        shot(app, "\(tag)-1-started")
        for i in [n - 1, 2] {
            tapSettled(walkButton(web, "==", "All stops"))
            let row = web.buttons.matching(NSPredicate(format: "label BEGINSWITH %@ AND label CONTAINS %@", "\(i + 1)", w[i].title)).firstMatch
            scrollIntoView(app, row)
            tapSettled(row)
            sleep(2)
            let pin = walkButton(web, "BEGINSWITH", "Stop \(i + 1) of \(n): ").frame
            let head = labelled(web.staticTexts, "==[c]", "Stop \(i + 1) of \(n)").frame.minY
            check("\(tag): marker \(i + 1) in the open", pin.midY > top && pin.midY < head && pin.minX >= 0 && pin.maxX <= screenFrame.maxX,
                  "\(frameText(pin)), bar ends \(Int(top)), panel starts \(Int(head))")
            shot(app, "\(tag)-stop-\(i + 1)")
        }
        markSeen(web)
        shot(app, "\(tag)-found")
        app.terminate()
        check("\(tag) layout", failures == 0, "failures=\(failures)")
    }

    // MARK: AW5

    func testAW5DamagedSave() throws {
        let app = launchMap()
        let web = waitBoot(app)
        check("damaged saved walk: nothing to continue", !walkButton(web, "CONTAINS", "Continue walk").exists)
        check("damaged saved walk: walk mode stays shut", !walkButton(web, "BEGINSWITH", "Leave the walk").exists)
        readMyLondon(app, web, "AW5-my-london")
        app.terminate()
        check("AW5 damaged save", failures == 0, "failures=\(failures)")
    }
}
