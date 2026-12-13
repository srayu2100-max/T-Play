"""Regression tests for the advisor's review of the T-Play side (docs/design/emergency-review-tplay.md): C1, H1-H4, M1-M6."""

import json
import os
import sys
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
        if sys.platform != "win32":                                # Windows cannot delete a file its holder has open, so nobody can remove a live lock there
            os.remove(path)                                        # but a lock file that was removed is taken again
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


# ---- round 2 ---------------------------------------------------------------------------------------------------------------------------

def test_r2_2_a_flood_of_junk_datagrams_never_blocks_a_signed_one_and_shows_a_fault(qapp, tmp_path):
    config = [{"id": "u1", "name": "Gateway", "type": "udp", "kind": "shelter", "scope": "self"}]
    win = make_zone(tmp_path, "Lobby")
    win.settings.update({"emergency_inputs": config, "emergency_trigger_keys": {"u1": {"name": "g", "key": "U" * 32, "plain": False}},
                         "emergency_udp_port": 0})
    manager = win.emergency.inputs
    try:
        manager.restart()
        listener = manager.udp
        assert listener is not None
        for n in range(1000):                                     # 1,000 junk datagrams in one second, from many addresses
            listener.handle(b"junk %d" % n, "10.0.%d.%d" % (n // 250, n % 250))
        for n in range(300):
            listener.handle(json.dumps({"input": "u1", "action": "start", "v": 1, "ts": 1, "nonce": "%016x" % n, "sig": "00"}).encode(), "10.9.9.9")
        QtWidgets.QApplication.processEvents()
        assert manager.status()[0]["state"] == "fault: flooded"
        listener.handle(json.dumps(ei.signed_body("U" * 32, "u1", "start")).encode(), "10.9.9.9")      # the real one, from a flooded address
        assert wait_until(lambda: win.emergency.active(), 15)
        assert manager.status()[0]["state"] == "ok" and win.emergency.active()[0]["kind"] == "shelter"
    finally:
        done(win)


def test_r2_2_the_gate_has_no_cap_of_its_own():
    gate = ei.TriggerGate(lambda: {"a": {"key": "k" * 20, "plain": False}}, lambda: 1000.0)
    codes = {gate.verify("10.0.0.7", {"input": "a", "action": "start"}, "", udp=True)[0] for _ in range(500)}
    assert codes == {401}
    assert gate.verify("10.0.0.7", ei.signed_body("k" * 20, "a", "start", now=1000, nonce="e" * 16), "", udp=True)[0] == 200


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


# ---- R2-1: the last way out --------------------------------------------------------------------------------------------------------------

def make_state(base, zone=""):
    folder = os.path.join(base, "zones", zone) if zone else base
    state = em.EmergencyState(os.path.join(folder, "emergency"))
    state.start(alert(id=WORDS["A"]), "talio")
    state.start(alert(id=WORDS["B"], kind="weather", title="SEVERE WEATHER WARNING"), "local")
    state.set_player("lb72xyz9")
    state.note_input("in1", WORDS["B"])
    return folder


def test_r2_1_end_emergency_ends_the_state_on_disk_and_touches_nothing_else(tmp_path):
    base = str(tmp_path / "home")
    main, spa = make_state(base), make_state(base, "Spa")
    for folder in (main, spa):
        with open(os.path.join(folder, "settings.json"), "w") as f:
            f.write('{"zone_name": "x"}')
    em.write_active(base, "Main", [alert(id=WORDS["A"])])
    with open(os.path.join(em.shared_folder(base), "presenter.lock"), "w") as f:
        f.write("1\n")
    ended = em.end_local_state(base)
    assert ended == sorted([WORDS["A"], WORDS["B"]])
    for folder in (main, spa):
        data = json.load(open(os.path.join(folder, "emergency", "state.json")))
        assert data["active"] == [] and data["inputs"] == {} and data["player"] == "lb72xyz9"       # nothing else is lost
        assert data["memory"][WORDS["A"]][1] == "ended_here"
        assert open(os.path.join(folder, "settings.json")).read() == '{"zone_name": "x"}'
        again = em.EmergencyState(os.path.join(folder, "emergency"))
        assert again.entries == {} and not again.start(alert(id=WORDS["A"]), "talio")         # Talio listing it does not bring it back
    assert em.read_active(base) == [] and not os.path.exists(os.path.join(em.shared_folder(base), "presenter.lock"))
    assert em.end_local_state(base) == []                                                     # and again does nothing


def test_r2_1_the_command_refuses_while_t_play_runs_unless_told_to_stop_it(tmp_path, monkeypatch):
    from tplay import __main__ as main_module
    from tplay import zones
    base = str(tmp_path / "home")
    folder = make_state(base)
    out, sent = [], []
    monkeypatch.setattr(zones, "running_zones", lambda base=None: [""] if not sent else [])
    monkeypatch.setattr(zones, "send", lambda folder, message, timeout_ms=800: sent.append(message) or True)
    assert main_module.end_emergency_command(False, base=base, out=out.append) == 2
    assert "running" in out[0] and "--stop-first" in out[0] and sent == []
    assert json.load(open(os.path.join(folder, "emergency", "state.json")))["active"]            # nothing was changed
    out.clear()
    assert main_module.end_emergency_command(True, base=base, out=out.append) == 0
    assert sent == ["end-and-quit"] and "Start T-Play again" in out[0]
    assert json.load(open(os.path.join(folder, "emergency", "state.json")))["active"] == []
    out.clear()
    assert main_module.end_emergency_command(False, base=base, out=out.append) == 0 and "nothing was active" in out[0]


def test_r2_1_the_flag_exists_and_the_screen_text_matches_the_24_hour_rule(qapp, tmp_path):
    import subprocess
    import sys
    done_ = subprocess.run([sys.executable, "-m", "tplay", "--help"], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    assert "--end-emergency" in done_.stdout and "--stop-first" in done_.stdout
    assert "24 hours" in ui.EmergencyController.IN_TALIO and "returns if Talio" not in ui.EmergencyController.IN_TALIO
    text = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "EMERGENCY.md"), encoding="utf-8").read()
    for words in ("Ending a message when nothing else works", "--end-emergency", "state.json", "presenter.lock", "%APPDATA%"):
        assert words in text
    assert "--end-emergency" in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md"), encoding="utf-8").read()


def test_r2_1_a_running_window_ends_and_closes_on_the_stop_message(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        win.emergency.start(alert(id=WORDS["A"]), "talio")
        win.emergency.end_here_everywhere("command line")           # what "end-and-quit" does first
        assert not win.emergency.active() and win.emergency.state.ended_here() == [WORDS["A"]]
        del win.quit
        win.emergency.clearing = False
        win.quitting = False
        assert not win.emergency.blocking()
    finally:
        done(win)


# ---- the round 2 lows ----------------------------------------------------------------------------------------------------------------------

def test_r2_l2_the_pin_bar_closes_by_itself_and_every_screen_waits_while_one_is_busy(qapp, tmp_path, monkeypatch):
    win = make_zone(tmp_path, screens=two_screens)
    try:
        win.settings["emergency_pin"] = "87654321"
        win.emergency.start(alert(id=WORDS["B"]), "local")
        first, second = win.emergency.presenter.screens
        first.ask_pin("PIN?", lambda text: None)
        assert first.pin_timeout.isActive() and first.pin_timeout.interval() == 60000
        raised = []
        monkeypatch.setattr(second, "raise_", lambda: raised.append(1))
        second.show()
        for _ in range(8):
            second.on_timer()
        assert raised == []                                         # the other monitor leaves the keyboard alone
        first.pin_timeout.timeout.emit()
        assert not first.pin_bar.isVisibleTo(first)
        for _ in range(8):
            second.on_timer()
        assert raised                                               # and re-raises again once the PIN bar is gone
    finally:
        done(win)


@pytest.mark.skipif(sys.platform == "win32", reason="the test removes the lock file the presenter holds open to imitate another process taking over; "
                    "Windows refuses to delete an open file (WinError 32), so that situation cannot arise there")
def test_r2_l3_a_presenter_that_lost_its_lock_stops_showing_and_does_not_delete_the_new_holders_file(qapp, tmp_path):
    lobby = make_zone(tmp_path, "Lobby")
    try:
        lobby.emergency.start(alert(id=WORDS["B"]), "local")
        presenter = lobby.emergency.presenter
        assert presenter.holding and presenter.screens
        path = presenter.lock_path
        os.remove(path)
        with open(path, "w") as f:
            f.write("1\nsomeone\nelsewhere\n")                    # another process's lock file
        presenter.still_ours = lambda: False                           # (a second process cannot be made here)
        presenter.try_lock = lambda force=False: False                 # and it keeps the lock
        assert presenter.refresh(force=True) is False
        assert presenter.screens == [] and not presenter.holding
        assert os.path.exists(path) and open(path).read().startswith("1\n")      # its file was not removed
        assert presenter.orphans
    finally:
        done(lobby)


@pytest.mark.skipif(sys.platform == "win32", reason="the test removes the lock file the presenter holds open to imitate another process taking over; "
                    "Windows refuses to delete an open file (WinError 32), so that situation cannot arise there")
def test_final_a_release_on_exit_does_not_delete_a_lock_file_that_is_not_ours(qapp, tmp_path):
    lobby = make_zone(tmp_path, "Lobby")
    try:
        lobby.emergency.start(alert(id=WORDS["B"]), "local")
        presenter = lobby.emergency.presenter
        assert presenter.holding
        path = presenter.lock_path
        os.remove(path)
        with open(path, "w") as f:
            f.write("1\nsomeone\nelsewhere\n")
        presenter.still_ours = lambda: False
        presenter.release()                                            # what closing T-Play does
        assert not presenter.holding
        assert os.path.exists(path) and open(path).read().startswith("1\n")
    finally:
        done(lobby)


def test_r2_l4_a_contact_that_opened_during_a_power_cut_clears_the_restored_alert(qapp, tmp_path):
    from test_emergency_inputs import Clock as FakeClock, FakeReader
    clock, readers = FakeClock(), {}
    cfg = [{"id": "in1", "name": "Relay", "type": "serial", "device": "COM4", "line": "cts", "kind": "fire", "scope": "self",
            "steady_ms": 500, "on_release": "clear"}]
    win = make_zone(tmp_path, "Lobby")
    win.settings["emergency_inputs"] = cfg
    win.emergency.start(alert(id=WORDS["B"]), "local")
    win.emergency.state.note_input("in1", WORDS["B"])
    win.emergency.allclear_s = 0.05
    manager = win.emergency.inputs
    try:
        manager.close()
        manager.clock, manager.poll = clock, False
        manager.reader_factory = lambda c: readers.setdefault(c["id"], FakeReader(c))
        manager.restart()
        readers["in1"].level = False                                # the contact is open (it opened while T-Play was off)
        for _ in range(4):
            clock.now += 0.5
            manager.tick(clock.now)
        assert not win.emergency.active()
    finally:
        done(win)


def test_r2_l5_the_phone_all_clear_also_ends_lan_alerts_of_the_other_zones(qapp, tmp_path):
    lobby, spa = make_zone(tmp_path, "Lobby"), make_zone(tmp_path, "Spa")
    spa.emergency.allclear_s = lobby.emergency.allclear_s = 0.05
    try:
        lobby.emergency.start(alert(id=WORDS["A"]), "talio")           # the phone's own zone has only a Talio alert
        spa.emergency.start(alert(id=WORDS["B"], kind="weather", title="SEVERE WEATHER WARNING"), "lan")
        lobby.emergency.housekeeping()
        lobby.remote_emergency("emergency_clear", {"_role": "manager"})
        spa.emergency.housekeeping()
        assert not spa.emergency.active() and [a["id"] for a in lobby.emergency.active()] == [WORDS["A"]]
    finally:
        done(lobby, spa)


def test_r2_l1_the_ended_markers_are_kept_for_an_hour_only(qapp, tmp_path):
    win = make_zone(tmp_path)
    try:
        em.write_marker(win.emergency.base_dir, "ended", WORDS["A"], {"how": "pin"}, clock=lambda: time.time() - 7200)
        win.emergency.start(alert(id=WORDS["A"]), "local")
        win.emergency.housekeeping()
        assert win.emergency.state.has(WORDS["A"])                     # a two-hour-old marker no longer ends it
        screen = win.emergency.presenter.screens[0]
        assert "24 hours" in screen.end_button.toolTip() or "every zone" in screen.end_button.toolTip()
    finally:
        done(win)
