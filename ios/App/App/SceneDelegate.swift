import UIKit
import Capacitor
import WebKit
#if DEBUG
import Network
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
/// `-LUNetProbe <url,url,…>` loads each URL (an image) a few seconds after the
/// page loads and logs whether it was reachable, so the test can show that the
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
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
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

