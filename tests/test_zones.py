import json
import os

from tplay import autostart, zones


def test_zone_names_and_folders(tmp_path):
    assert zones.safe_name("  Lobby / Bar ") == "Lobby - Bar"
    assert zones.safe_name("Spa: relax") == "Spa- relax"
    assert zones.zone_dir("", str(tmp_path)) == str(tmp_path)
    assert zones.zone_dir("Spa", str(tmp_path)) == os.path.join(str(tmp_path), "zones", "Spa")
    for name in ("Spa", "Lobby"):
        os.makedirs(os.path.join(tmp_path, "zones", name))
        (tmp_path / "zones" / name / "settings.json").write_text("{}")
    os.makedirs(os.path.join(tmp_path, "zones", "half-made"))      # no settings yet: not listed
    assert zones.list_zones(str(tmp_path)) == ["Lobby", "Spa"]
    assert zones.instance_name(str(tmp_path / "zones" / "Spa")) != zones.instance_name(str(tmp_path))


def test_launch_command_names_the_zone():
    assert zones.launch_command("Spa", ["--autoplay"])[-3:] == ["--zone", "Spa", "--autoplay"]
    assert "--zone" not in zones.launch_command("")


def test_each_zone_has_its_own_login_entry(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    home = str(tmp_path)
    assert autostart.command("Spa")[-3:] == ["--zone", "Spa", "--autoplay"]
    assert autostart.entry_name("Spa") == "T-Play (Spa)" and autostart.entry_name() == "T-Play"
    for platform in ("darwin", "linux"):
        autostart.enable(platform, home, zone="Spa")
        autostart.enable(platform, home)
        assert autostart.is_enabled(platform, home, zone="Spa") and autostart.is_enabled(platform, home)
        autostart.disable(platform, home, zone="Spa")
        assert not autostart.is_enabled(platform, home, zone="Spa") and autostart.is_enabled(platform, home)
    assert autostart.mac_plist_path(home, "Pool Bar").endswith("com.tplay.player.pool-bar.plist")


def test_only_one_zone_installs_an_update(tmp_path):
    base = str(tmp_path)
    assert zones.claim_update(base)
    assert not zones.claim_update(base)                          # another zone already is
    lock = os.path.join(base, zones.UPDATE_LOCK)
    os.utime(lock, (0, 0))                                       # a lock left from long ago
    assert zones.claim_update(base)


def test_other_zones_close_for_an_update_and_start_again(tmp_path):
    base = str(tmp_path)
    for name in ("Lobby", "Spa", "Pool"):
        os.makedirs(os.path.join(base, "zones", name))
        with open(os.path.join(base, "zones", name, "settings.json"), "w") as f:
            f.write("{}")
    running = {zones.zone_dir(z, base) for z in ("", "Lobby", "Spa")}   # Pool is set up but not running
    sent = []

    def sender(folder, message):
        sent.append((folder, message))
        return folder in running

    others = zones.prepare_update("Lobby", base, sender)
    assert sorted(others) == ["", "Spa"]
    assert (zones.zone_dir("Spa", base), "quit") in sent and (zones.zone_dir("", base), "quit") in sent
    assert (zones.zone_dir("Pool", base), "quit") not in sent
    with open(os.path.join(base, zones.RESTART_FILE), encoding="utf-8") as f:
        assert json.load(f)["zones"][0] == "Lobby"

    zones.claim_update(base)
    launched = []
    started, main_was_running = zones.resume_after_update(base, lambda z, extra: launched.append((z, extra)))
    assert sorted(started) == ["Lobby", "Spa"] and main_was_running
    assert all(extra == ["--autoplay"] for _, extra in launched)
    assert not os.path.exists(os.path.join(base, zones.RESTART_FILE))
    assert not os.path.exists(os.path.join(base, zones.UPDATE_LOCK))
    assert zones.resume_after_update(base, lambda *a: launched.append(a)) == ([], True)   # nothing pending


def test_instance_name_follows_the_disks_case_rules(tmp_path, monkeypatch):
    a, b = str(tmp_path / "Zones" / "Lobby"), str(tmp_path / "Zones" / "lobby")
    if os.name == "nt":
        assert zones.instance_name(a) == zones.instance_name(b)      # Windows: one folder, one instance
    else:
        assert zones.instance_name(a) != zones.instance_name(b)      # a case-sensitive disk: two folders
    monkeypatch.setattr(os.path, "normcase", lambda p: p.lower())     # whatever the system: case-insensitive
    assert zones.instance_name(a) == zones.instance_name(b)


def test_a_zone_name_that_differs_only_in_case_is_the_same_zone(tmp_path):
    base = str(tmp_path)
    os.makedirs(os.path.join(base, "zones", "Lobby"))
    with open(os.path.join(base, "zones", "Lobby", "settings.json"), "w") as f:
        f.write("{}")
    assert zones.existing_zone("lobby", base) == "Lobby" and zones.existing_zone("LOBBY ", base) == "Lobby"
    assert zones.existing_zone("Spa", base) == ""
