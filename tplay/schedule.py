"""The music schedule: what plays when, and when the venue is open.

A schedule item (a dict, saved in settings["schedule"]):
    id       unique number; a higher id was added later and wins where items overlap
    kind     "playlist" (a saved playlist's name), "stream" (a link) or "folder" (a folder path)
    source   that playlist name, link or folder
    name     what people see ("Night drive", "Lobby")
    days     weekdays it plays on, 0 = Monday … 6 = Sunday (ignored when date is set)
    date     "YYYY-MM-DD" for a one-off event, else ""
    start    "HH:MM"
    end      "HH:MM" ("00:00" means midnight at the end of the day; an end before the start runs past midnight)
    volume   0-100, or None to keep the current volume
    shuffle  True / False

Operating hours (settings["hours"]): {"0": ["07:00", "23:00"], …, "6": None}; None = closed all day.
A closing time at or before the opening time means open past midnight.
"""

import datetime as dt
import re

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DAY_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
KINDS = ("playlist", "stream", "folder")
DEFAULT_HOURS = {str(d): ["07:00", "23:00"] for d in range(7)}


def minutes(text):
    """"07:30" -> 450. Bad text -> None. Minutes must be 00-59, hours 0-23 (or exactly "24:00")."""
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text) if isinstance(text, str) else None
    if not match:
        return None
    hours, mins = int(match.group(1)), int(match.group(2))
    if mins > 59 or hours > 24 or (hours == 24 and mins):
        return None
    return hours * 60 + mins


def _int_list(value, low, high):
    """The integers in `value` between low and high; anything that is not a list gives []."""
    if not isinstance(value, (list, tuple)):
        return []
    return [d for d in value if isinstance(d, int) and not isinstance(d, bool) and low <= d <= high]


