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
