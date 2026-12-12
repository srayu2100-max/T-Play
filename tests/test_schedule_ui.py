"""The schedule in the window: music switches by itself, by-hand changes wait, closing time, the screens."""

import datetime as dt
import os
import time

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore, QtWidgets

from tplay.settings import Settings
from tplay.ui import MainWindow

from test_ui import FakePlayer

MON = dt.date(2026, 12, 7)
LOBBY = "https://muxu.test/proxy/rpvpoo?mp=/stream"


def at(hhmm, day=0):
    h, m = map(int, hhmm.split(":"))
    return dt.datetime.combine(MON + dt.timedelta(days=day), dt.time(h, m))


@pytest.fixture
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    music = tmp_path / "music"
    music.mkdir()
    for name in ("m1.mp3", "m2.mp3", "n1.mp3", "n2.mp3"):
        (music / name).write_bytes(b"x")
    quiet = tmp_path / "quiet"
    quiet.mkdir()
    (quiet / "q1.mp3").write_bytes(b"x")
    settings = Settings(str(tmp_path / "config"))
    settings["autoplay_on_start"] = False
    settings["fallback_folder"] = str(quiet)
    settings["playlists"] = {"Morning focus": [{"source": str(music / "m1.mp3")}, {"source": str(music / "m2.mp3")}],
                             "Night drive": [{"source": str(music / "n1.mp3")}, {"source": str(music / "n2.mp3")}]}
    settings["schedule"] = [
        {"id": 1, "kind": "playlist", "source": "Morning focus", "name": "Morning focus", "days": [0, 1, 2, 3, 4],
         "date": "", "start": "07:00", "end": "10:00", "volume": 40, "shuffle": False},
        {"id": 2, "kind": "stream", "source": LOBBY, "name": "Lobby", "days": [0, 1, 2, 3, 4], "date": "",
         "start": "10:00", "end": "17:00", "volume": 50, "shuffle": False},
        {"id": 3, "kind": "playlist", "source": "Night drive", "name": "Night drive", "days": [0, 1, 2, 3, 4],
         "date": "", "start": "17:00", "end": "21:00", "volume": None, "shuffle": False}]
    settings.save()
    for name in ("information", "warning"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name, staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    window = MainWindow(settings, FakePlayer())
    for timer in (window.timer, window.update_timer, window.first_update_check, window.info_timer,
                  window.schedule_timer, window.first_schedule_run):
        timer.stop()
    window.now = at("14:28")
    window.clock = lambda: window.now
    yield window
    window.quitting = True
    window.close()


def test_music_switches_by_itself(win):
    win.run_schedule()
    assert [t.source for t in win.queue] == [LOBBY] and win.player.played[-1] == LOBBY
    assert win.settings["volume"] == 50
    win.now = at("17:00")
    win.run_schedule()
    assert win.player.played[-1].endswith("n1.mp3") and len(win.queue) == 2
    assert win.settings["volume"] == 50                     # Night drive keeps the volume
    played = len(win.player.played)
    win.now = at("17:00:30".rsplit(":", 1)[0])
    win.run_schedule()
    assert len(win.player.played) == played                 # same item: not restarted
    win.now = at("08:00", day=1)
    win.run_schedule()
    assert win.player.played[-1].endswith("m1.mp3") and win.settings["volume"] == 40


def test_by_hand_changes_wait_for_the_next_change(win):
    win.run_schedule()
    win.toggle_play()                                       # paused by hand during Lobby
    assert win.manual_until == at("17:00")
    win.now = at("16:00")
    win.run_schedule()
    assert win.player.state == "paused"
    win.now = at("17:00")
    win.run_schedule()                                      # the schedule takes over again
    assert win.player.played[-1].endswith("n1.mp3") and win.manual_until is None


def test_closing_time_silent_then_quiet(win, tmp_path):
    win.settings["use_hours"] = True
    win.settings["hours"] = {str(d): ["07:00", "20:00"] for d in range(7)}
    win.now = at("19:00")
    win.run_schedule()
    assert win.player.played[-1].endswith("n1.mp3")
    win.now = at("20:00")
    win.run_schedule()
    assert win.player.state == "stopped" and not win.active    # closed: silent
    win.settings["closed_mode"] = "quiet"
    win.scheduled_key = None
    win.volume.setValue(55)
    win.run_schedule()
    assert win.player.played[-1].endswith("q1.mp3") and win.settings["volume"] == 20
    win.now = at("17:30", day=1)
    win.run_schedule()                                      # opens again: Night drive, volume back to 55
    assert win.player.played[-1].endswith("n1.mp3") and win.settings["volume"] == 55


def test_schedule_page_shows_the_week_and_the_day(win, monkeypatch):
    win.show_page(win.PAGE_SCHEDULE)
    page = win.schedule_page
    page.select_day(win.now.weekday())                      # the test's Monday, whatever day the test runs on
    assert "Lobby" in page.now_text.text() and "17:00" in page.now_text.text()
    assert page.next_text.text() == "Night drive at 17:00"
    assert page.day_table.rowCount() == 3 and page.day_table.item(1, 2).text() == "Live stream"
    win.show()
    QtWidgets.QApplication.processEvents()
    win.schedule_page.timeline.repaint()
    assert len(page.timeline.blocks) == 15                  # 3 items x 5 weekdays
    page.select_day(6)
    assert page.day_table.rowCount() == 0 and not page.day_empty.isHidden()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes))
    page.delete_item(1)
    assert [i["id"] for i in Settings(win.settings.directory)["schedule"]] == [2, 3]
    win.hide()


