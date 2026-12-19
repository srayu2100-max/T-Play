"""The honesty sentence is on every document and screen of the emergency announcement, and the version is 0.6.0."""

import os

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import __version__
from tplay import emergency as em
from tplay.remote_page import PAGE

from test_emergency_ui import done, make_zone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SENTENCE = "This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan."


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def test_the_sentence_in_the_code_is_the_one_the_brief_names():
    assert em.HONESTY == SENTENCE


@pytest.mark.parametrize("parts", [("README.md",), ("docs", "TALIO-API.md"), ("docs", "ZONE-CONTROL.md"), ("docs", "EMERGENCY.md")])
def test_every_document_says_it_is_not_a_fire_alarm(parts):
    assert SENTENCE in read(*parts)


def test_the_emergency_document_covers_what_a_venue_needs():
    text = read("docs", "EMERGENCY.md")
    for words in ("**not** a fire alarm", "Per-platform checklist", "DTR", "volt-free", "X-Talio-Signature", "TPlayTrigger1",
                  "Node-RED", "Drills and tests", "must never be wired into a detection or sounder circuit", "installer** connects as a non-safety auxiliary output"):
        assert words in text, words
    assert "## Emergency (0.6.0)" in read("docs", "TALIO-API.md")
    for words in ("/wait", "/ack", "/raise", "status.emergency", "place.player", "emergency_audio"):
        assert words in read("docs", "TALIO-API.md")
    zone = read("docs", "ZONE-CONTROL.md")
    for words in ("/trigger", "emergency_start", "UDP", "emergency PIN", "never relays it again"):
        assert words in zone


def test_the_phone_page_the_panel_and_the_settings_page_say_it(qapp, tmp_path):
    assert SENTENCE in PAGE
    win = make_zone(tmp_path, "Lobby")
    try:
        panel = win.emergency.open_panel(run=False)
        texts = " ".join(w.text() for w in panel.findChildren(QtWidgets.QLabel))
        assert SENTENCE in texts
        from tplay.emergency_ui import EmergencySettingsPage
        page = EmergencySettingsPage(win.settings, win.emergency)
        assert SENTENCE in " ".join(w.text() for w in page.findChildren(QtWidgets.QLabel))
        panel.close()
    finally:
        done(win)


def test_the_version_is_0_6_0_or_newer():
    parts = __version__.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)
    assert tuple(int(p) for p in parts) >= (0, 6, 0)
