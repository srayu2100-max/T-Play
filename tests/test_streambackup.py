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
        with open(path, "rb") as f:
            header, audio = sb.unseal(sb.computer_key(str(tmp_path)), f.read())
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


# ---- delay mode -----------------------------------------------------------------------------------------------

def make_pieces(base, url, starts, now=None):
    key = sb.computer_key(base)
    folder = sb.stream_folder(base, url)
    os.makedirs(folder, exist_ok=True)
    for start in starts:
        with open(os.path.join(folder, "%d.tpb" % start), "wb") as f:
            f.write(sb.seal(key, {"mime": "audio/mpeg", "seconds": 60, "start": start}, b"%d|" % start * 50))
    return folder


def test_delay_mode_plays_in_order_then_replays_then_returns_to_live():
    now = 1_800_000_000
    found = [(now - 60 * m, "p%d" % m) for m in (5, 4, 3, 2, 1)]
    assert sb.DelayServer.start_piece(found, 3, now) == 2                      # the minute 3 minutes ago
    i, mark, replay = sb.DelayServer.next_piece(found, now - 180, now - 180, False, 3, now)
    assert found[i][0] == now - 120 and not replay                              # in order
    i, mark, replay = sb.DelayServer.next_piece(found, now - 60, now - 60, False, 3, now)
    assert i == 0 and replay and mark == now - 60                               # newest reached: replay from the oldest
    i, mark, replay = sb.DelayServer.next_piece(found, now - 300, now - 60, True, 3, now)
    assert found[i][0] == now - 240 and replay                                  # replaying in order
    found.append((now, "p0"))                                                   # the internet is back
    i, mark, replay = sb.DelayServer.next_piece(found, now - 240, now - 60, True, 3, now)
    assert not replay and found[i][0] == now - 180                              # back to 3 minutes behind


def test_the_delay_server_streams_the_recording_from_minutes_ago(tmp_path, monkeypatch):
    import urllib.request
    monkeypatch.setattr(sb.DelayServer, "LEAD_S", 10_000)         # don't wait for real time in a test
    url = "https://radio.example/stream"
    now = int(time.time())
    make_pieces(str(tmp_path), url, [now - 60 * m for m in (5, 4, 3, 2, 1)])
    server = sb.DelayServer(str(tmp_path))
    try:
        local = server.url(url, 3)
        assert local.startswith("http://127.0.0.1:") and local.endswith("/live.mp3")
        with urllib.request.urlopen(local, timeout=10) as response:
            assert response.headers["Content-Type"] == "audio/mpeg"
            body = response.read(200 * 3 + 50)
        starts = [int(x) for x in body.decode().split("|") if x]
        assert starts[0] == now - 180 and now - 120 in starts                 # 3 minutes behind, then on in order
        with pytest.raises(Exception):
            urllib.request.urlopen(local.replace(server.token, "wrong"), timeout=5)   # only T-Play's own key
    finally:
        server.close()


def test_with_delay_mode_the_stream_plays_from_the_recording(qapp, tmp_path):
    win = make_window(tmp_path, "Bar")
    try:
        url = "http://radio.example/stream"
        win.settings.update({"stream_backup_on": True, "stream_delay_on": True, "stream_delay_minutes": 3})
        now = int(time.time())
        make_pieces(win.backup_folder(), url, [now - 60 * m for m in (5, 4, 3, 2, 1)])
        win.queue, win.current = [Track(url, "Bar radio")], 0
        win.play_index(0)
        assert win.on_delay and win.player.played[-1].startswith("http://127.0.0.1:")
        assert win.talio_status()["delay"] == {"on": True, "playing": True, "minutes": 3, "target": 3}
        win.retry_stream()                                      # if our own delayed stream ever stops
        assert not win.on_delay and win.player.played[-1] == url
        win.delay_off_until = 0
        win.check_delay()                                       # half a minute later: back to delay mode
        assert win.on_delay
    finally:
        win.recorder.stop()
        if win.delay_server:
            win.delay_server.close()
        win.quitting = True
        win.control.close()
        win.close()


