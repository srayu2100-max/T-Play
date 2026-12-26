"""T-Play was renamed Pulse (26 Dec 2026). The name is new everywhere people see it; what computers installed earlier
depend on is unchanged: their settings folder, the release files they update from, their login entry, their
single-copy lock, the product key and the Talio protocol. These tests pin both halves."""

import hashlib
import os
import re
import subprocess
import sys
import tarfile
import time
import types
from pathlib import Path

import pytest

import tplay
from tplay import autostart, settings, updater

ROOT = Path(__file__).resolve().parent.parent


# ---- the name ---------------------------------------------------------------------------------------------------

def test_the_name_is_pulse_and_the_old_name_is_kept_for_compatibility():
    assert tplay.APP_NAME == "Pulse" and tplay.LEGACY_NAME == "T-Play"
    assert "Pulse" in tplay.DISCLAIMER and "T-Play" not in tplay.DISCLAIMER


def test_the_old_name_is_left_only_where_old_installs_need_it():
    """Source files that still say "T-Play" are the ones that must: the settings folder, the login entries, the
    release files, the Talio User-Agent and the key of the stream recordings."""
    allowed = {"settings.py", "autostart.py", "updater.py", "talio.py", "streambackup.py", "__init__.py", "playlist.py",
               "smooth.py", "ui.py", "emergency.py"}      # the last four: the User-Agent that streams saw before
    found = {p.name for p in (ROOT / "tplay").glob("*.py") if "T-Play" in p.read_text(encoding="utf-8")}
    assert found <= allowed, "T-Play is still written in: %s" % sorted(found - allowed)
    for name in ("README.md", "docs/EMERGENCY.md", "docs/ZONE-CONTROL.md", "packaging/windows/READ ME.txt",
                 "packaging/t-play.desktop", "packaging/install-linux.sh"):
        text = (ROOT / name).read_text(encoding="utf-8")
        text = text.replace("srayu2100-max/T-Play", "")
        for line in text.splitlines():
            if "T-Play" in line:
                assert any(word in line for word in ("before", "renamed", "called", "old", "earlier")), (name, line)


def test_internal_names_did_not_change():
    from tplay import talio_licence
    assert "tplay" in talio_licence.PRODUCTS and talio_licence.PRODUCTS["tplay"] == "Pulse"
    assert autostart.LABEL == "com.tplay.player"
    assert updater.REPO == "srayu2100-max/T-Play" and updater.DEB_FOLDER == "/opt/t-play"
    assert updater.APP_ID == "{8C5E2F4A-6B1D-4C3E-9A7F-2D4B6E8F1A3C}"
    assert '"User-Agent": "T-Play/%s"' in (ROOT / "tplay" / "talio.py").read_text(encoding="utf-8")
    assert 'person=b"T-Play backup"' in (ROOT / "tplay" / "streambackup.py").read_text(encoding="utf-8")
    assert "AppId={{8C5E2F4A-6B1D-4C3E-9A7F-2D4B6E8F1A3C}" in (ROOT / "packaging" / "windows" / "Pulse.iss").read_text()


def test_the_one_copy_lock_name_is_the_same_as_before_the_rename(monkeypatch):
    from tplay import zones
    monkeypatch.setattr(zones.getpass, "getuser", lambda: "u")
    key = "u|%s" % os.path.normcase(os.path.abspath("/home/u/.config/t-play"))
    expected = "t-play-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    assert zones.instance_name("/home/u/.config/t-play") == expected     # an old install keeps its lock (and its zones')


# ---- the settings folder: old installs keep theirs, new installs get Pulse ----------------------------------------

SHAPES = {
    "win32": (lambda home: {"APPDATA": str(home / "AppData" / "Roaming")}, lambda home: home / "AppData" / "Roaming", "Pulse", "T-Play"),
    "darwin": (lambda home: {}, lambda home: home / "Library" / "Application Support", "Pulse", "T-Play"),
    "linux": (lambda home: {}, lambda home: home / ".config", "pulse-player", "t-play"),
}


