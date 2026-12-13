"""The single-copy socket cannot be taken first by another user (audit 19); zone names cannot stop alerts (audit 20)."""

import os
import socket
import stat
import sys

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import mailer, zones
from tplay.__main__ import single_instance

from test_netcontrol import make_window, wait_until


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


unix_only = pytest.mark.skipif(sys.platform == "win32", reason="Linux and macOS sockets")


@unix_only
def test_the_socket_lives_in_a_folder_only_this_user_can_write_to(tmp_path, monkeypatch):
    import shutil
    import tempfile
    # a short path under /tmp: a unix socket path must stay under 100 bytes, and macOS test folders are far longer
    runtime = tempfile.mkdtemp(prefix="tp", dir="/tmp")
    try:
        monkeypatch.setenv("XDG_RUNTIME_DIR", runtime)
        name = zones.socket_name(str(tmp_path / "config"))
        assert os.path.dirname(name) == runtime and name.endswith(".sock") and len(name) < 100
        os.chmod(runtime, 0o777)                                 # another user could add a socket here: not used
        assert os.path.dirname(zones.socket_name(str(tmp_path / "config"))) != runtime
    finally:
        shutil.rmtree(runtime, ignore_errors=True)


@unix_only
def test_a_socket_made_first_by_another_user_does_not_stop_t_play(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    tmp_path.chmod(0o700)
    folder = str(tmp_path / "config")
    name = zones.socket_name(folder)
    squatter = socket.socket(socket.AF_UNIX)
    squatter.bind(name)
    squatter.listen(5)
    try:
        os.chown(name, 12345, 12345)
    except PermissionError:
        squatter.close()
        pytest.skip("cannot make a file owned by another user here")
    squatter.settimeout(0.3)
    try:
        assert zones.foreign_socket(name)
        assert zones.send(folder, "show") is False               # nothing is sent to a stranger's socket
        server = single_instance(folder)
        assert server is not None                                # T-Play starts instead of "showing" the squatter
        assert server.isListening() and os.stat(name).st_uid == os.geteuid()
        assert stat.S_IMODE(os.stat(name).st_mode) & 0o077 == 0  # and its socket is this user's only
        with pytest.raises(socket.timeout):
            squatter.accept()                                    # the squatter never heard from us
        server.close()
    finally:
        squatter.close()


def test_two_copies_still_find_each_other(qapp, tmp_path):
    first = single_instance(str(tmp_path))
    assert first is not None
    assert single_instance(str(tmp_path)) is None
    first.close()


def test_an_alert_for_a_zone_with_a_line_break_in_its_name_is_still_sent(qapp, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda values, subject, body, timeout=20: sent.append(subject))
    win = make_window(tmp_path, "Office")
    try:
        win.settings.update({"email_on": True, "email_to": "owner@example.com", "smtp_user": "a@example.com",
                             "smtp_password": "pw"})
        page = win.zones_page
        page.ALERT_AFTER = 0
        address = "10.0.0.9:47810"
        page.zones[address] = {"status": None, "error": "", "seen": 0, "remote": True}
        page.names[address] = "Bar\r\nX"
        page.on_answer(address, {"zone": "Bar\r\nX", "outlet": "Bar X", "state": "paused",
                                 "schedule": "By schedule · until 23:00"}, "")
        assert wait_until(lambda: len(sent) == 1)
        assert sent == ["T-Play: Bar X needs attention"]                # the audit's example, exactly
        page.names["10.0.0.7:47810"] = mailer.one_line("Bar\r\nX")
        assert page.names["10.0.0.7:47810"] == "Bar X"
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_a_subject_with_line_breaks_is_made_one_line_even_if_a_name_got_through(monkeypatch):
    assert mailer.one_line("T-Play: Bar\r\nX needs attention") == "T-Play: Bar X needs attention"
    assert mailer.one_line(None) == "" and mailer.one_line("a b\x00c") == "a b c"
    seen = []

    class FakeSMTP:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, **k):
            pass

        def login(self, *a):
            pass

        def send_message(self, message, **k):
            seen.append(message["Subject"])
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    mailer.send({"email_to": "a@example.com", "smtp_host": "h", "smtp_port": 587, "smtp_user": "u", "smtp_password": "p",
                 "smtp_security": "starttls", "smtp_from": "n@example.com", "email_provider": "other"},
                "T-Play: Bar\r\nX needs attention", "body")
    assert seen == ["T-Play: Bar X needs attention"]


def test_an_update_that_needs_an_administrator_is_not_downloaded_again(qapp, tmp_path, monkeypatch):
    from tplay import updater
    win = make_window(tmp_path, "Lobby")
    downloads = []
    try:
        win.settings["auto_update"] = True
        monkeypatch.setattr(updater, "install_kind", lambda *a, **k: "setup")
        monkeypatch.setattr(updater, "installs_silently", lambda kind: True)

        def needs_admin(*a, **k):
            raise updater.NeedsAdministrator("This copy of T-Play is installed for every user: an administrator must update it.")
        monkeypatch.setattr(updater, "windows_install_scope", needs_admin)
        monkeypatch.setattr(updater, "download", lambda *a, **k: downloads.append(1))
        update = updater.Update("9.9.9", "https://github.com/x", "T-Play-Windows-Setup.exe", 10, "sha256:" + "0" * 64, "page")
        win.on_update_found(update, "", False)                         # the automatic check
        assert downloads == [] and win.settings["update_blocked_version"] == "9.9.9"
        assert "administrator" in win.update_text.text()
        win.on_update_found(update, "", False)                         # six hours later: nothing starts again
        assert downloads == [] and not win.updating
        # A later release is tried again.
        newer = updater.Update("9.9.10", update.url, update.name, 10, update.digest, "page")
        win.on_update_found(newer, "", False)
        assert win.settings["update_blocked_version"] == "9.9.10" and downloads == []
        assert "update_blocked_version" not in win.settings.export_data()
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_the_controller_says_which_zones_clock_is_wrong(qapp, tmp_path):
    win = make_window(tmp_path, "Office")
    try:
        page = win.zones_page
        address = "10.0.0.9:47810"
        page.zones[address] = {"status": None, "error": "", "seen": 0, "remote": True}
        page.on_answer(address, {"zone": "Bar", "outlet": "Bar", "state": "playing", "schedule": "", "clock_diff_s": 600}, "")
        message = win.statusBar().currentMessage()
        assert "Bar" in message and "10 minutes" in message and "clock" in message
    finally:
        win.quitting = True
        win.control.close()
        win.close()
