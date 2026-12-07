import pytest


@pytest.fixture(autouse=True)
def separate_settings_folder(tmp_path, monkeypatch):
    """Every test gets its own T-Play settings folder, never the real one."""
    monkeypatch.setenv("TPLAY_HOME", str(tmp_path / "t-play-home"))
    monkeypatch.setenv("TPLAY_NO_TALIO", "1")       # never join the real Talio from a test
