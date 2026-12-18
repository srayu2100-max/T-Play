"""Emergency announcement: the state, the checks and the sounds (no Qt, so it can be tested without a window).

T-Play is background-music software. The emergency announcement stops the music and shows and plays a message on
T-Play computers. It is NOT a certified fire alarm (see HONESTY, which is shown on every screen that sends or sets
up an emergency message).

This module has:
    * clean_alert() / clean_clear(): every alert and every All clear, from Talio, the network, a phone or an input,
      is checked here (docs/design/emergency-announcement.md, 3.1 and 3.2);
    * EmergencyState: which alerts are active on one zone, priorities, what was ended, and what survives a restart;
    * the shared files that let several zones on one computer show ONE message (write_active / read_active);
    * the sounds: a generated chime, and the owner's own recordings (checked by name, size and first bytes);
    * relay(): the signed LAN relay to the other T-Play computers.
"""

import datetime as dt
import hashlib
import json
import math
import os
import re
import secrets
import struct
import threading
import time
import wave

HONESTY = ("This does not replace the building's certified fire alarm. "
           "In a fire, follow the building's alarm and evacuation plan.")
HONESTY_SHORT = "Follow the building's fire alarm and staff instructions. This screen does not replace the fire alarm."

STATE_VERSION = 1
REMEMBER_S = 24 * 3600            # an ended or cleared alert is remembered this long and never starts again
LAN_MAX_AGE_S = 24 * 3600         # a LAN or local alert older than this is dropped when T-Play starts
ACTIVE_STALE_S = 30               # a zone's shared file that was not renewed for this long is not shown
MAX_ACTIVE = 20
MAX_SOUND_BYTES = 15 * 1024 * 1024
SOUND_EXTENSIONS = ("mp3", "m4a", "aac", "wav", "ogg", "opus", "flac")
SOUND_KINDS = ("fire", "shelter", "weather", "custom", "all_clear")
ORIGINS = ("web", "app", "phone", "contact", "lan_trigger", "udp", "webhook")
ID_RE = re.compile(r"^ea_[A-Za-z0-9]{8,32}\Z")
_WORD = re.compile(r"[A-Za-z0-9_.:\-]{1,64}")

# priority: real fire 4 > shelter 3 > weather 2 > custom 1 > any test 0 (D13). Colours: white text on each, tested >= 7:1.
KINDS = {
    "fire": {"priority": 4, "colour": "#A50E0E", "icon": "triangle", "word": "Fire",
             "default_title": "FIRE \u2013 EVACUATE NOW",
             "default_text": "Leave the building by the nearest exit. Do not use the lifts."},
    "shelter": {"priority": 3, "colour": "#854700", "icon": "square", "word": "Shelter in place",
                "default_title": "SHELTER IN PLACE",
                "default_text": "Stay inside. Move away from windows and wait for instructions."},
    "weather": {"priority": 2, "colour": "#0B3D91", "icon": "circle", "word": "Severe weather",
                "default_title": "SEVERE WEATHER WARNING",
                "default_text": "Stay indoors and away from windows until the all clear."},
    "custom": {"priority": 1, "colour": "#4A148C", "icon": "diamond", "word": "Custom message",
               "default_title": "ATTENTION", "default_text": ""},
}
ALL_CLEAR = {"colour": "#1B5E20", "icon": "check", "default_title": "ALL CLEAR",
             "default_text": "The emergency is over."}
TEXT_COLOUR = "#FFFFFF"


