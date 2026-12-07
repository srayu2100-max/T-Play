"""Every button and menu item in every T-Play window: is it wired to something, and does clicking it work?

Dialogs, file pickers and web links are answered automatically so the clicks run unattended.
"""

import sys

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtGui, QtWidgets

from tplay import zones
from tplay.settings import Settings
from tplay.ui import AboutDialog, MainWindow, NetworkStreamDialog, SettingsDialog

from test_ui import FakePlayer


@pytest.fixture
def quiet(monkeypatch):
    """Answer every pop-up at once and collect errors raised inside button handlers."""
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: errors.append("%s: %s" % (kind.__name__, value)))
    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda self: QtWidgets.QDialog.Rejected)
    for name in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name, staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([], "")))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: ""))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", staticmethod(lambda *a, **k: ("", False)))
    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("", False)))
    monkeypatch.setattr(QtWidgets.QMenu, "exec", lambda self, *a, **k: None)
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", staticmethod(lambda url: True))
    monkeypatch.setattr(zones, "launch", lambda zone="", extra=(), popen=None: None)
    return errors


@pytest.fixture
def window(qapp, tmp_path, quiet):
    for name in ("a.mp3", "b.mp3", "c.mp3"):
        (tmp_path / name).write_bytes(b"x")
    settings = Settings(str(tmp_path / "config"))
    settings["autoplay_on_start"] = False
    settings["queue"] = [{"source": str(tmp_path / n), "artist": "Lumen Row", "album": "Slow Rivers"}
                         for n in ("a.mp3", "b.mp3", "c.mp3")]
    settings["playlists"] = {"Morning focus": settings["queue"][:2]}
    settings["schedule"] = [{"id": 1, "kind": "playlist", "source": "Morning focus", "name": "Morning focus",
                             "days": list(range(7)), "date": "", "start": "00:00", "end": "23:59", "volume": None,
                             "shuffle": False}]
    win = MainWindow(settings, FakePlayer())
    win.timer.stop()
    win.update_timer.stop()
    win.first_update_check.stop()
    win.schedule_timer.stop()
    win.first_schedule_run.stop()
    win.info_timer.stop()
    win.quit = lambda: None
    win.check_for_updates = lambda manual=False: None   # no real GitHub checks from the About button
    win.show()
    yield win
    win.quitting = True
    if win.widget:
        win.widget.close()
    win.close()


@pytest.fixture
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wired(button):
    meta = button.metaObject()
    for signature in ("clicked(bool)", "toggled(bool)", "pressed()"):
        if button.isSignalConnected(meta.method(meta.indexOfSignal(signature))):
            return True
    if button.group() is not None:          # handled by its button group (day tabs, kind choice)
        group = button.group()
        meta = group.metaObject()
        return any(group.isSignalConnected(meta.method(meta.indexOfSignal(sig)))
                   for sig in ("idClicked(int)", "buttonClicked(QAbstractButton*)", "idToggled(int,bool)"))
    return bool(isinstance(button, QtWidgets.QToolButton) and button.menu())


def name_of(button):
    return button.text() or button.accessibleName() or button.toolTip() or button.objectName() or "?"


def check_buttons(widget, errors, skip=()):
    """Click every visible button in widget. Returns the names of buttons that do nothing."""
    unwired = []
    buttons = [b for b in widget.findChildren(QtWidgets.QAbstractButton) if b.isVisibleTo(widget)]
    assert buttons, "no buttons found"
    for button in buttons:
        name = name_of(button)
        if name in skip or isinstance(button, (QtWidgets.QCheckBox, QtWidgets.QRadioButton)):
            continue
        if not wired(button):
            unwired.append(name)
            continue
        if isinstance(button, QtWidgets.QToolButton) and button.menu():
            continue   # opens a menu; its items are clicked in test_every_menu_item_works
        before = len(errors)
        button.click()
        QtWidgets.QApplication.processEvents()
        assert len(errors) == before, "Clicking %r failed: %s" % (name, errors[before:])
    return unwired


def test_every_main_window_button_works(window, quiet):
    # The search box's own clear button is part of Qt and has no label.
    unwired = check_buttons(window, quiet, skip=("Quit",))
    assert unwired == [], "Buttons that do nothing: %s" % unwired


