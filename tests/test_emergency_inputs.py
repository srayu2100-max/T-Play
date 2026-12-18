"""Relay contacts and supervision of emergency inputs: the logic with a moved clock, a serial port with an injected line
reader, GPIO with a fake gpioget (both libgpiod versions), faults and recovery. No hardware and no real port is opened."""

import os
import sys

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import emergency_inputs as ei

from test_emergency_ui import done, make_zone


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Clock:
    def __init__(self, now=10_000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeReader:
    """Stands in for a serial or GPIO reader: a level the test sets, and an error it can raise."""

    def __init__(self, cfg):
        self.cfg, self.level, self.error, self.opened, self.closed = cfg, False, None, 0, 0

    def open(self):
        self.opened += 1
        if self.error:
            raise self.error

    def read(self):
        if self.error:
            raise self.error
        return self.level

    def close(self):
        self.closed += 1


def contact_zone(tmp_path, clock, readers, **cfg):
    win = make_zone(tmp_path, "Lobby")
    inputs = [dict({"id": "in1", "name": "Fire panel relay", "type": "serial", "device": "COM4", "line": "cts", "kind": "fire",
                    "scope": "self", "steady_ms": 2000}, **cfg)]
    win.settings["emergency_inputs"] = inputs

    def factory(c):
        readers[c["id"]] = FakeReader(c)
        return readers[c["id"]]
    manager = win.emergency.inputs
    manager.clock, manager.reader_factory, manager.poll = clock, factory, False
    manager.restart()
    return win, manager


# ---- the contact logic ------------------------------------------------------------------------------------------------------

def test_the_line_must_be_steady_before_start_and_a_release_does_nothing_by_default():
    logic = ei.ContactLogic(2000)
    assert logic.update(False, 0) == [] and logic.update(True, 1) == []
    assert logic.update(True, 2.9) == []                       # 1.9 s: not yet
    assert logic.update(True, 3.0) == ["start"]
    assert logic.update(True, 10) == []                        # once
    assert logic.update(False, 11) == [] and logic.update(False, 20) == []      # on_release nothing
    assert logic.update(True, 30) == [] and logic.update(True, 32) == ["start"]   # a new closing is a new start


def test_a_short_blip_never_starts():
    logic = ei.ContactLogic(2000)
    assert logic.update(True, 0) == [] and logic.update(True, 1.5) == []
    assert logic.update(False, 1.6) == [] and logic.update(False, 10) == []
    assert logic.update(True, 11) == [] and logic.update(True, 12) == []


def test_release_with_clear_gives_the_all_clear_after_it_is_steady():
    logic = ei.ContactLogic(1000, "clear")
    logic.update(True, 0)
    assert logic.update(True, 1) == ["start"]
    assert logic.update(False, 5) == [] and logic.update(False, 5.5) == []
    assert logic.update(False, 6) == ["clear"]
    assert logic.update(False, 9) == []


def test_a_chattering_line_is_unstable_until_it_has_been_steady_for_thirty_seconds():
    logic = ei.ContactLogic(500)
    now, level = 0.0, False
    for _ in range(12):                                       # 12 changes in 12 seconds
        now += 1
        level = not level
        logic.update(level, now)
    assert logic.unstable
    held = level
    assert logic.update(held, now + 20) == [] and logic.unstable          # 20 s steady: still ignored (even when active)
    events = logic.update(held, now + 31)
    assert not logic.unstable and events == (["start"] if held else [])


# ---- a serial input on a window ---------------------------------------------------------------------------------------------

def test_a_serial_contact_starts_the_message_after_the_steady_time_and_a_person_ends_it(qapp, tmp_path):
    clock, readers = Clock(), {}
    win, manager = contact_zone(tmp_path, clock, readers)
    try:
        reader = readers["in1"]
        manager.tick(clock.now)
        assert manager.status()[0]["state"] == "ok" and reader.opened == 1 and manager.status()[0]["line"] == "open"
        reader.level = True
        manager.tick(clock.now)
        clock.now += 1.9
        manager.tick(clock.now)
        assert not win.emergency.active() and manager.status()[0]["line"] == "closed"
        clock.now += 0.2
        manager.tick(clock.now)
        got = win.emergency.active()
        assert got and got[0]["kind"] == "fire" and got[0]["origin"] == "contact" and got[0]["by"].startswith("Fire panel relay (")
        assert manager.status()[0]["last_signal"]
        # the contact opening again leaves the alert (a person gives the All clear)
        reader.level = False
        for _ in range(4):
            clock.now += 1
            manager.tick(clock.now)
        assert win.emergency.active()
        # closing again while it is still active starts nothing new
        reader.level = True
        for _ in range(4):
            clock.now += 1
            manager.tick(clock.now)
        assert len(win.emergency.active()) == 1
    finally:
        done(win)


def test_on_release_clear_gives_the_all_clear(qapp, tmp_path):
    clock, readers = Clock(), {}
    win, manager = contact_zone(tmp_path, clock, readers, on_release="clear", steady_ms=500)
    win.emergency.allclear_s = 0.05
    try:
        readers["in1"].level = True
        for _ in range(3):
            clock.now += 0.5
            manager.tick(clock.now)
        assert win.emergency.active()
        readers["in1"].level = False
        for _ in range(4):
            clock.now += 0.5
            manager.tick(clock.now)
        assert not win.emergency.active()
    finally:
        done(win)


def test_active_when_the_contact_opens_for_a_normally_closed_loop(qapp, tmp_path):
    clock, readers = Clock(), {}
    win, manager = contact_zone(tmp_path, clock, readers, active="open", steady_ms=500)
    try:
        readers["in1"].level = True                          # closed: all is well
        for _ in range(4):
            clock.now += 0.5
            manager.tick(clock.now)
        assert not win.emergency.active()
        readers["in1"].level = False                         # the loop opens (or a wire is cut)
        for _ in range(3):
            clock.now += 0.5
            manager.tick(clock.now)
        assert win.emergency.active()
    finally:
        done(win)


def test_a_missing_device_is_a_fault_that_is_retried_every_five_seconds_and_recovers(qapp, tmp_path):
    clock, readers = Clock(), {}
    win, manager = contact_zone(tmp_path, clock, readers)
    try:
        reader = readers["in1"]
        reader.error = FileNotFoundError("device not found")
        manager.tick(clock.now)
        assert manager.status()[0]["state"] == "fault: device not found"
        opened = reader.opened
        clock.now += 3
        manager.tick(clock.now)
        assert reader.opened == opened                       # not before 5 s
        clock.now += 2.5
        manager.tick(clock.now)
        assert reader.opened == opened + 1 and manager.status()[0]["state"] == "fault: device not found"
        reader.error = None
        clock.now += 5.5
        manager.tick(clock.now)
        assert manager.status()[0]["state"] == "ok" and manager.status()[0]["error"] == ""
        # a permission problem says what to do, and the fault reaches the status bar and the log once
        reader.error = PermissionError("no permission to use COM4 (on Linux, add this user to the dialout group)")
        reader.opened = 0
        clock.now += 5.5
        manager.tick(clock.now)
        assert "dialout" in manager.status()[0]["state"] and "COM4" in manager.fault_text or "Fire panel" in manager.fault_text
        assert "Emergency input fault" in win.statusBar().currentMessage()
    finally:
        done(win)


def test_a_chattering_contact_is_reported_as_unstable_and_recovers(qapp, tmp_path):
    clock, readers = Clock(), {}
    win, manager = contact_zone(tmp_path, clock, readers, steady_ms=500)
    try:
        for index in range(13):
            readers["in1"].level = bool(index % 2)
            clock.now += 1
            manager.tick(clock.now)
        assert manager.status()[0]["state"] == "fault: unstable" and not win.emergency.active()
        readers["in1"].level = False
        clock.now += 31
        manager.tick(clock.now)
        assert manager.status()[0]["state"] == "ok"
    finally:
        done(win)


def test_a_fault_is_written_to_the_log_once(qapp, tmp_path, monkeypatch):
    from tplay import applog
    lines = []
    monkeypatch.setattr(applog, "write", lambda text, folder=None: lines.append(text))
    clock, readers = Clock(), {}
    win, manager = contact_zone(tmp_path, clock, readers)
    try:
        readers["in1"].error = FileNotFoundError("device not found")
        for _ in range(5):
            manager.tick(clock.now)
            clock.now += 6
        assert [l for l in lines if "Fire panel relay" in l] == ["emergency input Fire panel relay: device not found"]
    finally:
        done(win)


def test_a_reader_that_cannot_be_made_is_a_fault_and_the_others_still_run(qapp, tmp_path):
    clock, readers = Clock(), {}
    win = make_zone(tmp_path, "Lobby")
    win.settings["emergency_inputs"] = [
        {"id": "in1", "name": "Bad", "type": "gpio", "device": "gpiochip0:17", "kind": "fire", "scope": "self"},
        {"id": "in2", "name": "Good", "type": "serial", "device": "COM5", "line": "dsr", "kind": "shelter", "scope": "self", "steady_ms": 500}]

    def factory(cfg):
        if cfg["id"] == "in1":
            raise ValueError("nope")
        readers[cfg["id"]] = FakeReader(cfg)
        return readers[cfg["id"]]
    manager = win.emergency.inputs
    manager.clock, manager.reader_factory, manager.poll = clock, factory, False
    try:
        manager.restart()
        states = {s["id"]: s["state"] for s in manager.status()}
        assert states["in1"] == "fault: nope" and states["in2"] == "ok"
        readers["in2"].level = True
        for _ in range(3):
            clock.now += 0.5
            manager.tick(clock.now)
        assert win.emergency.active()[0]["kind"] == "shelter"
    finally:
        done(win)


def test_an_input_that_is_switched_off_or_removed_is_closed(qapp, tmp_path):
    clock, readers = Clock(), {}
    win, manager = contact_zone(tmp_path, clock, readers)
    try:
        reader = readers["in1"]
        manager.tick(clock.now)
        win.settings["emergency_inputs"] = [dict(win.settings["emergency_inputs"][0], off=True)]
        manager.restart()
        assert reader.closed >= 1 and manager.status()[0]["state"] == "off" and manager.contacts == {}
        win.settings["emergency_inputs"] = []
        manager.restart()
        assert manager.status() == []
    finally:
        done(win)


# ---- supervision of network inputs ------------------------------------------------------------------------------------------------

def test_a_silent_integration_becomes_a_fault_and_a_heartbeat_brings_it_back(qapp, tmp_path):
    clock = Clock()
    win = make_zone(tmp_path, "Lobby")
    win.settings["emergency_inputs"] = [{"id": "in1", "name": "BMS", "type": "http", "kind": "weather", "scope": "self", "heartbeat_min": 5}]
    manager = win.emergency.inputs
    manager.clock, manager.poll = clock, False
    try:
        manager.restart()
        manager.tick(clock.now)
        clock.now += 4 * 60
        manager.tick(clock.now)
        assert manager.status()[0]["state"] == "ok"
        clock.now += 90
        manager.tick(clock.now)
        assert manager.status()[0]["state"] == "fault: no signal for 5 min"
        assert "Emergency input fault: BMS" in win.statusBar().currentMessage()
        manager.handle_action("in1", "heartbeat", "http")
        assert manager.status()[0]["state"] == "ok" and not win.emergency.active()
        clock.now += 6 * 60
        manager.tick(clock.now)
        assert manager.status()[0]["state"].startswith("fault: no signal")
        # the status that goes to Talio carries it
        assert win.talio_status()["emergency"]["inputs"][0]["state"].startswith("fault: no signal")
    finally:
        done(win)


# ---- GPIO (libgpiod command line tools, both versions) -------------------------------------------------------------------------------

def fake_gpioget(version, levels):
    calls = []

    def run(argv, timeout=3):
        calls.append(list(argv))
        if argv[1:] == ["--version"]:
            return 0, "gpioget (libgpiod) v%s\n" % version, ""
        value = levels[0]
        if version.startswith("2"):
            return 0, '"17"=%s\n' % ("active" if value else "inactive"), ""
        return 0, "%d\n" % value, ""
    return run, calls


def test_gpio_reads_both_libgpiod_versions_and_a_closed_contact_reads_low():
    levels = [0]
    run, calls = fake_gpioget("1.6.3", levels)
    reader = ei.GpioReader("gpiochip0:17", runner=run)
    assert reader.read() is True                               # low: the contact is closed
    assert calls[-1] == ["gpioget", "-B", "pull-up", "gpiochip0", "17"]
    levels[0] = 1
    assert reader.read() is False
    run, calls = fake_gpioget("2.1", levels)
    reader = ei.GpioReader("gpiochip0:17", runner=run)
    assert reader.read() is False
    assert calls[-1] == ["gpioget", "--bias=pull-up", "-c", "gpiochip0", "17"]
    levels[0] = 0
    assert reader.read() is True


def test_gpio_faults_are_plain_and_the_device_is_checked():
    def missing(argv, timeout=3):
        raise FileNotFoundError("no gpioget")
    reader = ei.GpioReader("gpiochip0:17", runner=missing, which=lambda name: None)
    with pytest.raises(FileNotFoundError, match="install gpiod"):
        reader.read()
    reader = ei.GpioReader("gpiochip0:17", runner=lambda argv, timeout=3: (1, "", "gpioget: cannot find line 17"), which=lambda n: "/usr/bin/gpioget")
    reader.version = 1
    with pytest.raises(FileNotFoundError, match="device not found"):
        reader.read()
    reader.runner = lambda argv, timeout=3: (0, "banana", "")
    with pytest.raises(ValueError):
        reader.read()
    for bad in ("gpiochip0; rm -rf /", "gpiochip0:17 18", "../x:1", "gpiochip0", "$(id):1"):
        with pytest.raises(ValueError):
            ei.GpioReader(bad)


def test_gpio_never_uses_a_shell():
    seen = {}

    class Done:
        returncode, stdout, stderr = 0, "1\n", ""

    def fake_run(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        return Done()
    import subprocess
    original = subprocess.run
    subprocess.run = fake_run
    try:
        ei.run_tool(["gpioget", "-B", "pull-up", "gpiochip0", "17"])
    finally:
        subprocess.run = original
    assert seen["shell"] is False and isinstance(seen["argv"], list)


# ---- a serial port on a real (pseudo) terminal ---------------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="a pseudo terminal is a Unix thing")
def test_the_serial_reader_refuses_anything_that_is_not_a_serial_port(tmp_path):
    plain = tmp_path / "file"
    plain.write_bytes(b"x")
    reader = ei.SerialReader(str(plain), "cts")
    with pytest.raises(OSError):
        reader.open()
    assert reader.handle is None
    with pytest.raises(FileNotFoundError, match="device not found"):
        ei.SerialReader(str(tmp_path / "ttyUSB9"), "cts").open()


@pytest.mark.skipif(sys.platform != "linux", reason="modem lines of a pseudo terminal are Linux-specific")
def test_the_serial_reader_reads_a_modem_line_of_a_pseudo_terminal():
    master, slave = os.openpty()
    try:
        reader = ei.SerialReader(os.ttyname(slave), "cts")
        reader.open()
        assert reader.read() in (True, False)               # a pty has no modem lines: the call works, the value is whatever it says
        reader.close()
        assert reader.handle is None
    except OSError:
        pytest.skip("this kernel's pseudo terminals do not support modem-line calls")
    finally:
        os.close(master)
        os.close(slave)


def test_inputs_cannot_name_a_directory_or_a_parent():
    base = {"id": "in1", "name": "x", "type": "serial", "line": "cts", "kind": "fire"}
    for device in ("/dev/..", "/dev/../etc/passwd", "COM4/../x", "/etc/passwd"):
        with pytest.raises(ValueError):
            ei.clean_input(dict(base, device=device))
    assert ei.clean_input(dict(base, device="/dev/ttyUSB0"))["device"] == "/dev/ttyUSB0"
    assert ei.clean_input(dict(base, device="/dev/cu.usbserial-1410"))["device"] == "/dev/cu.usbserial-1410"
    assert ei.clean_input(dict(base, device="\\\\.\\COM12"))["device"] == "\\\\.\\COM12"


# ---- the settings page --------------------------------------------------------------------------------------------------------------

def test_the_inputs_section_keeps_keys_secret_and_saves_what_was_edited(qapp, tmp_path):
    win = make_zone(tmp_path, "Lobby")
    try:
        from tplay.emergency_ui import InputsSection
        section = InputsSection(win.settings, win.emergency)
        assert section.inputs == [] and not section.buttons["edit"].isEnabled()
        section.inputs = [ei.clean_input({"id": "in1", "name": "BMS", "type": "http", "kind": "weather", "scope": "self"})]
        section.fill()
        section.list.setCurrentRow(0)
        assert section.buttons["key"].isEnabled() and not section.buttons["revoke"].isEnabled()
        section.keys["in1"] = {"name": "BMS", "key": ei.new_trigger_key(), "plain": False}
        section.fill()
        assert "key made" in section.list.item(0).text() and section.buttons["revoke"].isEnabled()
        assert section.apply() == ""
        assert win.settings["emergency_inputs"][0]["id"] == "in1" and win.settings["emergency_trigger_keys"]["in1"]["key"]
        assert section.keys["in1"]["key"] not in section.list.item(0).text()         # the key is never listed
        section.revoke_key()
        assert section.apply() == "" and win.settings["emergency_trigger_keys"] == {}
        assert win.settings["emergency_udp_port"] == 47801
        # keys and inputs are not exported or imported (settings.py)
        from tplay.settings import NOT_EXPORTED
        assert "emergency_trigger_keys" in NOT_EXPORTED and "emergency_inputs" in NOT_EXPORTED
    finally:
        done(win)


def test_the_udp_listener_survives_what_windows_raises_for_an_oversized_datagram():
    """Windows raises WSAEMSGSIZE (10040) when a datagram is bigger than the buffer, where Linux and macOS truncate it. That
    used to end the listener thread, so one oversized packet switched the UDP trigger off."""
    import socket as socket_module
    import threading as threading_module

    class WinError(OSError):
        winerror = 10040

    rejected = threading_module.Event()
    listener = ei.UdpListener("127.0.0.1", 0, gate=None, on_event=lambda *a: None)
    real_sock = listener.sock
    answers = [WinError(10040, "message too long"), ConnectionResetError(10054, "reset"), socket_module.timeout()]

    class FakeSock:
        def recvfrom(self, size):
            if answers:
                raise answers.pop(0)
            rejected.set()
            raise socket_module.timeout()

        def fileno(self):
            return 5

        def close(self):
            pass

    listener.stopped = True                       # stop the real thread, then run the loop here with the fake socket
    listener.thread.join(2)
    real_sock.close()
    listener.stopped = False
    listener.sock = FakeSock()
    seen = []
    listener.handle = lambda data, ip: seen.append(len(data))
    thread = threading_module.Thread(target=listener.run, daemon=True)
    thread.start()
    assert rejected.wait(3)                       # it went on after both errors
    listener.stopped = True
    thread.join(2)
    assert seen == [ei.MAX_DATAGRAM + 1]
