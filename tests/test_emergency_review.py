"""Regression tests for the advisor's review of the T-Play side (docs/design/emergency-review-tplay.md): C1, H1-H4, M1-M6."""

import json
import os
import time

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from PySide6.QtCore import Qt

from tplay import emergency as em
from tplay import emergency_inputs as ei
from tplay import emergency_ui as ui

from test_emergency_net import know, lan_zone
from test_emergency_talio import FakeTalio, em_answer, pump, wav_bytes, zone as talio_zone
from test_emergency_ui import Clock, FakeOutputs, alert, done, make_zone, two_screens
from test_netcontrol import wait_until

WORDS = {"A": "ea_talioalert0001", "B": "ea_localalert0002"}


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def panel_does_not_block(monkeypatch):
    monkeypatch.setattr(ui.EmergencyPanel, "exec", lambda self: 0)


# ---- C1: the All clear needs the hold and the PIN, and never ends a Talio alert ----------------------------------------------------

def test_c1_a_talio_alert_cannot_be_cleared_from_the_panel_the_phone_or_the_network(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.start(alert(id=WORDS["A"]), "talio")
        panel = win.emergency.open_panel(run=False)
        assert not panel.clear_button.isEnabled() and "Talio" in panel.clear_note.text()
        panel.clear_button.held.emit()
        assert win.emergency.active() and "Talio" in panel.message.text()
        with pytest.raises(ValueError, match="Talio"):
            win.remote_emergency("emergency_clear", {"_role": "manager"})
        assert win.emergency.clear_alerts() == [] and win.emergency.active()
        clear = {"v": 1, "ids": [WORDS["A"]], "at": em.now_iso(), "by": "x", "text": "", "false_alarm": False, "test": False}
        assert win.emergency.receive_clear(clear) == [] and win.emergency.active()      # a signed All clear from a peer cannot either
        win.emergency.reconcile({"seq": 99, "active": [alert(id=WORDS["A"], seq=17)], "cleared": []})
        assert win.emergency.active()
        # End here on this computer still works (and is the way out when Talio cannot be reached)
        assert win.emergency.request_end_here() and not win.emergency.active()
    finally:
        done(win)


def test_c1_a_mixed_all_clear_ends_only_local_alerts_and_tells_only_about_them(qapp, tmp_path):
    win = make_zone(tmp_path)
    win.emergency.allclear_s = 0.05
    try:
        win.emergency.start(alert(id=WORDS["A"]), "talio")
        win.emergency.start(alert(id=WORDS["B"], kind="weather", title="SEVERE WEATHER WARNING"), "local")
        sent, raised = [], []
        win.emergency.lan_ready = lambda: True
        win.emergency.targets = lambda scope="lan": ["127.0.0.1:1"]
        win.emergency.relay_alert = lambda alert, addresses=None, action="emergency_start", value=None: sent.append((action, value))
        win.emergency.clear_raised.connect(lambda clear: raised.append(clear))
        win.remote_emergency("emergency_clear", {"_role": "emergency"})
        assert [a["id"] for a in win.emergency.active()] == [WORDS["A"]]
        assert sent[0][0] == "emergency_clear" and sent[0][1]["ids"] == [WORDS["B"]]      # Talio's alert is not in what is relayed
        assert raised and raised[0]["ids"] == [WORDS["B"]]
        # an alert that came by the network is relayed on but Talio is not told about it
        sent.clear(), raised.clear()
        win.emergency.start(alert(id="ea_lanalert00003", kind="custom", title="ATTENTION", text="x"), "lan")
        win.emergency.clear_alerts()
        assert sent and sent[0][1]["ids"] == ["ea_lanalert00003"] and raised == []
    finally:
        done(win)


def test_c1_the_panels_all_clear_asks_for_the_hold_and_the_pin_by_the_same_rule_as_sending(qapp, tmp_path):
    win = make_zone(tmp_path)
    win.emergency.allclear_s = 0.05
    try:
        win.settings["manager_pin"] = "123456"
        win.emergency.start(alert(id=WORDS["B"]), "local")
        panel = win.emergency.open_panel(run=False)
        assert isinstance(panel.clear_button, ui.HoldButton) and panel.clear_button.hold_ms == 3000      # a hold, not a click
        asked = []
        win.emergency.pin_prompt = lambda text: asked.append(text) or "000000"
        panel.clear_button.held.emit()
        assert len(asked) == 1 and win.emergency.active() and "PIN is not right" in panel.message.text()      # a wrong PIN changes nothing
        win.emergency.pin_prompt = lambda text: None                    # cancelled
        panel.clear_button.held.emit()
        assert win.emergency.active()
        win.emergency.pin_prompt = lambda text: "123456"
        panel.clear_button.held.emit()
        assert not win.emergency.active()
        # no PIN set: a hold of 5 seconds, and nothing is asked
        win.settings["manager_pin"] = ""
        win.emergency.resume_music()
        win.emergency.start(alert(id="ea_localalert0004"), "local")
        asked.clear()
        panel.refresh()
        assert panel.clear_button.hold_ms == 5000
        panel.clear_button.held.emit()
        assert asked == [] and not win.emergency.active()
    finally:
        done(win)


def test_c1_the_phone_page_needs_a_hold_to_give_the_all_clear():
    from tplay.remote_page import PAGE
    assert "Hold to give the All clear" in PAGE and "confirm(\"Give the All clear" not in PAGE
    assert "lastBanner" in PAGE                      # an unchanged banner is not rebuilt, so a hold in progress survives a poll


# ---- H1: End here with two zones on one computer ----------------------------------------------------------------------------------

def test_h1_end_here_on_the_screen_ends_every_zone_of_the_computer(qapp, tmp_path):
    lobby, spa = make_zone(tmp_path, "Lobby"), make_zone(tmp_path, "Spa")
    try:
        lobby.emergency.start(alert(id=WORDS["A"], kind="weather", title="SEVERE WEATHER WARNING"), "local")
        spa.emergency.start(alert(id=WORDS["B"]), "local")                      # fire: the screen shows this one
        lobby.emergency.housekeeping()
        assert lobby.emergency.presenter.holding and lobby.emergency.presenter.screens[0].title.text().startswith("FIRE")
        screen = lobby.emergency.presenter.screens[0]
        lobby.emergency.screen_end_requested(screen)                            # no PIN set: the hold was enough
        assert not lobby.emergency.active()
        spa.emergency.housekeeping()
        assert not spa.emergency.active() and not spa.player.held
        lobby.emergency.housekeeping()
        assert lobby.emergency.presenter.screens == [] and not lobby.emergency.presenter.holding
    finally:
        done(lobby, spa)


# ---- H2: the PIN is typed on the message itself -------------------------------------------------------------------------------------

def test_h2_the_pin_is_asked_on_the_screen_and_the_screen_does_not_take_the_keyboard_back(qapp, tmp_path, monkeypatch):
    win = make_zone(tmp_path)
    try:
        win.settings["emergency_pin"] = "87654321"
        win.emergency.start(alert(id=WORDS["B"]), "local")
        screen = win.emergency.presenter.screens[0]
        calls = []
        monkeypatch.setattr(screen, "raise_", lambda: calls.append("raise"))
        monkeypatch.setattr(screen, "activateWindow", lambda: calls.append("activate"))
        screen.end_requested.emit()                                              # the hold is done
        assert screen.pin_bar.isVisibleTo(screen) and "activate" in calls          # once, to put the keyboard on the field
        calls.clear()
        screen.show()
        for _ in range(12):
            screen.on_timer()
        assert "activate" not in calls and "raise" not in calls                    # while the PIN is typed nothing moves the focus
        screen.pin_field.setText("87654321")
        QtTest.QTest.keyClick(screen.pin_field, Qt.Key_Return)
        assert not win.emergency.active() and win.emergency.presenter.screens == []
        # Escape cancels, and the message stays
        win.emergency.start(alert(id="ea_localalert0005"), "local")
        screen = win.emergency.presenter.screens[0]
        screen.end_requested.emit()
        QtTest.QTest.keyClick(screen.pin_field, Qt.Key_Escape)
        assert not screen.pin_bar.isVisibleTo(screen) and win.emergency.active()
    finally:
        done(win)


def test_h2_the_pin_dialog_of_the_panel_is_always_on_top_and_belongs_to_the_asker(qapp, monkeypatch):
    seen = {}

    def fake_exec(self):
        seen["parent"], seen["top"] = self.parent(), bool(self.windowFlags() & Qt.WindowStaysOnTopHint)
        return 0
    monkeypatch.setattr(QtWidgets.QInputDialog, "exec", fake_exec)
    holder = QtWidgets.QWidget()
    assert ui.ask_pin_dialog(holder, "PIN?") is None
    assert seen == {"parent": holder, "top": True}


# ---- H3: two monitors ----------------------------------------------------------------------------------------------------------------

def test_h3_a_mouse_hold_survives_focus_moving_between_monitors(qapp, tmp_path):
    win = make_zone(tmp_path, screens=two_screens)
    try:
        win.emergency.start(alert(id=WORDS["B"]), "local")
        screens = win.emergency.presenter.screens
        assert len(screens) == 2
        clock = Clock()
        button = screens[0].end_button
        button.clock = clock
        button.begin()
        for step in range(12):
            clock.now += 0.6
            for screen in screens:
                screen.beats = 3                                  # the 2-second timers of both monitors fire
                screen.on_timer()
            QtWidgets.QApplication.sendEvent(button, QtGui.QFocusEvent(QtCore.QEvent.FocusOut, Qt.ActiveWindowFocusReason))
            button.tick()
            if not button.holding():
                break
        assert not win.emergency.active()                          # no PIN set: the 5 s hold finished and ended the message
    finally:
        done(win)


def test_h3_the_timer_never_activates_a_window_and_a_keyboard_hold_still_ends_on_focus_loss(qapp, tmp_path, monkeypatch):
    win = make_zone(tmp_path, screens=two_screens)
    try:
        win.emergency.start(alert(id=WORDS["B"]), "local")
        screens = win.emergency.presenter.screens
        activated = []
        for screen in screens:
            monkeypatch.setattr(screen, "activateWindow", lambda: activated.append(1))
            screen.show()
            for _ in range(8):
                screen.on_timer()
        assert activated == []
        button = screens[0].end_button
        QtTest.QTest.keyPress(button, Qt.Key_Space)
        assert button.holding()
        QtWidgets.QApplication.sendEvent(button, QtGui.QFocusEvent(QtCore.QEvent.FocusOut, Qt.ActiveWindowFocusReason))
        assert not button.holding()                                # a keyboard hold ends when the focus goes
    finally:
        done(win)


# ---- H4: the All clear for everyone, on the full screen --------------------------------------------------------------------------------------

def test_h4_all_clear_for_everyone_from_the_senders_screen_ends_the_alert_on_another_zone(qapp, tmp_path):
    sender, receiver = lan_zone(tmp_path, "Front desk", manager_pin="123456"), lan_zone(tmp_path, "Spa")
    try:
        know(sender, receiver)
        result = sender.emergency.raise_alert("fire", origin="app", scope="lan")
        assert wait_until(lambda: receiver.emergency.active(), 15)
        screen = sender.emergency.presenter.screens[0]
        assert screen.clear_button.isVisibleTo(screen) and screen.end_button.isVisibleTo(screen)      # two separate, labelled controls
        assert "everyone" in screen.clear_button.text() and "this computer" in screen.end_button.text()
        sender.emergency.allclear_s = receiver.emergency.allclear_s = 0.05
        screen.clear_requested.emit()                                # the hold is done: the PIN is typed on the screen
        assert screen.pin_bar.isVisibleTo(screen) and sender.emergency.active()
        screen.pin_field.setText("000000")
        screen.pin_ok.click()
        assert sender.emergency.active() and "not right" in screen.say_label.text()
        screen.clear_requested.emit()
        screen.pin_field.setText("123456")
        screen.pin_ok.click()
        assert not sender.emergency.active()
        assert wait_until(lambda: not receiver.emergency.active(), 15)
        assert receiver.emergency.state.remembered(result["id"])
    finally:
        done(sender, receiver)


def test_h4_the_screen_offers_no_all_clear_for_a_talio_alert(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.start(alert(id=WORDS["A"]), "talio")
        screen = win.emergency.presenter.screens[0]
        assert not screen.clear_button.isVisibleTo(screen) and screen.end_button.isVisibleTo(screen)
        screen.clear_requested.emit()
        assert "Talio" in screen.say_label.text() and win.emergency.active()
        win.emergency.start(alert(id=WORDS["B"], kind="weather", title="SEVERE WEATHER WARNING"), "local")
        assert screen.clear_button.isVisibleTo(screen)
    finally:
        done(win)


# ---- M1: a clock jump ---------------------------------------------------------------------------------------------------------------

def test_m1_an_old_lock_file_does_not_make_a_second_presenter(qapp, tmp_path):
    lobby, spa = make_zone(tmp_path, "Lobby"), make_zone(tmp_path, "Spa")
    try:
        lobby.emergency.start(alert(id=WORDS["B"]), "local")
        assert lobby.emergency.presenter.holding
        path = lobby.emergency.presenter.lock_path
        long_ago = time.time() - 3600                              # what a clock correction looks like to Qt
        os.utime(path, (long_ago, long_ago))
        spa.emergency.start(alert(id="ea_localalert0006"), "local")
        assert spa.emergency.presenter.try_lock(True) is False and spa.emergency.presenter.screens == []
        assert lobby.emergency.presenter.holding and len(lobby.emergency.presenter.screens) == 1
        lobby.emergency.presenter.refresh(force=True)
        assert os.path.exists(path)                                # and the holder's lock is still there
        os.remove(path)                                            # but a lock file that was removed is taken again
        assert lobby.emergency.presenter.refresh(force=True) and os.path.exists(path)
    finally:
        done(lobby, spa)


# ---- M2: the business's own wording ------------------------------------------------------------------------------------------------------

def test_m2_the_texts_from_talio_are_used_for_alerts_raised_on_site(qapp, tmp_path):
    win = make_zone(tmp_path)
    win.emergency.allclear_s = 0.05
    try:
        win.settings["emergency_texts"] = {"fire": {"title": "ไฟไหม้ FIRE", "text": "ออกทางบันได", "text2": "Use the stairs."}}
        result = win.emergency.raise_alert("fire", origin="app", scope="self")
        got = win.emergency.state.get(result["id"])
        assert got["title"] == "ไฟไหม้ FIRE" and got["text"] == "ออกทางบันได" and got["text2"] == "Use the stairs."
        assert win.emergency.presenter.screens[0].body2.text() == "Use the stairs."
        win.emergency.end_here("hold")
        panel = win.emergency.open_panel(run=False)
        panel.choose("fire")
        assert "ไฟไหม้ FIRE" in panel.preview.text() and "Use the stairs." in panel.preview.text()
        panel.choose("shelter")                                   # no wording set for this kind: the built-in one
        assert "SHELTER IN PLACE" in panel.preview.text()
        win.emergency.end_here("hold")
        # what a person types (a manager's own text) is used as typed
        result = win.emergency.raise_alert("fire", text="Lift 2 is out", origin="phone", scope="self")
        assert win.emergency.state.get(result["id"])["text"] == "Lift 2 is out"
    finally:
        done(win)


# ---- M3: forged UDP addresses ---------------------------------------------------------------------------------------------------------------

def test_m3_bad_datagrams_from_an_address_do_not_lock_that_address_out_but_http_still_does():
    clock = [1000.0]
    gate = ei.TriggerGate(lambda: {"a": {"key": "k" * 20, "plain": False}}, lambda: clock[0])
    for n in range(ei.FAILS_PER_ADDRESS * 3):
        bad = ei.signed_body("z" * 20, "a", "start", now=1000, nonce="%016x" % n)
        assert gate.verify("10.0.0.5", bad, "", udp=True)[0] == 401
    good = ei.signed_body("k" * 20, "a", "start", now=1000, nonce="c" * 16)
    assert gate.verify("10.0.0.5", good, "", udp=True)[0] == 200                   # the real sender is not locked out
    for n in range(ei.FAILS_PER_ADDRESS):
        gate.verify("10.0.0.6", ei.signed_body("z" * 20, "a", "start", now=1000, nonce="%016x" % (n + 100)))
    assert gate.verify("10.0.0.6", ei.signed_body("k" * 20, "a", "start", now=1000, nonce="d" * 16))[0] == 429   # TCP: per address
    # only the whole UDP port is capped
    flood = [gate.verify("10.0.0.7", {"input": "a", "action": "start"}, "", udp=True)[0] for _ in range(ei.UDP_CHECKS_PER_SECOND + 5)]
    assert flood[-1] == 429
    clock[0] += 1.5
    assert gate.verify("10.0.0.7", ei.signed_body("k" * 20, "a", "start", now=clock[0], nonce="e" * 16), "", udp=True)[0] == 200


# ---- M4: a recording removed in Talio --------------------------------------------------------------------------------------------------------

def test_m4_a_recording_removed_in_talio_stops_playing_but_the_owners_own_stays(qapp, tmp_path):
    fake = FakeTalio()
    fake.files["fire.wav"] = wav_bytes()
    win = talio_zone(tmp_path, fake)
    try:
        own = tmp_path / "own.wav"
        own.write_bytes(wav_bytes())
        win.settings["emergency_sounds"] = {"weather": em.import_sound(str(own), win.settings.directory, "weather")}
        win.talio.note_emergency(None, em_answer(seq=2, setup={"emergency_audio": {"fire": fake.base + "/files/fire.wav"}}, setup_version="e1"))
        assert pump(lambda: (win.settings["emergency_sounds"] or {}).get("fire"))
        name = win.settings["emergency_sounds"]["fire"]
        folder = os.path.join(win.settings.directory, "emergency")
        assert os.path.exists(os.path.join(folder, name))
        win.talio.note_emergency(None, em_answer(seq=3, setup={"emergency_volume": 90}, setup_version="e2"))      # the recording is gone
        assert "fire" not in win.settings["emergency_sounds"] and not os.path.exists(os.path.join(folder, name))
        assert win.emergency.status()["sounds"]["fire"] == "tone" and win.emergency.status()["sounds"]["weather"] == "ready"
        # the business removed its whole set-up: Talio answers with an empty version and no setup object
        win.talio.note_emergency(None, em_answer(seq=4, setup={"emergency_audio": {"fire": fake.base + "/files/fire.wav"},
                                                                 "emergency_texts": {"fire": {"title": "X", "text": "y", "text2": ""}}},
                                                  setup_version="e3"))
        assert pump(lambda: (win.settings["emergency_sounds"] or {}).get("fire"))
        win.talio.note_emergency(None, em_answer(seq=5, setup_version=""))
        assert "fire" not in win.settings["emergency_sounds"] and win.settings["emergency_texts"] == {}
        assert win.settings["emergency_setup_version"] == "" and win.settings["emergency_sounds"].get("weather")
    finally:
        done(win)
        fake.close()


# ---- M5: music after a stream that was reconnecting ------------------------------------------------------------------------------------------

def test_m5_music_returns_after_the_all_clear_when_a_stream_was_reconnecting(qapp, tmp_path):
    win = make_zone(tmp_path)
    win.emergency.allclear_s = 0.05
    try:
        win.play_index(0)
        win.player.stop()
        win.active = False
        win.retry_timer.start(60000)                            # the stream dropped and is being retried
        win.emergency.start(alert(id=WORDS["B"]), "local")
        assert not win.retry_timer.isActive() and win.emergency.was_playing
        win.emergency.clear_alerts()
        win.emergency.resume_music()
        assert win.active and win.player.is_playing()
        # the same on the fallback folder
        win.emergency.start(alert(id="ea_localalert0007"), "local")
        win.emergency.end_here("hold")
        win.active = False
        win.on_fallback = True
        win.emergency.start(alert(id="ea_localalert0008"), "local")
        assert win.emergency.was_playing
        win.emergency.end_here("hold")
        win.on_fallback = False
    finally:
        done(win)


# ---- M6: a relay contact that is still closed after a restart --------------------------------------------------------------------------------

def test_m6_a_contact_still_closed_after_a_restart_gives_one_alert_and_its_release_clears_it(qapp, tmp_path):
    from test_emergency_inputs import Clock as FakeClock, FakeReader
    clock, readers = FakeClock(), {}
    win = make_zone(tmp_path, "Lobby")
    cfg = [{"id": "in1", "name": "Fire panel relay", "type": "serial", "device": "COM4", "line": "cts", "kind": "fire",
            "scope": "self", "steady_ms": 500, "on_release": "clear"}]
    win.settings["emergency_inputs"] = cfg

    def start(window):
        manager = window.emergency.inputs
        manager.close()                       # whatever the window made from the saved settings on its own
        manager.clock, manager.poll = clock, False
        manager.reader_factory = lambda c: readers.setdefault(c["id"], FakeReader(c))
        manager.restart()
        return manager
    try:
        manager = start(win)
        readers["in1"].level = True
        for _ in range(3):
            clock.now += 0.5
            manager.tick(clock.now)
        first = [a["id"] for a in win.emergency.active()]
        assert len(first) == 1
        # restart: the window is closed, a new one reads state.json (the relay is still closed)
        win.emergency.timer.stop()
        win.emergency.presenter.release()
        win.emergency.inputs.close()
        win.quitting = True
        win.close()
        again = make_zone(tmp_path, "Lobby")
        again.settings["emergency_inputs"] = cfg
        again.emergency.restore()
        assert [a["id"] for a in again.emergency.active()] == first
        assert again.emergency.raised_by == {"in1": first[0]}
        readers.clear()
        manager = start(again)
        readers["in1"].level = True
        for _ in range(4):
            clock.now += 0.5
            manager.tick(clock.now)
        assert [a["id"] for a in again.emergency.active()] == first                  # still one alert, not two
        again.emergency.allclear_s = 0.05
        readers["in1"].level = False
        for _ in range(4):
            clock.now += 0.5
            manager.tick(clock.now)
        assert not again.emergency.active()                                          # the release ended the restored one
        win = again
    finally:
        done(win)
