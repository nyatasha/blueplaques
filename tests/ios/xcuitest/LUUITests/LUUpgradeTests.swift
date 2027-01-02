import XCTest

/// In-place upgrade test, run by tests/ios/upgrade_state.py: an older Release
/// build makes the collection, the current build is installed over it, and the
/// same reads must give the same answers. Nothing here names the product, so
/// the same steps run on builds from before and after a rename.
extension LUUITests {
    struct UpgradeExpect: Decodable {
        let seed: [Find]
        let walkName: String
        let link: String
        let added: String
        let displayName: String
    }

    func upgradeExpect() throws -> UpgradeExpect {
        let raw = try XCTUnwrap(env["LU_UPGRADE"], "LU_UPGRADE not set")
        return try JSONDecoder().decode(UpgradeExpect.self, from: Data(raw.utf8))
    }

    /// Saves each seed plaque with real taps ("Mark as seen").
    func testUP1Seed() throws {
        let e = try upgradeExpect()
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
        sleep(3)
        app.terminate()
        check("UP1 seed", failures == 0, "failures=\(failures)")
    }

    /// Reads what a person sees of the saved state: totals, the walk's progress and the backup link.
    func testUP2Read() throws {
        let e = try upgradeExpect()
        let prefix = env["LU_SHOT"] ?? "read"
        let app = launch()
        let web = waitBoot(app)
        shot(app, "\(prefix)-1-map")
        let (count, xp) = myLondonTotals(app, web, "\(prefix)-2-mylondon")
        print("LU_UI state totals \(count) discoveries, \(xp)")
        let level = labelled(web.staticTexts, "BEGINSWITH", "Explorer · Level")
        print("LU_UI state level \(level.exists ? level.label : "not shown")")

        tapSettled(labelled(web.buttons, "==", "Walks"))
        let card = labelled(web.links, "CONTAINS", e.walkName)
        check("walk card", card.waitForExistence(timeout: 30))
        print("LU_UI state walk \(card.label)")
        shot(app, "\(prefix)-3-walks")

        // The app's own export: the link in the sheet, and Copy link.
        tapSettled(labelled(web.buttons, "==", "My London"))
        let move = labelled(web.buttons, "CONTAINS", "Move to another device")
        _ = move.waitForExistence(timeout: 15)
        scrollIntoView(app, move)
        tapSettled(move)
        let field = web.textViews.firstMatch
        _ = field.waitForExistence(timeout: 15)
        let link = (field.value as? String) ?? ""
        check("backup link", link.contains("#restore=lu1-"))
        print("LU_UI state backup \(link)")
        shot(app, "\(prefix)-4-backup")
        tapSettled(labelled(web.buttons, "==", "Copy link"))
        let toast = labelled(web.staticTexts, "==", "Backup link copied")
        check("Copy link confirms", toast.waitForExistence(timeout: 8))
        sleep(1)
        app.terminate()
        check("UP2 read", failures == 0, "failures=\(failures)")
    }

    /// Adds the backup link through "Add from link", as a person would paste it.
    func testUP3Import() throws {
        let e = try upgradeExpect()
        let prefix = env["LU_SHOT"] ?? "import"
        let app = launch()
        let web = waitBoot(app)
        // An empty collection offers the import straight from My London.
        tapSettled(labelled(web.buttons, "==", "My London"))
        let bring = labelled(web.buttons, "CONTAINS", "Bring a collection here")
        check("empty My London offers Bring a collection here", bring.waitForExistence(timeout: 15))
        tapSettled(bring)
        let field = web.textViews.firstMatch
        check("paste field", field.waitForExistence(timeout: 15))
        pasteAndAdd(web, field, e.link)
        let restore = labelled(web.buttons, "BEGINSWITH", "Restore my")
        check("restore offered", restore.waitForExistence(timeout: 15), restore.exists ? restore.label : "missing")
        shot(app, "\(prefix)-1-confirm")
        tapSettled(restore)
        check("toast says \(e.added)", labelled(web.staticTexts, "==", e.added).waitForExistence(timeout: 10))
        sleep(2)
        app.terminate()
        check("UP3 import", failures == 0, "failures=\(failures)")
    }

    /// Reads the cards of the themed sets named in LU_SETS (My London › Collections), as VoiceOver would.
    func testUP5Collections() throws {
        let sets = try XCTUnwrap(env["LU_SETS"], "LU_SETS not set").split(separator: "|").map(String.init)
        let prefix = env["LU_SHOT"] ?? "sets"
        let app = launch()
        let web = waitBoot(app)
        tapSettled(labelled(web.buttons, "==", "My London"))
        let segment = web.descendants(matching: .any).matching(NSPredicate(format: "label == %@ AND elementType != 48", "Collections")).firstMatch
        check("Collections offered", segment.waitForExistence(timeout: 15))
        tapSettled(segment)
        for (i, name) in sets.enumerated() {
            let card = labelled(web.buttons, "CONTAINS", name)
            check("\(name) card", card.waitForExistence(timeout: 15))
            scrollIntoView(app, card)
            print("LU_UI state set\(i) \(card.label.replacingOccurrences(of: "\n", with: " "))")
            shot(app, "\(prefix)-\(i + 1)")
        }
        sleep(1)
        app.terminate()
        check("UP5 collections", failures == 0, "failures=\(failures)")
    }

    /// The name iOS shows: the Home Screen icon, and the app's row and page in Settings.
    func testUP4SystemName() throws {
        let e = try upgradeExpect()
        let prefix = env["LU_SHOT"] ?? "name"
        let home = springboard
        XCUIDevice.shared.press(.home)
        sleep(1)
        XCUIDevice.shared.press(.home)
        let icon = home.icons.matching(NSPredicate(format: "label == %@", e.displayName)).firstMatch
        for _ in 0..<4 where !(icon.exists && icon.isHittable) { home.swipeLeft(); sleep(1) }
        check("Home Screen icon named \(e.displayName)", icon.exists && icon.isHittable, icon.exists ? frameText(icon.frame) : "missing")
        print("LU_UI state icons \(home.icons.matching(NSPredicate(format: "label == %@", e.displayName)).count)")
        screen("\(prefix)-home-screen")

        let settings = XCUIApplication(bundleIdentifier: "com.apple.Preferences")
        settings.terminate()
        settings.launch()
        // The simulator lists apps under Settings › Apps (iOS 18 and later), at the end of the first page.
        let apps = settings.descendants(matching: .any).matching(NSPredicate(format: "label == 'Apps' AND elementType != 48")).firstMatch
        for _ in 0..<8 where !(apps.exists && apps.isHittable) { settings.swipeUp(); usleep(500_000) }
        check("Settings › Apps", apps.exists && apps.isHittable)
        if apps.exists && apps.isHittable { apps.tap() }
        let row = settings.descendants(matching: .any).matching(NSPredicate(format: "label == %@", e.displayName)).firstMatch
        _ = row.waitForExistence(timeout: 8)
        for _ in 0..<6 where !(row.exists && row.isHittable) { settings.swipeUp(); usleep(500_000) }
        check("Settings lists \(e.displayName)", row.exists && row.isHittable)
        screen("\(prefix)-settings-apps")
        if row.exists && row.isHittable {
            row.tap()
            sleep(2)
            screen("\(prefix)-settings-page")
        }
        settings.terminate()
        check("UP4 system name", failures == 0, "failures=\(failures)")
    }
}
