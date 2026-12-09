import UIKit
import Capacitor
import WebKit
#if DEBUG
import Network
import CoreLocation
#endif

class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }

        window = UIWindow(windowScene: windowScene)
        window?.rootViewController = AppBridgeViewController()
        window?.makeKeyAndVisible()

        SceneDelegateProxy.shared.scene(scene, willConnectTo: session, options: connectionOptions)
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        SceneDelegateProxy.shared.scene(scene, openURLContexts: URLContexts)
    }

    func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
        SceneDelegateProxy.shared.scene(scene, continue: userActivity)
    }
}

/// Capacitor's bridge view controller. In a Release build this subclass adds
/// nothing. Debug builds carry the test hook below, which acts only when a
/// UI test passes its launch arguments.
class AppBridgeViewController: CAPBridgeViewController {
    override func webViewConfiguration(for instanceConfiguration: InstanceConfiguration) -> WKWebViewConfiguration {
        let configuration = super.webViewConfiguration(for: instanceConfiguration)
        #if DEBUG
        TestNetworkHook.apply(to: configuration)
        #endif
        return configuration
    }

    override func capacitorDidLoad() {
        super.capacitorDidLoad()
        #if DEBUG
        if let webView = webView {
            TestNetworkHook.scheduleProbe(in: webView)
            TestProgressHook.start(in: webView)
            TestLocationHook.inject(into: webView)
            TestLocationHook.start(in: webView)
        }
        #endif
    }
}

#if DEBUG
/// Test hook for tests/ios/device_tests.py (Debug builds only).
///
/// `-LUBlockNetworkVia 127.0.0.1:<port>` routes every request the web view
/// makes, to any host, through an HTTP CONNECT proxy at that address. The
/// test runs a proxy there that refuses every connection and logs it, so
/// external access is blocked from the web view's first request and every
/// attempt is recorded. The proxy is set on the data store before the web
/// view exists. If the OS cannot do this (before iOS 17) the app stops rather
/// than run unblocked.
///
/// `-LUNetProbe <url,url,…>` loads each URL (an image) a few seconds (or
/// `-LUNetProbeDelay` seconds) after the page loads and logs whether it was reachable, so the test can show that the
/// block works (offline) and that the same probe gets through (online).
/// Results go to the unified log as "LU_NET …".
enum TestNetworkHook {
    static func apply(to configuration: WKWebViewConfiguration) {
        guard let spec = UserDefaults.standard.string(forKey: "LUBlockNetworkVia"), !spec.isEmpty else {
            NSLog("LU_NET block=none")
            return
        }
        let parts = spec.split(separator: ":")
        guard parts.count == 2, let raw = UInt16(parts[1]), let port = NWEndpoint.Port(rawValue: raw) else {
            fatalError("LU_NET bad -LUBlockNetworkVia value \(spec)")
        }
        guard #available(iOS 17.0, *) else {
            fatalError("LU_NET cannot block: WKWebsiteDataStore.proxyConfigurations needs iOS 17")
        }
        let endpoint = NWEndpoint.hostPort(host: NWEndpoint.Host(String(parts[0])), port: port)
        configuration.websiteDataStore.proxyConfigurations = [ProxyConfiguration(httpCONNECTProxy: endpoint)]
        NSLog("LU_NET block=proxy %@ store=%@ configured-before-webview=yes",
              spec, configuration.websiteDataStore.isPersistent ? "persistent" : "ephemeral")
    }

    static func scheduleProbe(in webView: WKWebView, attempt: Int = 0) {
        guard let list = UserDefaults.standard.string(forKey: "LUNetProbe"), !list.isEmpty else { return }
        let urls = list.split(separator: ",").map(String.init)
        // `-LUNetProbeDelay <s>` holds the first try back, so a traffic capture
        // can record the app's own requests before the probe adds its three.
        let delay = attempt == 0 ? max(1, UserDefaults.standard.double(forKey: "LUNetProbeDelay")) : 1
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
            // Probe from the app's booted page. webView.url changes when a
            // navigation starts, before the page commits, so checking it would
            // run the probe in the blank document the web view starts with.
            webView.evaluateJavaScript("location.protocol + '|' + document.readyState + '|' + !!window.__lu") { raw, _ in
                let ready = (raw as? String) == "capacitor:|complete|true"
                if !ready && attempt < 90 {
                    scheduleProbe(in: webView, attempt: attempt + 1)
                    return
                }
                startProbe(in: webView, urls: urls, ready: ready)
            }
        }
    }

    private static func startProbe(in webView: WKWebView, urls: [String], ready: Bool) {
            NSLog("LU_NET probe start page=%@ booted=%@ urls=%ld", webView.url?.absoluteString ?? "nil",
                  ready ? "yes" : "NO", urls.count)
            // Image loads, not fetch(): from the capacitor:// origin a no-cors
            // fetch fails even with the network up, so it cannot tell the two
            // apart. Every probe URL is an image. The page records the result
            // and the hook polls for it: a promise handed back through
            // callAsyncJavaScript was dropped before the loads finished.
            let js = """
            (() => {
              window.__luProbe = { imgs: [], out: [], result: null };
              const urls = \(String(data: try! JSONSerialization.data(withJSONObject: urls), encoding: .utf8)!);
              const next = i => {
                if (i >= urls.length) { window.__luProbe.result = window.__luProbe.out.join(' | '); return; }
                const u = urls[i], img = new Image(), t0 = Date.now();
                window.__luProbe.imgs.push(img);
                let settled = false;
                const done = text => { if (settled) return; settled = true; window.__luProbe.out.push(text); next(i + 1); };
                setTimeout(() => done(`blocked ${u} error=timeout ms=${Date.now() - t0}`), 10000);
                img.onload = () => done(`reachable ${u} size=${img.naturalWidth}x${img.naturalHeight} ms=${Date.now() - t0}`);
                img.onerror = () => done(`blocked ${u} error=load-failed ms=${Date.now() - t0}`);
                img.src = u + (u.includes('?') ? '&' : '?') + 'lu_probe=' + Date.now();
              };
              next(0);
              return 'started';
            })()
            """
            webView.evaluateJavaScript(js) { value, error in
                NSLog("LU_NET probe started value=%@ error=%@", "\(String(describing: value))", "\(String(describing: error))")
                if let error = error { NSLog("LU_NET probe error %@", "\(error)"); return }
                pollProbe(webView, tries: 0)
            }
    }

    private static func pollProbe(_ webView: WKWebView, tries: Int) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
            webView.evaluateJavaScript("JSON.stringify(window.__luProbe ? { result: window.__luProbe.result, done: window.__luProbe.out.length } : null)") { raw, error in
                let state = (raw as? String).flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) } as? [String: Any]
                if tries % 10 == 0 { NSLog("LU_NET probe poll %ld %@ %@", tries, "\(String(describing: raw))", "\(String(describing: error))") }
                if let text = state?["result"] as? String {
                    NSLog("LU_NET probe page=%@ %@", webView.url?.absoluteString ?? "?", text)
                } else if tries < 60 {
                    pollProbe(webView, tries: tries + 1)
                } else {
                    NSLog("LU_NET probe error no result after 60 s")
                }
            }
        }
    }
}
#endif