@pytest.mark.parametrize("platform", sorted(SHAPES))
def test_settings_folder_new_install_old_install_and_both(tmp_path, platform):
    env_of, base_of, new_name, old_name = SHAPES[platform]
    home = tmp_path / "home"
    environ = env_of(home)
    base = base_of(home)
    new, old = base / new_name, base / old_name
    where = lambda: settings.config_dir(platform, str(home), environ)

    assert where() == str(new)                                   # nothing there: a new install uses Pulse
    old.mkdir(parents=True)
    (old / "settings.json").write_text("{}")
    assert where() == str(old)                                   # installed before the rename: the same folder
    assert where() == str(old)                                   # and again, nothing moved
    assert not new.exists() and (old / "settings.json").read_text() == "{}"
    new.mkdir()                                                  # an empty Pulse folder never hides the settings
    assert where() == str(old)
    (new / "settings.json").write_text("{}")                     # a Pulse folder that holds settings is the chosen one
    assert where() == str(new)
    assert settings.config_candidates(platform, str(home), environ) == (str(new), str(old))


def test_settings_folder_override_and_real_platform(tmp_path, monkeypatch):
    monkeypatch.setenv("TPLAY_HOME", str(tmp_path / "x"))
    assert settings.config_dir() == str(tmp_path / "x")
    monkeypatch.delenv("TPLAY_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "ad"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert os.path.basename(settings.config_dir()).lower() in ("pulse", "pulse-player")


def test_the_zone_folders_stay_under_the_old_folder(tmp_path, monkeypatch):
    from tplay import zones
    old = tmp_path / "t-play"
    (old / "zones" / "Lobby").mkdir(parents=True)
    (old / "zones" / "Lobby" / "settings.json").write_text("{}")
    monkeypatch.setattr(settings, "config_dir", lambda *a, **k: str(old))
    monkeypatch.setattr(zones, "config_dir", lambda *a, **k: str(old))
    assert zones.list_zones() == ["Lobby"] and zones.zone_dir("Lobby") == str(old / "zones" / "Lobby")


# ---- the updater finds both names ---------------------------------------------------------------------------------

def release(*names, tag="v9.9.9"):
    return {"tag_name": tag, "html_url": "https://example/r",
            "assets": [{"name": n, "browser_download_url": "http://127.0.0.1/%s" % n, "size": 5} for n in names]}


CASES = [("win32", None, "Pulse-Windows-Setup.exe", "T-Play-Windows-Setup.exe"),
         ("darwin", None, "Pulse-macOS.dmg", "T-Play-macOS.dmg"),
         ("linux", "appimage", "Pulse-Linux-x86_64.AppImage", "T-Play-Linux-x86_64.AppImage"),
         ("linux", "deb", "Pulse-Linux-amd64.deb", "T-Play-Linux-amd64.deb"),
         ("linux", "folder", "Pulse-Linux.tar.gz", "T-Play-Linux.tar.gz")]


@pytest.mark.parametrize("platform,kind,new,old", CASES)
def test_the_updater_accepts_both_names_and_prefers_pulse(monkeypatch, platform, kind, new, old):
    monkeypatch.setenv("TPLAY_PRETEND_VERSION", "0.0.1")
    assert updater.asset_name(platform, kind) == new and updater.asset_names(platform, kind) == [new, old]
    assert updater.check(release(old, "other.zip"), platform, kind).name == old        # a release made before the rename
    assert updater.check(release(new), platform, kind).name == new
    assert updater.check(release(old, new), platform, kind).name == new                # both: Pulse wins, in any order
    assert updater.check(release(new, old), platform, kind).name == new
    assert updater.check(release("nothing.zip"), platform, kind) is None
    assert updater.check(release(old, tag="v0.0.1"), platform, kind) is None           # not newer


def test_every_name_the_updater_accepts_is_a_file_the_build_publishes():
    """The workflow must produce the Pulse files, and the T-Play copies the computers installed before the rename
    look for, and attach both kinds to a release."""
    text = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    for platform, kind, new, old in CASES:
        assert new in text and old in text, (new, old)
    assert re.search(r"files: \|\n\s+Pulse-\*\.\*\n\s+T-Play-\*\.\*", text)
    assert re.search(r"path: \|\n\s+Pulse-\*\.\*\n\s+T-Play-\*\.\*", text)
    assert "--name Pulse" in text and "--name T-Play" not in text
    assert "com.tplay.player" in text                                     # the macOS bundle id is unchanged
    assert "Package: t-play" in text and "/opt/t-play" in text           # so is the .deb package


def make_archive(tmp_path, top, program, with_link=False):
    src = tmp_path / "src" / top
    src.mkdir(parents=True)
    (src / program).write_text("#!/bin/sh\necho new\n")
    os.chmod(src / program, 0o755)
    if with_link:
        os.symlink(program, src / "T-Play")
    archive = tmp_path / "update.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(src, arcname=top)
    return archive


def run_linux_update(tmp_path, installed_program, archive):
    installed = tmp_path / "apps" / "T-Play"
    installed.mkdir(parents=True)
    (installed / installed_program).write_text("#!/bin/sh\necho old\n")
    os.chmod(installed / installed_program, 0o755)
    running = subprocess.Popen(["sleep", "1"])
    log = updater.install(str(archive), "folder", executable=str(installed / installed_program), relaunch=False,
                          log_folder=str(tmp_path), pid=running.pid)
    running.wait()
    for _ in range(100):
        if os.path.exists(log) and re.search(r"installed|could not|no Pulse", Path(log).read_text()):
            break
        time.sleep(0.1)
    return installed, Path(log).read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="the Linux helper is a shell script")
