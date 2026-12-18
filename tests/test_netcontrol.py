"""Zone control between T-Play computers: the small web service, announcements and the controller page."""

import socket
import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import netcontrol
from tplay.settings import Settings
from tplay.ui import MainWindow

from test_ui import FakePlayer


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def in_background(func, timeout=10):
    """Run func on another thread while this (GUI) thread keeps answering, like a remote computer would."""
    box = []

    def work():
        try:
            box.append((True, func()))
        except Exception as error:
            box.append((False, error))
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    end = time.time() + timeout
    while thread.is_alive() and time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
    assert box, "no answer in time"
    ok, value = box[0]
    if not ok:
        raise value
    return value


def wait_until(check, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if check():
            return True
        time.sleep(0.02)
    return False


def test_key_and_address_helpers():
    key = netcontrol.new_key()
    assert len(key) == 19 and key.count("-") == 3 and key != netcontrol.new_key()
    assert netcontrol.normalise_address("10.0.0.5") == "10.0.0.5:47810"
    assert netcontrol.normalise_address(" http://10.0.0.5:47811/ ") == "10.0.0.5:47811"
    assert netcontrol.normalise_address("bar.local:47812") == "bar.local:47812"
    for bad in ("", "a b", "host:x", "host:0", ":47810"):
        assert netcontrol.normalise_address(bad) is None
    found = netcontrol.parse_announcement(b'{"tplay": 1, "port": 47811, "zone": "Spa"}', "10.0.0.9")
    assert found == ("10.0.0.9:47811", {"tplay": 1, "port": 47811, "zone": "Spa"})
    for bad in (b"junk", b'{"tplay": 1, "port": 80}', b'{"port": 47811}', b"\xff"):
        assert netcontrol.parse_announcement(bad, "10.0.0.9") is None


def test_server_needs_the_right_key(qapp):
    calls = []
    server = netcontrol.ControlServer("KEY-1", lambda: {"zone": "Lobby"},
                                      lambda action, value: calls.append((action, value)) or {"ok": action})
    try:
        address = "127.0.0.1:%d" % server.port
        assert netcontrol.FIRST_PORT <= server.port <= netcontrol.LAST_PORT
        assert in_background(lambda: netcontrol.request(address, "KEY-1"))["zone"] == "Lobby"
        assert in_background(lambda: netcontrol.command(address, "KEY-1", "volume", 40)) == {"ok": "volume"}
        assert calls == [("volume", 40)]
        with pytest.raises(PermissionError):
            in_background(lambda: netcontrol.request(address, "WRONG"))
        with pytest.raises(PermissionError):
            in_background(lambda: netcontrol.command(address, "", "pause"))
        assert calls == [("volume", 40)]                      # nothing ran without the key
    finally:
        server.close()


def test_two_servers_get_different_ports(qapp):
    first = netcontrol.ControlServer("k", dict, lambda a, v: {})
    second = netcontrol.ControlServer("k", dict, lambda a, v: {})
    try:
        assert first.port != second.port
    finally:
        first.close()
        second.close()


def test_announcement_arrives(qapp):
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind(("127.0.0.1", 0))
    except OSError:
        pytest.skip("no local UDP")
    port = listener.getsockname()[1]
    listener.settimeout(3)
    old = netcontrol.DISCOVERY_PORT
    netcontrol.DISCOVERY_PORT = port
    try:
        netcontrol.announce({"zone": "Spa", "outlet": "Main hotel"}, 47812, targets=("127.0.0.1",))
        data, sender = listener.recvfrom(4096)
    finally:
        netcontrol.DISCOVERY_PORT = old
        listener.close()
    address, info = netcontrol.parse_announcement(data, sender[0])
    assert address == "127.0.0.1:47812" and info["zone"] == "Spa" and info["outlet"] == "Main hotel"


def make_window(tmp_path, zone, playlists=None):
    settings = Settings(str(tmp_path / zone))
    settings["autoplay_on_start"] = False
    settings["auto_update"] = False
    songs = []
    for name in ("a.mp3", "b.mp3"):
        path = tmp_path / ("%s-%s" % (zone, name))
        path.write_bytes(b"x")
        songs.append({"source": str(path), "artist": "Lumen Row"})
    settings["queue"] = songs
    settings["playlists"] = playlists or {"Evening lounge": songs}
    settings["control_on"] = True
    settings["network_key"] = "TEST-KEY"
    settings["outlet_name"] = "Main hotel"
    settings["zone_name"] = zone
    win = MainWindow(settings, FakePlayer())
    for timer in (win.timer, win.update_timer, win.first_update_check, win.schedule_timer, win.first_schedule_run,
                  win.info_timer, win.announce_timer):
        timer.stop()
    win.quit = lambda: None
    return win


def test_a_window_can_be_controlled_from_elsewhere(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        assert win.control is not None
        address = "127.0.0.1:%d" % win.control.port
        status = in_background(lambda: netcontrol.request(address, "TEST-KEY"))
        assert status["zone"] == "Lobby" and status["outlet"] == "Main hotel"
        assert status["state"] == "stopped" and status["playlists"] == ["Evening lounge"]

        status = in_background(lambda: netcontrol.command(address, "TEST-KEY", "play"))
        assert status["state"] == "playing" and win.player.is_playing()
        status = in_background(lambda: netcontrol.command(address, "TEST-KEY", "volume", 35))
        assert status["volume"] == 35 and win.volume.value() == 35
        status = in_background(lambda: netcontrol.command(address, "TEST-KEY", "mute"))
        assert status["muted"] and win.volume.value() == 0
        status = in_background(lambda: netcontrol.command(address, "TEST-KEY", "mute"))
        assert not status["muted"] and win.volume.value() == 35
        status = in_background(lambda: netcontrol.command(address, "TEST-KEY", "pause"))
        assert status["state"] == "paused"
        status = in_background(lambda: netcontrol.command(address, "TEST-KEY", "play_stream",
                                                          "http://radio.example/stream"))
        assert status["kind"] == "stream" and win.queue[0].source == "http://radio.example/stream"
        assert ["http://radio.example/stream", ""] in [list(s) for s in status["streams"]] or status["streams"]
        status = in_background(lambda: netcontrol.command(address, "TEST-KEY", "play_playlist", "Evening lounge"))
        assert status["kind"] == "playlist" and len(win.queue) == 2
        with pytest.raises(Exception):
            in_background(lambda: netcontrol.command(address, "TEST-KEY", "play_playlist", "Nope"))
        with pytest.raises(Exception):
            in_background(lambda: netcontrol.command(address, "TEST-KEY", "format_disk"))

        win.settings["control_on"] = False                    # turning it off closes the service
        win.restart_control()
        assert win.control is None
    finally:
        win.quitting = True
        if win.control:
            win.control.close()
        win.close()


def test_controller_page_shows_and_controls_zones(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    spa = make_window(tmp_path, "Spa")
    lobby = make_window(tmp_path, "Lobby")
    try:
        lobby.show()
        page = lobby.zones_page
        # Typed-in address (as for another building) plus the zone found on this network.
        answers = iter([("127.0.0.1:%d" % spa.control.port, True), ("not an address!", True)])
        monkeypatch.setattr(QtWidgets.QInputDialog, "getText", staticmethod(lambda *a, **k: next(answers)))
        lobby.show_page(lobby.PAGE_ZONES)
        assert page.active
        page.add_address()
        page.add_address()                                    # a bad address is refused
        spa_address = "127.0.0.1:%d" % spa.control.port
        assert lobby.settings["remote_outlets"] == [spa_address]
        assert wait_until(lambda: (page.zones[spa_address]["status"] or {}).get("zone") == "Spa")
        card = page.cards[spa_address]
        assert card.play.isEnabled() and "Main hotel" in [b.text().split("  ")[0] for b in
                                                           page.findChildren(QtWidgets.QPushButton)]

        card.play.click()
        assert wait_until(lambda: spa.player.is_playing())
        assert wait_until(lambda: card.state == "playing")
        card.volume.setValue(20)
        card.volume.sliderReleased.emit()
        assert wait_until(lambda: spa.volume.value() == 20)
        index = card.music.findText("Playlist: Evening lounge")
        assert index > 0
        card.music.activated.emit(index)
        assert wait_until(lambda: card.state == "playing" and spa.queue[0].source.endswith("Spa-a.mp3"))
        page.pause_all.click()
        assert wait_until(lambda: not spa.player.is_playing())

        lobby.settings["network_key"] = "OTHER"               # a wrong key shows on the card
        page.poll()
        assert wait_until(lambda: "key" in page.zones[spa_address]["error"])
        assert "key" in card.pill.text().lower()

        page.forget(spa_address)
        assert spa_address not in page.zones and lobby.settings["remote_outlets"] == []
        lobby.show_page(lobby.PAGE_SONGS)
        assert not page.active
    finally:
        for win in (spa, lobby):
            win.quitting = True
            if win.control:
                win.control.close()
            win.close()


def test_controller_page_explains_the_network_key(qapp, tmp_path):
    win = make_window(tmp_path, "Bar")
    try:
        win.settings["network_key"] = ""
        win.settings["control_on"] = False
        win.restart_control()
        win.zones_page.refresh()
        assert "network key" in win.zones_page.notice.text()
        assert not win.zones_page.notice_box.isHidden()
    finally:
        win.quitting = True
        win.close()


def test_settings_checks_and_export(tmp_path):
    from tplay.settings import NOT_EXPORTED, accepts
    assert accepts("volume", 40) and not accepts("volume", "loud") and not accepts("volume", True)
    assert accepts("schedule_on", False) and not accepts("schedule_on", 1) and not accepts("nope", 1)
    settings = Settings(str(tmp_path))
    assert settings.update({"volume": 33, "repeat": "yes", "bogus": 1, "audio_output": "x"},
                           keys=None) == ["volume", "audio_output"]
    data = settings.export_data()
    assert data["volume"] == 33 and not any(key in data for key in NOT_EXPORTED)


def test_schedule_can_be_read_and_changed_from_elsewhere(qapp, tmp_path):
    win = make_window(tmp_path, "Spa")
    try:
        address = "127.0.0.1:%d" % win.control.port
        plan = in_background(lambda: netcontrol.command(address, "TEST-KEY", "get_plan"))
        assert plan["zone"] == "Spa" and plan["playlists"] == ["Evening lounge"] and plan["schedule"] == []
        item = {"id": 1, "kind": "playlist", "source": "Evening lounge", "name": "Evening lounge",
                "days": [0, 1, 2, 3, 4, 5, 6], "date": "", "start": "18:00", "end": "23:00", "volume": 40,
                "shuffle": False}
        plan = in_background(lambda: netcontrol.command(address, "TEST-KEY", "set_plan",
                                                        {"schedule": [item], "use_hours": True, "volume": 1}))
        assert plan["schedule"][0]["start"] == "18:00" and plan["use_hours"] is True
        assert win.settings["schedule"][0]["name"] == "Evening lounge" and win.settings["volume"] != 1  # only plan keys
        assert Settings(win.settings.directory)["use_hours"] is True                                  # saved
        with pytest.raises(Exception):
            in_background(lambda: netcontrol.command(address, "TEST-KEY", "set_plan", {"use_hours": "yes"}))
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_schedule_page_plans_and_copies_to_another_outlet(qapp, tmp_path, monkeypatch):
    from tplay import schedule_ui
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    spa = make_window(tmp_path, "Spa", playlists={"Spa calm": []})
    lobby = make_window(tmp_path, "Lobby")
    try:
        spa.settings["outlet_name"] = "City outlet"
        lobby.show()
        spa_address = "127.0.0.1:%d" % spa.control.port
        lobby.settings["remote_outlets"] = [spa_address]
        lobby.show_page(lobby.PAGE_SCHEDULE)
        page = lobby.schedule_page
        assert wait_until(lambda: page.zone_pick.findData("@" + spa_address) >= 0)
        assert "Spa · City outlet" in [page.zone_pick.itemText(i) for i in range(page.zone_pick.count())]

        page.choose_zone("@" + spa_address)                   # plan the Spa, at another outlet
        assert page.plan_settings()["zone"] == "Spa" and "Spa" in page.subtitle.text()
        page.set_automatic(False)
        assert spa.settings["schedule_on"] is False
        dialog = schedule_ui.ScheduleItemDialog(lobby, page.plan_settings(), [], None)
        assert [dialog.playlist.itemText(i) for i in range(dialog.playlist.count())] == ["Spa calm"]
        dialog.close()

        # Copy the lobby's schedule to the Spa.
        page.choose_zone(lobby.zone)
        lobby.settings["schedule"] = [{"id": 7, "kind": "stream", "source": "http://radio.example/s", "name": "Radio",
                                       "days": [0], "date": "", "start": "08:00", "end": "12:00", "volume": None,
                                       "shuffle": False}]
        monkeypatch.setattr(schedule_ui.CopyScheduleDialog, "exec", lambda self: QtWidgets.QDialog.Accepted)
        monkeypatch.setattr(schedule_ui.CopyScheduleDialog, "chosen", lambda self: ["@" + spa_address])
        page.copy_schedule()
        assert spa.settings["schedule"][0]["name"] == "Radio" and spa.settings["schedule_on"] is True
    finally:
        for win in (spa, lobby):
            win.quitting = True
            if win.control:
                win.control.close()
            win.close()


def test_silent_zone_warning(qapp, tmp_path):
    win = make_window(tmp_path, "Office")
    try:
        page = win.zones_page
        page.ALERT_AFTER = 0
        address = "10.0.0.9:47810"
        page.zones[address] = {"status": None, "error": "", "seen": 0, "remote": True}
        page.on_answer(address, None, "timed out")
        assert page.alert_box.isVisibleTo(page) and "not connected" in page.alert_text.text()
        playing = {"zone": "Bar", "outlet": "Riverside", "state": "playing", "schedule": "By schedule · until 23:00"}
        page.on_answer(address, playing, "")
        assert not page.alert_box.isVisibleTo(page) and "playing again" in win.statusBar().currentMessage()
        page.on_answer(address, dict(playing, state="paused"), "")
        assert "should be playing" in page.alert_text.text() and "Bar (Riverside)" in page.alert_text.text()
        page.on_answer(address, dict(playing, state="paused", schedule="Closed"), "")   # closed: no warning
        assert not page.alert_box.isVisibleTo(page)
        win.settings["zone_alerts"] = False
        page.on_answer(address, None, "timed out")
        assert not page.alert_box.isVisibleTo(page)
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_export_and_import_settings(qapp, tmp_path, monkeypatch):
    from tplay.ui import SettingsDialog
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes))
    win = make_window(tmp_path, "Lobby")
    other = make_window(tmp_path, "New")
    try:
        win.settings["volume"] = 42
        win.settings["audio_output"] = "usb-1"
        target = str(tmp_path / "backup.json")
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (target, "")))
        SettingsDialog(win.settings, win).export_settings()
        monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (target, "")))
        other.settings["playlists"] = {}
        dialog = SettingsDialog(other.settings, other)
        monkeypatch.setattr(dialog, "exec", lambda: (dialog.import_settings(), dialog.result())[1])
        monkeypatch.setattr(SettingsDialog, "__new__", lambda cls, *a, **k: dialog)
        monkeypatch.setattr("tplay.ui.SettingsDialog", lambda *a, **k: dialog)
        other.open_settings()
        assert other.settings["volume"] == 42 and other.volume.value() == 42
        assert "Evening lounge" in other.settings["playlists"] and other.settings["audio_output"] == ""
        assert Settings(other.settings.directory)["volume"] == 42
    finally:
        for w in (win, other):
            w.quitting = True
            if w.control:
                w.control.close()
            w.close()


