"""T-Play's own log: t-play.log next to settings.json. Kept small (the newest ~512 KB).

What it holds helps find problems on a venue computer: where settings were read from and whether that worked,
saves that failed, and errors nobody saw on screen. It never holds passwords, tokens or keys."""

import datetime as dt
import os
import sys
import traceback

MAX_BYTES = 512 * 1024
_folder = None


def start(folder):
    global _folder
    _folder = folder
    previous = sys.excepthook

    def hook(kind, value, tb):
        write("Error: " + "".join(traceback.format_exception(kind, value, tb)).strip())
        previous(kind, value, tb)
    sys.excepthook = hook


def path():
    return os.path.join(_folder, "t-play.log") if _folder else ""


def write(text, folder=None):
    folder = folder or _folder
    if not folder:
        return
    target = os.path.join(folder, "t-play.log")
    try:
        os.makedirs(folder, exist_ok=True)
        if os.path.isfile(target) and os.path.getsize(target) > MAX_BYTES:
            with open(target, "rb") as f:
                f.seek(-MAX_BYTES // 2, os.SEEK_END)
                tail = f.read()
            with open(target, "wb") as f:
                f.write(tail)
        with open(target, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), text))
    except OSError:
        pass


def tail(lines=200, folder=None):
    try:
        with open(os.path.join(folder or _folder, "t-play.log"), encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()[-lines:]
    except (OSError, TypeError):
        return []