@pytest.mark.parametrize("top,program,link", [("Pulse", "Pulse", False), ("T-Play", "Pulse", True), ("T-Play", "T-Play", False)])
def test_the_linux_helper_takes_the_pulse_archive_and_the_compatibility_one(tmp_path, top, program, link):
    """An old install (its folder and program named T-Play) updates from either archive and can still be started
    by the old name (menu entries and login entries made before the rename use it)."""
    installed, log = run_linux_update(tmp_path, "T-Play", make_archive(tmp_path, top, program, link))
    assert "installed" in log, log
    assert sorted(os.listdir(tmp_path / "apps")) == ["T-Play"]          # the folder keeps its name; no leftovers
    started = subprocess.run([str(installed / "T-Play")], capture_output=True, text=True).stdout.strip()
    assert started == "new"
    if program == "Pulse":
        assert (installed / "Pulse").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the Linux helper is a shell script")
def test_the_linux_helper_refuses_an_archive_with_no_app(tmp_path):
    installed, log = run_linux_update(tmp_path, "T-Play", make_archive(tmp_path, "Other", "Other"))
    assert "no Pulse app" in log
    assert (installed / "T-Play").read_text().endswith("old\n")


def test_the_mac_and_deb_helpers_know_both_names():
    assert "Pulse.app T-Play.app" in updater.MAC_HELPER
    assert 'program="$target/Pulse"; [ -x "$program" ] || program="$target/T-Play"' in updater.DEB_HELPER
    for script in (updater.MAC_HELPER, updater.LINUX_HELPER, updater.DEB_HELPER, updater.APPIMAGE_HELPER):
        if sys.platform != "win32":
            assert subprocess.run(["/bin/sh", "-n", "-c", script], capture_output=True).returncode == 0


# ---- the login entries ----------------------------------------------------------------------------------------

