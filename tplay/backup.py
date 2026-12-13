"""Automatic copies of a zone's settings (playlists, schedule, everything): every day and before each update."""

import datetime as dt
import json
import os
import shutil

KEEP_DAYS = 30
KEEP_AT_LEAST = 5
REASONS = {"daily": "Daily backup", "before-update": "Before an update", "before-restore": "Before a restore",
           "before-import": "Before an import",
           "before-talio": "Before settings from Talio", "talio": "Asked for by Talio"}


def folder(settings_dir):
    return os.path.join(settings_dir, "backups")


def make(settings_dir, reason="daily", now=None):
    """Copy settings.json into the backups folder. Returns the copy's path, or None if there is nothing yet."""
    source = os.path.join(settings_dir, "settings.json")
    if not os.path.isfile(source):
        return None
    now = now or dt.datetime.now()
    from .settings import private_dir
    private_dir(folder(settings_dir))
    name = "settings-%s-%s.json" % (now.strftime("%Y%m%d-%H%M%S"), reason)
    target = os.path.join(folder(settings_dir), name)
    shutil.copy2(source, target)
    if os.name != "nt":
        os.chmod(target, 0o600)               # holds the network key, PINs and tokens: this user only
    prune(settings_dir, now)
    return target


def listing(settings_dir):
    """[(path, when, reason)] newest first."""
    found = []
    try:
        names = os.listdir(folder(settings_dir))
    except OSError:
        return []
    for name in names:
        if not (name.startswith("settings-") and name.endswith(".json")):
            continue
        parts = name[len("settings-"):-len(".json")].split("-", 2)
        try:
            when = dt.datetime.strptime(parts[0] + parts[1], "%Y%m%d%H%M%S")
        except (ValueError, IndexError):
            continue
        found.append((os.path.join(folder(settings_dir), name), when, parts[2] if len(parts) > 2 else ""))
    return sorted(found, key=lambda item: item[1], reverse=True)


def prune(settings_dir, now=None):
    """Remove copies older than KEEP_DAYS, always keeping the newest KEEP_AT_LEAST."""
    now = now or dt.datetime.now()
    for path, when, _reason in listing(settings_dir)[KEEP_AT_LEAST:]:
        if now - when > dt.timedelta(days=KEEP_DAYS):
            try:
                os.remove(path)
            except OSError:
                pass


def daily(settings_dir, now=None):
    """Make today's copy if there is none yet. Returns its path or None."""
    now = now or dt.datetime.now()
    if any(when.date() == now.date() for _p, when, _r in listing(settings_dir)):
        return None
    return make(settings_dir, "daily", now)


def read(path):
    """The settings saved in a backup (a dict). Raises ValueError if it is not one."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as error:
        raise ValueError("Could not read the backup: %s" % error)
    if not isinstance(data, dict):
        raise ValueError("This is not a T-Play backup.")
    return data


def describe(when, reason):
    return "%s · %s" % (when.strftime("%a %d %b %Y, %H:%M"), REASONS.get(reason, reason or "Backup"))