def test_without_enough_recording_the_stream_plays_directly(qapp, tmp_path):
    win = make_window(tmp_path, "Gym")
    try:
        url = "http://radio.example/stream"
        win.settings.update({"stream_backup_on": True, "stream_delay_on": True, "stream_delay_minutes": 5})
        now = int(time.time())
        make_pieces(win.backup_folder(), url, [now - 60])        # only 1 minute recorded yet
        win.queue, win.current = [Track(url, "Gym radio")], 0
        win.play_index(0)
        assert not win.on_delay and win.player.played[-1] == url
    finally:
        win.recorder.stop()
        win.quitting = True
        win.control.close()
        win.close()


def test_an_hour_behind_covers_an_hour_without_internet():
    now = 1_800_000_000
    found = [(now - 60 * m, "p%d" % m) for m in range(75, 0, -1)]              # 75 minutes recorded
    i = sb.DelayServer.start_piece(found, 60, now)
    assert found[i][0] == now - 3600                                            # starts an hour back
    from tplay.talio import clean_config
    assert clean_config({"stream_delay_minutes": 60}) == {"stream_delay_minutes": 60}
    assert clean_config({"stream_delay_minutes": 121}) == {}


# ---- recording status and stream quality ---------------------------------------------------------------------

def test_quality_picks_the_link_and_auto_steps_down_when_the_internet_keeps_dropping(qapp, tmp_path):
    win = make_window(tmp_path, "Pool")
    try:
        url, low = "http://radio.example/128", "http://radio.example/64"
        win.settings.update({"stream_backup_on": True, "stream_low_links": {url: low}})
        assert win.stream_link(url) == url                                   # Best by default
        win.settings["stream_quality"] = "low"
        assert win.stream_link(url) == low
        assert win.stream_link("http://other.example/s") == "http://other.example/s"   # no low link: its own
        win.settings["stream_quality"] = "auto"
        assert win.stream_link(url) == url
        win.queue, win.current = [Track(url, "Pool radio")], 0
        win.play_index(0)
        assert win.player.played[-1] == url and win.recorder.link == url
        win.recorder.drops = [time.time() - 30 * i for i in range(3)]       # 3 drops in 10 minutes
        win.check_quality()
        assert win.stream_link(url) == low and win.recorder.link == low and win.player.played[-1] == low
        assert win.recorder.url == url              # its minutes still go with the stream, so delay mode carries on
        assert win.talio_status()["backup"]["low_data"] is True
    finally:
        win.recorder.stop()
        win.quitting = True
        win.control.close()
        win.close()