def test_add_and_change_items_with_the_window(win, monkeypatch):
    from tplay.schedule_ui import ScheduleItemDialog
    page = win.schedule_page
    items = win.settings["schedule"]
    dialog = ScheduleItemDialog(win, win.settings, items, None, default_day=0)
    assert dialog.kind() == "playlist" and dialog.playlist.count() == 2
    dialog.kind_buttons[1].click()
    dialog.stream.setEditText("udp://@:1234")
    dialog.set_days([5, 6])
    dialog.start.setTime(QtCore.QTime(12, 0))
    dialog.end.setTime(QtCore.QTime(2, 0))                  # runs past midnight
    dialog.set_volume.setChecked(True)
    dialog.volume.setValue(30)
    item = dialog.result_item()
    assert item["kind"] == "stream" and item["source"] == "udp://@:1234" and item["days"] == [5, 6]
    assert dialog.save.isEnabled() and dialog.warning.isHidden()
    dialog.set_days([0])
    assert not dialog.warning.isHidden() and "Lobby" in dialog.warning.text()   # overlaps on Monday
    dialog.stream.setEditText("not a link")
    assert not dialog.save.isEnabled()

    # Through the page: the dialog answers "Save" with a new weekend item.
    class Answer(ScheduleItemDialog):
        def exec(self):
            self.kind_buttons[0].click()
            self.playlist.setCurrentIndex(self.playlist.findData("Night drive"))
            self.set_days([5, 6])
            self.start.setTime(QtCore.QTime(18, 0))
            self.end.setTime(QtCore.QTime(23, 0))
            return QtWidgets.QDialog.Accepted
    monkeypatch.setattr("tplay.schedule_ui.ScheduleItemDialog", Answer)
    page.edit_item(None)
    saved = Settings(win.settings.directory)["schedule"]
    assert saved[-1]["id"] == 4 and saved[-1]["days"] == [5, 6] and saved[-1]["source"] == "Night drive"


def test_operating_hours_window(win):
    from tplay.schedule_ui import OperatingHoursDialog
    dialog = OperatingHoursDialog(win.settings, win)
    dialog.use.setChecked(True)
    is_open, start, end, closed = dialog.rows[6]
    is_open.setChecked(False)
    dialog.rows[4][2].setTime(QtCore.QTime(1, 0))           # Friday open past midnight
    dialog.quiet.setChecked(True)
    dialog.apply()
    hours = win.settings["hours"]
    assert win.settings["use_hours"] and hours["6"] is None and hours["4"] == ["07:00", "01:00"]
    assert win.settings["closed_mode"] == "quiet"


def test_another_zone_reloads_its_schedule(win, monkeypatch, tmp_path):
    other = Settings(win.settings.directory)
    other["schedule"] = []
    other.save()
    win.reload_schedule()
    assert win.settings["schedule"] == []


def test_opening_with_nothing_scheduled_plays_the_music_again(win):
    """8 Dec 2026, "the scheduler still does not work well": after closing time, the music came back only when a
    schedule line began exactly at opening time."""
    win.settings["use_hours"] = True
    win.settings["hours"] = {str(d): ["06:00", "20:00"] for d in range(7)}
    win.now = at("19:00")
    win.run_schedule()
    win.now = at("20:00")
    win.run_schedule()
    assert not win.active                                   # closed: silent
    win.now = at("06:30", day=1)                            # open, and nothing scheduled before 07:00
    win.run_schedule()
    assert win.active and win.player.played[-1].endswith("n1.mp3")
    win.now = at("07:00", day=1)
    win.run_schedule()
    assert win.player.played[-1].endswith("m1.mp3")


def test_a_missing_playlist_is_tried_again(win):
    win.settings["playlists"] = {"Night drive": win.settings["playlists"]["Night drive"]}   # Morning focus not here yet
    win.now = at("08:00")
    win.run_schedule()
    assert not win.player.played                            # cannot play it yet
    win.settings["playlists"] = {**win.settings["playlists"],
                                 "Morning focus": [{"source": win.settings["playlists"]["Night drive"][0]["source"]}]}
    win.rebuild_playlists()
    win.run_schedule()                                      # 15 seconds later: it is there now
    assert win.player.played and win.scheduled_key[0] == 1


def test_back_to_the_schedule_at_once(win):
    win.run_schedule()
    win.toggle_play()                                       # paused by hand during Lobby: waits until 17:00
    assert win.manual_until == at("17:00")
    win.run_talio_command("resume_schedule", None)          # from Talio, or the schedule page's button
    assert win.manual_until is None and win.player.played[-1] == LOBBY and win.player.state == "playing"


