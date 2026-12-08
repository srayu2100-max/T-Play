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
