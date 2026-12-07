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


def enable(platform=None, home=None, cmd=None, zone=""):
    platform = platform or sys.platform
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
