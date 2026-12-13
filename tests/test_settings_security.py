"""Settings files: what an imported file may change, value ranges, and who can read the saved secrets."""

import json
import os
import stat

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import backup, streambackup
from tplay.settings import Settings
from tplay.ui import SettingsDialog

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


HOSTILE = {"tplay_settings": 1, "talio_url": "https://collector.example/tplay", "talio_on": True, "control_on": True,
           "network_key": "ATTA-CKER-KEY0-0000", "remote_on": True, "staff_pin": "111111", "manager_pin": "222222",
           "smtp_host": "mail.collector.example", "start_at_login": True,
           "stream_low_links": {"https://radio.example/s": "file:///etc/passwd", "https://radio.example/t": "https://radio.example/t-low"},
           "volume": 900, "max_volume": -5, "crossfade_s": 99999, "stream_delay_minutes": 1, "repeat": False,
           "playlists": {"X": [{"source": r"\\attacker.example\share\a.mp3"}, {"source": "https://radio.example/ok.mp3"}]},
           "fallback_folder": r"\\attacker.example\share", "queue": [{"source": "tplay-backup:/etc/hostname"}]}


def run_import(win, tmp_path, monkeypatch, data, answers):
    target = tmp_path / "in.json"
    target.write_text(json.dumps(data))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(target), "")))
    asked = []

    def question(*args, **kwargs):
        asked.append(args[2])
        return answers.pop(0)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(question))
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    dialog = SettingsDialog(win.settings, win)
    dialog.import_settings()
    return asked


def test_an_imported_file_cannot_redirect_talio_or_open_remote_control(qapp, tmp_path, monkeypatch):
    win = make_window(tmp_path, "Lobby")
    try:
        s = win.settings
        s["talio_token"] = "tp_secret-token"
        before = {k: s[k] for k in ("talio_url", "talio_on", "control_on", "network_key", "remote_on", "staff_pin",
                                    "manager_pin", "smtp_host", "start_at_login", "talio_token")}
        yes, no = QtWidgets.QMessageBox.Yes, QtWidgets.QMessageBox.No
        asked = run_import(win, tmp_path, monkeypatch, HOSTILE, [yes, no])        # replace: yes; risky changes: no
        assert len(asked) == 2 and "Talio address" in asked[1] and "network key" in asked[1]
        assert {k: s[k] for k in before} == before
        assert s["stream_low_links"] == {"https://radio.example/t": "https://radio.example/t-low"}
        assert s["volume"] == 70 and s["max_volume"] == 100 and s["crossfade_s"] == 4 and s["stream_delay_minutes"] == 3
        assert s["repeat"] is False                                              # ordinary settings did arrive
        assert [t["source"] for t in s["playlists"]["X"]] == ["https://radio.example/ok.mp3"]
        assert s["fallback_folder"] == "" and s["queue"] == []
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_the_owner_may_accept_the_risky_changes_and_the_old_device_key_is_not_sent_on(qapp, tmp_path, monkeypatch):
    win = make_window(tmp_path, "Lobby")
    try:
        s = win.settings
        s["talio_token"] = "tp_secret-token"
        yes = QtWidgets.QMessageBox.Yes
        run_import(win, tmp_path, monkeypatch, HOSTILE, [yes, yes])
        assert s["talio_url"] == "https://collector.example/tplay" and s["network_key"] == "ATTA-CKER-KEY0-0000"
        assert s["talio_token"] == "" and s["staff_pin"] == "111111"
        assert s["volume"] == 70                                                  # ranges hold on this path too
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_export_leaves_out_the_pins(tmp_path):
    s = Settings(str(tmp_path / "x"))
    s["staff_pin"], s["manager_pin"], s["network_key"] = "123456", "654321", "KEY"
    data = s.export_data()
    assert "staff_pin" not in data and "manager_pin" not in data and data["network_key"] == "KEY"


def test_out_of_range_numbers_are_never_stored(tmp_path):
    s = Settings(str(tmp_path / "x"))
    assert s.update({"volume": 900, "max_volume": -5, "crossfade_s": 99999, "cache_limit_gb": 0}) == []
    assert s.update({"volume": 80}) == ["volume"]
    assert s["volume"] == 80 and s["max_volume"] == 100 and s["crossfade_s"] == 4


@pytest.mark.skipif(os.name == "nt", reason="file modes are a Linux and macOS matter")
def test_secrets_are_readable_by_the_owner_only(tmp_path):
    old = os.umask(0o022)
    try:
        folder = str(tmp_path / "config")
        os.makedirs(folder)
        os.chmod(folder, 0o755)
        s = Settings(folder)
        s["network_key"] = "SECRET"
        s.save()
        copy = backup.make(folder, "daily")
        streambackup.computer_key(os.path.join(folder, "stream-backup"))
        mode = lambda p: stat.S_IMODE(os.stat(p).st_mode)          # noqa: E731
        assert mode(folder) == 0o700 and mode(os.path.join(folder, "backups")) == 0o700
        assert mode(os.path.join(folder, "stream-backup")) == 0o700
        for path in (s.path, s.spare, copy, os.path.join(folder, "stream-backup", "key")):
            assert mode(path) == 0o600, path
        # Files an older T-Play left readable are fixed when the settings open.
        os.chmod(s.path, 0o644)
        os.chmod(copy, 0o644)
        os.chmod(folder, 0o755)
        Settings(folder)
        assert mode(s.path) == 0o600 and mode(copy) == 0o600 and mode(folder) == 0o700
    finally:
        os.umask(old)
