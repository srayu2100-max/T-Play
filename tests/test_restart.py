"""Talio's "restart" command: T-Play closes cleanly and starts itself again as a new process.
The new process is never really started here (zones.relaunch is replaced), and nothing uses a port or a shell."""

import datetime as dt
import json
import os
import sys
import time

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import talio, zones

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(seconds=0.6):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)


def iso(seconds_ago=0):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    window = make_window(tmp_path, "Lobby")
    window.spawned, window.closed = [], []
    monkeypatch.setattr(zones, "relaunch", lambda pid, zone="", extra=(), popen=None: window.spawned.append((pid, zone, list(extra))))
    window.quit = lambda: window.closed.append(True)
    yield window
    window.quitting = True
    window.control.close()
    window.close()


def result(win, ident):
    return [r for r in win.talio.results if r["id"] == ident][0]


def test_restart_is_a_known_command():
    assert "restart" in talio.COMMANDS


def test_a_fresh_restart_reports_ok_then_closes_and_starts_a_new_copy(win):
    win.show()
    win.talio.run({"id": "r1", "action": "restart", "value": None, "at": iso(5)})
    assert result(win, "r1") == {"id": "r1", "ok": True, "error": ""}      # queued for Talio before the window closes
    assert win.spawned == [(os.getpid(), "Lobby", ["--autoplay"])]          # the new copy is told which process to wait for
    assert win.player.state == "stopped"                                     # the music is stopped first
    assert win.closed == []                                                  # not closed in the same breath
    pump()
    assert win.closed == [True]                                              # closed a moment later, once
    saved = json.loads(open(os.path.join(win.settings.directory, "talio-restart.json")).read())
    assert saved["seen"] == ["r1"] and time.time() - saved["last"] < 30


def test_a_hidden_window_restarts_in_the_background(win):
    win.hide()
    win.talio.run({"id": "r1", "action": "restart"})
    assert win.spawned[0][2] == ["--autoplay", "--background"]


def test_a_command_older_than_five_minutes_is_ignored(win):
    win.talio.run({"id": "old", "action": "restart", "at": iso(301)})
    assert not result(win, "old")["ok"] and "older than 5 minutes" in result(win, "old")["error"]
    win.talio.run({"id": "new", "action": "restart", "at": iso(240)})
    assert result(win, "new")["ok"]
    assert len(win.spawned) == 1


def test_a_bad_time_is_ignored_but_no_time_is_accepted(win):
    win.talio.run({"id": "bad", "action": "restart", "at": "yesterday"})
    assert not result(win, "bad")["ok"] and win.spawned == []
    win.talio.run({"id": "plain", "action": "restart"})            # a Talio that does not send the time
    assert result(win, "plain")["ok"] and len(win.spawned) == 1


def test_the_same_command_is_not_run_twice(win):
    win.talio.run({"id": "r1", "action": "restart", "at": iso(1)})
    path = os.path.join(win.settings.directory, "talio-restart.json")
    record = json.loads(open(path).read())
    record["last"] = 0                                             # long ago: only the id is what stops it now
    open(path, "w").write(json.dumps(record))
    win.talio.run({"id": "r1", "action": "restart", "at": iso(1)})
    assert not win.talio.results[-1]["ok"] and "already handled" in win.talio.results[-1]["error"]
    assert len(win.spawned) == 1


def test_a_second_restart_right_after_the_first_is_refused(win):
    """A restart loop is impossible: the new copy finds the note on disk and ignores more restarts for two minutes."""
    win.talio.run({"id": "r1", "action": "restart", "at": iso(1)})
    win.talio.run({"id": "r2", "action": "restart", "at": iso(1)})
    assert not result(win, "r2")["ok"] and "a moment ago" in result(win, "r2")["error"]
    assert len(win.spawned) == 1
    path = os.path.join(win.settings.directory, "talio-restart.json")
    record = json.loads(open(path).read())
    record["last"] = time.time() - 121
    open(path, "w").write(json.dumps(record))
    win.talio.run({"id": "r3", "action": "restart", "at": iso(1)})
    assert result(win, "r3")["ok"] and len(win.spawned) == 2


def test_if_the_new_copy_cannot_start_this_one_keeps_running(win, monkeypatch):
    def broken(*a, **k):
        raise OSError("no such program")
    monkeypatch.setattr(zones, "relaunch", broken)
    win.talio.run({"id": "r1", "action": "restart", "at": iso(1)})
    assert not result(win, "r1")["ok"] and "could not start again" in result(win, "r1")["error"]
    pump()
    assert win.closed == []


def test_the_instance_lock_is_released_before_closing(win):
    class Server:
        closed = False

        def close(self):
            Server.closed = True
    win.instance_server = Server()
    win.talio.run({"id": "r1", "action": "restart", "at": iso(1)})
    assert Server.closed


def test_the_closing_message_carries_the_ok_result(win):
    win.talio.run({"id": "r1", "action": "restart", "at": iso(1)})
    body = win.talio.body("shutdown")
    assert body["event"] == "shutdown" and {"id": "r1", "ok": True, "error": ""} in body["results"]


def test_relaunch_command_for_a_source_run_and_a_frozen_build(monkeypatch):
    made = []

    def popen(command, **kwargs):
        made.append((command, kwargs))
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("_MEIPASS2", "/tmp/old")
    zones.relaunch(4321, "Spa", ["--autoplay"], popen=popen)
    command, kwargs = made[-1]
    assert command == [sys.executable, "-m", "tplay", "--zone", "Spa", "--after-pid", "4321", "--autoplay"]
    assert "_MEIPASS2" not in kwargs["env"] and kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert kwargs["stdin"] is not None
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    zones.relaunch(4321, "", [], popen=popen)
    assert made[-1][0] == [sys.executable, "--after-pid", "4321"]


def test_the_new_copy_waits_for_the_old_one_to_exit():
    states = iter([True, True, False])
    slept = []
    assert zones.wait_for_exit(7, alive=lambda pid: next(states), sleep=slept.append) is True
    assert len(slept) == 2
    ticks = iter(range(0, 1000))
    assert zones.wait_for_exit(7, timeout=5, alive=lambda pid: True, sleep=lambda s: None, clock=lambda: next(ticks)) is False


def test_a_dead_process_is_not_alive():
    assert zones.pid_alive(os.getpid()) is True
    assert zones.pid_alive(0) is False