#if DEBUG
/// Progress hook for tests/ios/progress_tests.py (Debug builds only).
///
/// `-LUProgressDump YES` polls the page every 0.25 s for `__lu.snapshot()` (the
/// same derived values the screens show: ids, XP, level, achievements, quests)
/// and `__lu.storage()` (which copy of the save was used, durable writes), and
/// appends each change as one JSON line to Library/Caches/LUTest/progress.jsonl
/// in the app container, where the runner reads it. Nothing is changed.
///
/// `-LUProgressCollect <id>` asks the page, once it is ready, to collect that
/// plaque through the app's own collect path (`__lu.collect`), so the runner
/// can try a duplicate discovery and see that it is refused.
enum TestProgressHook {
    static let launchID = UUID().uuidString
    static var last: String?
    static var collectDone = false

    static var file: URL {
        let dir = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("LUTest", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("progress.jsonl")
    }

    static func append(_ object: [String: Any]) {
        var row = object
        row["t"] = ISO8601DateFormatter.string(from: Date(), timeZone: TimeZone(identifier: "UTC")!,
                                               formatOptions: [.withInternetDateTime, .withFractionalSeconds])
        row["launch"] = launchID
        guard var data = try? JSONSerialization.data(withJSONObject: row, options: [.sortedKeys]) else { return }
        data.append(0x0A)
        if let handle = try? FileHandle(forWritingTo: file) {
            handle.seekToEndOfFile()
            handle.write(data)
            try? handle.close()
        } else {
            try? data.write(to: file)
        }
    }

    static func start(in webView: WKWebView) {
        guard UserDefaults.standard.bool(forKey: "LUProgressDump") else { return }
        let info = Bundle.main.infoDictionary ?? [:]
        append(["event": "launch",
                "version": info["CFBundleShortVersionString"] as? String ?? "?",
                "build": info["CFBundleVersion"] as? String ?? "?"])
        NSLog("LU_PROGRESS hook on, file=%@", file.path)
        poll(webView)
    }

    static func poll(_ webView: WKWebView) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
            let js = "(window.__lu && window.__lu.snapshot) ? JSON.stringify({snap: __lu.snapshot(), storage: __lu.storage()}) : null"
            webView.evaluateJavaScript(js) { raw, _ in
                if let text = raw as? String {
                    if text != last {
                        last = text
                        let parsed = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) ?? text
                        append(["event": "state", "data": parsed])
                    }
                    if !collectDone, let id = UserDefaults.standard.string(forKey: "LUProgressCollect"), !id.isEmpty {
                        collectDone = true
                        let call = "__lu.collect(\(String(data: try! JSONSerialization.data(withJSONObject: [id]), encoding: .utf8)!)[0]); 'called'"
                        webView.evaluateJavaScript(call) { value, error in
                            append(["event": "collect-attempt", "id": id,
                                    "result": "\(value ?? "nil")", "error": error.map { "\($0)" } ?? ""])
                        }
                    }
                }
                poll(webView)
            }
        }
    }
}
#endif