def _id(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def clock(mins):
    mins %= 24 * 60
    return "%02d:%02d" % (mins // 60, mins % 60)


def span(start, end):
    """(start, end) in minutes from the start of the day; end may be past 24:00 when running past midnight."""
    s, e = minutes(start), minutes(end)
    if s is None or e is None:
        return None
    if e <= s:
        e += 24 * 60
    return s, e


def clean_item(item):
    """A valid copy of a saved item, or None."""
    if not isinstance(item, dict):
        return None
    kind = item.get("kind")
    source = item.get("source")
    if kind not in KINDS or not isinstance(source, str) or not source.strip():
        return None
    if span(item.get("start"), item.get("end")) is None:
        return None
    days = _int_list(item.get("days"), 0, 6)
    date = item.get("date") or ""
    if date:
        if not isinstance(date, str):
            return None
        try:
            dt.date.fromisoformat(date)
        except (TypeError, ValueError):
            return None
    elif not days:
        return None
    volume = item.get("volume")
    if not (isinstance(volume, int) and 0 <= volume <= 100):
        volume = None
    return {"id": _id(item.get("id")), "kind": kind, "source": source.strip(),
            "name": str(item.get("name") or source).strip(), "days": sorted(set(days)), "date": date,
            "start": item["start"], "end": item["end"], "volume": volume, "shuffle": bool(item.get("shuffle"))}


def clean_items(items):
    return [i for i in (clean_item(x) for x in (items or [])) if i]


def clean_hours(hours):
    out = {}
    for day in range(7):
        value = (hours or {}).get(str(day), DEFAULT_HOURS[str(day)])
        if isinstance(value, (list, tuple)) and len(value) == 2 and span(*value):
            out[str(day)] = [value[0], value[1]]
        else:
            out[str(day)] = None
    return out


def _occurrences(item, day):
    """The times (as datetimes) an item plays that start on the given date."""
    s, e = span(item["start"], item["end"])
    if item["date"]:
        if item["date"] != day.isoformat():
            return []
    elif day.weekday() not in item["days"]:
        return []
    midnight = dt.datetime.combine(day, dt.time())
    return [(midnight + dt.timedelta(minutes=s), midnight + dt.timedelta(minutes=e))]


def _open_periods(hours, day):
    value = clean_hours(hours)[str(day.weekday())]
    if value is None:
        return []
    s, e = span(*value)
    midnight = dt.datetime.combine(day, dt.time())
    return [(midnight + dt.timedelta(minutes=s), midnight + dt.timedelta(minutes=e))]


def is_open(now, hours):
    """True if the venue is open at this moment (today's hours, or yesterday's running past midnight)."""
    for day in (now.date() - dt.timedelta(days=1), now.date()):
        for start, end in _open_periods(hours, day):
            if start <= now < end:
                return True
    return False


def active_item(now, items, hours=None):
    """The item that should play now, or None. One-off events beat weekly items; otherwise the item
    added last wins. Nothing plays while the venue is closed (when hours are given)."""
    if hours is not None and not is_open(now, hours):
        return None
    best = None
    for item in clean_items(items):
        for day in (now.date() - dt.timedelta(days=1), now.date()):
            for start, end in _occurrences(item, day):
                if start <= now < end:
                    rank = (1 if item["date"] else 0, item["id"])
                    if best is None or rank > best[0]:
                        best = (rank, item)
    return best[1] if best else None


def next_change(now, items, hours=None, horizon_days=8):
    """When what should play next changes (an item starts or ends, or the venue opens or closes)."""
    moments = set()
    for offset in range(-1, horizon_days):
        day = now.date() + dt.timedelta(days=offset)
        for item in clean_items(items):
            for start, end in _occurrences(item, day):
                moments.update((start, end))
        if hours is not None:
            for start, end in _open_periods(hours, day):
                moments.update((start, end))
    later = sorted(m for m in moments if m > now)
    current = active_item(now, items, hours)
    for moment in later:
        if active_item(moment, items, hours) != current:
            return moment
    return None


def items_on(day_index, items, date=None):
    """Weekly items on a weekday (plus one-off events on that date), sorted by start time."""
    found = []
    for item in clean_items(items):
        if item["date"]:
            if date is not None and item["date"] == date.isoformat():
                found.append(item)
        elif day_index in item["days"]:
            found.append(item)
    return sorted(found, key=lambda i: (minutes(i["start"]), i["id"]))


def overlaps(candidate, items):
    """Other items that play at the same time as candidate on at least one shared day."""
    candidate = clean_item(candidate)
    if candidate is None:
        return []
    cs, ce = span(candidate["start"], candidate["end"])
    found = []
    for item in clean_items(items):
        if item["id"] == candidate["id"]:
            continue
        shared = set(item["days"]) & set(candidate["days"]) if not (item["date"] or candidate["date"]) else (
            {1} if item["date"] == candidate["date"] and item["date"] else set())
        if not shared:
            continue
        s, e = span(item["start"], item["end"])
        if s < ce and cs < e:
            found.append(item)
    return found


def days_text(days):
    days = sorted(days)
    if days == list(range(7)):
        return "Every day"
    if days == [0, 1, 2, 3, 4]:
        return "Weekdays"
    if days == [5, 6]:
        return "Weekend"
    if len(days) > 2 and days == list(range(days[0], days[-1] + 1)):
        return "%s–%s" % (DAY_SHORT[days[0]], DAY_SHORT[days[-1]])
    return ", ".join(DAY_SHORT[d] for d in days)


def end_text(end):
    return "24:00" if end == "00:00" else end


# ---- announcements -------------------------------------------------------------
# {"id", "name", "source" (sound file or link), "days" (0 = Monday), "date" ("" or YYYY-MM-DD), "times": ["HH:MM"]}

def clean_announcement(item):
    if not isinstance(item, dict):
        return None
    source = item.get("source")
    if not isinstance(source, str) or not source.strip():
        return None
    raw_times = item.get("times")
    times = sorted({t for t in (raw_times if isinstance(raw_times, (list, tuple)) else [])
                    if isinstance(t, str) and minutes(t) is not None and minutes(t) < 24 * 60})
    days = sorted(set(_int_list(item.get("days"), 0, 6)))
    date = item.get("date") or ""
    if date:
        if not isinstance(date, str):
            return None
        try:
            dt.date.fromisoformat(date)
        except (TypeError, ValueError):
            return None
    if not times or not (days or date):
        return None
    return {"id": _id(item.get("id")), "name": str(item.get("name") or source).strip(),
            "source": source.strip(), "days": days, "date": date, "times": times}


def clean_announcements(items):
    return [a for a in (clean_announcement(x) for x in (items or [])) if a]


def due_announcements(since, now, items):
    """Announcements with a time after `since` and up to `now` (both datetimes), in time order."""
    due = []
    day = since.date()
    while day <= now.date():
        for item in clean_announcements(items):
            if (item["date"] and item["date"] != day.isoformat()) or \
                    (not item["date"] and day.weekday() not in item["days"]):
                continue
            for text in item["times"]:
                at = dt.datetime.combine(day, dt.time(minutes(text) // 60, minutes(text) % 60))
                if since < at <= now:
                    due.append((at, item))
        day += dt.timedelta(days=1)
    return [item for _at, item in sorted(due, key=lambda pair: pair[0])]


def free_slot(weekday, items, hours=None, length_min=240):
    """A free time on a weekday for a new item: the first gap of at least an hour (up to `length_min` long) inside the
    opening hours, or ("17:00", "21:00") when the day is full. Returns ("HH:MM", "HH:MM")."""
    open_span = (7 * 60, 23 * 60)
    if hours is not None:
        value = clean_hours(hours)[str(weekday)]
        if value is not None:
            open_span = span(*value)
    busy = sorted(span(i["start"], i["end"]) for i in clean_items(items) if not i["date"] and weekday in i["days"])
    start = open_span[0]
    for s, e in busy + [(open_span[1], open_span[1])]:
        if s - start >= 60:
            end = min(s, start + length_min, open_span[1])
            return clock(start), ("24:00" if end == 24 * 60 else clock(end))
        start = max(start, e)
        if start >= open_span[1]:
            break
    return "17:00", "21:00"


def hours_note(item, hours):
    """When an item reaches outside the opening hours, what actually plays, e.g.
    "Open 07:00-23:00 on Sat: this plays 07:00-11:00 only." ("" when it fits)."""
    if hours is None:
        return ""
    s, e = span(item["start"], item["end"]) or (0, 0)
    days = [dt.date.fromisoformat(item["date"]).weekday()] if item.get("date") else item.get("days", [])
    notes = []
    for day in days:
        value = clean_hours(hours)[str(day)]
        if value is None:
            notes.append("closed on %s: it does not play then" % DAY_SHORT[day])
            continue
        os_, oe = span(*value)
        if s < os_ or e > oe:
            a, b = max(s, os_), min(e, oe)
            text = "plays %s-%s only" % (clock(a), "24:00" if b == 24 * 60 else clock(b)) if a < b else "does not play"
            notes.append("open %s-%s on %s: it %s" % (value[0], value[1], DAY_SHORT[day], text))
    if not notes:
        return ""
    unique = list(dict.fromkeys(notes))
    return ("Outside the opening hours: " + "; ".join(unique[:3]) + ("…" if len(unique) > 3 else "") +
            ". Change the times, or the opening hours.")
