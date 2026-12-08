"""Offline backup of live streams: recorded, locked to this computer, played when the internet drops."""

import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import streambackup as sb
from tplay.playlist import Track

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_a_piece_plays_only_on_this_computer(tmp_path, monkeypatch):
    key = sb.computer_key(str(tmp_path))
    sealed = sb.seal(key, {"mime": "audio/mpeg", "station": "Lobby radio"}, b"\xff\xfb" * 5000)
    assert b"\xff\xfb\xff\xfb" not in sealed and b"Lobby radio" not in sealed     # nothing readable in the file
    header, audio = sb.unseal(key, sealed)
    assert header["station"] == "Lobby radio" and audio == b"\xff\xfb" * 5000
    broken = bytearray(sealed)
    broken[100] ^= 1
    assert sb.unseal(key, bytes(broken)) is None                                  # changed: refused
    monkeypatch.setattr(sb, "_machine_id", lambda: b"another computer")
    assert sb.unseal(sb.computer_key(str(tmp_path)), sealed) is None             # copied elsewhere: refused


def test_old_pieces_are_deleted(tmp_path):
    url = "http://radio.example/stream"
    folder = sb.stream_folder(str(tmp_path), url)
    os.makedirs(folder)
    now = 1_800_000_000
    for age_h in (1, 9, 11, 30):
        open(os.path.join(folder, "%d.tpb" % (now - age_h * 3600)), "wb").close()
    sb.prune(str(tmp_path), 10, now=now)
    assert len(sb.pieces(str(tmp_path), url)) == 2


def test_only_plain_radio_links_are_recorded():
    assert sb.can_record("https://radio.example/stream") and sb.can_record("http://1.2.3.4:8000/live.mp3")
    assert not sb.can_record("https://radio.example/live.m3u8") and not sb.can_record("udp://@:1234")


class FakeRadio:
    """An Icecast-style station: audio bytes with the song title every METAINT bytes."""
    METAINT = 1000

    def __init__(self):
        fake = self
        self.up = True

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if not fake.up:
                    self.send_response(503)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("icy-name", "Lobby radio")
                self.send_header("icy-metaint", str(fake.METAINT))
                self.end_headers()
                meta = b"StreamTitle='Glass Harbour';"
                meta += b"\0" * (-len(meta) % 16)
                try:
                    while fake.up:
                        self.wfile.write(b"A" * fake.METAINT + bytes([len(meta) // 16]) + meta)
                        time.sleep(0.01)
                except OSError:
                    pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/stream" % self.server.server_address[1]

    def close(self):
        self.up = False
        self.server.shutdown()
        self.server.server_close()


def wait(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if check():
            return True
        time.sleep(0.02)
    return False


def test_the_recorder_saves_locked_pieces_without_the_song_titles_in_the_sound(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(sb, "SEGMENT_S", 1)
    radio = FakeRadio()
    rec = sb.Recorder(str(tmp_path))
    try:
        rec.record(radio.url, keep_hours=10)
        assert wait(lambda: len(sb.pieces(str(tmp_path), radio.url)) >= 2)
        assert rec.state == "recording" and rec.station == "Lobby radio"
        path = sb.pieces(str(tmp_path), radio.url)[0][1]
        header, audio = sb.unseal(sb.computer_key(str(tmp_path)), open(path, "rb").read())
        assert set(audio) == {ord("A")}                       # the title blocks are taken out of the sound
        assert header["station"] == "Lobby radio" and header["songs"][0][1] == "Glass Harbour"
        assert header["mime"] == "audio/mpeg"
    finally:
        rec.stop()
        radio.close()


def test_no_internet_plays_the_backup_then_goes_back_live(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        url = "http://radio.example/stream"
        win.settings.update({"stream_backup_on": True})
        base = win.backup_folder()
        key = sb.computer_key(base)
        folder = sb.stream_folder(base, url)
        os.makedirs(folder, exist_ok=True)
        start = int(time.time()) - 600
        for i in range(2):
            with open(os.path.join(folder, "%d.tpb" % (start + i * 300)), "wb") as f:
                f.write(sb.seal(key, {"mime": "audio/mpeg", "station": "Lobby radio"}, b"piece%d" % i))
        win.queue, win.current = [Track(url, "Lobby radio")], 0
        win.play_index(0)
        win.recorder.stop()
        win.recorder.state = "offline"                    # the stream does not answer any more
        win.retry_stream()
        assert win.on_backup and len(win.queue) == 2 and "Offline backup" in win.queue[0].title
        assert win.player.data == b"piece0"               # played from memory, never as a readable file
        assert win.control_status()["kind"] == "backup"
        win.save_queue()
        assert win.settings["queue"][0]["source"] == url  # the saved queue stays the live stream
        win.next_track(auto=True)
        assert win.player.data == b"piece1"
        win.next_track(auto=True)
        assert win.player.data == b"piece0"               # the backup repeats until the internet is back
        win.recorder.changed.emit("recording")            # the stream answers again
        assert not win.on_backup and win.queue[0].source == url and win.player.played[-1] == url
    finally:
        win.recorder.stop()
        win.quitting = True
        win.control.close()
        win.close()


def test_switched_off_means_no_recording_and_no_backup(qapp, tmp_path):
    win = make_window(tmp_path, "Spa")
    try:
        win.queue, win.current = [Track("http://radio.example/stream", "Spa radio")], 0
        win.play_index(0)
        assert win.recorder.url == ""                     # off by default: the licence must allow it
        win.recorder.state = "offline"
        win.retry_stream()
        assert not win.on_backup
    finally:
        win.recorder.stop()
        win.quitting = True
        win.control.close()
        win.close()
