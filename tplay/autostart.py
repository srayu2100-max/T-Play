"""Open T-Play when the user logs in, on Windows, macOS and Linux.

Each zone on a computer has its own entry, so every zone starts again after a restart.
"""

import os
import plistlib
import re
import sys

LABEL = "com.tplay.player"
NAME = "T-Play"


def _slug(zone):
    return re.sub(r"[^A-Za-z0-9]+", "-", zone).strip("-").lower() or "zone"


def entry_name(zone=""):
    """Windows startup entry name: "T-Play", or "T-Play (Lobby)" for a zone."""
    return "%s (%s)" % (NAME, zone) if zone else NAME


def command(zone=""):
    """The command that starts T-Play (for this zone) and begins playing."""
    base = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "tplay"]
    return base + (["--zone", zone] if zone else []) + ["--autoplay"]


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
    """Why the app, run from where it is now, must not be set to open at login (text), or "". On macOS a T-Play opened
    from the mounted disk image (/Volumes/...) or from a translocated copy disappears when the disk is ejected."""
    exe = exe or sys.executable
    if (platform or sys.platform) == "darwin" and (exe.startswith("/Volumes/") or "/AppTranslocation/" in exe):
        return ("T-Play is running from the downloaded disk image. Drag T-Play to the Applications folder, open it "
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
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, entry_name(zone), 0, winreg.REG_SZ, " ".join(_quote(a) for a in cmd))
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
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, entry_name(zone))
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
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                winreg.QueryValueEx(key, entry_name(zone))
            return True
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
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                return str(winreg.QueryValueEx(key, entry_name(zone))[0])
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


def reconcile(platform=None, home=None, cmd=None, zone=""):
    """For a zone set to open at login: make the login entry hold this T-Play's command. The entry goes stale when
    T-Play is moved or installed properly after being run from Downloads or the portable folder, or when something
    else removed it. Returns True when the entry was written again."""
    platform = platform or sys.platform
    cmd = cmd or command(zone)
    if unsuitable_location(cmd[0], platform):
        return False             # run from the disk image: never replace a good entry with that path
    if current_command(platform, home, zone) == " ".join(_quote(a) for a in cmd):
        return False
    enable(platform, home, cmd, zone)
    return True


# ---- Windows: T-Play.exe copied on its own into the Startup folder ------------------------------------------------
# T-Play for Windows is a folder: T-Play.exe needs the _internal folder beside it. A bare copy of the exe in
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


def broken_startup_copies(folder):
    """T-Play*.exe files in folder with no _internal folder beside them: copies that cannot start. A shortcut
    (.lnk), other programs, and a whole T-Play folder (with its _internal) are not listed."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    if os.path.isdir(os.path.join(folder, "_internal")):
        return []
    return [os.path.join(folder, n) for n in names
            if n.lower().endswith(".exe") and n.lower().startswith("t-play") and os.path.isfile(os.path.join(folder, n))]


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