def test_silent_zone_sends_email(qapp, tmp_path, monkeypatch):
    from tplay import mailer
    sent = []
    monkeypatch.setattr(mailer, "send", lambda values, subject, body, timeout=20: sent.append((values, subject)))
    win = make_window(tmp_path, "Office")
    try:
        win.settings.update({"email_on": True, "email_to": "owner@example.com", "smtp_user": "a@example.com",
                             "smtp_password": "pw"})
        page = win.zones_page
        page.ALERT_AFTER = 0
        address = "10.0.0.9:47810"
        page.zones[address] = {"status": None, "error": "", "seen": 0, "remote": True}
        page.on_answer(address, None, "timed out")
        assert wait_until(lambda: len(sent) == 1, 15) and "needs attention" in sent[0][1]
        page.on_answer(address, {"zone": "Bar", "state": "playing", "schedule": ""}, "")
        assert wait_until(lambda: len(sent) == 2, 15) and "playing again" in sent[1][1]
        win.settings["email_on"] = False
        page.on_answer(address, None, "timed out")
        QtWidgets.QApplication.processEvents()
        time.sleep(0.2)
        assert len(sent) == 2
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def remote_call(address, pin, path, body=None):
    import json as _json
    import urllib.error
    import urllib.request
    request = urllib.request.Request("http://%s%s" % (address, path), method="POST" if body is not None else "GET",
                                     data=_json.dumps(body).encode() if body is not None else None,
                                     headers={netcontrol.PIN_HEADER: pin, "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            text = response.read().decode()
            return response.status, (text if path in ("/", "/remote") else _json.loads(text))
    except urllib.error.HTTPError as error:
        return error.code, _json.loads(error.read().decode() or "{}")


def test_phone_remote_with_staff_and_manager_pins(qapp, tmp_path):
    win = make_window(tmp_path, "Pool")
    try:
        win.settings.update({"control_on": False, "remote_on": True, "staff_pin": "1111", "manager_pin": "9999",
                             "max_volume": 70})
        win.apply_limits()
        win.restart_control()
        address = "127.0.0.1:%d" % win.control.port
        assert win.remote_link().endswith(":%d/" % win.control.port)
        code, page = in_background(lambda: remote_call(address, "", "/"))
        assert code == 200 and "T-Play remote" in page
        code, status = in_background(lambda: remote_call(address, "1111", "/remote/status"))
        assert code == 200 and status["role"] == "staff" and "playlists" not in status and status["max_volume"] == 70
        code, status = in_background(lambda: remote_call(address, "1111", "/remote/command", {"action": "play"}))
        assert code == 200 and status["state"] == "playing"
        code, status = in_background(lambda: remote_call(address, "1111", "/remote/command",
                                                          {"action": "volume", "value": 95}))
        assert status["volume"] == 70                                     # the limit holds for phones too
        code, _ = in_background(lambda: remote_call(address, "1111", "/remote/command",
                                                     {"action": "play_playlist", "value": "Evening lounge"}))
        assert code == 403                                                # staff may not change the music
        code, status = in_background(lambda: remote_call(address, "9999", "/remote/command",
                                                          {"action": "play_playlist", "value": "Evening lounge"}))
        assert code == 200 and status["role"] == "manager" and status["playlists"] == ["Evening lounge"]
        code, _ = in_background(lambda: remote_call(address, "", "/status"))   # zone control stays off
        assert code == 401
        for _ in range(5):                                                # guessing PINs locks out for a minute
            assert in_background(lambda: remote_call(address, "0000", "/remote/status"))[0] == 401
        assert in_background(lambda: remote_call(address, "1111", "/remote/status"))[0] == 401
    finally:
        win.quitting = True
        if win.control:
            win.control.close()
        win.close()
