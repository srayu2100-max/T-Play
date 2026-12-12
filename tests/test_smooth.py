"""Smooth live streams (smooth.py): a station whose connection drops is heard without a gap."""

import http.server
import threading
import time
import urllib.request

from tplay import smooth

RATE = 16000          # bytes per second (128 kbit/s)


class Station:
    """A pretend internet radio: sends RATE bytes a second; drops every listener at `drop_at` and refuses new ones
    for `down_s` seconds."""

    def __init__(self, drop_at=3.0, down_s=3.0):
        self.started, self.drop_at, self.down_s, self.connections = time.time(), drop_at, down_s, 0
        station = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                now = time.time() - station.started
                if station.drop_at <= now < station.drop_at + station.down_s:
                    self.send_error(503)
                    return
                station.connections += 1
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("icy-br", "128")
                self.end_headers()
                n = 0
                try:
                    while True:
                        t = time.time() - station.started
                        if station.drop_at <= t < station.drop_at + station.down_s:
                            return                         # the internet drops
                        self.wfile.write(bytes([n % 251]) * (RATE // 10))
                        self.wfile.flush()
                        n += 1
                        time.sleep(0.1)
                except OSError:
                    return

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/stream" % self.httpd.server_address[1]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_only_plain_radio_links_are_buffered():
    assert smooth.can_buffer("https://radio.example/stream")
    assert not smooth.can_buffer("https://radio.example/live.m3u8")
    assert not smooth.can_buffer("udp://@:1234")


def test_a_drop_shorter_than_the_buffer_is_not_heard():
    station = Station(drop_at=7.0, down_s=3.0)
    server = smooth.SmoothServer()
    try:
        url = server.url(station.url, 5)
        opened = time.time()
        response = urllib.request.urlopen(url, timeout=30)       # waits until 5 seconds are in memory
        assert 4 <= time.time() - opened < 15
        got, longest_wait, start = 0, 0.0, time.time()
        while time.time() - start < 9:                           # play 9 seconds, through the 3-second drop
            want = int(RATE * (time.time() - start + 0.5)) - got  # a player reads about as fast as it plays
            if want > 0:
                before = time.time()
                chunk = response.read(min(want, 4096))
                longest_wait = max(longest_wait, time.time() - before)
                assert chunk, "the stream stopped"
                got += len(chunk)
            else:
                time.sleep(0.05)
        assert station.connections >= 2                          # it reconnected in the background
        assert longest_wait < 1.0                                # and the player never waited on the internet
        assert got >= RATE * 8.5
        info = server.info(station.url)
        assert info["state"] == "playing" and info["drops_hour"] >= 1 and info["seconds"] == 5
        response.close()
    finally:
        server.close()
        station.close()


def test_the_buffer_is_kept_in_memory_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    station = Station(drop_at=99, down_s=0)
    server = smooth.SmoothServer()
    try:
        response = urllib.request.urlopen(server.url(station.url, 5), timeout=30)
        assert response.read(1000)
        response.close()
        assert list(tmp_path.iterdir()) == []                    # nothing written to disk
    finally:
        server.close()
        station.close()


def test_tplay_plays_live_streams_through_the_buffer(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from test_netcontrol import make_window
    from tplay.playlist import Track
    monkeypatch.delenv("TPLAY_NO_SMOOTH", raising=False)
    station = Station(drop_at=99, down_s=0)
    win = make_window(tmp_path, "Lobby")
    try:
        assert win.settings["stream_buffer_s"] == 30                        # on by default
        win.settings["stream_buffer_s"] = 15
        win.queue = [Track(station.url, "Lobby radio", "")]
        win.play_index(0)
        assert win.player.played[-1].startswith("http://127.0.0.1:") and win.player.played[-1].endswith("/15/live")
        status = win.talio_status()["smooth"]
        assert status["on"] and status["seconds"] == 15 and status["playing"]
        win.settings["stream_buffer_s"] = 0                                   # off: the station itself
        win.play_index(0)
        assert win.player.played[-1] == station.url
    finally:
        win.quitting = True
        win.control.close()
        win.close()
        station.close()


# ---- Shoutcast v1 ("ICY 200 OK"), non-audio answers, the direct fallback -------------------------------------------

import socket


class RawStation:
    """A station that writes the whole answer itself, so it can start with "ICY 200 OK" or send a login page first.
    answers: a list of (status line + headers as bytes, sends audio); the last one repeats."""

    def __init__(self, answers):
        self.answers, self.connections = answers, 0
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.running = True
        self.url = "http://127.0.0.1:%d/stream" % self.sock.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.answer, args=(conn,), daemon=True).start()

    def answer(self, conn):
        with conn:
            self.connections += 1
            index = min(self.connections, len(self.answers)) - 1
            head, audio = self.answers[index]
            try:
                conn.settimeout(5)
                conn.recv(4096)
                conn.sendall(head)
                while audio and self.running:
                    conn.sendall(b"\x42" * (RATE // 10))
                    time.sleep(0.1)
            except OSError:
                pass

    def close(self):
        self.running = False
        self.sock.close()


ICY = b"ICY 200 OK\r\nContent-Type: audio/mpeg\r\nicy-br: 128\r\n\r\n"
LOGIN_PAGE = b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<html>Please log in to the hotel Wi-Fi</html>"


def test_icy_status_line_station_plays():
    station = RawStation([(ICY, True)])
    server = smooth.SmoothServer()
    try:
        response = urllib.request.urlopen(server.url(station.url, 5), timeout=30)
        assert response.status == 200
        data = response.read(RATE)
        assert data and set(data) == {0x42}
        response.close()
        assert server.info(station.url)["state"] == "playing"
    finally:
        server.close()
        station.close()


def test_feed_recovers_after_a_non_audio_answer():
    station = RawStation([(LOGIN_PAGE, False), (ICY, True)])
    server = smooth.SmoothServer()
    try:
        started = time.time()
        response = urllib.request.urlopen(server.url(station.url, 5), timeout=40)
        assert response.status == 200 and response.read(1000)
        assert time.time() - started < 30
        assert station.connections >= 2
        response.close()
    finally:
        server.close()
        station.close()


def test_a_feed_whose_thread_ended_is_replaced(monkeypatch):
    monkeypatch.setattr(smooth, "MAX_NON_AUDIO", 2)
    station = RawStation([(LOGIN_PAGE, False)])
    feed = smooth.Feed(station.url, 5)
    try:
        deadline = time.time() + 15
        while not feed.stop.is_set() and time.time() < deadline:
            time.sleep(0.1)
        assert feed.stop.is_set() and feed.state == "unsupported"
        assert "not audio" in feed.last_error
    finally:
        station.close()
    server = smooth.SmoothServer()
    try:
        server.feeds[station.url] = feed                  # the dead feed is in the table...
        assert server.feed(station.url, 5) is not feed    # ...and the next listener gets a new one
    finally:
        server.close()


def test_feed_keeps_last_error():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()                                           # nothing listens here
    feed = smooth.Feed("http://127.0.0.1:%d/x" % port, 5)
    try:
        deadline = time.time() + 3
        while not feed.info()["error"] and time.time() < deadline:
            time.sleep(0.05)
        assert feed.info()["error"]
    finally:
        feed.stop.set()


def test_after_two_failures_the_station_plays_directly(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from test_netcontrol import make_window
    from tplay.playlist import Track
    monkeypatch.delenv("TPLAY_NO_SMOOTH", raising=False)
    win = make_window(tmp_path, "Lobby")
    link = "http://127.0.0.1:9/stream"
    try:
        win.queue = [Track(link, "Lobby radio", "")]
        for _ in range(2):
            win.play_index(0)
            assert win.player.played[-1].startswith("http://127.0.0.1:") and win.player.played[-1].endswith("/30/live")
            win.player.state = "failed"                     # the smooth server answered 503
            win.tick()
        win.play_index(0)
        assert win.player.played[-1] == link               # the third time the player gets the station itself
    finally:
        win.quitting = True
        win.control.close()
        win.close()
