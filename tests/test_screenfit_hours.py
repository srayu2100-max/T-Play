"""Windows fit small screens; opening hours are quick to set (owner, 8 Dec 2026)."""

import datetime as dt

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore, QtWidgets

from tplay import schedule as sc
from tplay.schedule_ui import OperatingHoursDialog, TimeBox, parse_time
from tplay.settings import Settings
from tplay.widgets import fit_to_screen


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.mark.parametrize("typed,expected", [("7", "07:00"), ("730", "07:30"), ("7:30", "07:30"), ("7.30", "07:30"),
                                            ("19 45", "19:45"), ("2359", "23:59"), ("0", "00:00")])
def test_times_can_be_typed_the_way_people_write_them(typed, expected):
    assert parse_time(typed).toString("HH:mm") == expected


@pytest.mark.parametrize("typed", ["", "25", "7:75", "12345", "abc"])
def test_nonsense_is_not_a_time(typed):
    assert not parse_time(typed).isValid()


def test_a_time_box_takes_a_typed_time_and_refuses_nonsense(qapp):
    box = TimeBox("07:00")
    seen = []
    box.timeChanged.connect(lambda t: seen.append(t.toString("HH:mm")))
    box.setEditText("2130")
    box._typed()
    assert box.time().toString("HH:mm") == "21:30" and seen == ["21:30"]
    box.setEditText("99")
    box._typed()
    assert box.time().toString("HH:mm") == "21:30" and box.currentText() == "21:30"


def test_every_day_is_set_in_one_step(qapp, tmp_path):
    settings = Settings(str(tmp_path))
    dialog = OperatingHoursDialog(settings)
    dialog.use.setChecked(True)
    dialog.rows[6][0].setChecked(False)                 # Sunday closed before
    dialog.all_from.setTime(QtCore.QTime(9, 0))
    dialog.all_until.setTime(QtCore.QTime(22, 30))
    dialog.set_every_day(dialog.all_from.time(), dialog.all_until.time())
    dialog.apply()
    assert all(settings["hours"][str(d)] == ["09:00", "22:30"] for d in range(7))


def test_open_24_hours_means_always_open(qapp, tmp_path):
    settings = Settings(str(tmp_path))
    dialog = OperatingHoursDialog(settings)
    dialog.use.setChecked(True)
    dialog.set_every_day(QtCore.QTime(0, 0), QtCore.QTime(0, 0))
    dialog.apply()
    hours = sc.clean_hours(settings["hours"])
    for hour in (0, 3, 12, 23):
        assert sc.is_open(dt.datetime(2026, 12, 8, hour, 15), hours)


def test_a_big_window_is_made_to_fit_a_small_screen(qapp):
    win = QtWidgets.QMainWindow()
    win.resize(5000, 4000)
    win.setMinimumSize(4000, 3000)
    fit_to_screen(win)
    area = win.screen().availableGeometry()
    assert win.width() <= area.width() and win.height() <= area.height()
    assert win.x() >= area.left() and win.y() >= area.top()
