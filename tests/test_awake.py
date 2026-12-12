"""The computer is kept awake while music plays (awake.py)."""

from tplay.awake import KeepAwake


class FakeProcess:
    def __init__(self, command, **_kw):
        self.command, self.ended = command, False

    def terminate(self):
        self.ended = True


def test_macos_keeps_awake_with_caffeinate_and_lets_go():
    started = []
    keep = KeepAwake("darwin", runner=lambda c, **kw: started.append(FakeProcess(c)) or started[-1])
    keep.set(True)
    keep.set(True)                                  # asked twice: one caffeinate only
    assert len(started) == 1 and started[0].command[:3] == ["caffeinate", "-i", "-w"]
    keep.set(False)
    assert started[0].ended and not keep.on


def test_a_failure_never_stops_the_music():
    def broken(*_a, **_kw):
        raise OSError("no such program")
    keep = KeepAwake("darwin", runner=broken)
    keep.set(True)                                  # does not raise
    assert keep.on is False


def test_linux_inhibitor_tied_to_our_pid(monkeypatch):
    import os
    started = []
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    keep = KeepAwake("linux", runner=lambda c, **kw: started.append(FakeProcess(c)) or started[-1])
    keep.set(True)
    command = started[0].command
    assert command[0] == "systemd-inhibit" and "--pid=%d" % os.getpid() in command and "infinity" not in command
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/systemd-inhibit" if name == "systemd-inhibit" else None)
    other = KeepAwake("linux", runner=lambda c, **kw: started.append(FakeProcess(c)) or started[-1])
    other.set(True)
    assert started[1].command[-3:-1] == ["sh", "-c"] and str(os.getpid()) in started[1].command[-1]


def test_awake_keeps_the_reason(monkeypatch):
    def broken(*_a, **_kw):
        raise OSError("no such program")
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    keep = KeepAwake("linux", runner=broken)
    keep.set(True)
    assert "no such program" in keep.last_error
