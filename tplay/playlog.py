"""Play log: what played in each zone and when, one CSV file per month (opens in Excel or Google Sheets)."""

import csv
import datetime as dt
import os

COLUMNS = ["date", "time", "zone", "title", "artist", "album", "kind", "source", "reason"]


def folder(settings_dir):
    return os.path.join(settings_dir, "playlog")


def path_for(settings_dir, when=None):
    when = when or dt.datetime.now()
    return os.path.join(folder(settings_dir), "plays-%s.csv" % when.strftime("%Y-%m"))


def add(settings_dir, zone, title, artist="", album="", kind="", source="", reason="", when=None):
    """Write one line. Errors are ignored: the log must never stop the music."""
    when = when or dt.datetime.now()
    path = path_for(settings_dir, when)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
            writer = csv.writer(f)
            if new:
                writer.writerow(COLUMNS)
            writer.writerow([when.strftime("%Y-%m-%d"), when.strftime("%H:%M:%S"), zone, title, artist, album,
                             kind, source, reason])
    except OSError:
        pass


def months(settings_dir):
    """The months that have a log, newest first: [(label, path)]."""
    try:
        names = sorted((n for n in os.listdir(folder(settings_dir)) if n.startswith("plays-") and n.endswith(".csv")),
                       reverse=True)
    except OSError:
        return []
    found = []
    for name in names:
        try:
            label = dt.datetime.strptime(name[6:13], "%Y-%m").strftime("%B %Y")
        except ValueError:
            continue
        found.append((label, os.path.join(folder(settings_dir), name)))
    return found


def read(path):
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []
