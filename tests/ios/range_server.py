"""
In-process static server for the iOS web bundle, with HTTP Range support.

The bundled street map (basemap/london.pmtiles) is read in byte ranges. In the
app, Capacitor's WebViewAssetHandler answers a `Range: bytes=a-b` request with
206, `Content-Range` and only those bytes (FileHandle seek + read); without a
Range header it returns the whole file with 200. This handler does the same,
so Chrome-based bundle checks see what the app sees. Python's own
SimpleHTTPRequestHandler ignores Range, which pmtiles rejects.

    from range_server import serve
    httpd, port, log = serve(directory)      # log: list of (path, range, status, bytes)
    ...
    httpd.shutdown()
"""

import functools
import http.server
import os
import re
import socketserver
import threading


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    log = None   # set per server

    def log_message(self, *args):
        pass

    def handle(self):
        # The renderer aborts reads it no longer needs (a fast pan or zoom).
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_head(self):
        path = self.translate_path(self.path)
        rng = self.headers.get("Range")
        if not rng or not os.path.isfile(path):
            return super().send_head()
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        size = os.path.getsize(path)
        if not m or not m.group(1):
            self.send_error(416)
            return None
        start = int(m.group(1))
        end = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
        if start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return None
        f = open(path, "rb")
        f.seek(start)
        self._range_left = end - start + 1
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.log is not None:
            self.log.append((self.path, rng, 206, end - start + 1))
        return f

    def copyfile(self, source, outputfile):
        left = getattr(self, "_range_left", None)
        if left is None:
            return super().copyfile(source, outputfile)
        while left > 0:
            chunk = source.read(min(65536, left))
            if not chunk:
                break
            outputfile.write(chunk)
            left -= len(chunk)
        self._range_left = None


def serve(directory):
    log = []
    handler = functools.partial(type("H", (RangeHandler,), {"log": log}), directory=directory)
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, httpd.server_address[1], log
