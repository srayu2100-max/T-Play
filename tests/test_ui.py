"""Window logic, run without a screen and with a stand-in player."""

import os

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

    def play(self, source):
        self.played.append(source)
        self.state = "playing"
        return True

    def is_playing(self): return self.state == "playing"
    def ended(self): return self.state == "ended"
    def failed(self): return self.state == "failed"
    def pause(self): self.state = "paused"
    def resume(self): self.state = "playing"
    def stop(self): self.state = "stopped"
    def position(self): return 0.25
    def set_position(self, fraction): pass
    def time_ms(self): return 61000
    def length_ms(self): return 244000
    def meta(self): return dict(self.tags)
    def buffer_percent(self): return 100
    tags = {}
    def set_volume(self, percent): pass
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
    yield win
    win.timer.stop()
    win.quitting = True
    win.close()


def test_queue_shows_and_plays(window):
    assert window.table.rowCount() == 3
    assert window.table.item(0, 4).text() == "Local file"
    window.play_index(1)
    assert window.player.played[-1].endswith("b.mp3")
    assert window.now_title.text() == "b" and window.play_button.text() == "Pause"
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
    assert window.active is False and window.play_button.text() == "Play"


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
    assert window.player.state == "paused" and window.play_button.text() == "Play"
    window.toggle_widget()
    assert window.widget.title.text() == "a" and window.widget.play.text() == "Play"
    window.toggle_widget()
    assert window.widget is None
    assert Settings(window.settings.directory)["queue"][0]["title"] == "a"


def test_tags_fill_in_title_artist_and_artwork(window, tmp_path):
    from PySide6 import QtCore, QtGui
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
    assert window.artwork == 0 and window.art.text() == "No artwork"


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