def luminance(colour):
    """Relative luminance of "#RRGGBB" (WCAG)."""
    value = colour.lstrip("#")
    parts = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(first, second):
    """WCAG contrast ratio between two colours."""
    a, b = sorted((luminance(first), luminance(second)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def now_iso(clock=time.time):
    return dt.datetime.fromtimestamp(clock(), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id():
    """A new alert id for an alert started by T-Play itself."""
    return "ea_" + secrets.token_hex(8)


# ---- checking what arrives ------------------------------------------------------------------------------------------

_REMOVED = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")      # invisible and direction-changing marks
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def clean_text(value, limit, name="text"):
    """One line, no control characters, at most `limit` characters; raises ValueError."""
    if not isinstance(value, str):
        raise ValueError("%s must be text" % name)
    text = " ".join(_CONTROL.sub(" ", _REMOVED.sub("", value)).split())
    if len(text) > limit:
        raise ValueError("%s is longer than %d characters" % (name, limit))
    return text


def clean_time(value, name="at"):
    """An ISO UTC time ("2026-12-14T09:02:11Z", also with fractions or +00:00) as "...Z"; raises ValueError."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?(Z|\+00:00)", value):
        raise ValueError("%s is not a time" % name)
    try:
        when = dt.datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        raise ValueError("%s is not a time" % name)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_of(iso):
    """Seconds since 1970 of a time written by clean_time()."""
    return dt.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()


def clean_id(value):
    if not isinstance(value, str) or not ID_RE.match(value):
        raise ValueError("bad alert id")
    return value


def clean_source_zone(value):
    if not isinstance(value, dict):
        raise ValueError("source_zone must be an object")
    zone_id = value.get("zone_id")
    port = value.get("port")
    if not isinstance(zone_id, str) or not re.fullmatch(r"[A-Za-z0-9]{4,64}", zone_id):
        raise ValueError("bad source zone id")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("bad source zone port")
    return {"zone_id": zone_id, "port": port, "computer": clean_text(value.get("computer", ""), 80, "computer")}


def clean_alert(value):
    """The alert (3.1) with every field checked, or ValueError. Unknown fields are dropped."""
    if not isinstance(value, dict):
        raise ValueError("an alert must be an object")
    if value.get("v", 1) != 1 or isinstance(value.get("v", 1), bool):
        raise ValueError("unknown alert version")
    kind = value.get("kind")
    if kind not in KINDS:
        raise ValueError("unknown kind of alert")
    test = value.get("test", False)
    if not isinstance(test, bool):
        raise ValueError("test must be true or false")
    title = clean_text(value.get("title", "") or "", 60, "title") or KINDS[kind]["default_title"]
    text = clean_text(value.get("text", "") or "", 280, "text")
    if not text and kind != "custom":
        text = KINDS[kind]["default_text"]
    origin = value.get("origin", "web")
    if origin not in ORIGINS:
        origin = "web"          # an alert is never refused because of a label: it is still shown
    players = value.get("players", [])
    if not isinstance(players, list) or len(players) > 500 or not all(
            isinstance(p, str) and _WORD.fullmatch(p) for p in players):
        raise ValueError("bad player list")
    out = {"v": 1, "id": clean_id(value.get("id")), "kind": kind, "title": title, "text": text,
           "text2": clean_text(value.get("text2", "") or "", 280, "text2"), "test": test,
           "at": clean_time(value.get("at") or now_iso()), "by": clean_text(value.get("by", "") or "", 80, "by"),
           "origin": origin, "business": clean_text(value.get("business", "") or "", 120, "business"),
           "players": list(players)}
    if value.get("seq") is not None:
        seq = value["seq"]
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise ValueError("bad seq")
        out["seq"] = seq
    if value.get("source_zone") is not None:
        out["source_zone"] = clean_source_zone(value["source_zone"])
    return out


def clean_clear(value):
    """The All clear (3.2) with every field checked, or ValueError."""
    if not isinstance(value, dict):
        raise ValueError("an All clear must be an object")
    if value.get("v", 1) != 1 or isinstance(value.get("v", 1), bool):
        raise ValueError("unknown version")
    ids = value.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 50:
        raise ValueError("an All clear needs 1 to 50 alert ids")
    out = {"v": 1, "ids": [clean_id(i) for i in ids], "at": clean_time(value.get("at") or now_iso()),
           "by": clean_text(value.get("by", "") or "", 80, "by"),
           "text": clean_text(value.get("text", "") or "", 280, "text") or ALL_CLEAR["default_text"]}
    for key in ("false_alarm", "test"):
        flag = value.get(key, False)
        if not isinstance(flag, bool):
            raise ValueError("%s must be true or false" % key)
        out[key] = flag
    return out


def priority(alert):
    """0 for any test, else the kind's priority (D13)."""
    return 0 if alert.get("test") else KINDS[alert["kind"]]["priority"]


def make_alert(kind, title="", text="", text2="", test=False, origin="app", by="", business="", players=(),
               source_zone=None, clock=time.time):
    """A new alert started on this computer (checked like every other)."""
    value = {"v": 1, "id": new_id(), "kind": kind, "title": title, "text": text, "text2": text2, "test": bool(test),
             "at": now_iso(clock), "by": by, "origin": origin, "business": business, "players": list(players)}
    if source_zone:
        value["source_zone"] = source_zone
    return clean_alert(value)


# ---- the state of one zone -------------------------------------------------------------------------------------------

def _private_write(path, text):
    """Write a small file for this user only, replacing the old one in one step."""
    from .settings import open_private, private_dir
    private_dir(os.path.dirname(path))
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open_private(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    last = None
    for attempt in range(10):            # Windows may hold a file for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError as error:
            last = error
            time.sleep(0.03 * (attempt + 1))
    raise last


class EmergencyState:
    """The alerts that are active on one zone. Saved to <folder>/state.json, so a restart or crash during an
    emergency comes back in emergency."""

    def __init__(self, folder, clock=time.time, log=None):
        self.folder = folder
        self.path = os.path.join(folder, "state.json")
        self.clock = clock
        self.log = log or (lambda text: None)
        self.entries = {}            # id -> {"alert", "source", "since", "since_ts", "state", "error", "n"}
        self.memory = {}             # id -> [time, "cleared" | "ended_here" | "replaced"]
        self.counter = 0
        self.player = ""             # this zone's Talio player id (from Talio's answers)
        self.inputs = {}             # input id -> id of the alert that input raised (kept over a restart)
        self.last_reason = ""        # why the last start() did not start the alert
        self.replaced = []           # the drills that the last start() ended because a real alert began
        self.lock = threading.RLock()
        self.load()

    # -- saving
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        now = self.clock()
        self.player = data.get("player") if isinstance(data.get("player"), str) else ""
        self.counter = data.get("counter") if isinstance(data.get("counter"), int) else 0
        for ident, item in (data.get("memory") or {}).items():
            if isinstance(item, list) and len(item) == 2 and isinstance(item[0], (int, float)) and \
                    now - item[0] < REMEMBER_S and ID_RE.match(str(ident)) and item[1] in ("cleared", "ended_here", "replaced"):
                self.memory[ident] = [item[0], item[1]]
        saved_inputs = data.get("inputs") if isinstance(data.get("inputs"), dict) else {}
        for item in data.get("active") or []:
            try:
                alert = clean_alert(item["alert"])
                since_ts = float(item["since_ts"])
                source = item["source"] if item.get("source") in ("talio", "lan", "local") else "local"
            except (KeyError, ValueError, TypeError):
                continue
            if source != "talio" and now - since_ts > LAN_MAX_AGE_S:
                self.log("emergency: dropped the %s alert %s, which is more than 24 hours old" % (alert["kind"], alert["id"]))
                continue
            if alert["id"] in self.memory:
                continue
            self.counter += 1
            self.entries[alert["id"]] = {"alert": alert, "source": source, "since": item.get("since") or alert["at"],
                                         "since_ts": since_ts, "state": "received", "error": "", "n": self.counter}
        self.inputs = {k: v for k, v in saved_inputs.items() if isinstance(k, str) and v in self.entries}

    def note_input(self, input_id, ident):
        """The alert an input raised: remembered, so a restart does not make a second one."""
        with self.lock:
            self.inputs[input_id] = ident
            self.save()

    def save(self):
        data = {"v": STATE_VERSION, "player": self.player, "counter": self.counter, "memory": self.memory,
                "inputs": {k: v for k, v in self.inputs.items() if v in self.entries},
                "active": [{"alert": e["alert"], "source": e["source"], "since": e["since"], "since_ts": e["since_ts"]}
                           for e in self.entries.values()]}
        try:
            _private_write(self.path, json.dumps(data))
        except OSError as error:
            self.log("emergency: the state could not be saved: %s" % error)

    def forget_old(self):
        now = self.clock()
        for ident in [i for i, (when, _how) in self.memory.items() if now - when >= REMEMBER_S]:
            del self.memory[ident]

    # -- questions
    def remembered(self, ident):
        """True when this alert was ended or cleared here within the last 24 hours."""
        with self.lock:
            self.forget_old()
            return ident in self.memory

    def has(self, ident):
        return ident in self.entries

    def get(self, ident):
        with self.lock:
            return self._view(self.entries[ident]) if ident in self.entries else None

    @staticmethod
    def _view(entry):
        return dict(entry["alert"], source=entry["source"], since=entry["since"], state=entry["state"],
                    error=entry["error"])

    def _ordered(self):
        return sorted(self.entries.values(), key=lambda e: (-priority(e["alert"]), -e["n"]))

    def active(self):
        """The active alerts (copies with source, since, state, error), the most important first."""
        with self.lock:
            return [self._view(e) for e in self._ordered()]

    def current(self):
        """The alert to show now (D13), or None."""
        with self.lock:
            ordered = self._ordered()
            return self._view(ordered[0]) if ordered else None

    def ended_here(self):
        with self.lock:
            return [i for i, (_t, how) in self.memory.items() if how == "ended_here"]

    # -- changes
    def start(self, alert, source):
        """Start an alert. True when it is now active. Otherwise last_reason says why not: "known" (already
        active), "ended" (ended or cleared here before), "test" (a test while a real alert is active)."""
        alert = clean_alert(alert)
        with self.lock:
            self.last_reason = ""
            self.replaced = []
            if self.remembered(alert["id"]):
                self.last_reason = "ended"
                return False
            if alert["id"] in self.entries:
                self.last_reason = "known"
                return False
            if len(self.entries) >= MAX_ACTIVE:
                self.last_reason = "full"
                return False
            if alert["test"] and any(not e["alert"]["test"] for e in self.entries.values()):
                self.last_reason = "test"
                return False
            if not alert["test"]:           # a real alert ends the drills that are running (D10)
                for ident in [i for i, e in self.entries.items() if e["alert"]["test"]]:
                    self.replaced.append(self.entries.pop(ident)["alert"])
                    self.memory[ident] = [self.clock(), "replaced"]
            self.counter += 1
            self.entries[alert["id"]] = {"alert": alert, "source": source if source in ("talio", "lan", "local") else "local",
                                         "since": now_iso(self.clock), "since_ts": self.clock(), "state": "received",
                                         "error": "", "n": self.counter}
            self.save()
            return True

    def clear(self, ids, info=None):
        """End these alerts (an All clear). Every id is remembered, also one that was not active, so a late copy of
        the same alert never starts again. Returns the alerts that were active."""
        with self.lock:
            ended = []
            for ident in ids:
                if not ID_RE.match(str(ident)):
                    continue
                entry = self.entries.pop(ident, None)
                self.memory[ident] = [self.clock(), "cleared"]
                if entry:
                    ended.append(self._view(entry))
            self.forget_old()
            self.save()
            return ended

    def end_here(self, ident=None, how="pin"):
        """End one alert (or all) on this computer only. Returns the alerts that were active."""
        with self.lock:
            ended = []
            for key in ([ident] if ident else list(self.entries)):
                entry = self.entries.pop(key, None)
                if entry:
                    self.memory[key] = [self.clock(), "ended_here"]
                    ended.append(dict(self._view(entry), how=how))
            self.save()
            return ended

    def set_state(self, ident, state, error=""):
        with self.lock:
            if ident in self.entries:
                self.entries[ident]["state"], self.entries[ident]["error"] = state, error

    def set_player(self, player):
        if isinstance(player, str) and _WORD.fullmatch(player) and player != self.player:
            self.player = player
            self.save()

    def status_alerts(self, report=None, screens=0):
        """The "active" list of status.emergency (3.3)."""
        report = report or {}
        out = []
        for alert in self.active():
            item = {"id": alert["id"], "kind": alert["kind"], "test": alert["test"], "since": alert["since"],
                    "source": alert["source"], "state": alert["state"], "outputs_ok": report.get("ok", 0),
                    "outputs_failed": list(report.get("failed", [])), "screens": screens}
            if alert["error"]:
                item["error"] = alert["error"]
            out.append(item)
        return out


# ---- several zones, one computer ---------------------------------------------------------------------------------------

def zone_folders(base_dir):
    """The settings folders of the main window and of every zone on this computer."""
    folders = [base_dir]
    try:
        names = sorted(os.listdir(os.path.join(base_dir, "zones")))
    except OSError:
        names = []
    return folders + [os.path.join(base_dir, "zones", n) for n in names if os.path.isdir(os.path.join(base_dir, "zones", n))]


def end_local_state(base_dir, clock=time.time):
    """The last-resort way out (command line --end-emergency), for a computer where T-Play is NOT running: every alert in
    every zone's emergency/state.json is ended here (remembered as ended for 24 hours, as End here does, so Talio listing it
    again does not bring it back), the shared active files and the presenter lock are removed. Nothing else in the
    settings is touched. Returns the ids that were active."""
    ended = []
    for folder in zone_folders(base_dir):
        path = os.path.join(folder, "emergency", "state.json")
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        memory = data.get("memory") if isinstance(data.get("memory"), dict) else {}
        for item in data.get("active") or []:
            try:
                ident = item["alert"]["id"]
            except (KeyError, TypeError):
                continue
            if isinstance(ident, str) and ID_RE.match(ident):
                memory[ident] = [clock(), "ended_here"]
                ended.append(ident)
        data["memory"], data["active"], data["inputs"] = memory, [], {}
        _private_write(path, json.dumps(data))
    shared = shared_folder(base_dir)
    for sub in ("active", "allclear", "relayed"):
        try:
            names = os.listdir(os.path.join(shared, sub))
        except OSError:
            continue
        for name in names:
            if name.endswith(".json"):
                try:
                    os.remove(os.path.join(shared, sub, name))
                except OSError:
                    pass
    try:
        os.remove(os.path.join(shared, "presenter.lock"))
    except OSError:
        pass
    return sorted(set(ended))


def shared_folder(base_dir):
    return os.path.join(base_dir, "emergency")


def active_file(base_dir, zone_name):
    from .zones import safe_name
    return os.path.join(shared_folder(base_dir), "active", (safe_name(zone_name or "Main") or "Main") + ".json")


def write_active(base_dir, zone_name, alerts, clock=time.time):
    """What this zone has active, for the zone that shows the message (one per computer)."""
    path = active_file(base_dir, zone_name)
    if not alerts:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    _private_write(path, json.dumps({"zone": zone_name or "Main", "updated": clock(), "pid": os.getpid(),
                                     "alerts": alerts}))


def read_active(base_dir, clock=time.time):
    """The union of the alerts of every zone on this computer (fresh files only), as a list of alert dicts."""
    folder = os.path.join(shared_folder(base_dir), "active")
    out, seen = [], set()
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    now = clock()
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or now - float(data.get("updated", 0)) > ACTIVE_STALE_S:
                continue
            for item in data.get("alerts") or []:
                alert = clean_alert(item)
                if alert["id"] not in seen:
                    seen.add(alert["id"])
                    out.append(dict(alert, since=item.get("since") or alert["at"], source=item.get("source", "lan"),
                                    zone=data.get("zone", "")))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    out.sort(key=lambda a: a["since"], reverse=True)          # the newest first ...
    out.sort(key=lambda a: -priority(a))                      # ... then the most important (a stable sort)
    return out


def write_marker(base_dir, folder, ident, data, clock=time.time):
    path = os.path.join(shared_folder(base_dir), folder, ident + ".json")
    _private_write(path, json.dumps(dict(data, at=clock())))


def remove_marker(base_dir, folder, ident):
    try:
        os.remove(os.path.join(shared_folder(base_dir), folder, ident + ".json"))
    except OSError:
        pass


def read_markers(base_dir, folder, clock=time.time, max_age=REMEMBER_S):
    """{id: data} of the markers in a shared folder ("ended", "allclear"); old ones are removed."""
    path = os.path.join(shared_folder(base_dir), folder)
    out = {}
    try:
        names = os.listdir(path)
    except OSError:
        return out
    now = clock()
    for name in names:
        if not name.endswith(".json"):
            continue
        full = os.path.join(path, name)
        try:
            with open(full, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or now - float(data.get("at", 0)) > max_age:
                os.remove(full)
                continue
            out[name[:-5]] = data
        except (OSError, ValueError, TypeError):
            continue
    return out


def claim_relay(base_dir, ident):
    """True for the first zone on this computer that asks to relay this alert (the others stay quiet)."""
    from .settings import private_dir
    folder = os.path.join(shared_folder(base_dir), "relayed")
    private_dir(folder)
    try:
        for name in os.listdir(folder):            # old claims go
            full = os.path.join(folder, name)
            if time.time() - os.path.getmtime(full) > REMEMBER_S:
                os.remove(full)
    except OSError:
        pass
    try:
        handle = os.open(os.path.join(folder, ident), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    except OSError:
        return True            # cannot tell: relaying twice is better than never
    os.close(handle)
    return True


# ---- sounds ------------------------------------------------------------------------------------------------------------

def _tone(freq, seconds, rate=44100, amplitude=0.5, fade=0.01):
    """Samples of a sine tone with 10 ms fades (no clicks), as a list of ints (16-bit)."""
    count = int(rate * seconds)
    fade_n = max(1, int(rate * fade))
    out = []
    for i in range(count):
        envelope = min(1.0, i / fade_n, (count - 1 - i) / fade_n)
        out.append(int(32767 * amplitude * envelope * math.sin(2 * math.pi * freq * i / rate)))
    return out


def make_tone(path, kind="fire", rate=44100):
    """Write the chime for this kind (16-bit mono WAV, -6 dBFS). The alert chime is 880 Hz 0.4 s, 660 Hz 0.4 s and
    2 s of silence; the All clear is 660 Hz then 880 Hz, once. Deliberately not the ISO 8201 evacuation pattern, so
    it is never mistaken for the building's fire alarm."""
    if kind == "all_clear":
        samples = _tone(660, 0.4, rate) + _tone(880, 0.4, rate)
    else:
        samples = _tone(880, 0.4, rate) + _tone(660, 0.4, rate) + [0] * int(rate * 2.0)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(struct.pack("<%dh" % len(samples), *samples))
    return path


def sound_magic_ok(head, extension):
    """True when the first bytes of a file fit its extension."""
    ext = extension.lower().lstrip(".")
    if ext == "mp3":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
    if ext == "aac":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xF0 == 0xF0) or head[4:8] == b"ftyp"
    if ext == "m4a":
        return head[4:8] == b"ftyp"
    if ext == "wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext in ("ogg", "opus"):
        return head[:4] == b"OggS"
    if ext == "flac":
        return head[:4] == b"fLaC"
    return False


def sound_problem(path, folder=None):
    """Why path is not a usable emergency sound ("" when it is): extension, size, first bytes, place."""
    from .sources import emergency_file_ok
    if folder is not None and not emergency_file_ok(path, folder):
        return "not an audio file inside the emergency folder"
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext not in SOUND_EXTENSIONS:
        return "not an audio file"
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError as error:
        return "cannot be read: %s" % error
    if size > MAX_SOUND_BYTES:
        return "larger than 15 MB"
    if size < 64 or not sound_magic_ok(head, ext):
        return "not an audio file"
    return ""


def sound_for(kind, settings_dir, names=None):
    """(path, "ready" or "tone") for a kind: the owner's recording when it is there and valid, else the chime
    (made when missing)."""
    folder = os.path.join(settings_dir, "emergency")
    name = (names or {}).get(kind)
    if isinstance(name, str) and name and os.path.basename(name) == name:
        path = os.path.join(folder, name)
        if not sound_problem(path, folder):
            return path, "ready"
    tone = os.path.join(folder, "chime-%s.wav" % ("all_clear" if kind == "all_clear" else "alert"))
    if not os.path.isfile(tone):
        make_tone(tone, kind)
    return tone, "tone"


def sound_state(kind, settings_dir, names=None, busy=(), errors=None):
    """The status.emergency.sounds value of one kind: ready, tone, downloading or "error: ..."."""
    if kind in busy:
        return "downloading"
    if (errors or {}).get(kind):
        return "error: %s" % errors[kind]
    name = (names or {}).get(kind)
    if isinstance(name, str) and name and os.path.basename(name) == name:
        folder = os.path.join(settings_dir, "emergency")
        problem = sound_problem(os.path.join(folder, name), folder)
        if not problem:
            return "ready"
        return "error: %s" % problem
    return "tone"


def import_sound(source, settings_dir, kind, label="local"):
    """Copy a recording from this computer into the emergency folder (so a USB stick or network path that goes
    away later never breaks the alarm sound). Returns the new file name; raises ValueError with the reason."""
    folder = os.path.join(settings_dir, "emergency")
    ext = os.path.splitext(source)[1].lower().lstrip(".")
    if ext not in SOUND_EXTENSIONS:
        raise ValueError("Choose an audio file (%s)." % ", ".join(SOUND_EXTENSIONS))
    try:
        size = os.path.getsize(source)
        if size > MAX_SOUND_BYTES:
            raise ValueError("The file is larger than 15 MB.")
        with open(source, "rb") as f:
            data = f.read(MAX_SOUND_BYTES + 1)
    except OSError as error:
        raise ValueError("The file cannot be read: %s" % error)
    return store_sound(data, folder, kind, ext, label)


def store_sound(data, folder, kind, ext, label=""):
    """Check and save the bytes of a recording as <kind>-<label><sha256[:8]>.<ext>; the old file of this kind is
    removed only after the new one is valid."""
    if kind not in SOUND_KINDS:
        raise ValueError("unknown kind of sound")
    if len(data) > MAX_SOUND_BYTES:
        raise ValueError("The file is larger than 15 MB.")
    if len(data) < 64 or not sound_magic_ok(data[:16], ext):
        raise ValueError("The file is not an audio file of the kind its name says.")
    name = "%s-%s%s.%s" % (kind, label + "-" if label else "", hashlib.sha256(data).hexdigest()[:8], ext)
    path = os.path.join(folder, name)
    from .settings import private_dir
    private_dir(folder)
    tmp = path + ".%d.part" % os.getpid()
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    for other in os.listdir(folder):               # the old recordings of this kind
        if other != name and other.startswith(kind + "-") and other.rsplit(".", 1)[-1] in SOUND_EXTENSIONS:
            try:
                os.remove(os.path.join(folder, other))
            except OSError:
                pass
    return name


def fetch_sound(url, folder, kind, policy, opener=None, timeout=60):
    """Download a recording that Talio named. The link (and every redirect) must pass the source policy; at most
    15 MB; the extension and the first bytes must fit. Returns the file name; raises ValueError with the reason."""
    import urllib.error
    import urllib.request
    from urllib.parse import urlparse
    from .net import ssl_context
    from .sources import SourceRefused

    def allowed(link):
        if urlparse(link).scheme not in ("http", "https"):
            raise ValueError("only http and https links are used for emergency sounds")
        try:
            return policy.check(link, "emergency sound")
        except SourceRefused as error:
            raise ValueError(str(error))

    class Checked(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            allowed(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    link = allowed(url)
    path = urlparse(link).path
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext not in SOUND_EXTENSIONS:
        raise ValueError("the link does not end in %s" % "/".join(SOUND_EXTENSIONS))
    opener = opener or urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl_context()), Checked())
    request = urllib.request.Request(link, headers={"User-Agent": "T-Play-emergency"})
    try:
        with opener.open(request, timeout=timeout) as response:
            length = response.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > MAX_SOUND_BYTES:
                raise ValueError("larger than 15 MB")
            data = response.read(MAX_SOUND_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise ValueError("the server answered %d" % error.code)
    except (OSError, urllib.error.URLError) as error:
        raise ValueError("could not download: %s" % (getattr(error, "reason", None) or error))
    return store_sound(data, folder, kind, ext)


# ---- relay to the other computers -------------------------------------------------------------------------------------

def relay(addresses, key, action, value, send=None, retries=(3, 10), timeout=3, workers=16, sleep=time.sleep):
    """Send an emergency_start / emergency_clear to every address (signed zone control), in parallel (16 at a
    time, 3 s each), with retries after 3 s and 10 s for the ones that failed. The value carries "relayed": true,
    so a receiver never relays again (one hop, no storms). Returns {address: {"ok": bool, "error": str}}."""
    from concurrent.futures import ThreadPoolExecutor
    if send is None:
        from . import netcontrol

        def send(address, act, val):
            return netcontrol.command(address, key, act, val, timeout=timeout)
    value = dict(value, relayed=True)
    results = {a: {"ok": False, "error": "not sent"} for a in addresses}

    def one(address):
        error = ""
        for attempt in range(len(retries) + 1):
            try:
                send(address, action, value)
                return address, {"ok": True, "error": ""}
            except Exception as problem:
                error = str(problem) or type(problem).__name__
                if attempt < len(retries):
                    sleep(retries[attempt] if attempt == 0 else retries[attempt] - retries[attempt - 1])
        return address, {"ok": False, "error": error}

    if not addresses:
        return results
    with ThreadPoolExecutor(max_workers=min(workers, len(addresses))) as pool:
        for address, result in pool.map(one, list(addresses)):
            results[address] = result
    return results