def test_every_now_playing_button_works(window, quiet):
    window.show_now_playing()
    QtWidgets.QApplication.processEvents()
    page = window.views.widget(1)
    assert check_buttons(page, quiet) == []


def test_every_menu_item_works(window, quiet):
    actions = list(window.speed.menu().actions())
    if window.tray:
        actions += [a for a in window.tray_menu.actions() if a.text() != "Quit"]
    for action in actions:
        if action.isSeparator():
            continue
        before = len(quiet)
        action.trigger()
        QtWidgets.QApplication.processEvents()
        assert len(quiet) == before, "Menu item %r failed: %s" % (action.text(), quiet[before:])


def test_every_checkbox_changes_its_setting(window, quiet):
    for check, key in ((window.offline_check, "offline"), (window.shuffle_button, "shuffle"),
                       (window.repeat_button, "repeat")):
        start = window.settings[key]
        check.click()
        assert window.settings[key] != start, "%s did not change %s" % (name_of(check), key)
        check.click()
        assert window.settings[key] == start


def test_desktop_widget_buttons_work(window, quiet):
    window.toggle_widget()
    QtWidgets.QApplication.processEvents()
    assert check_buttons(window.widget, quiet) == []


@pytest.mark.parametrize("make", [
    lambda win: SettingsDialog(win.settings, win),
    lambda win: AboutDialog(win),
    lambda win: NetworkStreamDialog(win),
], ids=["settings", "about", "network-stream"])
def test_every_dialog_button_works(window, quiet, make):
    dialog = make(window)
    dialog.show()
    QtWidgets.QApplication.processEvents()
    assert check_buttons(dialog, quiet) == []
    dialog.close()


def test_table_right_click_menu(window, quiet):
    window.table.selectRow(1)
    menu = window.build_table_menu()
    items = {a.text(): a for a in menu.actions()}
    assert list(items) == ["Play", "Remove from queue"]
    items["Play"].trigger()
    assert window.current == 1
    before = len(window.queue)
    window.table.selectRow(2)
    window.build_table_menu().actions()[-1].trigger()
    assert len(window.queue) == before - 1 and not quiet
    window.table.selectRow(0)
    window.table.setRangeSelected(QtWidgets.QTableWidgetSelectionRange(0, 0, 1, 5), True)
    assert window.build_table_menu().actions()[-1].text() == "Remove 2 from queue"


def test_every_schedule_page_button_works(window, quiet):
    window.show_page(window.PAGE_SCHEDULE)
    QtWidgets.QApplication.processEvents()
    page = window.schedule_page
    assert page.day_table.rowCount() == 1                     # Edit and Delete buttons exist
    assert check_buttons(page, quiet) == []


@pytest.mark.parametrize("which", ["item", "hours"])
def test_schedule_window_buttons_work(window, quiet, which):
    from tplay.schedule_ui import OperatingHoursDialog, ScheduleItemDialog
    settings = window.settings
    dialog = (ScheduleItemDialog(window, settings, settings["schedule"], settings["schedule"][0])
              if which == "item" else OperatingHoursDialog(settings, window))
    dialog.show()
    QtWidgets.QApplication.processEvents()
    assert check_buttons(dialog, quiet) == []
    dialog.close()


def test_every_zone_controller_button_works(window, quiet):
    page = window.zones_page
    address = "10.0.0.7:47810"
    page.zones[address] = {"status": {"zone": "Spa", "outlet": "Main hotel", "state": "playing", "title": "Spa",
                                      "artist": "", "kind": "stream", "volume": 40, "muted": False,
                                      "schedule": "By schedule · until 22:00", "playlists": ["Calm"],
                                      "streams": [["http://x/stream", "Spa radio"]]},
                           "error": "", "seen": 0, "remote": True}
    sent = []
    page.send = lambda addr, action, value=None: sent.append((addr, action, value))
    page.ask = lambda addr: None
    window.show_page(window.PAGE_ZONES)
    QtWidgets.QApplication.processEvents()
    page.forget = lambda addr: sent.append((addr, "forget", None))
    for card in page.cards.values():
        card.forget.clicked.disconnect()
        card.forget.clicked.connect(lambda: page.forget(address))
    assert check_buttons(page, quiet) == []
    assert {a for _, a, _ in sent} >= {"previous", "next", "pause", "mute", "forget"}
    window.show_page(window.PAGE_SONGS)