def test_the_recording_status_says_what_happens(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        url = "http://radio.example/stream"
        win.settings.update({"stream_backup_on": True, "stream_delay_on": True, "stream_delay_minutes": 60})
        now = int(time.time())
        make_pieces(win.backup_folder(), url, [now - 60 * m for m in (3, 2, 1)])
        win.queue, win.current = [Track(url, "Lobby radio")], 0
        win.play_index(0)                                         # 3 of 60 minutes: plays live meanwhile
        win.recorder.state, win.recorder.kbps = "recording", 128
        assert win.recording_line() == "Live · recording 128 kbit/s · 3 of 60 min ready for delay mode"
        win.recorder.drops = [time.time() - 100]
        win.recorder.state = "offline"
        assert win.recording_line() == "Internet down: reconnecting · 3 min recorded, 1 drops in the last hour"
        assert win.talio_status()["recording_line"].startswith("Internet down")
    finally:
        win.recorder.stop()
        win.quitting = True
        win.control.close()
        win.close()


def test_talio_can_set_the_quality_but_only_with_real_links():
    from tplay.talio import clean_config
    assert clean_config({"stream_quality": "auto"}) == {"stream_quality": "auto"}
    assert clean_config({"stream_quality": "ultra"}) == {}
    cleaned = clean_config({"stream_low_links": {"http://a/128": " http://a/64 ", "http://b": "file:///etc/x"}})
    assert cleaned == {"stream_low_links": {"http://a/128": "http://a/64"}}


def test_a_60_minute_delay_starts_after_minutes_not_an_hour(qapp, tmp_path):
    """Owner, 8 Dec 2026: "delay mode at 60 minutes, I want it efficient": with 7 minutes recorded it already plays
    6 minutes behind (and grows with every drop), instead of playing live for the first hour."""
    win = make_window(tmp_path, "Bar")
    try:
        url = "http://radio.example/stream"
        win.settings.update({"stream_backup_on": True, "stream_delay_on": True, "stream_delay_minutes": 60})
        now = int(time.time())
        make_pieces(win.backup_folder(), url, [now - 60 * m for m in range(7, 0, -1)])
        assert win.delay_minutes_now(url) == 6
        win.queue, win.current = [Track(url, "Bar radio")], 0
        win.play_index(0)
        assert win.on_delay and win.player.played[-1].endswith("/6/live.mp3")
        assert win.talio_status()["delay"]["minutes"] == 6 and win.talio_status()["delay"]["target"] == 60
        assert "6 min behind" in win.recording_line()
        win.player.played.clear()
        make_pieces(win.backup_folder(), url, [now - 60 * m for m in (3, 2)])   # too little after a long gap
        import shutil
        shutil.rmtree(os.path.join(win.backup_folder()), ignore_errors=True)
        make_pieces(win.backup_folder(), url, [now - 60 * m for m in (3, 2, 1)])
        assert win.delay_minutes_now(url) == 2 and not win.delay_ready(url)    # under 5 minutes: not yet
    finally:
        win.recorder.stop()
        if win.delay_server:
            win.delay_server.close()
        win.quitting = True
        win.control.close()
        win.close()


def test_the_recorder_records_an_icy_status_line_station(qapp, tmp_path, monkeypatch):
    from test_smooth import ICY, RawStation
    monkeypatch.setattr(sb, "SEGMENT_S", 1)
    station = RawStation([(ICY, True)])
    rec = sb.Recorder(str(tmp_path))
    try:
        rec.record(station.url, keep_hours=10)
        assert wait(lambda: len(sb.pieces(str(tmp_path), station.url)) >= 1)
        assert rec.state == "recording"
    finally:
        rec.stop()
        station.close()


def test_the_recorder_retries_after_a_login_page_and_keeps_the_reason(qapp, tmp_path, monkeypatch):
    from test_smooth import ICY, LOGIN_PAGE, RawStation
    monkeypatch.setattr(sb, "SEGMENT_S", 1)
    station = RawStation([(LOGIN_PAGE, False), (ICY, True)])
    rec = sb.Recorder(str(tmp_path))
    try:
        rec.record(station.url, keep_hours=10)
        assert wait(lambda: rec.state == "recording", 20)
        assert station.connections >= 2
    finally:
        rec.stop()
        station.close()


def make_foreign_pieces(base, url, starts, monkeypatch):
    """Pieces sealed with another key than this computer's now (a renamed PC, another network adapter)."""
    with monkeypatch.context() as m:
        m.setattr(sb, "_machine_id", lambda: b"the same PC before it was renamed")
        return make_pieces(base, url, starts)


def test_delay_server_gives_up_on_unreadable_pieces(tmp_path, monkeypatch):
    import urllib.error
    import urllib.request
    url = "https://radio.example/stream"
    now = int(time.time())
    make_foreign_pieces(str(tmp_path), url, [now - 60 * m for m in (5, 4, 3, 2, 1)], monkeypatch)
    server = sb.DelayServer(str(tmp_path))
    try:
        cpu, wall = time.process_time(), time.time()
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(server.url(url, 3), timeout=5)
        assert caught.value.code == 404
        assert time.time() - wall < 2 and time.process_time() - cpu < 0.5
    finally:
        server.close()


def test_delay_server_stops_when_pieces_become_unreadable_while_playing(tmp_path, monkeypatch):
    import urllib.request
    monkeypatch.setattr(sb.DelayServer, "LEAD_S", 10_000)
    url = "https://radio.example/stream"
    now = int(time.time())
    folder = make_pieces(str(tmp_path), url, [now - 60 * m for m in (3, 2, 1)])
    server = sb.DelayServer(str(tmp_path))
    try:
        response = urllib.request.urlopen(server.url(url, 3), timeout=10)
        assert response.read(10)
        for name in os.listdir(folder):                                   # every piece is damaged
            with open(os.path.join(folder, name), "r+b") as f:
                f.seek(60)
                f.write(b"\0\0\0\0")
        cpu = time.process_time()
        end = time.time() + 6
        while response.read(65536) and time.time() < end:                 # read until the server hangs up
            pass
        assert time.time() < end and time.process_time() - cpu < 1.5
        response.close()
    finally:
        server.close()


def test_delay_not_ready_when_pieces_unreadable(qapp, tmp_path, monkeypatch):
    win = make_window(tmp_path, "Bar")
    try:
        url = "https://radio.example/stream"
        win.settings["stream_backup_on"] = win.settings["stream_delay_on"] = True
        win.settings["stream_delay_minutes"] = 3
        now = int(time.time())
        starts = [now - 60 * m for m in range(8, 0, -1)]
        make_pieces(win.backup_folder(), url, starts)
        assert win.delay_ready(url)                                       # readable: ready
        for start, path in sb.pieces(win.backup_folder(), url):
            os.remove(path)
        make_foreign_pieces(win.backup_folder(), url, starts, monkeypatch)
        assert not win.delay_ready(url)
        assert sb.pieces(win.backup_folder(), url) == []                  # the unusable pieces were cleared
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_computer_key_stable(tmp_path, monkeypatch):
    import uuid
    monkeypatch.setattr(uuid, "getnode", lambda: 1)
    first = sb.computer_key(str(tmp_path))
    monkeypatch.setattr(uuid, "getnode", lambda: 2)
    monkeypatch.setattr("platform.node", lambda: "another-name")
    assert sb.computer_key(str(tmp_path)) == first


def test_key_change_clears_old_pieces_once(tmp_path, monkeypatch):
    url = "https://radio.example/stream"
    now = int(time.time())
    base = str(tmp_path)
    sb.ensure_key_id(base)                                                  # the key in use first
    make_foreign_pieces(base, url, [now - 60 * m for m in range(10, 5, -1)], monkeypatch)     # old key (A)
    sb.ensure_key_id(base)                                                  # nothing to clear: same key
    sb.usable_pieces(base, url)
    assert sb.ensure_key_id(base) is False
    make_pieces(base, url, [now - 60 * m for m in range(5, 0, -1)])         # this key (B)
    with monkeypatch.context() as m:
        m.setattr(sb, "_machine_id", lambda: b"after the rename")
        sb.ensure_key_id(base)                                              # B -> C: the key changed
        assert sb.pieces(base, url) == []                                  # every piece was made with A or B
        make_pieces(base, url, [now - 60, now])
        assert sb.ensure_key_id(base) is False                              # once only
        assert len(sb.pieces(base, url)) == 2


def test_delay_minutes_ignore_unreadable(qapp, tmp_path, monkeypatch):
    win = make_window(tmp_path, "Bar")
    try:
        url = "https://radio.example/stream"
        win.settings["stream_delay_minutes"] = 20
        now = int(time.time())
        make_foreign_pieces(win.backup_folder(), url, [now - 60 * m for m in range(20, 5, -1)], monkeypatch)
        make_pieces(win.backup_folder(), url, [now - 60 * m for m in range(5, 0, -1)])
        assert win.delay_minutes_now(url) <= 4
        assert len(sb.pieces(win.backup_folder(), url)) == 5               # the old ones were deleted
    finally:
        win.quitting = True
        win.control.close()
        win.close()
