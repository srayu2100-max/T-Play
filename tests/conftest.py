import os

import pytest

# For the whole test run, not only inside each test: windows a test leaves open must never join the real Talio.
os.environ["TPLAY_NO_TALIO"] = "1"
os.environ["TPLAY_NO_SMOOTH"] = "1"
os.environ["TPLAY_NO_AWAKE"] = "1"      # tests never change the test computer's sleep settings     # older tests check the player opens the station link itself; test_smooth tests the buffer


@pytest.fixture(autouse=True)
def separate_settings_folder(tmp_path, monkeypatch):
    """Every test gets its own T-Play settings folder, never the real one."""
    monkeypatch.setenv("TPLAY_HOME", str(tmp_path / "t-play-home"))
    monkeypatch.setenv("TPLAY_NO_TALIO", "1")       # never join the real Talio from a test
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))  # "start with the computer" entries stay in the test


@pytest.fixture(autouse=True)
def stop_windows_left_open():
    """After each test, stop what every T-Play window it left open still runs, as Quit would: its control server,
    trigger listener, player and timers, and hide it. Left running, hundreds of them made the Windows test run so slow
    from 13 Dec that the network tests timed out (on Windows only; each test file passed alone). The windows are not
    closed: closing the last one would tell Qt the application is quitting, which later tests do not expect."""
    yield
    try:
        from PySide6 import QtCore, QtWidgets
    except ImportError:
        return
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    import sys
    ui = sys.modules.get("tplay.ui")
    for w in list(app.topLevelWidgets()):
        try:
            if ui is not None and isinstance(w, ui.MainWindow):
                if w.control:
                    w.control.close()
                    w.control = None
                w.emergency.inputs.close()
                w.player.stop()
                if w.smooth_server is not None:
                    w.smooth_server.close()
                    w.smooth_server = None
            for timer in w.findChildren(QtCore.QTimer):
                timer.stop()
            w.hide()
        except (RuntimeError, AttributeError):
            pass                    # already gone, or half-made by the test
