"""Redirects of live streams: relative links work, a loop stops, and the smooth server counts listeners safely."""

import http.server
import threading
import time
import urllib.request

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import net, smooth, streambackup as sb


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Redirecting:
    """/loop always redirects to itself; /start redirects to /real (a relative link); /real is a short radio stream."""

    def __init__(self):
        self.requests = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.requests.append(self.path)
                if self.path.startswith("/loop"):
                    self.send_response(302)
                    self.send_header("Location", "/loop?n=%d" % len(fake.requests))
                    self.end_headers()
                elif self.path.startswith("/start"):
                    self.send_response(302)
                    self.send_header("Location", "/real")
                    self.end_headers()
                elif self.path.startswith("/file"):
                    self.send_response(302)
                    self.send_header("Location", "file:///etc/passwd")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.end_headers()
                    try:
                        for _ in range(200):
                            self.wfile.write(b"\x01" * 1600)
                            self.wfile.flush()
                            time.sleep(0.05)
                    except OSError:
                        pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_redirect_target_completes_relative_links_and_refuses_other_schemes():
    assert net.redirect_target("https://a.example/x/y?z=1", "/real") == "https://a.example/real"
    assert net.redirect_target("https://a.example/x/y", "next") == "https://a.example/x/next"
    assert net.redirect_target("http://a.example/x", "https://b.example/s") == "https://b.example/s"
    for bad in ("file:///etc/passwd", "ftp://x/y", "javascript:1", ""):
        with pytest.raises(OSError):
            net.redirect_target("https://a.example/x", bad) if bad else net.redirect_target("file:///x", "")


def test_the_recorder_stops_following_a_redirect_loop(qapp, tmp_path):
    station = Redirecting()
    recorder = sb.Recorder(str(tmp_path))
    try:
        with pytest.raises(OSError, match="redirects"):
            recorder._record_once(station.base + "/loop", b"k" * 32, str(tmp_path), threading.Event())
        assert len(station.requests) <= 6
    finally:
        station.close()


def test_the_recorder_and_the_smooth_buffer_follow_a_relative_redirect(qapp, tmp_path):
    station = Redirecting()
    try:
        # The recorder reaches /real (it records until stopped).
        recorder = sb.Recorder(str(tmp_path))
        stop = threading.Event()
        thread = threading.Thread(target=lambda: _ignore(lambda: recorder._record_once(station.base + "/start", b"k" * 32,
                                                                                         str(tmp_path), stop)), daemon=True)
        thread.start()
        deadline = time.time() + 10
        while "/real" not in station.requests and time.time() < deadline:
            time.sleep(0.05)
        stop.set()
        assert station.requests[:2] == ["/start", "/real"] and recorder.state == "recording"
        thread.join(5)
        # The smooth feed does the same.
        del station.requests[:]
        feed = smooth.Feed(station.base + "/start", 5)
        deadline = time.time() + 10
        while feed.state != "playing" and time.time() < deadline:
            time.sleep(0.05)
        assert feed.state == "playing" and "/real" in station.requests
        feed.stop.set()
    finally:
        station.close()


def _ignore(func):
    try:
        func()
    except Exception:
        pass


def test_a_redirect_to_a_file_is_not_followed(qapp, tmp_path):
    station = Redirecting()
    try:
        with pytest.raises(OSError, match="not a web address"):
            sb.Recorder(str(tmp_path))._record_once(station.base + "/file", b"k" * 32, str(tmp_path), threading.Event())
    finally:
        station.close()


def test_the_smooth_server_gives_a_station_one_id():
    server = smooth.SmoothServer()
    try:
        link = "http://127.0.0.1:9/never"
        first = server.feed(link, 5)
        first.stop.set()
        server.feed(link, 5)                                   # the feed is made again
        server.feed(link, 5)
        assert list(server.ids.values()).count(link) == 1
    finally:
        server.close()
