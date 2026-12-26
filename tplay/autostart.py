"""Open Pulse when the user logs in, on Windows, macOS and Linux.

Each zone on a computer has its own entry, so every zone starts again after a restart.
"""

import os
import plistlib
import re
import sys

LABEL = "com.tplay.player"           # unchanged: the same login entry an installation before the rename made
NAME = "Pulse"
LEGACY_NAME = "T-Play"               # the Windows startup entry name before the rename
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _slug(zone):
    return re.sub(r"[^A-Za-z0-9]+", "-", zone).strip("-").lower() or "zone"


def entry_name(zone=""):
    """Windows startup entry name: "Pulse", or "Pulse (Lobby)" for a zone."""
    return "%s (%s)" % (NAME, zone) if zone else NAME


def legacy_entry_name(zone=""):
    """The Windows startup entry name before the rename: "T-Play", or "T-Play (Lobby)"."""
    return "%s (%s)" % (LEGACY_NAME, zone) if zone else LEGACY_NAME


def _windows_entry(winreg, key, zone):
    """(value name, command) of this zone's Windows startup entry, the Pulse one first, else the T-Play one made
    before the rename; None when there is none."""
    for name in (entry_name(zone), legacy_entry_name(zone)):
        try:
            return name, str(winreg.QueryValueEx(key, name)[0])
        except FileNotFoundError:
            continue
    return None


def command(zone=""):
    """The command that starts Pulse (for this zone) and begins playing."""
    base = [_program()] if getattr(sys, "frozen", False) else [sys.executable, "-m", "tplay"]
    return base + (["--zone", zone] if zone else []) + ["--autoplay"]


def _program(executable=None):
    """The program a login entry should start. When Pulse was started under its old name (T-Play.exe, or a T-Play link
    to Pulse) and the Pulse program is beside it, that one: so the entry written never carries the old name."""
    executable = executable or sys.executable
    folder, name = os.path.split(executable)
    new = {"t-play.exe": "Pulse.exe", "t-play": "Pulse"}.get(name.lower())
    if new and os.path.isfile(os.path.join(folder, new)):
        return os.path.join(folder, new)
    return executable


def mac_plist_path(home=None, zone=""):
    label = LABEL + ("." + _slug(zone) if zone else "")
    return os.path.join(home or os.path.expanduser("~"), "Library", "LaunchAgents", label + ".plist")


def linux_desktop_path(home=None, zone=""):
    home = home or os.path.expanduser("~")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(base, "autostart", "t-play%s.desktop" % ("-" + _slug(zone) if zone else ""))


def _quote(arg):
    return '"' + arg.replace('"', '\\"') + '"' if (" " in arg or '"' in arg) else arg


def unsuitable_location(exe=None, platform=None):
    """Why the app, run from where it is now, must not be set to open at login (text), or "". On macOS a Pulse opened
    from the mounted disk image (/Volumes/...) or from a translocated copy disappears when the disk is ejected."""
    exe = exe or sys.executable
    if (platform or sys.platform) == "darwin" and (exe.startswith("/Volumes/") or "/AppTranslocation/" in exe):
        return ("Pulse is running from the downloaded disk image. Drag Pulse to the Applications folder, open it "
                "from there, and then turn this on.")
    return ""


def enable(platform=None, home=None, cmd=None, zone=""):
    platform = platform or sys.platform
    if cmd is None:
        problem = unsuitable_location(platform=platform)
        if problem:
            raise ValueError(problem)
    cmd = cmd or command(zone)
    if platform == "win32":
        import winreg
        # CreateKeyEx also opens the startup list when it exists, and makes it when it doesn't.
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, entry_name(zone), 0, winreg.REG_SZ, " ".join(_quote(a) for a in cmd))
            try:                                  # the entry made before the rename is replaced, not left beside it
                winreg.DeleteValue(key, legacy_entry_name(zone))
            except FileNotFoundError:
                pass
    elif platform == "darwin":
        path = mac_plist_path(home, zone)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        label = os.path.basename(path)[:-len(".plist")]
        with open(path, "wb") as f:
            plistlib.dump({"Label": label, "ProgramArguments": cmd, "RunAtLoad": True}, f)
    else:
        path = linux_desktop_path(home, zone)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("[Desktop Entry]\nType=Application\nName=%s\n" % entry_name(zone) +
                    "Exec=" + " ".join(_quote(a) for a in cmd) + "\n"
                    "X-GNOME-Autostart-enabled=true\n")