def test_quiet_close_then_open_restores_music(win):
    win.settings["schedule"] = [dict(win.settings["schedule"][2], start="18:00", end="21:00", volume=70)]
    win.settings["use_hours"] = True
    win.settings["hours"] = {str(d): ["07:00", "23:00"] for d in range(7)}
    win.settings["closed_mode"] = "quiet"
    win.now = at("18:30")
    win.run_schedule()
    assert win.settings["volume"] == 70 and win.player.played[-1].endswith("n1.mp3")
    win.now = at("23:30")
    win.run_schedule()                                       # closed: quiet music at 20%
    assert win.player.played[-1].endswith("q1.mp3") and win.settings["volume"] == 20 and win.on_fallback
    assert [os.path.basename(t["source"]) for t in win.settings["queue"]] == ["n1.mp3", "n2.mp3"]
    win.now = at("07:30", day=1)                             # opening: nothing is scheduled at that time
    win.run_schedule()
    assert [os.path.basename(t.source) for t in win.queue] == ["n1.mp3", "n2.mp3"]
    assert win.settings["volume"] == 70 and not win.on_fallback
    assert win.player.played[-1].endswith("n1.mp3")
    assert win.fallback_of is None


def test_fallback_does_not_overwrite_saved_queue(win, tmp_path, monkeypatch):
    from tplay.playlist import Track
    import tplay.ui as ui
    links = ["http://127.0.0.1:9/a", "http://127.0.0.1:9/b"]
    win.queue = [Track(l, "Link") for l in links]
    win.save_queue()
    win.current = 0
    win.active = True
    for _ in range(2):                                       # every link fails
        win.handle_error()
    assert win.on_fallback and win.player.played[-1].endswith("q1.mp3")
    assert [t["source"] for t in win.settings["queue"]] == links          # the venue's queue is still the saved one
    assert Settings(win.settings.directory)["queue"][0]["source"] == links[0]
    win.fallback_retry_at = 0                                # five minutes later
    win.queue_reachable = lambda tracks: True                # the links answer again
    win.tick()
    end = time.time() + 5
    while win.fallback_probe is not True and time.time() < end:
        time.sleep(0.02)
    win.tick()
    assert not win.on_fallback and [t.source for t in win.queue] == links
    assert win.active


def test_fallback_retry_does_not_interrupt_while_links_still_fail(win):
    from tplay.playlist import Track
    win.queue = [Track("http://127.0.0.1:9/a", "Link"), Track("http://127.0.0.1:9/b", "Link")]
    win.active = True
    for _ in range(2):
        win.handle_error()
    assert win.on_fallback
    played = len(win.player.played)
    win.queue_reachable = lambda tracks: False               # still no internet
    win.fallback_retry_at = 0
    win.tick()
    end = time.time() + 5
    while win.fallback_probe is not False and time.time() < end:
        time.sleep(0.02)
    win.tick()
    assert win.on_fallback and len(win.player.played) == played      # the fallback music was not touched
    assert win.fallback_retry_at > time.time() + 100 and win.fallback_probe is None


def test_restart_while_closed_quiet_restores_volume(win, tmp_path):
    win.settings["schedule"] = [dict(win.settings["schedule"][2], start="18:00", end="21:00", volume=70)]
    win.settings["use_hours"] = True
    win.settings["hours"] = {str(d): ["07:00", "23:00"] for d in range(7)}
    win.settings["closed_mode"] = "quiet"
    win.now = at("18:30")
    win.run_schedule()
    win.now = at("23:30")
    win.run_schedule()
    assert win.settings["volume"] == 20
    win.save_queue()
    # the computer restarts during the night
    from tplay.settings import Settings
    from tplay.ui import MainWindow
    again = MainWindow(Settings(win.settings.directory), FakePlayer())
    for timer in (again.timer, again.update_timer, again.first_update_check, again.info_timer,
                  again.schedule_timer, again.first_schedule_run):
        timer.stop()
    try:
        again.clock = lambda: again.now
        again.now = at("02:00", day=1)
        again.run_schedule()
        assert again.on_fallback
        again.now = at("07:30", day=1)
        again.run_schedule()
        assert again.settings["volume"] == 70 and not again.on_fallback
        assert again.settings["volume_before_closed"] == -1
    finally:
        again.quitting = True
        again.close()


def test_queue_probe_uses_the_secure_context_and_really_connects(win, monkeypatch):
    import http.server
    import threading
    import urllib.request
    from tplay import net
    from tplay.playlist import Track
    seen = []
    real = urllib.request.urlopen

    def spy(*args, **kwargs):
        seen.append(kwargs.get("context"))
        return real(*args, **kwargs)
    monkeypatch.setattr(urllib.request, "urlopen", spy)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    up = Track("http://127.0.0.1:%d/a" % httpd.server_address[1], "Up")
    assert win.queue_reachable([up]) is True                      # a real request to a local server
    assert seen and seen[0] is net.ssl_context()                  # with T-Play's own certificate list
    httpd.shutdown()
    httpd.server_close()
    assert win.queue_reachable([up]) is False                     # nothing listens any more
