"""Settings survive restarts on venue computers (owner, 8 Dec 2026: "after restarting it asks to set up again")."""

import json
import os

from tplay import applog, backup
from tplay.settings import Settings


def test_saved_settings_come_back(tmp_path):
    s = Settings(str(tmp_path))
    s["setup_done"], s["business_type"] = True, "hotel"
    s.save()
    again = Settings(str(tmp_path))
    assert again["setup_done"] and again["business_type"] == "hotel" and again.load_result == "ok"
    assert os.path.isfile(tmp_path / "settings.bak.json")


def test_a_damaged_file_is_restored_from_the_second_copy(tmp_path):
    s = Settings(str(tmp_path))
    s["setup_done"], s["volume"] = True, 33
    s.save()
    (tmp_path / "settings.json").write_bytes(b"\x00" * 300)          # what a power cut can leave
    again = Settings(str(tmp_path))
    assert again["setup_done"] and again["volume"] == 33
    assert again.load_result == "restored from the second copy"
    assert json.loads((tmp_path / "settings.json").read_text())["setup_done"] is True   # written back
    assert any("restored" in line for line in applog.tail(folder=str(tmp_path)))


def test_with_both_files_gone_the_daily_backup_is_used(tmp_path):
    s = Settings(str(tmp_path))
    s["setup_done"], s["business_name"] = True, "Pullman"
    s.save()
    backup.make(str(tmp_path), "daily")
    os.remove(tmp_path / "settings.json")
    os.remove(tmp_path / "settings.bak.json")
    again = Settings(str(tmp_path))
    assert again["setup_done"] and again["business_name"] == "Pullman"
    assert again.load_result.startswith("restored from the backup of")


def test_a_brand_new_computer_starts_with_the_setup(tmp_path):
    s = Settings(str(tmp_path))
    assert s.load_result == "new" and not s["setup_done"]


def test_a_file_windows_holds_for_a_moment_is_still_saved(tmp_path, monkeypatch):
    s = Settings(str(tmp_path))
    real, calls = os.replace, []

    def busy(src, dst):                  # antivirus or indexing holds the file for the first two tries
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(13, "The process cannot access the file")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", busy)
    s["setup_done"] = True
    s.save()
    assert json.loads((tmp_path / "settings.json").read_text())["setup_done"] is True


def test_a_file_windows_never_lets_go_of_is_written_in_place(tmp_path, monkeypatch):
    s = Settings(str(tmp_path))
    s.save()

    def never(src, dst):
        raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(os, "replace", never)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    s["setup_done"] = True
    s.save()
    assert json.loads((tmp_path / "settings.json").read_text())["setup_done"] is True
    assert any("could not be replaced" in line for line in applog.tail(folder=str(tmp_path)))


def test_after_a_restart_no_setup_and_the_music_starts(tmp_path, monkeypatch):
    """Set up, quit, then start as Windows does at login (with --autoplay)."""
    import pytest
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from tplay.playlist import Track
    from tplay.ui import MainWindow
    from test_ui import FakePlayer

    def pump(ms):
        clock = QtCore.QElapsedTimer()
        clock.start()
        while clock.elapsed() < ms:
            app.processEvents()
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x")
    first = MainWindow(Settings(str(tmp_path / "home")), FakePlayer(), autoplay=False)
    first.first_setup()
    dialog = first.setup_dialog
    list(dialog.cards.values())[0].click()
    dialog.done_button.click()
    first.queue, first.current = [Track(str(song), "Song")], 0
    first.save_queue()
    first.quit()
    pump(300)
    player = FakePlayer()
    second = MainWindow(Settings(str(tmp_path / "home")), player, autoplay=True)
    second.first_setup()
    pump(2500)
    try:
        assert getattr(second, "setup_dialog", None) is None          # not asked again
        assert player.played == [str(song)]                           # and the music started by itself
    finally:
        second.quitting = True
        if second.control:
            second.control.close()
        second.close()


def test_the_first_setup_starts_t_play_with_the_computer(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from tplay import autostart
    from tplay.ui import MainWindow
    from test_ui import FakePlayer
    calls = []
    monkeypatch.setattr(autostart, "enable", lambda zone="", **_k: calls.append(zone))
    win = MainWindow(Settings(str(tmp_path / "home")), FakePlayer())
    try:
        win.first_setup()
        assert win.setup_dialog.start_with_computer.isChecked()          # on unless they untick it
        list(win.setup_dialog.cards.values())[0].click()
        win.setup_dialog.done_button.click()
        assert calls == [""] and win.settings["start_at_login"] and win.settings["autoplay_on_start"]
        assert Settings(str(tmp_path / "home"))["start_at_login"]
    finally:
        win.quitting = True
        if win.control:
            win.control.close()
        win.close()
