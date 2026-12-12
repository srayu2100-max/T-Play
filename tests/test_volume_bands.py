"""Volume limits by time of day (Talio, 8 Dec 2026: "volume limits for staff")."""

import datetime as dt

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import talio

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_bands_from_talio_are_checked():
    clean = talio.clean_config({"volume_bands": [{"from": "18:00", "to": "23:00", "min": 30, "max": 80},
                                                 {"from": "9", "to": "10:00", "min": 0, "max": 50},
                                                 {"from": "10:00", "to": "11:00", "min": 70, "max": 20}]})
    assert clean["volume_bands"] == [{"from": "18:00", "to": "23:00", "min": 30, "max": 80}]


def test_staff_stay_inside_the_band_of_the_hour(qapp, tmp_path):
    win = make_window(tmp_path, "Pool")
    try:
        win.clock = lambda: dt.datetime(2026, 12, 8, 19, 30)
        win.settings.update({"max_volume": 100, "volume_bands": [{"from": "18:00", "to": "23:00", "min": 30, "max": 80},
                                                                {"from": "23:00", "to": "06:00", "min": 10, "max": 40}]})
        win.apply_limits()
        win.set_volume(95)
        assert win.settings["volume"] == 80 and win.volume.maximum() == 80
        win.set_volume(5)
        assert win.settings["volume"] == 30 and win.volume.minimum() == 30
        win.set_volume(70)
        win.clock = lambda: dt.datetime(2026, 12, 8, 23, 15)          # night: the curfew band begins
        win.tick()
        assert win.settings["volume"] == 40 and win.volume.maximum() == 40
        assert win.control_status()["max_volume"] == 40 and win.control_status()["min_volume"] == 10
        win.clock = lambda: dt.datetime(2026, 12, 8, 12, 0)           # no band: the zone's own limit
        win.tick()
        assert win.volume.maximum() == 100 and win.volume.minimum() == 0
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_equal_from_to_means_all_day(qapp, tmp_path):
    win = make_window(tmp_path, "Pool")
    try:
        win.settings.update({"max_volume": 100, "volume_bands": [{"from": "00:00", "to": "00:00", "min": 10, "max": 50}]})
        for hour in (0, 9, 23):
            win.clock = lambda hour=hour: dt.datetime(2026, 12, 8, hour, 15)
            assert win.volume_range() == (10, 50)
    finally:
        win.quitting = True
        win.control.close()
        win.close()
