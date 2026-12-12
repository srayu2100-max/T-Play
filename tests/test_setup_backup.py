"""Business setup (Talio Enterprise Suite types) and automatic configuration backups."""

import datetime as dt
import json
import os

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import backup, business
from tplay.settings import Settings

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_business_types():
    assert [business.name(k) for k in business.TYPES] == ["Hotel", "Business", "Retail Shop", "Restaurant / Bar",
                                                          "Spa", "Fitness & Gym", "Other Service"]
    assert business.place("hotel") == "outlet" and business.place("retail", plural=True) == "stores"
    assert business.place("", capital=True) == "Location" and "Lobby" in business.zone_ideas("hotel")


def test_backups_daily_before_update_and_pruned(tmp_path):
    folder = str(tmp_path)
    assert backup.daily(folder) is None                       # nothing to copy yet
    settings = Settings(folder)
    settings["volume"] = 21
    settings.save()
    monday = dt.datetime(2026, 12, 7, 9, 0)
    first = backup.daily(folder, monday)
    assert first and backup.daily(folder, monday.replace(hour=15)) is None      # once a day
    backup.make(folder, "before-update", monday.replace(hour=16))
    assert [r for _p, _w, r in backup.listing(folder)] == ["before-update", "daily"]
    with open(first, encoding="utf-8") as f:
        assert json.load(f)["volume"] == 21
    for day in range(1, 41):                                   # 40 more days of copies
        backup.daily(folder, monday + dt.timedelta(days=day))
    kept = backup.listing(folder)
    assert all(monday + dt.timedelta(days=40) - when <= dt.timedelta(days=30) for _p, when, _r in kept)
    assert "Before an update" in backup.describe(monday, "before-update")


def test_restore_a_backup(qapp, tmp_path, monkeypatch):
    from tplay.ui import SettingsDialog
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings["volume"] = 30
        win.settings.save()
        backup.make(win.settings.directory, "daily", dt.datetime(2026, 12, 1, 9, 0))
        win.settings["volume"] = 90
        win.settings["playlists"] = {}
        dialog = SettingsDialog(win.settings, win)
        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", staticmethod(lambda *a, **k: (a[3][-1], True)))
        monkeypatch.setattr("tplay.ui.SettingsDialog", lambda *a, **k: dialog)
        monkeypatch.setattr(dialog, "exec", lambda: (dialog.restore_backup(), dialog.result())[1])
        win.open_settings()
        assert win.settings["volume"] == 30 and win.volume.value() == 30
        assert "Evening lounge" in win.settings["playlists"]
        assert "before-restore" in [r for _p, _w, r in backup.listing(win.settings.directory)]   # can be undone
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_first_setup_sets_the_business(qapp, tmp_path):
    from tplay.setup_ui import BusinessSetupDialog
    win = make_window(tmp_path, "")
    try:
        win.zone = ""
        assert not win.settings["setup_done"]
        win.first_setup()
        dialog = win.setup_dialog
        assert dialog.isVisible() and not dialog.done_button.isEnabled()
        dialog.cards["hotel"].click()
        assert "Lobby" in dialog.ideas.text() and "outlet" in dialog.place_label.text()
        dialog.business_name.setText("Riverside Grand")
        dialog.place_name.setText("Main hotel")
        dialog.done_button.click()
        assert win.settings["business_type"] == "hotel" and win.settings["setup_done"]
        assert Settings(win.settings.directory)["business_name"] == "Riverside Grand"
        win.zones_page.refresh()
        assert win.zones_page.title.text() == "All outlets"
        assert "RIVERSIDE GRAND" in win.zones_page.section.text()
        assert win.zones_page.add_button.text() == "Add outlet by address"
        win.setup_dialog = None
        win.first_setup()                                      # not again
        assert win.setup_dialog is None

        win.settings["business_type"] = "retail"
        win.zones_page.refresh()
        assert win.zones_page.title.text() == "All stores"
        skipped = BusinessSetupDialog(Settings(str(tmp_path / "other")), first=True)
        skipped.skip()
        assert skipped.settings["setup_done"] and skipped.settings["business_type"] == ""
    finally:
        win.quitting = True
        if win.control:
            win.control.close()
        win.close()


def test_every_setup_button_works(qapp, tmp_path):
    from tplay.setup_ui import BusinessSetupDialog
    dialog = BusinessSetupDialog(Settings(str(tmp_path)), first=False)
    dialog.show()
    for key, card in dialog.cards.items():
        card.click()
        assert dialog.kind() == key and dialog.done_button.isEnabled()
    dialog.done_button.click()
    assert os.path.exists(os.path.join(str(tmp_path), "settings.json"))
