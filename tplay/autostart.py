"""Open T-Play when the user logs in, on Windows, macOS and Linux."""

import os
import plistlib
import sys

LABEL = "com.tplay.player"
NAME = "T-Play"


def command():
    """The command that starts T-Play and begins playing."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--autoplay"]
    return [sys.executable, "-m", "tplay", "--autoplay"]


def mac_plist_path(home=None):
    return os.path.join(home or os.path.expanduser("~"), "Library", "LaunchAgents", LABEL + ".plist")


def linux_desktop_path(home=None):
    home = home or os.path.expanduser("~")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(base, "autostart", "t-play.desktop")


def _quote(arg):
    return '"' + arg.replace('"', '\\"') + '"' if (" " in arg or '"' in arg) else arg


def enable(platform=None, home=None, cmd=None):
    platform = platform or sys.platform
    cmd = cmd or command()
    if platform == "win32":
        import winreg
        # CreateKeyEx also opens the startup list when it exists, and makes it when it doesn't.
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, " ".join(_quote(a) for a in cmd))
    elif platform == "darwin":
        path = mac_plist_path(home)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            plistlib.dump({"Label": LABEL, "ProgramArguments": cmd, "RunAtLoad": True}, f)
    else:
        path = linux_desktop_path(home)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("[Desktop Entry]\nType=Application\nName=T-Play\n"
                    "Exec=" + " ".join(_quote(a) for a in cmd) + "\n"
                    "X-GNOME-Autostart-enabled=true\n")


def disable(platform=None, home=None):
    platform = platform or sys.platform
    if platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, NAME)
        except FileNotFoundError:
            pass
        return
    path = mac_plist_path(home) if platform == "darwin" else linux_desktop_path(home)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def is_enabled(platform=None, home=None):
    platform = platform or sys.platform
    if platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                winreg.QueryValueEx(key, NAME)
            return True
        except FileNotFoundError:
            return False
    path = mac_plist_path(home) if platform == "darwin" else linux_desktop_path(home)
    return os.path.isfile(path)
