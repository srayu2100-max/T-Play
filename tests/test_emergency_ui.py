"""Emergency announcement on a window: the music stops, the full-screen message, End here, All clear, the panel.
No audio device and no network: a stand-in player and a stand-in output player are used."""

import datetime as dt
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from PySide6.QtCore import Qt

from tplay import emergency as em
from tplay import emergency_ui as ui
from tplay.settings import Settings
from tplay.ui import MainWindow, SettingsDialog

from test_netcontrol import wait_until
from test_ui import FakePlayer


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FakeOutputs:
    """Stands in for player.EmergencyPlayer: remembers what it was asked to play."""
    made = []

    def __init__(self, outputs="all", ids=(), folder=""):
        self.outputs, self.ids, self.folder = outputs, ids, folder
        self.calls = []
        FakeOutputs.made.append(self)

    def play_loop(self, path, volume, gap_ms=3000):
        self.calls.append(("loop", os.path.basename(path), volume))
        return True

    def play_once(self, path, volume):
        self.calls.append(("once", os.path.basename(path), volume))
        return True

    def stop(self):
        self.calls.append(("stop",))

    def report(self):
        return {"ok": 2, "failed": []}


def alert(**changes):
    value = {"v": 1, "id": "ea_8f3k2m9q4x7c1v5b", "kind": "fire", "title": "FIRE – EVACUATE NOW",
             "text": "Leave the building by the nearest exit.", "text2": "", "test": False, "at": em.now_iso(),
             "by": "Somchai K. (Security)", "origin": "web", "business": "Riverside Grand", "players": [], "seq": 17}
    value.update(changes)
    return value


def make_zone(tmp_path, name="Lobby", screens=None):
    FakeOutputs.made = []
    settings = Settings(str(tmp_path / name))
    settings["autoplay_on_start"] = False
    settings["auto_update"] = False
    songs = []
    for song in ("a.mp3", "b.mp3"):
        path = tmp_path / ("%s-%s" % (name, song))
        path.write_bytes(b"x")
        songs.append({"source": str(path), "artist": "Lumen Row"})
    settings["queue"] = songs
    settings["zone_name"] = name
    win = MainWindow(settings, FakePlayer(), emergency_player_factory=FakeOutputs, emergency_screens=screens)
    for timer in (win.timer, win.update_timer, win.first_update_check, win.schedule_timer, win.first_schedule_run,
                  win.info_timer, win.announce_timer):
        timer.stop()
    win.quit = lambda: None
    return win


def done(*windows):
    for win in windows:
        win.emergency.timer.stop()
        win.emergency.resume_timer.stop()
        win.emergency.presenter.release()
        win.quitting = True
        win.talio.timer.stop()
        if getattr(win.talio, "channel", None) is not None:
            win.talio.channel.stop()
        if win.control:
            win.control.close()
        win.close()


def two_screens():
    screen = QtGui.QGuiApplication.primaryScreen()
    return [screen, screen]


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


# ---- the music stops ---------------------------------------------------------------------------------------------------------