#if DEBUG
/// Location hook for tests/ios/location_tests.py (Debug builds only).
///
/// `-LULocationLog YES` polls every 0.25 s and writes "LU_LOC …" lines to the
/// unified log:
///   * `auth=<status>` whenever this app's CoreLocation authorisation changes,
///     read from a CLLocationManager the hook creates for that purpose (creating
///     one, and reading its status, never prompts);
///   * `js <step> <detail>` for each step js/native-location.js records
///     (request, permission, ask, answer, locate, fix, fail, watchdog);
///   * `pos <lat>,<lng> ±<m>` when the page first holds a position, so the run
///     can show the injected coordinates reached the app;
///   * `text scale=… system-body-px=… root-px=…` from js/text-size.js;
///   * `resource <url>` for every resource the page loaded from anywhere other
///     than the app bundle (capacitor://localhost), and `resources n=<count>`.
///
/// `-LULocationFault timeout|unavailable|hang` sets
/// window.__LU_TEST_LOCATION_FAULT before any page script runs (see
/// js/native-location.js: all three are mocked at the native call: 'timeout'
/// and 'unavailable' return the plugin's error codes, 'hang' never answers).
enum TestLocationHook {
    static let manager = CLLocationManager()
    static var lastAuth: String?
    static var jsSeen = 0
    static var posLogged = false
    static var resourcesSeen = 0
    static var lastText: String?

    /// Called from capacitorDidLoad: after Capacitor has installed its own
    /// WKUserContentController (CAPBridgeViewController replaces the one in
    /// webViewConfiguration(for:)) and before loadWebView() starts the page.
    static func inject(into webView: WKWebView) {
        let configuration = webView.configuration
        guard let fault = UserDefaults.standard.string(forKey: "LULocationFault"), !fault.isEmpty else { return }
        guard ["timeout", "unavailable", "hang"].contains(fault) else { fatalError("LU_LOC bad -LULocationFault \(fault)") }
        let script = WKUserScript(source: "window.__LU_TEST_LOCATION_FAULT = '\(fault)';",
                                  injectionTime: .atDocumentStart, forMainFrameOnly: true)
        configuration.userContentController.addUserScript(script)
        NSLog("LU_LOC fault=%@ injected-before-page=yes", fault)
    }

    static func authName(_ s: CLAuthorizationStatus) -> String {
        switch s {
        case .notDetermined: return "notDetermined"
        case .restricted: return "restricted"
        case .denied: return "denied"
        case .authorizedAlways: return "authorizedAlways"
        case .authorizedWhenInUse: return "authorizedWhenInUse"
        @unknown default: return "unknown"
        }
    }

    static func start(in webView: WKWebView) {
        guard UserDefaults.standard.bool(forKey: "LULocationLog") else { return }
        NSLog("LU_LOC hook on services=%@", CLLocationManager.locationServicesEnabled() ? "on" : "off")
        poll(webView)
    }

    static func poll(_ webView: WKWebView) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
            let auth = authName(manager.authorizationStatus)
            if auth != lastAuth {
                lastAuth = auth
                NSLog("LU_LOC auth=%@", auth)
            }
            let js = """
            JSON.stringify({
              log: (window.__luLocLog || []).slice(\(jsSeen)),
              pos: (window.__lu && window.__lu.state && window.__lu.state.userPos) || null,
              res: performance.getEntriesByType('resource').slice(\(resourcesSeen)).map(e => e.name),
              text: 'scale=' + (document.documentElement.dataset.textScale || 'none') +
                    ' system-body-px=' + (document.documentElement.dataset.systemBodyPx || '?') +
                    ' root-px=' + getComputedStyle(document.documentElement).fontSize
            })
            """
            webView.evaluateJavaScript(js) { raw, _ in
                if let text = raw as? String,
                   let obj = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] {
                    for row in obj["log"] as? [[String: Any]] ?? [] {
                        jsSeen += 1
                        NSLog("LU_LOC js %@ %@ t=%@", "\(row["ev"] ?? "?")", "\(row["detail"] ?? "")", "\(row["t"] ?? "")")
                    }
                    if !posLogged, let pos = obj["pos"] as? [String: Any],
                       let lat = pos["lat"] as? Double, let lng = pos["lng"] as? Double {
                        posLogged = true
                        NSLog("LU_LOC pos %.6f,%.6f ±%.0f", lat, lng, pos["accuracy"] as? Double ?? -1)
                    }
                    if let text = obj["text"] as? String, text != lastText {
                        lastText = text
                        NSLog("LU_LOC text %@", text)
                    }
                    let res = obj["res"] as? [String] ?? []
                    if !res.isEmpty {
                        resourcesSeen += res.count
                        for url in res where !url.hasPrefix("capacitor://localhost/") {
                            NSLog("LU_LOC resource %@", url)
                        }
                        NSLog("LU_LOC resources n=%ld", resourcesSeen)
                    }
                }
                poll(webView)
            }
        }
    }
}
#endif