class FakeRegistry:
    """Just enough of winreg for the Run key, kept in a dictionary."""
    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE, KEY_READ, REG_SZ = 2, 1, 1

    def __init__(self):
        self.values = {}

    def _key(self):
        registry = self

        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False
        key = Key()
        key.registry = registry
        return key

    def OpenKey(self, root, path, reserved=0, access=0):
        return self._key()

    CreateKeyEx = OpenKey

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], 1

    def SetValueEx(self, key, name, reserved, kind, value):
        self.values[name] = value

    def DeleteValue(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


@pytest.fixture
def registry(monkeypatch):
    fake = FakeRegistry()
    monkeypatch.setitem(sys.modules, "winreg", fake)
    return fake


OLD_CMD = r'"C:\Users\u\AppData\Local\Programs\T-Play\T-Play.exe" --autoplay'
NEW_CMD = [r"C:\Users\u\AppData\Local\Programs\T-Play\Pulse.exe", "--autoplay"]
NEW_TEXT = r'C:\Users\u\AppData\Local\Programs\T-Play\Pulse.exe --autoplay'


def test_windows_entry_names():
    assert autostart.entry_name() == "Pulse" and autostart.entry_name("Lobby") == "Pulse (Lobby)"
    assert autostart.legacy_entry_name() == "T-Play" and autostart.legacy_entry_name("Lobby") == "T-Play (Lobby)"


@pytest.mark.parametrize("zone", ["", "Lobby"])
def test_an_old_windows_login_entry_is_found_and_replaced_not_doubled(registry, zone):
    old = autostart.legacy_entry_name(zone)
    registry.values[old] = OLD_CMD
    assert autostart.is_enabled("win32", zone=zone)                            # found
    assert autostart.current_command("win32", zone=zone) == OLD_CMD
    assert autostart.reconcile("win32", cmd=NEW_CMD + (["--zone", zone] if zone else []), zone=zone) is True
    assert old not in registry.values                                           # the old one is gone
    assert list(registry.values) == [autostart.entry_name(zone)]                # exactly one entry, under the new name
    assert autostart.reconcile("win32", cmd=NEW_CMD + (["--zone", zone] if zone else []), zone=zone) is False   # stable


def test_enable_and_disable_on_windows_clear_both_names(registry):
    registry.values.update({"T-Play": OLD_CMD, "T-Play (Lobby)": OLD_CMD, "Other app": "x"})
    autostart.enable("win32", cmd=NEW_CMD)
    assert sorted(registry.values) == ["Other app", "Pulse", "T-Play (Lobby)"]   # only this zone's own old entry went
    autostart.disable("win32")
    assert sorted(registry.values) == ["Other app", "T-Play (Lobby)"]
    autostart.disable("win32", zone="Lobby")
    registry.values["T-Play"] = OLD_CMD
    autostart.disable("win32")
    assert sorted(registry.values) == ["Other app"] and not autostart.is_enabled("win32")


def test_a_new_windows_entry_wins_over_an_old_one_that_is_still_there(registry):
    registry.values.update({"T-Play": OLD_CMD, "Pulse": NEW_TEXT})
    assert autostart.current_command("win32") == NEW_TEXT
    assert autostart.reconcile("win32", cmd=NEW_CMD) is True and list(registry.values) == ["Pulse"]


def test_mac_and_linux_login_entries_keep_their_old_file_names(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    home = str(tmp_path)
    assert autostart.mac_plist_path(home).endswith("com.tplay.player.plist")
    assert autostart.mac_plist_path(home, "Lobby").endswith("com.tplay.player.lobby.plist")
    assert autostart.linux_desktop_path(home).endswith(os.path.join("autostart", "t-play.desktop"))
    assert autostart.linux_desktop_path(home, "Lobby").endswith("t-play-lobby.desktop")
    # An entry written before the rename is replaced in place (same file): never two entries.
    path = autostart.linux_desktop_path(home)
    os.makedirs(os.path.dirname(path))
    Path(path).write_text("[Desktop Entry]\nType=Application\nName=T-Play\nExec=/opt/t-play/T-Play --autoplay\n")
    assert autostart.is_enabled("linux", home)
    assert autostart.reconcile("linux", home, cmd=["/opt/t-play/Pulse", "--autoplay"]) is True
    text = Path(path).read_text()
    assert "Name=Pulse" in text and "Exec=/opt/t-play/Pulse --autoplay" in text and "T-Play" not in text
    assert os.listdir(os.path.dirname(path)) == ["t-play.desktop"]
    autostart.disable("linux", home)
    assert not autostart.is_enabled("linux", home)
    plist = autostart.mac_plist_path(home)
    autostart.enable("darwin", home, cmd=["/Applications/Pulse.app/Contents/MacOS/Pulse", "--autoplay"])
    autostart.enable("darwin", home, cmd=["/Applications/Pulse.app/Contents/MacOS/Pulse", "--autoplay"])
    assert os.listdir(os.path.dirname(plist)) == ["com.tplay.player.plist"]


def test_startup_folder_copies_of_either_name_are_found(tmp_path):
    for name in ("Pulse.exe", "T-Play.exe", "Pulse (2).exe", "Other.exe", "Pulse.lnk"):
        (tmp_path / name).write_bytes(b"MZ")
    found = sorted(os.path.basename(p) for p in autostart.broken_startup_copies(str(tmp_path)))
    assert found == ["Pulse (2).exe", "Pulse.exe", "T-Play.exe"]


# ---- the Windows installer ---------------------------------------------------------------------------------------

def test_the_windows_installer_keeps_t_play_exe_working_and_moves_only_its_own_entries():
    text = (ROOT / "packaging" / "windows" / "Pulse.iss").read_text(encoding="utf-8")
    assert "AppName=Pulse" in text and "OutputBaseFilename=Pulse-Windows-Setup" in text and "UsePreviousAppDir=yes" in text
    install_delete = text.split("[InstallDelete]")[1].split("\n[Files]")[0]
    assert "Name: \"{app}\\T-Play.exe\"" not in install_delete        # never deleted before the copy
    assert "{autodesktop}" not in install_delete.split("Type:", 1)[1]                          # the desktop shortcut keeps working
    assert 'DestName: "T-Play.exe"; Flags: ignoreversion; Check: HadTPlay' in text           # the new program is also T-Play.exe
    assert "function HadTPlay" in text and "HadTPlay;" in text                                # answered before any file is copied
    # login entries: only this installation's T-Play.exe, and a Pulse entry that exists is never overwritten
    assert "CommandStartsWith(Value, OldExe, Rest)" in text and "OldExe := ExpandConstant('{app}\\T-Play.exe')" in text
    assert "if RegValueExists(HKCU, RunKey, NewName) then" in text
    assert "'\\T-Play.exe', '\\Pulse.exe'" not in text
    # Startup folders: the setup removes only T-Play*.exe, never "Pulse*.exe" of other companies
    assert "DeleteExeCopies(Folder, 'T-Play*.exe')" in text and "'Pulse*.exe'" not in text
    assert "{userappdata}\\T-Play" in text and "{userappdata}\\Pulse" in text
    assert all(len(line) < 160 for line in text.splitlines())


def test_only_this_programs_own_startup_copy_names_are_matched(tmp_path):
    for name in ("Pulse.exe", "pulse (2).exe", "Pulse - Copy.exe", "T-Play.exe", "T-Play (3).exe"):
        assert autostart._startup_copy_name(name), name
    for name in ("PulseSecure.exe", "Pulse Monitor.exe", "Pulse.lnk", "Other.exe", "Pulsex.exe"):
        assert not autostart._startup_copy_name(name), name
    for name in ("PulseSecure.exe", "Pulse.exe"):
        (tmp_path / name).write_bytes(b"MZ")
    assert [os.path.basename(p) for p in autostart.broken_startup_copies(str(tmp_path))] == ["Pulse.exe"]


def test_a_program_started_under_its_old_name_writes_the_new_name_in_the_login_entry(tmp_path, monkeypatch):
    for old, new in (("T-Play.exe", "Pulse.exe"), ("T-Play", "Pulse")):
        folder = tmp_path / new
        folder.mkdir()
        (folder / new).write_bytes(b"x")
        assert autostart._program(str(folder / old)) == str(folder / new)
    lone = tmp_path / "lone"
    lone.mkdir()
    assert autostart._program(str(lone / "T-Play.exe")) == str(lone / "T-Play.exe")     # no Pulse beside it: unchanged
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Pulse" / "T-Play"))
    assert autostart.command("Lobby")[0] == str(tmp_path / "Pulse" / "Pulse")


def test_the_mac_app_gets_a_t_play_link_before_signing_and_ci_checks_old_updaters():
    text = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    link = text.index("ln -s Pulse dist/Pulse.app/Contents/MacOS/T-Play")
    assert link < text.index("codesign --force --deep --options runtime") and link < text.index("codesign --force --deep --sign -")
    assert "codesign --verify --deep --strict --verbose=2 dist/Pulse.app" in text
    assert "ref: 62f9198916ffd4ddb5533374888fd9b70d191be7" in text and "path: before-rename" in text
    assert text.count('sys.path.insert(0, "before-rename")') == 2                              # macOS and Linux use the old updater
    assert "Check an old T-Play install upgrades to Pulse (Windows)" in text


def test_streams_and_downloads_still_say_what_they_said_before_the_rename():
    from tplay import playlist, smooth
    assert playlist.USER_AGENT == "T-Play/0.1" and smooth.USER_AGENT == "T-Play smooth stream"
    for name, text in (("ui.py", '"User-Agent": "T-Play"'), ("emergency.py", '"User-Agent": "T-Play-emergency"')):
        assert text in (ROOT / "tplay" / name).read_text(encoding="utf-8")


def test_a_new_linux_install_does_not_use_pulseaudios_folder(tmp_path):
    new, old = settings.config_candidates("linux", str(tmp_path), {})
    assert os.path.basename(new) == "pulse-player" and os.path.basename(old) == "t-play"
    for platform in ("linux", "darwin", "win32"):
        assert os.path.basename(settings.config_candidates(platform, str(tmp_path), {"APPDATA": str(tmp_path)})[0]).lower() != "pulse" \
            or platform != "linux"


# ---- the player box ---------------------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="runs bash")
def test_the_player_box_script_takes_the_old_release_file_name_after_the_new_one(tmp_path):
    import functools
    import http.server
    import json
    import threading
    root = tmp_path / "web"
    root.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_address[1]
    try:
        def run(names):
            assets = []
            for name in names:
                data = name.encode() * 10
                (root / name).write_bytes(data)
                assets.append({"name": name, "browser_download_url": base + "/" + name,
                               "digest": "sha256:" + hashlib.sha256(data).hexdigest()})
            (root / "latest.json").write_text(json.dumps({"assets": assets}))
            dest = tmp_path / ("out-" + str(len(names)) + names[0])
            env = dict(os.environ, TPLAY_BOX_SOURCE_ONLY="1", TPLAY_RELEASE_API=base + "/latest.json", NO_PROXY="127.0.0.1",
                       no_proxy="127.0.0.1")
            done = subprocess.run(["bash", "-c", 'source "$1"; fetch_appimage "$2"', "x",
                                   str(ROOT / "packaging" / "player-box" / "setup-player-box.sh"), str(dest)],
                                  env=env, capture_output=True, text=True, timeout=60)
            return done, dest
        done, dest = run(["T-Play-Linux-x86_64.AppImage"])                       # a release made before the rename
        assert done.returncode == 0 and dest.read_bytes().startswith(b"T-Play")
        done, dest = run(["T-Play-Linux-x86_64.AppImage", "Pulse-Linux-x86_64.AppImage"])
        assert done.returncode == 0 and dest.read_bytes().startswith(b"Pulse")    # both: Pulse wins
    finally:
        server.shutdown()
        server.server_close()
    script = (ROOT / "packaging" / "player-box" / "setup-player-box.sh").read_text()
    assert 'image="$home/Pulse.AppImage"' in script and '[ -e "$home/T-Play.AppImage" ] && image="$home/T-Play.AppImage"' in script
    assert 'USER_NAME="${TPLAY_USER:-tplay}"' in script                          # the box's user name is unchanged
