"""Exercise real cancellation at both HTTP headers and body, without Internet access."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic
from threading import Event, Lock, Thread, current_thread
import unittest
from unittest.mock import patch

from tests.native import pixels, until
from propan_track import __version__
from propan_track.services import artwork


def fixture_only(server):
    # Keep real Soup, sockets and cancellation. Allow just the private fixture.
    def permitted(address):
        return (address.get_address().to_string() == "127.0.0.1"
                and address.get_port() == server.server_port)
    return patch.object(artwork, "_public_destination", permitted)


class TestDestinations(unittest.TestCase):
    def setUp(self):
        release = Event()
        self.addCleanup(release.set)
        seen = self.seen = []
        agents = self.agents = []
        data = pixels(2, 2).save_to_bufferv("png", [], [])[1]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                path = self.path
                seen.append(path)
                agents.append(self.headers.get("User-Agent"))
                redirects = {"/relative": "/ok", "/loop": "/loop", "/file": "file:///unused",
                             "/other": other, "/user": url.replace("http://", "http://u@")}
                if path in redirects:
                    self.send_response(302)
                    self.send_header("Location", redirects[path])
                    self.end_headers()
                    return
                if path == "/fail" or (path == "/later" and seen.count(path) == 1):
                    self.send_response(503)
                    self.end_headers()
                    return
                if path == "/stall":
                    release.wait(5)
                    return
                self.send_response(200)
                if path == "/large":
                    self.send_header("Content-Length", str(artwork.MAX_ARTWORK_BYTES + 1))
                self.end_headers()
                self.wfile.write(data + (bytes(2048) if path == "/stream" else b""))

        def start():
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            Thread(target=server.serve_forever, args=(.01,), daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            return server, f"http://127.0.0.1:{server.server_port}"

        self.server, url = start()
        self.url = url
        _, other = start()

    def test_destination_and_redirect_guards(self):
        fetch = artwork.fetch_artwork_sync
        for ip in ("::1", "::ffff:127.0.0.1", "10.0.0.1", "169.254.1.1", "224.0.0.1", "fd00::1"):
            address = artwork.Gio.InetSocketAddress.new_from_string(ip, 80)
            self.assertFalse(artwork._public_destination(address))
        self.assertTrue(artwork._public_destination(artwork.Gio.InetSocketAddress.new_from_string("1.1.1.1", 443)))
        self.assertIsNone(fetch(self.url + "/ok"))
        self.assertEqual(self.seen, [])
        with fixture_only(self.server):
            self.assertIsNotNone(fetch(self.url + "/relative"))
            for path in ("/other", "/user", "/file", "/loop"):
                self.assertIsNone(fetch(self.url + path))
            self.assertIsNone(fetch(self.url.replace("http://", "http://u@")))
            self.assertIsNone(fetch(self.url + "/bad\\uri"))
            self.assertIsNone(fetch(self.url + "/bad\nuri"))
        self.assertEqual(self.seen, ["/relative", "/ok", "/other", "/user", "/file"] + ["/loop"]*6)
        self.assertEqual(set(self.agents), {f"PropanTrack/{__version__}"})

    def test_declared_and_streaming_limits(self):
        with fixture_only(self.server), patch.object(artwork, "MAX_ARTWORK_BYTES", 1024):
            for path in ("/large", "/stream"):
                self.assertIsNone(artwork.fetch_artwork_sync(self.url + path))
        self.assertEqual(self.seen, ["/large", "/stream"])

    def test_recover_once_and_stop_after_three_service_failures(self):
        service = artwork.ArtworkService()
        self.addCleanup(service.shutdown)
        with fixture_only(self.server):
            for path, count, success in (("/later", 2, True), ("/fail", 3, False), ("/file", 1, False)):
                done = []
                service.request(self.url + path, lambda _, result: done.append(result))
                until(lambda: done)
                self.assertEqual(bool(done[0]), success)
                self.assertEqual(self.seen.count(path), count)
        done = []
        service.request(self.url + "/ok", lambda _, result: done.append(result))
        until(lambda: done)
        self.assertEqual(done, [None])
        self.assertNotIn("/ok", self.seen)

    def test_waiting_job_expires_before_workers_are_available(self):
        service = artwork.ArtworkService()
        self.addCleanup(service.shutdown)
        release = Event()
        started, done = [], []

        def blocked(uri, cancel):
            started.append(uri)
            release.wait(3)

        with patch.object(artwork, "fetch_artwork_sync", blocked), patch.object(
                artwork, "REQUEST_TIMEOUT_SECONDS", .20):
            try:
                for key in ("a", "b"):
                    service.request(key, lambda *args: done.append(args))
                    until(lambda: key in started)
                for i in range(300):
                    last = service.request(str(i), lambda *args: done.append(args))
                until(lambda: done, timeout=1)
            finally:
                release.set()
            until(lambda: not service._active)
            self.assertEqual(started, ["a", "b"])
            self.assertEqual(done, [(last, None)])
            self.assertFalse(service._waiting or service._timeout)

    def test_deadline_cancels_stalled_headers(self):
        service = artwork.ArtworkService()
        self.addCleanup(service.shutdown)
        done = []
        with fixture_only(self.server), patch.object(artwork, "REQUEST_TIMEOUT_SECONDS", .2):
            started = monotonic()
            service.request(self.url + "/stall", lambda _, result: done.append(result))
            until(lambda: done)
            self.assertLess(monotonic()-started, 2)
            self.assertEqual(done, [None])
            self.assertEqual(self.seen, ["/stall"])


class TestCancellation(unittest.TestCase):
    def test_latest_request_and_close_cancel_stalled_transports(self):
        seen, disconnected, workers = set(), set(), set()
        data = pixels(2, 2).save_to_bufferv("png", [], [])[1]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path != "/A":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data if self.path == "/D" else data[:1])
                seen.add(self.path)
                if self.path != "/D":
                    self.connection.settimeout(6)
                    try:
                        if self.connection.recv(1) == b"":
                            disconnected.add(self.path)
                    except ConnectionResetError:
                        disconnected.add(self.path)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        service = artwork.ArtworkService()
        self.addCleanup(service.shutdown)
        delivered = []
        fetch = artwork.fetch_artwork_sync
        lock = Lock()
        active = peak = 0

        def counted(*args):
            nonlocal active, peak
            with lock:
                workers.add(current_thread())
                active += 1
                peak = max(peak, active)
            try:
                return fetch(*args)
            finally:
                with lock:
                    active -= 1

        def request(key):
            uri = f"http://127.0.0.1:{server.server_port}/{key}"
            service.request(uri, lambda _, result: delivered.append(result))

        with fixture_only(server), patch.object(artwork, "fetch_artwork_sync", counted):
            for key in ("A", "B", "C"):
                request(key)
                until(lambda: "/"+key in seen)
            for i in range(20):
                request(str(i))
            request("D")
            until(lambda: delivered and {"/A", "/B", "/C"} <= disconnected)
            self.assertTrue(delivered[0].uri.endswith("/D"))
            request("close")
            until(lambda: "/close" in seen)
            service.shutdown()
            until(lambda: "/close" in disconnected and not active)
        self.assertEqual(len(delivered), 1)
        self.assertLessEqual(peak, 2)
        self.assertLessEqual(len(workers), 2)
