"""Sound features with the real engine: crossfade, loudness levelling, volume limit, play log."""

import math
import struct
import time
import wave

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import loudness, playlog


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def tone(path, seconds=3.0, amplitude=8000, rate=22050):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(amplitude * math.sin(i * 0.06)))
                               for i in range(int(rate * seconds))))
    return str(path)


def wait(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if check():
            return True
        time.sleep(0.02)
    return False


def test_gain_rule():
    assert loudness.gain_for(None) == 1.0 and loudness.gain_for(-30) == 1.0      # quiet: left alone
    assert loudness.gain_for(-14) == pytest.approx(10 ** (-6 / 20), rel=1e-3)   # 6 dB too loud
    assert loudness.gain_for(0) == pytest.approx(10 ** (-12 / 20), rel=1e-3)    # cut at most 12 dB


def test_analyzer_measures_and_remembers(qapp, tmp_path):
    loud, quiet = tone(tmp_path / "loud.wav", amplitude=20000), tone(tmp_path / "quiet.wav", amplitude=2000)
    analyzer = loudness.Analyzer(str(tmp_path))
    analyzer.want([loud, quiet, "http://radio.example/stream", str(tmp_path / "missing.mp3")])
    if not wait(lambda: analyzer.level(loud) is not None and analyzer.level(quiet) is not None, 20):
        pytest.skip("this system's media engine cannot decode WAV")
    assert analyzer.level(loud) == pytest.approx(-7.3, abs=1.0)
    assert analyzer.level(quiet) == pytest.approx(-27.3, abs=1.0)
    assert loudness.gain_for(analyzer.level(loud)) < 0.5 and loudness.gain_for(analyzer.level(quiet)) == 1.0
    again = loudness.Analyzer(str(tmp_path))                         # remembered on disk
    assert again.level(loud) == analyzer.level(loud)


def test_real_crossfade(qapp, tmp_path):
    from tplay.player import Player
    player = Player()
    if not player.available:
        pytest.skip("no media engine")
    first, second = tone(tmp_path / "a.wav", 4), tone(tmp_path / "b.wav", 4)
    player.set_volume(80)
    player.play(first)
    if not wait(lambda: player.is_playing() and player.time_ms() > 200, 15):
        pytest.skip("this system cannot play sound here")
    player.play(second, fade_ms=600, gain=0.5)
    assert player.fading()
    assert wait(lambda: not player.fading(), 10)
    assert player.is_playing() and player._output.volume() == pytest.approx(0.4, abs=0.02)   # 80% × 0.5
    player.announce(first, duck_percent=25)
    assert wait(lambda: player._duck <= 0.26, 5)                       # music went down
    assert wait(lambda: not player.announcing(), 15) and player._duck == 1.0   # and back up
    player.stop()


def test_volume_limit_crossfade_and_log(qapp, tmp_path):
    from test_netcontrol import make_window
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings["max_volume"] = 60
        win.apply_limits()
        win.volume.setValue(95)
        assert win.volume.value() == 60 and win.player.volume == 60
        win.play_index(0)
        assert win.player.fades[-1] == 0                               # nothing playing before: no fade
        win.next_track(auto=False)
        assert win.player.fades[-1] == 4000                            # skipping fades over 4 s
        win.player.time_ms = lambda: 241000                            # 3 s before the end (244 s)
        win.tick()
        assert win.player.fades[-1] == 4000 and win.current == 0       # crossfade started early, once
        count = len(win.player.played)
        win.player.time_ms = lambda: 1000                              # the new song has just begun
        win.tick()
        assert len(win.player.played) == count
        rows = playlog.read(playlog.path_for(win.settings.directory))
        assert [r["reason"] for r in rows] == ["by hand", "by hand", "next song"]
        assert rows[0]["zone"] == "Lobby" and rows[0]["kind"] == "file"
        assert playlog.months(win.settings.directory)[0][1].endswith(".csv")
        win.settings["play_log"] = False
        win.play_index(1)
        assert len(playlog.read(playlog.path_for(win.settings.directory))) == 3
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_stream_never_crossfades(qapp, tmp_path):
    from test_netcontrol import make_window
    from tplay.playlist import Track
    win = make_window(tmp_path, "Spa")
    try:
        win.queue = [Track("http://radio.example/a", "A"), Track(win.queue[0].source, "B")]
        win.play_index(0)
        win.next_track(auto=False)
        assert win.player.fades[-1] == 0
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_announcements_play_on_time_and_not_when_closed(qapp, tmp_path):
    import datetime as dt
    from test_netcontrol import make_window
    win = make_window(tmp_path, "Bar")
    try:
        now = [dt.datetime(2026, 12, 7, 16, 59, 58)]                  # a Monday
        win.clock = lambda: now[0]
        win.announce_checked = now[0]
        win.settings["announcements"] = [{"id": 1, "name": "Happy hour", "source": "/hh.mp3", "days": [0],
                                          "times": ["17:00"]}]
        win.settings["announce_duck"] = 15
        now[0] += dt.timedelta(seconds=5)
        win.run_announcements()
        assert win.player.announced == [("/hh.mp3", 15)]
        win.run_announcements()                                        # not twice
        assert len(win.player.announced) == 1
        win.settings.update({"use_hours": True, "hours": {str(d): ["18:00", "23:00"] for d in range(7)}})
        win.settings["announcements"][0]["times"] = ["17:01"]
        now[0] += dt.timedelta(seconds=60)
        win.run_announcements()                                        # closed at 17:01: silent
        assert len(win.player.announced) == 1
        win.control_command("announce", "Happy hour")                  # by hand / from Talio: plays anyway
        assert len(win.player.announced) == 2
        with pytest.raises(ValueError):
            win.control_command("announce", "")
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_room_noise_rules():
    from tplay import noise
    assert noise.quiet_level([]) is None and noise.quiet_level(list(range(100))) == 10
    assert noise.offset_for(-50, -50, 15) == 0                 # as quiet as usual
    assert noise.offset_for(-40, -50, 15) == 7                 # 10 dB louder: up 7 (3 dB dead zone)
    assert noise.offset_for(-10, -50, 15) == 15                # never more than the range
    assert noise.offset_for(None, -50, 15) == 0


def test_room_noise_turns_music_up_slowly_and_within_the_limit(qapp, tmp_path):
    from test_netcontrol import make_window
    win = make_window(tmp_path, "Bar")
    try:
        win.settings["max_volume"] = 75
        win.apply_limits()
        win.volume.setValue(70)
        follower = win.noise
        follower.max_points = 15
        for _ in range(50):                                     # a quiet evening
            follower.feed(-50)
            follower.decide()
        assert follower.offset == 0
        for _ in range(4):                                      # it gets busy: one point every 2 seconds
            follower.feed(-30)
            follower.decide()
        assert follower.offset == 4 and win.player.volume == 74
        for _ in range(20):
            follower.feed(-30)
            follower.decide()
        assert win.player.volume == 75 and win.volume.value() == 70   # the limit holds; the slider stays
        follower.stop()
        assert win.player.volume == 70
    finally:
        win.quitting = True
        win.control.close()
        win.close()