def test_an_alert_stops_the_music_and_nothing_can_start_it(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.settings["max_volume"] = 30
        win.settings["volume_bands"] = [{"from": "00:00", "to": "24:00", "min": 10, "max": 30}]
        win.apply_limits()
        win.play_index(0)
        assert win.player.is_playing() and win.active
        started, reason = win.emergency.start(alert(), "talio")
        assert started and win.emergency.blocking() and win.emergency.active()
        assert not win.player.is_playing() and not win.active and win.player.held
        assert win.control_status()["state"] == "emergency"
        for action, value in (("play", None), ("pause", None), ("next", None), ("volume", 50), ("play_playlist", "x"),
                              ("announce", "x"), ("resume_schedule", None), ("shuffle", True), ("mute", None)):
            with pytest.raises(PermissionError, match="Emergency active: music is off until All clear."):
                win.control_command(action, value)
        with pytest.raises(PermissionError):
            win.run_talio_command("play", None)
        win.play_index(1)                                    # nothing can start it: not the buttons, not auto-next
        win.toggle_play()
        assert not win.player.is_playing() and win.player.played == [win.queue[0].source]
        win.control_command("get_plan")                      # what is not music still works
        assert win.control_command("emergency_status")["supported"] == 1
        # the schedule and the announcements stay quiet
        win.settings["schedule"] = [{"id": 1, "name": "All day", "kind": "stream", "source": "http://example.com/s",
                                     "start": "00:00", "end": "24:00", "days": [0, 1, 2, 3, 4, 5, 6], "volume": None, "shuffle": False}]
        win.run_schedule(force=True)
        assert not win.player.is_playing() and win.scheduled_key is None
        win.settings["announcements"] = [{"id": 1, "name": "Hi", "source": str(tmp_path / "a.mp3"), "times": ["00:00"], "days": []}]
        win.run_announcements()
        assert not getattr(win.player, "announced", [])
        assert not win.play_announcement({"name": "x", "source": "y"})
        # the emergency sound ignores the volume limit and the bands
        outputs = FakeOutputs.made[-1]
        assert outputs.calls[0] == ("loop", "chime-alert.wav", 85) and win.volume_range()[1] == 30
        assert win.emergency.status()["active"][0]["state"] == "playing"
    finally:
        done(win)


def test_the_computer_is_kept_awake_with_its_screen_on(qapp, tmp_path, monkeypatch):
    from tplay.awake import KeepAwake
    monkeypatch.delenv("TPLAY_NO_AWAKE", raising=False)
    win = make_zone(tmp_path)
    started = []

    class Process:
        def __init__(self, command):
            self.command, self.ended = command, False
            started.append(self)

        def terminate(self):
            self.ended = True
    win.awake = KeepAwake("darwin", runner=lambda command, **kw: Process(command))
    try:
        win.emergency.allclear_s = 0.05
        win.emergency.start(alert(), "local")
        assert win.awake.on and win.awake.display and "-d" in started[-1].command
        win.emergency.clear_alerts(["ea_8f3k2m9q4x7c1v5b"], by="Anna", relay=False)
        assert wait_until(lambda: not win.emergency.blocking())
        assert win.awake.display is False                      # the screen may turn off again
    finally:
        done(win)


# ---- the message on the screens -----------------------------------------------------------------------------------------------

def test_one_message_window_per_screen_that_cannot_be_closed(qapp, tmp_path):
    win = make_zone(tmp_path, screens=two_screens)
    try:
        win.emergency.start(alert(text2="Quittez le bâtiment."), "talio")
        screens = win.emergency.presenter.screens
        assert len(screens) == 2 and all(s.isVisible() for s in screens)
        first = screens[0]
        assert first.title.text() == "FIRE – EVACUATE NOW" and "nearest exit" in first.body.text()
        assert first.body2.text() == "Quittez le bâtiment." and "Somchai K. (Security)" in first.info.text()
        assert first.footer.text() == em.HONESTY_SHORT and first.title.textFormat() == Qt.PlainText
        assert first.colour == em.KINDS["fire"]["colour"] and first.icon.shape == "triangle"
        first.close()                                           # the window's close button, Alt+F4
        assert first.isVisible()
        for key, modifier in ((Qt.Key_Escape, Qt.NoModifier), (Qt.Key_F4, Qt.AltModifier), (Qt.Key_W, Qt.ControlModifier),
                              (Qt.Key_Q, Qt.ControlModifier)):
            QtTest.QTest.keyClick(first, key, modifier)
        assert first.isVisible() and win.emergency.active()
        assert first.title.font().pixelSize() >= 48 and first.body.font().pixelSize() >= 32
        assert not first.top_band.isVisibleTo(first)           # a real alert has no TEST band
        # a drill is marked TEST in words and in stripes
        win.emergency.end_here("hold")
        win.emergency.start(alert(id="ea_drill00000001", test=True, kind="weather", title="SEVERE WEATHER WARNING"), "local")
        drill = win.emergency.presenter.screens[0]
        assert drill.title.text().startswith("TEST") and drill.top_band.isVisibleTo(drill) and drill.bottom_band.isVisibleTo(drill)
        assert drill.icon.shape == "circle"
        # two alerts: the top one and "+1 more"
        win.emergency.end_here("hold")
        win.emergency.start(alert(id="ea_weather00001", kind="weather", title="SEVERE WEATHER WARNING"), "talio")
        win.emergency.start(alert(id="ea_fire000000001"), "talio")
        top = win.emergency.presenter.screens[0]
        assert top.title.text().startswith("FIRE") and "+1 more" in top.more.text() and "Severe weather" in top.more.text()
        win.emergency.presenter.release()
        assert win.emergency.presenter.screens == [] and not win.emergency.presenter.holding
    finally:
        done(win)


def test_text_from_a_sender_is_never_shown_as_markup(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.start(alert(text="<b>bold</b> <img src=x> &amp;"), "talio")
        screen = win.emergency.presenter.screens[0]
        assert screen.body.textFormat() == Qt.PlainText and screen.body.text() == "<b>bold</b> <img src=x> &amp;"
    finally:
        done(win)


def test_end_here_needs_a_hold_and_the_pin_when_there_is_one(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        clock = Clock()
        win.settings["manager_pin"] = "123456"
        assert win.emergency.end_hold_s() == 3
        win.emergency.start(alert(), "talio")
        screen = win.emergency.presenter.screens[0]
        button = screen.end_button
        button.clock = clock
        assert button.hold_ms == 3000
        assert not screen.pin_bar.isVisibleTo(screen)
        button.begin()
        clock.now += 2.0
        button.tick()
        button.release()                                        # let go early: nothing
        assert not screen.pin_bar.isVisibleTo(screen) and win.emergency.active()
        button.begin()
        clock.now += 3.1
        button.tick()                                           # held 3 s: the PIN field appears ON the screen
        assert screen.pin_bar.isVisibleTo(screen) and win.emergency.active()
        screen.pin_field.setText("000000")                      # wrong
        screen.pin_ok.click()
        assert not screen.pin_bar.isVisibleTo(screen) and win.emergency.active() and not win.emergency.state.ended_here()
        assert "not right" in screen.say_label.text()
        button.release()
        button.begin()
        clock.now += 3.1
        button.tick()
        screen.pin_field.setText("123456")
        screen.pin_field.returnPressed.emit()
        assert not win.emergency.active() and win.emergency.state.ended_here() == ["ea_8f3k2m9q4x7c1v5b"]
        assert win.emergency.presenter.screens == []             # the screen is gone ...
        assert win.player.held is False                          # ... and the music may return
        assert not win.emergency.state.start(alert(), "talio")   # Talio listing it again does not bring it back
        asked = []
        # the emergency PIN works too, and with no PIN at all the hold is 5 s and nothing is asked
        win.settings["manager_pin"] = ""
        assert win.emergency.end_hold_s() == 5
        win.settings["emergency_pin"] = "87654321"
        assert win.emergency.end_hold_s() == 3 and win.emergency.pin_ok("87654321") and not win.emergency.pin_ok("")
        win.settings["emergency_pin"] = ""
        win.emergency.start(alert(id="ea_other0000001"), "talio")
        asked.clear()
        assert win.emergency.request_end_here() and asked == [] and not win.emergency.active()
    finally:
        done(win)


def test_the_hold_button_works_by_keyboard_and_only_when_held(qapp):
    clock = Clock()
    button = ui.HoldButton("Hold to send", 2000, clock)
    sent = []
    button.held.connect(lambda: sent.append(1))
    QtTest.QTest.keyPress(button, Qt.Key_Space)
    clock.now += 1.0
    button.tick()
    assert sent == [] and button.progress() == pytest.approx(0.5)
    QtTest.QTest.keyRelease(button, Qt.Key_Space)               # released early: nothing sent
    assert sent == [] and not button.holding()
    QtTest.QTest.keyPress(button, Qt.Key_Return)
    clock.now += 2.1
    button.tick()
    assert sent == [1]
    clock.now += 5
    button.tick()
    assert sent == [1]                                          # holding longer sends nothing more
    QtTest.QTest.keyRelease(button, Qt.Key_Return)
    QtTest.QTest.mousePress(button, Qt.LeftButton)              # a click (press and release at once) does nothing
    QtTest.QTest.mouseRelease(button, Qt.LeftButton)
    assert sent == [1] and button.accessibleDescription().startswith("Hold for 2 seconds")


# ---- All clear ---------------------------------------------------------------------------------------------------------------

def test_all_clear_shows_the_green_screen_then_brings_back_the_music(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.allclear_s = 0.3
        win.play_index(0)
        win.emergency.start(alert(), "local")
        assert not win.player.is_playing()
        win.emergency.clear_alerts(["ea_8f3k2m9q4x7c1v5b"], by="Anna (Duty manager)", relay=False)
        assert win.emergency.blocking() and not win.emergency.active()      # the ALL CLEAR screen is up
        screen = win.emergency.presenter.screens[0]
        assert screen.title.text() == "ALL CLEAR" and screen.colour == em.ALL_CLEAR["colour"] and not screen.end_button.isVisibleTo(screen)
        assert ("once", "chime-all_clear.wav", 85) in FakeOutputs.made[-1].calls
        with pytest.raises(PermissionError):
            win.control_command("play")                       # not yet: the screen is still up
        assert wait_until(lambda: not win.emergency.blocking(), 15)
        assert win.player.is_playing() and win.player.played[-1] == win.queue[0].source and not win.player.held
        assert win.emergency.presenter.screens == [] and not win.emergency.presenter.holding
        assert not win.emergency.state.start(alert(), "talio")          # a cleared alert never starts again
    finally:
        done(win)


def test_all_clear_follows_the_schedule_and_stays_silent_when_closed(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.allclear_s = 0.05
        win.settings["use_hours"] = True
        win.settings["schedule_on"] = True
        win.settings["hours"] = {str(d): ["07:00", "23:00"] for d in range(7)}
        win.clock = lambda: dt.datetime(2026, 12, 14, 3, 0)               # closed
        win.play_index(0)
        win.emergency.start(alert(), "local")
        win.emergency.clear_alerts(["ea_8f3k2m9q4x7c1v5b"], relay=False)
        assert wait_until(lambda: not win.emergency.blocking(), 15)
        assert not win.player.is_playing() and not win.active              # the venue is closed: it stays silent
        win.clock = lambda: dt.datetime(2026, 12, 14, 12, 0)              # open, with a scheduled stream
        win.settings["schedule"] = [{"id": 1, "name": "Lounge", "kind": "stream", "source": "http://example.com/live",
                                     "start": "00:00", "end": "24:00", "days": [0, 1, 2, 3, 4, 5, 6], "volume": None, "shuffle": False}]
        win.scheduled_key = None
        win.run_schedule(force=True)
        assert win.player.is_playing()
        win.emergency.start(alert(id="ea_second0000001"), "local")
        assert not win.player.is_playing()
        win.emergency.clear_alerts(["ea_second0000001"], relay=False)
        assert wait_until(lambda: not win.emergency.blocking(), 15)
        assert win.player.is_playing() and win.player.played[-1] == "http://example.com/live"      # back to the schedule
    finally:
        done(win)


def test_music_that_was_paused_stays_paused(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.allclear_s = 0.05
        win.emergency.start(alert(), "local")                                # nothing was playing
        win.emergency.clear_alerts(["ea_8f3k2m9q4x7c1v5b"], relay=False)
        assert wait_until(lambda: not win.emergency.blocking(), 15)
        assert not win.player.is_playing() and win.player.played == []
    finally:
        done(win)


def test_a_new_alert_during_the_all_clear_screen_keeps_the_music_off(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.allclear_s = 0.4
        win.play_index(0)
        win.emergency.start(alert(), "local")
        win.emergency.clear_alerts(["ea_8f3k2m9q4x7c1v5b"], relay=False)
        win.emergency.start(alert(id="ea_again0000001", kind="shelter", title="SHELTER IN PLACE"), "local")
        QtTest.QTest.qWait(700)
        assert win.emergency.blocking() and not win.player.is_playing() and win.player.held
        assert win.emergency.presenter.screens[0].title.text() == "SHELTER IN PLACE"
    finally:
        done(win)


def test_a_restart_during_an_emergency_comes_back_in_emergency(qapp, tmp_path):
    first = make_zone(tmp_path)
    first.emergency.start(alert(), "talio")
    folder = first.settings.directory
    done(first)
    again = MainWindow(Settings(folder), FakePlayer(), emergency_player_factory=FakeOutputs)
    try:
        again.talio.timer.stop()
        assert wait_until(lambda: again.emergency.blocking() and again.player.held)
        assert again.emergency.active()[0]["id"] == "ea_8f3k2m9q4x7c1v5b"
        assert wait_until(lambda: len(again.emergency.presenter.screens) == 1)
    finally:
        done(again)


def test_receiving_can_be_switched_off_only_on_the_computer(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.settings["emergency_on"] = False
        with pytest.raises(PermissionError):
            win.control_command("emergency_start", alert())
        assert not win.emergency.active()
    finally:
        done(win)


# ---- the panel and the button ---------------------------------------------------------------------------------------------------

def test_the_shortcut_opens_the_panel_and_never_sends(qapp, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(ui.EmergencyPanel, "exec", lambda self: opened.append(self) or 0)
    win = make_zone(tmp_path)
    try:
        assert win.emergency_action.shortcut() == QtGui.QKeySequence("Ctrl+Shift+E")
        assert win.emergency_action.shortcutContext() == Qt.WindowShortcut
        win.emergency_action.trigger()
        win.emergency_button.click()
        assert len(opened) == 2 and not win.emergency.active()
        panel = opened[0]
        assert panel.honesty.text() == em.HONESTY and "does not replace the building's certified fire alarm" in panel.honesty.text()
        panel.choose("fire")                                  # choosing a type sends nothing
        panel.buttons["shelter"].click()
        assert not win.emergency.active() and panel.kind == "shelter"
        assert panel.test.isChecked() is False                # a test is off by default
        assert panel.scope_self.isChecked()                   # zone control is off: this computer only
        assert "Turn on Zone control" in panel.lan_note.text() or "turn on Zone control" in panel.lan_note.text()
        panel.hold.begin()                                    # a hold that is let go early sends nothing
        panel.hold.release()
        assert not win.emergency.active()
        assert win.emergency_button.text() == "Emergency" and "certified" in win.emergency_button.toolTip()
        panel.custom.setPlainText("Lift 2 is out of use")
        panel.choose("custom")
        assert "Lift 2 is out of use" in panel.preview.text() and panel.preview.text().startswith("ATTENTION")
    finally:
        done(win)


def test_the_panel_sends_after_the_hold_and_the_pin(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(ui.EmergencyPanel, "exec", lambda self: 0)
    win = make_zone(tmp_path)
    try:
        win.settings["manager_pin"] = "123456"
        assert win.emergency.needs_send_pin()
        panel = win.emergency.open_panel(run=False)
        panel.choose("fire")
        panel.test.setChecked(True)
        win.emergency.pin_prompt = lambda text: "999999"
        panel.hold.held.emit()                                # the hold is done, but the PIN is wrong
        assert not win.emergency.active() and "PIN is not right" in panel.message.text()
        win.emergency.pin_prompt = lambda text: "123456"
        panel.hold.held.emit()
        active = win.emergency.active()
        assert len(active) == 1 and active[0]["test"] and active[0]["origin"] == "app" and active[0]["kind"] == "fire"
        assert panel.active_box.isVisibleTo(panel) and "TEST" in panel.active_text.text()
        assert panel.hold.accessibleName().startswith("Hold for 2 seconds to send")
        # All clear from the panel, with the false-alarm flag
        win.emergency.allclear_s = 0.05
        cleared = []
        win.emergency.cleared.connect(lambda ended, info: cleared.append(info))
        panel.false_alarm.setChecked(True)
        win.emergency.pin_prompt = lambda text: "123456"
        panel.clear_button.held.emit()
        assert cleared and cleared[0]["false_alarm"] is True and not win.emergency.active()
    finally:
        done(win)


def test_the_confirm_step_sends_for_people_who_cannot_hold(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(ui.EmergencyPanel, "exec", lambda self: 0)
    win = make_zone(tmp_path)
    try:
        asked = []
        monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda self: asked.append(self.text()) or 0)
        panel = win.emergency.open_panel(run=False)
        panel.send_confirmed()
        assert "Choose a type" in panel.message.text() and not win.emergency.active()
        panel.choose("fire")
        monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda self: self.buttons()[1])      # Cancel
        panel.send_confirmed()
        assert asked == ["Send FIRE – EVACUATE NOW to 1 zone?"] and not win.emergency.active()
        monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda self: self.buttons()[0])      # Send now
        panel.send_confirmed()
        assert win.emergency.active()[0]["kind"] == "fire"
    finally:
        done(win)


def test_the_honesty_sentence_is_on_the_settings_page_and_its_values_are_checked(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        dialog = SettingsDialog(win.settings, win)
        page = dialog.emergency_page
        assert page.honesty.text() == em.HONESTY
        assert "This does not replace the building's certified fire alarm." in page.honesty.text()
        assert [dialog.menu.item(i).text() for i in range(dialog.menu.count())].count("Emergency") == 1
        page.volume.setValue(95)
        page.hold.setValue(3)
        page.pin.setText("12")
        assert "6 to 8 digits" in page.apply() and win.settings["emergency_volume"] == 85          # nothing changed
        page.pin.setText("12345678")
        assert page.apply() == "" and win.settings["emergency_volume"] == 95 and win.settings["emergency_hold_ms"] == 3000
        assert win.settings["emergency_pin"] == "12345678" and win.settings["emergency_outputs"] == "all"
        win.settings["staff_pin"] = "12345678"
        assert "different" in page.apply()
        # a chosen recording is copied in; a wrong file is refused
        wav = em.make_tone(str(tmp_path / "usb" / "siren.wav"), "fire")
        assert page.use_file("fire", wav) == "" and page.sounds["fire"].text().startswith("ready")
        assert page.sounds["weather"].text().startswith("chime")
        page.use_chime("fire")
        assert page.sounds["fire"].text().startswith("chime")
        dialog.close()
    finally:
        done(win)


# ---- several zones on one computer ------------------------------------------------------------------------------------------------

def test_only_one_zone_presents_and_another_takes_over(qapp, tmp_path):
    lobby = make_zone(tmp_path, "Lobby")
    spa = make_zone(tmp_path, "Spa")
    try:
        assert lobby.emergency.base_dir == spa.emergency.base_dir and lobby.settings.directory != spa.settings.directory
        assert lobby.emergency.start(alert(), "talio")[0] and spa.emergency.start(alert(), "talio")[0]
        assert lobby.player.held and spa.player.held                       # each zone stops its own music
        assert lobby.emergency.presenter.holding and len(lobby.emergency.presenter.screens) == 1
        assert not spa.emergency.presenter.holding and spa.emergency.presenter.screens == []        # only one presents
        assert spa.emergency.active()[0]["state"] == "playing" and lobby.emergency.status()["active"][0]["screens"] == 1
        assert len([o for o in FakeOutputs.made if o.calls]) == 1           # and only one plays the sound
        lobby.emergency.presenter.release()                                   # the presenter goes (it crashed)
        assert spa.emergency.presenter.refresh(force=True)
        assert spa.emergency.presenter.holding and len(spa.emergency.presenter.screens) == 1
        assert not lobby.emergency.presenter.holding
        # the screen shows the most important alert of both zones
        lobby.emergency.start(alert(id="ea_weather00001", kind="weather", title="SEVERE WEATHER WARNING"), "talio")
        spa.emergency.presenter.refresh(force=True)
        assert spa.emergency.presenter.screens[0].title.text().startswith("FIRE")
        # End here on the presenting zone's screen ends the message on this whole computer
        spa.emergency.end_here("hold")
        assert not spa.emergency.active()
        lobby.emergency.housekeeping()
        assert not lobby.emergency.state.has("ea_8f3k2m9q4x7c1v5b") and lobby.emergency.state.has("ea_weather00001")
    finally:
        done(lobby, spa)


def test_a_test_never_masks_a_real_alert_on_the_window(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        assert win.emergency.start(alert(id="ea_drill00000001", test=True), "local")[0]
        ok, reason = win.emergency.start(alert(), "talio")
        assert ok and [a["id"] for a in win.emergency.active()] == ["ea_8f3k2m9q4x7c1v5b"]
        ok, reason = win.emergency.start(alert(id="ea_drill00000002", test=True), "local")
        assert not ok and reason == "test"
        assert win.emergency.presenter.screens[0].title.text() == "FIRE – EVACUATE NOW"
    finally:
        done(win)


def test_the_window_cannot_be_quit_while_an_alert_is_active(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        del win.quit                                   # the real quit (make_zone replaced it)
        win.emergency.start(alert(), "talio")
        win.quit()
        assert not win.quitting
        win.close()
        assert win.emergency.active()
    finally:
        done(win)


def test_mac_pin_window_touches_nothing_unless_qt_runs_on_cocoa(qapp, monkeypatch):
    """On macOS CI (Qt offscreen) winId() is not an NSView: sending it Objective-C messages crashed the whole test run."""
    monkeypatch.setattr(ui.sys, "platform", "darwin")
    widget = QtWidgets.QWidget()
    monkeypatch.setattr(QtGui.QGuiApplication, "platformName", staticmethod(lambda: "offscreen"))
    import ctypes
    monkeypatch.setattr(ctypes.cdll, "LoadLibrary", lambda *a: (_ for _ in ()).throw(AssertionError("must not load objc")))
    assert ui.mac_pin_window(widget) is False
