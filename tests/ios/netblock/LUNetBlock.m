// Test-only network block for the UNMODIFIED Release app on the simulator.
//
// tests/ios/offline_map.py builds this into a simulator dylib and the UI test
// launches the installed app with DYLD_INSERT_LIBRARIES pointing at it, plus
// LU_NETBLOCK_PROXY=127.0.0.1:<port>. The constructor runs when dyld loads the
// library, before the app's main(), so before Capacitor creates its web view.
// It sets an HTTP CONNECT proxy on WebKit's default website data store, the
// store Capacitor's WKWebViewConfiguration uses (CAPBridgeViewController:
// `WKWebViewConfiguration()`), so every request the web view makes, to any
// host, goes to the test's refusing proxy, which logs it and answers 403.
//
// Nothing here is compiled into the app; the Release binary is the one that
// ships. Same mechanism as the Debug-only TestNetworkHook in SceneDelegate.swift.
// Without LU_NETBLOCK_PROXY it does nothing. If the OS cannot set a proxy
// (before iOS 17) it stops the app rather than let it run unblocked.
//
// LU_NETBLOCK_PROBE=<url> (optional, with or without the proxy) loads that
// image from the app's own booted page LU_NETBLOCK_PROBE_DELAY seconds after
// launch (default 6) and logs "LU_NETBLOCK probe <url> load|error". Offline,
// "error" plus the proxy's log entry for that host shows the block was live in
// the web view; online, "load" shows the network was reachable.

#import <Foundation/Foundation.h>
#import <Network/Network.h>
#import <UIKit/UIKit.h>
#import <WebKit/WebKit.h>

static WKWebView *lu_find_webview(UIView *v) {
    if ([v isKindOfClass:[WKWebView class]]) return (WKWebView *)v;
    for (UIView *sub in v.subviews) { WKWebView *w = lu_find_webview(sub); if (w) return w; }
    return nil;
}

static void lu_probe(NSString *url, int attempt) {
    WKWebView *web = nil;
    for (UIScene *scene in UIApplication.sharedApplication.connectedScenes) {
        if (![scene isKindOfClass:[UIWindowScene class]]) continue;
        for (UIWindow *w in ((UIWindowScene *)scene).windows) { web = lu_find_webview(w); if (web) break; }
        if (web) break;
    }
    if (!web) {
        if (attempt < 150) dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{ lu_probe(url, attempt + 1); });
        else NSLog(@"LU_NETBLOCK probe %@ no-webview", url);
        return;
    }
    NSString *js = @"return await new Promise(r => { if (!window.__lu) return r('not-booted'); const i = new Image();"
                    " const t = setTimeout(() => r('timeout'), 15000);"
                    " i.onload = () => { clearTimeout(t); r('load'); }; i.onerror = () => { clearTimeout(t); r('error'); };"
                    " i.src = u + (u.includes('?') ? '&' : '?') + 'lu=' + Date.now(); });";
    [web callAsyncJavaScript:js arguments:@{ @"u": url } inFrame:nil inContentWorld:WKContentWorld.pageWorld
           completionHandler:^(id result, NSError *error) {
        NSString *r = error ? [NSString stringWithFormat:@"js-error %@", error.localizedDescription] : [result description];
        if ([r isEqualToString:@"not-booted"] && attempt < 150) {
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{ lu_probe(url, attempt + 1); });
            return;
        }
        NSLog(@"LU_NETBLOCK probe %@ %@", url, r);
    }];
}

__attribute__((constructor)) static void lu_netblock(void) {
    const char *probe = getenv("LU_NETBLOCK_PROBE");
    if (probe && *probe) {
        NSString *url = [NSString stringWithUTF8String:probe];
        const char *d = getenv("LU_NETBLOCK_PROBE_DELAY");
        double delay = d ? atof(d) : 6;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(delay * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{ lu_probe(url, 0); });
    }
    const char *spec = getenv("LU_NETBLOCK_PROXY");
    if (!spec || !*spec) { NSLog(@"LU_NETBLOCK proxy=none"); return; }
    NSArray<NSString *> *parts = [[NSString stringWithUTF8String:spec] componentsSeparatedByString:@":"];
    if (parts.count != 2) {
        NSLog(@"LU_NETBLOCK bad LU_NETBLOCK_PROXY %s", spec);
        abort();
    }
    if (@available(iOS 17.0, *)) {
        nw_endpoint_t endpoint = nw_endpoint_create_host(parts[0].UTF8String, parts[1].UTF8String);
        nw_proxy_config_t proxy = nw_proxy_config_create_http_connect(endpoint, NULL);
        WKWebsiteDataStore *store = [WKWebsiteDataStore defaultDataStore];
        store.proxyConfigurations = @[ proxy ];
        NSLog(@"LU_NETBLOCK proxy=%s store=default configured=%lu before-main=yes",
              spec, (unsigned long)store.proxyConfigurations.count);
    } else {
        NSLog(@"LU_NETBLOCK cannot block before iOS 17");
        abort();
    }
}