def disable(platform=None, home=None, zone=""):
    platform = platform or sys.platform
    if platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                for name in (entry_name(zone), legacy_entry_name(zone)):
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
        except FileNotFoundError:
            pass
        return
    path = mac_plist_path(home, zone) if platform == "darwin" else linux_desktop_path(home, zone)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def is_enabled(platform=None, home=None, zone=""):
    platform = platform or sys.platform
    if platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                return _windows_entry(winreg, key, zone) is not None
        except FileNotFoundError:
            return False
    path = mac_plist_path(home, zone) if platform == "darwin" else linux_desktop_path(home, zone)
    return os.path.isfile(path)


def current_command(platform=None, home=None, zone=""):
    """The command the login entry for this zone holds now (as one text, written as enable() writes it), or None
    when there is no entry."""
    platform = platform or sys.platform
    try:
        if platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                found = _windows_entry(winreg, key, zone)
                return found[1] if found else None
        if platform == "darwin":
            with open(mac_plist_path(home, zone), "rb") as f:
                return " ".join(_quote(a) for a in plistlib.load(f).get("ProgramArguments") or [])
        with open(linux_desktop_path(home, zone), encoding="utf-8") as f:
            for line in f.read().splitlines():
                if line.startswith("Exec="):
                    return line[len("Exec="):]
    except (OSError, ValueError, plistlib.InvalidFileException):
        pass
    return None


def _has_legacy_entry(platform, zone):
    """True when the Windows startup list still holds this zone's entry under its name before the rename."""
    if platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, legacy_entry_name(zone))
        return True
    except (OSError, ImportError):
        return False


def reconcile(platform=None, home=None, cmd=None, zone=""):
    """For a zone set to open at login: make the login entry hold this Pulse's command. The entry goes stale when
    Pulse is moved or installed properly after being run from Downloads or the portable folder, or when something
    else removed it. Returns True when the entry was written again."""
    platform = platform or sys.platform
    cmd = cmd or command(zone)
    if unsuitable_location(cmd[0], platform):
        return False             # run from the disk image: never replace a good entry with that path
    if current_command(platform, home, zone) == " ".join(_quote(a) for a in cmd) and not _has_legacy_entry(platform, zone):
        return False
    enable(platform, home, cmd, zone)
    return True


# ---- Windows: Pulse.exe copied on its own into the Startup folder ------------------------------------------------
# Pulse for Windows is a folder: Pulse.exe needs the _internal folder beside it. A bare copy of the exe in
# "shell:startup" fails at every login ("Failed to load Python DLL ...\_internal\python312.dll").

def startup_folders():
    """The Windows Startup folders (this user's and everyone's); [] on other systems."""
    if sys.platform != "win32":
        return []
    folders = []
    for variable, sub in (("APPDATA", r"Microsoft\Windows\Start Menu\Programs\Startup"),
                          ("PROGRAMDATA", r"Microsoft\Windows\Start Menu\Programs\StartUp")):
        if os.environ.get(variable):
            folders.append(os.path.join(os.environ[variable], sub))
    return folders


# Only names a copy of this program gets: Pulse.exe, "Pulse (2).exe", "Pulse (Lobby).exe", "Pulse - Copy.exe", and anything T-Play*.exe.
# Another company's "PulseSomething.exe" is not ours.
_COPY_NAME = re.compile(r"^(pulse( \([^)]*\)| - copy( \(\d+\))?)?|t-play.*)\.exe$", re.IGNORECASE)


def _startup_copy_name(name):
    return bool(_COPY_NAME.match(name))


def broken_startup_copies(folder):
    """Pulse.exe, Pulse (2).exe, Pulse - Copy.exe and T-Play*.exe files in folder with no _internal folder beside them: copies that cannot start. A shortcut
    (.lnk), other programs, and a whole Pulse folder (with its _internal) are not listed."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    if os.path.isdir(os.path.join(folder, "_internal")):
        return []
    return [os.path.join(folder, n) for n in names if _startup_copy_name(n) and os.path.isfile(os.path.join(folder, n))]


def set_aside(path, folder):
    """Move path into folder (made if needed; a name already there gets a number). Returns the new path."""
    import shutil
    os.makedirs(folder, exist_ok=True)
    base, ext = os.path.splitext(os.path.basename(path))
    target, number = os.path.join(folder, base + ext), 1
    while os.path.exists(target):
        number += 1
        target = os.path.join(folder, "%s (%d)%s" % (base, number, ext))
    shutil.move(path, target)
    return target
