"""Window logic, run without a screen and with a stand-in player."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay.settings import Settings
from tplay.ui import MainWindow, SettingsDialog


class FakePlayer:
    available = True
    error = ""

    def __init__(self):
        self.played = []
        self.state = "playing"

    held = False

    def set_emergency_hold(self, on):
        self.held = bool(on)
        if on:
            self.state = "stopped"

    def play(self, source, fade_ms=0, gain=1.0, data=None):
        if self.held:
            return False
        self.played.append(source)
        self.data = data
        self.fades = getattr(self, "fades", []) + [fade_ms]
        self.gains = getattr(self, "gains", []) + [gain]
        self.state = "playing"
        return True

    def set_gain(self, gain): self.gains = getattr(self, "gains", []) + [gain]
    def fading(self): return False

    def announce(self, source, duck_percent=20):
        if self.held:
            return False
        self.announced = getattr(self, "announced", []) + [(source, duck_percent)]
        return True

    def announcing(self): return False

    def is_playing(self): return self.state == "playing"
    def ended(self): return self.state == "ended"
    def failed(self): return self.state == "failed"
    def pause(self): self.state = "paused"
    def resume(self):
        if self.held:
            return False
        self.state = "playing"
    def stop(self): self.state = "stopped"
    def position(self): return 0.25
    def set_position(self, fraction): pass
    def time_ms(self): return 61000
    def length_ms(self): return 244000
    def meta(self): return dict(self.tags)
    def buffer_percent(self): return 100
    def set_output(self, device_id): self.output = device_id; return device_id in ("", "usb1")
    def error_text(self): return "Could not connect" if self.state == "failed" else ""
    tags = {}
    def set_volume(self, percent): self.volume = percent
    def set_rate(self, rate): pass


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, tmp_path):
    for name in ("a.mp3", "b.mp3", "c.mp3"):
        (tmp_path / name).write_bytes(b"x")
    settings = Settings(str(tmp_path / "config"))
    settings["autoplay_on_start"] = False
    settings["queue"] = [{"source": str(tmp_path / n)} for n in ("a.mp3", "b.mp3", "c.mp3")]
    win = MainWindow(settings, FakePlayer())
    win.first_update_check.stop()
    yield win
    win.timer.stop()
    win.quitting = True
    win.close()


def test_queue_shows_and_plays(window):
    assert window.table.rowCount() == 3
    assert window.table.item(0, 4).text() == "Local file"
    window.play_index(1)
    assert window.player.played[-1].endswith("b.mp3")
    assert window.now_title.text() == "b" and window.play_button.accessibleName() == "Pause"
    window.tick()
    assert window.time_label.text() == "1:01" and window.length_label.text() == "4:04"


def test_song_end_moves_on_and_repeats(window):
    window.play_index(2)
    window.player.state = "ended"
    window.tick()
    assert window.current == 0                    # repeat is on by default
    window.settings["repeat"] = False
    window.play_index(2)
    window.player.state = "ended"
    window.tick()
    assert window.active is False and window.play_button.accessibleName() == "Play"


def test_failed_songs_fall_back_to_folder(window, tmp_path):
    fallback = tmp_path / "fallback"
    fallback.mkdir()
    (fallback / "safe.mp3").write_bytes(b"x")
    window.settings["fallback_folder"] = str(fallback)
    window.play_index(0)
    for _ in range(3):
        window.player.state = "failed"
        window.tick()
    assert window.on_fallback and [t.title for t in window.queue] == ["safe"]
    assert window.player.played[-1].endswith("safe.mp3")


def test_pause_widget_and_queue_saved(window):
    window.play_index(0)
    window.toggle_play()
    assert window.player.state == "paused" and window.play_button.accessibleName() == "Play"
    window.toggle_widget()
    assert window.widget.title.text() == "a" and window.widget.play.accessibleName() == "Play"
    window.toggle_widget()
    assert window.widget is None
    assert Settings(window.settings.directory)["queue"][0]["title"] == "a"


def test_tags_fill_in_title_artist_and_artwork(window, tmp_path):
    from PySide6 import QtGui
    image = QtGui.QImage(10, 10, QtGui.QImage.Format_RGB32)
    image.fill(0xFF8A1F)
    window.play_index(0)
    window.player.tags = {"title": "a.mp3"}            # a file name is not a real title
    window.tick()
    assert window.queue[0].title == "a"
    window.player.tags = {"title": "Real Title", "artist": "Real Artist", "album": "Real Album",
                          "image": image}
    window.tick()
    track = window.queue[0]
    assert (track.title, track.artist, track.album) == ("Real Title", "Real Artist", "Real Album")
    assert window.table.item(0, 1).text() == "Real Title" and window.artwork == image.cacheKey()
    window.play_index(1)
    assert window.artwork == 0 and window.art_image is None


def test_closing_window_keeps_playing_when_tray_exists(window):
    window.play_index(0)
    window.tray = type("Tray", (), {"hide": lambda self: None})()
    window.close()
    assert window.player.state == "playing"
    window.quitting = True
    window.close()
    assert window.player.state == "stopped"
    window.tray = None


def test_settings_dialog_saves(window):
    dialog = SettingsDialog(window.settings, window)
    dialog.ahead.setValue(7)
    dialog.shuffle.setChecked(True)
    dialog.accept()
    saved = Settings(window.settings.directory)
    assert saved["download_ahead"] == 7 and saved["shuffle"] is True and saved["start_at_login"] is False


def test_built_in_player_reads_and_finishes_a_real_file(app, tmp_path):
    """The real player (no stand-in) opens a sound file, reads its length and reaches the end."""
    import math
    import struct
    import wave

    from PySide6 import QtCore

    from tplay.player import Player

    path = tmp_path / "tone.wav"
    with wave.open(str(path), "wb") as tone:
        tone.setnchannels(1)
        tone.setsampwidth(2)
        tone.setframerate(8000)
        tone.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 5))) for i in range(8000)))
    player = Player()
    assert player.available, player.error
    assert player.play(str(path))
    clock = QtCore.QElapsedTimer()
    clock.start()
    while not player.ended() and clock.elapsed() < 10000:
        app.processEvents()
    assert player.ended() and not player.failed() and player.length_ms() == 1000

    player.play(str(tmp_path / "missing.mp3"))
    clock.restart()
    while not player.failed() and clock.elapsed() < 5000:
        app.processEvents()
    assert player.failed()


@pytest.fixture
def radio(app, tmp_path):
    settings = Settings(str(tmp_path / "config"))
    settings["autoplay_on_start"] = False
    settings["queue"] = [{"source": "https://muxu.test/proxy/rpvspa?mp=/stream"},
                         {"source": "https://muxu.test/proxy/rpvpoo?mp=/stream"}]
    win = MainWindow(settings, FakePlayer())
    win.info_timer.stop()
    win.request_stream_info = lambda: None   # no real network lookups in tests
    yield win
    win.timer.stop()
    win.retry_timer.stop()
    win.quitting = True
    win.close()


def test_dropped_stream_reconnects_to_the_same_stream(radio):
    radio.play_index(0)
    assert radio.table.item(0, 4).text() == "Live stream"
    for expected_delay in (3, 6, 12):
        radio.player.state = "failed"
        radio.tick()
        assert radio.retry_timer.isActive() and radio.retry_timer.interval() == expected_delay * 1000
        assert "Reconnecting in %d s" % expected_delay in radio.buffer_label.text()
        radio.retry_timer.timeout.emit()                 # the wait is over
        assert radio.current == 0 and radio.player.played[-1].endswith("rpvspa?mp=/stream")
    radio.player.state = "ended"                          # the server closed the stream
    radio.tick()
    assert radio.retry_timer.isActive() and radio.current == 0


def test_pressing_play_while_reconnecting_stops_trying(radio):
    radio.play_index(0)
    radio.player.state = "failed"
    radio.tick()
    radio.toggle_play()
    assert not radio.retry_timer.isActive() and not radio.active


def test_station_name_and_song_are_shown(radio):
    radio.play_index(0)
    radio.on_stream_info("https://muxu.test/proxy/rpvspa?mp=/stream",
                         {"station": "La Résidence Phou Vao Luang Prabang - Spa", "song": "Ariel Kalma - Saxanza"})
    assert radio.queue[0].title == "La Résidence Phou Vao Luang Prabang - Spa"
    assert radio.now_title.text() == "La Résidence Phou Vao Luang Prabang - Spa"
    assert radio.now_artist.text() == "Now: Ariel Kalma - Saxanza"
    radio.on_stream_info("https://muxu.test/proxy/rpvpoo?mp=/stream", {"station": "Lobby"})  # not playing: ignored
    assert radio.queue[1].title == "rpvpoo"
    radio.play_index(1)
    assert radio.now_artist.text() == ""                  # old song is not shown for the new stream


def test_real_player_reconnects_to_the_same_link(app, tmp_path):
    """A stream that was down, or that ended, plays again when the same link is opened again."""
    import functools
    import http.server
    import math
    import struct
    import threading
    import wave

    from PySide6 import QtCore

    from tplay.player import Player

    web = tmp_path / "web"
    web.mkdir()
    with wave.open(str(web / "s.wav"), "wb") as tone:
        tone.setnchannels(1)
        tone.setsampwidth(2)
        tone.setframerate(8000)
        tone.writeframes(b"".join(struct.pack("<h", int(4000 * math.sin(i / 5))) for i in range(8000)))

    up = threading.Event()   # while not set, the "stream server" answers 503 Service Unavailable

    class Server(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            if not up.is_set():
                self.send_error(503)
                return
            super().do_GET()

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Server, directory=str(web)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/s.wav" % httpd.server_address[1]

    def wait(cond, ms):
        clock = QtCore.QElapsedTimer()
        clock.start()
        while not cond() and clock.elapsed() < ms:
            app.processEvents()

    player = Player()
    player.set_volume(0)
    try:
        player.play(url)                          # the server is down
        wait(player.failed, 20000)
        assert player.failed()

        up.set()
        player.stop()
        player.play(url)                          # the server is back: same link
        wait(lambda: player.failed() or player.ended(), 20000)
        assert player.ended() and not player.failed()

        player.play(url)                          # it ended: same link again
        wait(lambda: player.failed() or player.time_ms() > 300, 20000)
        assert not player.failed() and player.time_ms() > 300
    finally:
        player.stop()
        httpd.shutdown()


def test_second_copy_shows_the_first_instead_of_starting(app, tmp_path):
    from tplay.__main__ import single_instance
    first = single_instance(str(tmp_path))
    assert first is not None
    shown = []
    first.newConnection.connect(lambda: shown.append(first.nextPendingConnection()))
    assert single_instance(str(tmp_path)) is None          # a second copy steps aside
    for _ in range(50):
        app.processEvents()
        if shown:
            break
    assert shown
    first.close()
    assert single_instance(str(tmp_path / "other")) is not None   # other settings folder: allowed


def test_design_parts_work(window):
    # Search filters the song table.
    window.search_edit.setText("b")
    assert [window.table.isRowHidden(r) for r in range(3)] == [True, False, True]
    window.search_edit.clear()
    assert not any(window.table.isRowHidden(r) for r in range(3))
    # Footer shuffle / repeat buttons and the Now playing ones stay in step with settings.
    window.shuffle_button.setChecked(True)
    assert window.settings["shuffle"] and window.np_shuffle.isChecked()
    window.np_repeat.setChecked(False)
    assert not window.settings["repeat"] and not window.repeat_button.isChecked()
    # Both play buttons and the volume sliders follow each other.
    window.play_index(0)
    assert window.np_play.accessibleName() == "Pause"
    window.np_volume.setValue(33)
    assert window.volume.value() == 33 and window.settings["volume"] == 33
    # Now playing view hides the control bar; back to the library shows it again.
    window.show()
    window.show_now_playing()
    assert window.views.currentIndex() == 1 and window.footer.isHidden()
    window.show_library()
    assert not window.footer.isHidden()
    window.hide()
    # Song length is learned while it plays and shown in the TIME column.
    window.tick()
    assert window.queue[0].duration_ms == 244000 and window.table.item(0, 5).text() == "4:04"


def test_saved_playlists(window):
    window.save_playlist("Lobby")
    assert "Lobby" in window.settings["playlists"] and window.playlist_box.count() == 1
    window.clear_queue()
    window.load_playlist("Lobby")
    assert [t.title for t in window.queue] == ["a", "b", "c"]
    window.delete_playlist("Lobby")
    assert window.playlist_box.count() == 0 and "Lobby" not in Settings(window.settings.directory)["playlists"]


def test_albums_and_artists(window):
    window.queue[0].album, window.queue[1].album = "Afterglow", "Afterglow"
    window.queue[2].artist = "Sela Marsh"
    window.show_page(window.PAGE_ALBUMS)
    assert window.album_table.rowCount() == 1 and window.album_table.item(0, 1).text() == "2"
    window.open_group("Sela Marsh")
    assert window.pages.currentIndex() == window.PAGE_SONGS
    assert [window.table.isRowHidden(r) for r in range(3)] == [True, True, False]


def test_about_and_settings_dialogs_open(window):
    from tplay.ui import AboutDialog
    about = AboutDialog(window)
    texts = " ".join(w.text() for w in about.findChildren(QtWidgets.QLabel))
    assert "Aitthiphol Kamolsatian" in texts and "mailto:srayu2100@gmail.com" in texts and "as is" in texts
    about.close()


def test_remove_songs_and_links_from_the_queue(window):
    window.play_index(1)                                   # playing b
    window.remove_tracks([0])                              # remove a song before it
    assert [t.title for t in window.queue] == ["b", "c"] and window.current == 0
    assert window.player.played[-1].endswith("b.mp3")      # b keeps playing
    window.table.selectRow(0)
    window.remove_selected()                               # remove the playing one: moves on to c
    assert [t.title for t in window.queue] == ["c"] and window.player.played[-1].endswith("c.mp3")
    assert window.now_title.text() == "c"
    window.remove_tracks([0])                              # remove the last one
    assert window.queue == [] and not window.active
    assert Settings(window.settings.directory)["queue"] == []


def test_delete_key_and_selection_do_not_change_what_plays(window):
    window.play_index(0)
    window.table.selectRow(2)
    from tplay.widgets import PLAYING_ROLE
    assert window.table.item(0, 1).data(PLAYING_ROLE) and not window.table.item(2, 1).data(PLAYING_ROLE)
    assert window.remove_button.isEnabled()
    window.show()
    window.table.setFocus()
    from PySide6 import QtCore, QtTest
    QtTest.QTest.keyClick(window.table, QtCore.Qt.Key_Delete)
    window.hide()
    assert [t.title for t in window.queue] == ["a", "b"] and window.current == 0
    assert not window.remove_button.isEnabled()


def test_dropped_stream_link_can_be_removed_while_reconnecting(radio):
    radio.play_index(0)
    radio.player.state = "failed"
    radio.tick()
    assert radio.retry_timer.isActive()
    radio.remove_tracks([0])                               # the dead link is gone; the other stream plays
    assert not radio.retry_timer.isActive() or radio.current == 0
    assert len(radio.queue) == 1 and radio.player.played[-1].endswith("rpvpoo?mp=/stream")


def _ffmpeg():
    import shutil
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


@pytest.mark.parametrize("protocol,muxer", [("udp", "mpegts"), ("rtp", "rtp_mpegts")])
def test_real_player_receives_udp_and_rtp(app, protocol, muxer):
    """A sender streams a tone to this computer; T-Play plays it from a VLC-style link."""
    import socket
    import subprocess

    from PySide6 import QtCore

    from tplay.player import Player

    ffmpeg = _ffmpeg()
    if not ffmpeg:
        pytest.skip("no stream sender (ffmpeg) available")
    def free_pair():
        """An even UDP port whose next port is free too (RTP uses both)."""
        for _ in range(50):
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.bind(("0.0.0.0", 0))
            port = probe.getsockname()[1]
            probe.close()
            if port % 2:
                continue
            try:
                for candidate in (port, port + 1):
                    check = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    check.bind(("0.0.0.0", candidate))
                    check.close()
                return port
            except OSError:
                continue
        pytest.skip("no free UDP port pair")

    port = free_pair()
    player = Player()
    player.set_volume(0)
    player.play("%s://@:%d" % (protocol, port))
    sender = subprocess.Popen([ffmpeg, "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi",
                               "-i", "sine=frequency=440:sample_rate=44100", "-c:a", "mp2", "-f", muxer,
                               "%s://127.0.0.1:%d" % (protocol, port)])
    try:
        clock = QtCore.QElapsedTimer()
        clock.start()
        while player.time_ms() < 2000 and not player.failed() and clock.elapsed() < 30000:
            app.processEvents()
        assert player.time_ms() >= 2000 and not player.failed(), player.error_text()
    finally:
        sender.kill()
        sender.wait()
        player.stop()


def test_network_stream_window_builds_links(app):
    from tplay.ui import NetworkStreamDialog
    dialog = NetworkStreamDialog()
    assert dialog.link() == "udp://@:1234" and dialog.ok.isEnabled()
    dialog.rtp.setChecked(True)
    dialog.multicast.setChecked(True)
    dialog.port.setValue(5004)
    assert dialog.link() == "" and not dialog.ok.isEnabled()      # needs a multicast address
    dialog.address.setText("10.0.0.1")
    assert dialog.link() == "" and "multicast address" in dialog.problem.text()
    dialog.address.setText("239.1.1.1")
    assert dialog.link() == "rtp://@239.1.1.1:5004" and dialog.ok.isEnabled()
    dialog.other.setText("srt://example.test:9000")
    assert dialog.link() == "srt://example.test:9000"


def test_update_notice_when_this_copy_cannot_update_itself(window, monkeypatch):
    from tplay import updater
    monkeypatch.setattr(updater, "install_kind", lambda *a, **k: None)
    update = updater.Update("9.9.9", "https://github.com/x", "T-Play-Linux.tar.gz", 1, "", "https://github.com/x")
    window.on_update_found(update, "", False)
    assert not window.update_bar.isHidden() and "9.9.9 is available" in window.update_text.text()
    assert window.update_action.text() == "Download"


def test_automatic_update_downloads_installs_and_restarts(window, monkeypatch, tmp_path):
    from tplay import updater
    calls = []
    monkeypatch.setattr(updater, "install_kind", lambda *a, **k: "folder")
    monkeypatch.setattr(updater, "download", lambda update, folder, progress=None, **_k: str(tmp_path / update.name))
    monkeypatch.setattr(updater, "install", lambda path, **k: calls.append((path, k.get("relaunch"))))
    monkeypatch.setattr(window, "quit", lambda: calls.append("quit"))
    window.play_index(0)
    update = updater.Update("9.9.9", "https://github.com/x", "T-Play-Linux.tar.gz", 1, "", "https://github.com/x")
    window.on_update_found(update, "", False)            # auto_update is on by default
    for _ in range(200):
        QtWidgets.QApplication.processEvents()
        if "quit" in calls:
            break
    assert calls == [(str(tmp_path / "T-Play-Linux.tar.gz"), True), "quit"]
    assert Settings(window.settings.directory)["queue"][0]["title"] == "a"   # queue saved for the restart


def test_sound_output_falls_back_when_unplugged(window):
    window.settings["audio_output"] = "usb9"
    window.settings["audio_output_name"] = "USB Audio (Spa)"
    window.apply_output()
    assert window.player.output == ""                       # back to the default output
    assert "USB Audio (Spa)" in window.statusBar().currentMessage()
    window.settings["audio_output"] = "usb1"
    window.apply_output()
    assert window.player.output == "usb1"


def test_settings_choose_output_and_list_zones(window, monkeypatch):
    from tplay import zones
    from tplay.player import Player
    from tplay.ui import SettingsDialog
    monkeypatch.setattr(Player, "outputs", staticmethod(lambda: [("usb1", "USB Audio (Lobby)", False),
                                                                  ("spk", "Speakers", True)]))
    monkeypatch.setattr(zones, "list_zones", lambda base=None: ["Lobby", "Spa"])
    launched = []
    monkeypatch.setattr(zones, "launch", lambda zone="", extra=(): launched.append(zone))
    dialog = SettingsDialog(window.settings, window)
    assert [dialog.output.itemText(i) for i in range(dialog.output.count())] == [
        "Computer's default output", "USB Audio (Lobby)", "Speakers (default)"]
    dialog.output.setCurrentIndex(1)
    open_buttons = [b for b in dialog.findChildren(QtWidgets.QPushButton) if b.text() == "Open"]
    assert len(open_buttons) == 2                             # Lobby and Spa
    open_buttons[1].click()
    assert launched == ["Spa"]
    dialog.accept()
    assert window.settings["audio_output"] == "usb1" and window.settings["audio_output_name"] == "USB Audio (Lobby)"


def test_zone_window_shows_its_name(app, tmp_path):
    settings = Settings(str(tmp_path / "zones" / "Spa"))
    settings["zone_name"] = "Spa"
    win = MainWindow(settings, FakePlayer())
    try:
        assert win.windowTitle() == "T-Play — Spa"
    finally:
        win.timer.stop()
        win.quitting = True
        win.close()


def test_running_copies_answer_show_and_quit_messages(tmp_path):
    """Another T-Play process (as a zone would be) receives "quit" and closes, like during an update."""
    import subprocess
    import sys
    import time

    from tplay import zones
    folder = str(tmp_path / "zone")
    os.makedirs(folder)
    script = (
        "import sys, os\n"
        "from PySide6 import QtCore\n"
        "app = QtCore.QCoreApplication([])\n"
        "from tplay import zones\n"
        "from tplay.__main__ import single_instance\n"
        "server = single_instance(sys.argv[1])\n"
        "def got(message):\n"
        "    open(os.path.join(sys.argv[1], 'got.txt'), 'a').write(message + '\\n')\n"
        "    if message == 'quit':\n"
        "        app.quit()\n"
        "zones.serve(server, got)\n"
        "open(os.path.join(sys.argv[1], 'ready'), 'w').close()\n"
        "QtCore.QTimer.singleShot(30000, app.quit)\n"
        "app.exec()\n")
    env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    other = subprocess.Popen([sys.executable, "-c", script, folder], env=env)
    try:
        for _ in range(300):
            if os.path.exists(os.path.join(folder, "ready")):
                break
            time.sleep(0.05)
        assert zones.send(folder, "ping", 3000)
        assert zones.send(folder, "quit", 3000)
        assert other.wait(15) == 0
        with open(os.path.join(folder, "got.txt")) as f:
            assert f.read().split() == ["ping", "quit"]
        assert not zones.send(folder, "show", 500)      # it has closed
    finally:
        if other.poll() is None:
            other.kill()


def test_the_update_download_shows_its_progress(window, monkeypatch, tmp_path):
    """Owner, 8 Dec 2026: after clicking Update now there needs to be a download progress bar."""
    import threading
    import time
    from tplay import updater
    w = window
    size = 48 * 1024 * 1024
    upd = updater.Update("9.9.9", "https://github.com/x", "T-Play-Windows-Setup.exe", size, "", "https://github.com/x")
    go = threading.Event()

    def slow_download(update, folder, progress=None, **_k):
        for pct in (0, 25, 50):
            progress(pct, size * pct // 100, size)
        go.wait(60)
        return str(tmp_path / update.name)
    monkeypatch.setattr(updater, "download", slow_download)
    monkeypatch.setattr(updater, "install_kind", lambda *a, **k: "inno")
    monkeypatch.setattr(updater, "install", lambda *a, **k: None)
    monkeypatch.setattr(w, "quit", lambda: None)
    w.on_update_found(upd, "", True)
    w.update_action.click()
    for _ in range(1500):                                        # up to 15 s: a busy CI machine is slow
        QtWidgets.QApplication.processEvents()
        if w.update_progress.value() == 50:
            break
        time.sleep(0.01)
    assert w.update_progress.isVisibleTo(w.update_bar) and w.update_progress.value() == 50
    assert "50% (24.0 of 48.0 MB)" in w.update_text.text()
    w.on_update_progress(-1, 3 * 1024 * 1024, 0)                 # a server that does not say the size
    assert w.update_progress.maximum() == 0 and "3.0 MB" in w.update_text.text()
    go.set()
    for _ in range(1500):
        QtWidgets.QApplication.processEvents()
        if not w.update_progress.isVisibleTo(w.update_bar):
            break
        time.sleep(0.01)
    assert not w.update_progress.isVisibleTo(w.update_bar)        # downloaded: on to installing


def test_a_broken_startup_copy_is_offered_for_removal(window, tmp_path, monkeypatch):
    from tplay import autostart
    startup = tmp_path / "Startup"
    startup.mkdir()
    (startup / "T-Play.exe").write_bytes(b"MZ")
    monkeypatch.setattr(autostart, "startup_folders", lambda: [str(startup)])
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from tplay import zones
    monkeypatch.setattr(zones, "base_dir", lambda: str(tmp_path / "base"))
    enabled = []
    monkeypatch.setattr(autostart, "enable", lambda *a, **k: enabled.append(k.get("zone", "")))
    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or QtWidgets.QMessageBox.No))
    assert window.offer_startup_copy_cleanup() is False                    # "No": nothing is touched
    assert (startup / "T-Play.exe").exists() and not enabled and "Failed to load Python DLL" in asked[0]
    assert (tmp_path / "base" / "startup-copy-declined").exists()          # No: not asked again, in any zone
    assert window.offer_startup_copy_cleanup() is False
    assert len(asked) == 1
    os.remove(tmp_path / "base" / "startup-copy-declined")
    os.remove(tmp_path / "base" / "startup-copy-asked")                     # (a later login)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes))
    assert window.offer_startup_copy_cleanup() is True
    assert not (startup / "T-Play.exe").exists()
    assert (tmp_path / "appdata" / "T-Play" / "removed-startup" / "T-Play.exe").exists()
    assert enabled and window.settings["start_at_login"]                   # T-Play's own login entry is on


def test_keep_awake_off_from_talio_releases_at_once(window):
    window.settings["keep_awake"] = True
    window.awake.on = True
    released = []
    window.awake.set = lambda wanted: released.append(wanted)
    window.settings["keep_awake"] = False                    # as Talio's settings do
    window.settings_changed(talio=False)
    assert released == [False]


def test_download_failures_keep_a_reason(window, tmp_path):
    from tplay.cache import Cache, Downloader
    done = []
    downloader = Downloader(Cache(str(tmp_path / "c"), 1 << 30), None, lambda url, ok: done.append((url, ok)))
    downloader.request("http://127.0.0.1:9/never.mp3")
    end = time.time() + 10
    while not done and time.time() < end:
        time.sleep(0.05)
    assert done and done[0][1] is False and downloader.last_error


def test_startup_copy_question_only_once_per_login_and_failed_move_is_explained(window, tmp_path, monkeypatch):
    from tplay import autostart, zones
    startup = tmp_path / "Startup"
    startup.mkdir()
    (startup / "T-Play.exe").write_bytes(b"MZ")
    monkeypatch.setattr(autostart, "startup_folders", lambda: [str(startup)])
    monkeypatch.setattr(zones, "base_dir", lambda: str(tmp_path / "base"))
    monkeypatch.setattr(autostart, "enable", lambda *a, **k: None)
    asked, warned = [], []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(1) or QtWidgets.QMessageBox.Yes))
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a[2])))
    def refuse(path, folder):
        raise PermissionError("Access is denied")
    monkeypatch.setattr(autostart, "set_aside", refuse)
    window.offer_startup_copy_cleanup()
    assert (tmp_path / "base" / "startup-copy-declined").exists()        # and not asked again at the next login
    os.remove(tmp_path / "base" / "startup-copy-declined")               # (as if it were another zone window)
    window.offer_startup_copy_cleanup()
    assert len(asked) == 1                                               # asked once, not again for another window
    assert warned and "administrator" in warned[0] and "Access is denied" in warned[0]
