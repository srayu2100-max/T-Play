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
        assert in_background(lambda: netcontrol.request(address, "KEY-1")) == {"zone": "Lobby"}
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
