"""Talio connection: Pulse zones managed from the Talio Enterprise Suite web app.

Each Pulse zone talks to Talio with one request, every POLL seconds (see docs/TALIO-API.md):

    POST {talio_url}/sync          Authorization: Bearer {device token}
      sends: who this zone is, what it plays, alerts, results of earlier commands, its config version
      gets:  new settings to apply (playlists, schedule, limits, …) and commands to run (play, volume, …)

Only Pulse starts connections (outgoing HTTPS), so no ports need opening at the venue and no VPN is needed.
"""

import hashlib
import json
import os
import platform
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request

from PySide6 import QtCore

from . import __version__
from .net import ssl_context

DEFAULT_URL = "https://fanxtlynaooxywfgtird.supabase.co/functions/v1/talio-tplay"   # the talio-tplay function of Talio Enterprise Suite
OLD_DEFAULT_URL = "https://talioenterprisesuite.cloud/api/tplay/v1"   # never existed; saved by copies set up before 8 Dec 2026
POLL_SECONDS = 30
REFUSED_POLL_SECONDS = 600       # a device Talio refused is asked again only this often
REPORT_EVERY_S = 600             # the settings, queue and log are sent when they change, and at least this often
BIG_KEYS = ("settings", "queue", "log")
# Settings Talio may set. Anything else in "config" is ignored.
# Everything the app's own windows can set, the Talio web app can set too (owner, 8 Dec 2026: "web app full control
# on the local app"), except what belongs to the computer or is a secret: start at login, phone-remote PINs, mail
# password, LINE/Telegram tokens and the Talio key stay set on the computer only.
CONFIG_KEYS = ("playlists", "schedule", "schedule_on", "use_hours", "hours", "closed_mode", "fallback_folder",
               "max_volume", "volume", "crossfade_s", "level_loudness", "announce_duck", "outlet_name",
               "business_type", "business_name", "zone_alerts", "play_log", "announcements",
               "offline", "cache_limit_gb", "download_ahead", "repeat", "shuffle", "auto_update", "autoplay_on_start",
               "noise_on", "noise_range", "remote_on", "email_on", "email_to", "daily_report_on", "daily_report_time",
               "audio_output", "audio_output_name", "stream_backup_on", "stream_backup_minutes",
               "stream_delay_on", "stream_delay_minutes", "stream_quality", "stream_low_links", "stream_buffer_s", "keep_awake", "volume_bands")
COMMANDS = ("play", "pause", "next", "previous", "volume", "mute", "play_playlist", "play_stream", "set_plan",
            "check_update", "backup_now", "announce", "shuffle", "repeat", "play_track",
            "resume_schedule", "restart")
EMERGENCY_SETUP_KEYS = ("emergency_texts", "emergency_audio", "emergency_volume", "emergency_outputs", "emergency_hold_ms")
WAIT_TIMEOUT_S = 40              # client timeout of a /wait call; Talio holds it for 25 s
WAIT_BACKOFF_S = (2, 5, 15)      # after the 1st, 2nd, 3rd and later failed /wait
WAIT_OFF_S = 600                 # Talio said {"wait": false}: the loop rests this long
MAX_REPORTED_BYTES = 400_000     # the settings report leaves out the playlists if they are bigger than this
RANGES = {"volume": (0, 100), "max_volume": (0, 100), "crossfade_s": (0, 12), "announce_duck": (0, 100),
          "cache_limit_gb": (1, 500), "download_ahead": (0, 20), "noise_range": (0, 40),
          "stream_backup_minutes": (60, 1440),
          "stream_delay_minutes": (2, 120), "stream_buffer_s": (0, 120)}


def clean_emergency_value(key, value):
    """One emergency set-up value from Talio (design 6.5), or None when it makes no sense."""
    import re
    if key == "emergency_volume":
        return value if isinstance(value, int) and not isinstance(value, bool) and 30 <= value <= 100 else None
    if key == "emergency_hold_ms":
        return value if isinstance(value, int) and not isinstance(value, bool) and 1000 <= value <= 5000 else None
    if key == "emergency_outputs":
        return value if value in ("all", "zone") else None
    kinds = ("fire", "shelter", "weather", "custom")
    if key == "emergency_texts":
        if not isinstance(value, dict):
            return None
        out = {}
        for kind, item in value.items():
            if kind in kinds and isinstance(item, dict):
                from .emergency import clean_text
                try:
                    out[kind] = {"title": clean_text(item.get("title", ""), 60), "text": clean_text(item.get("text", ""), 280),
                                 "text2": clean_text(item.get("text2", ""), 280)}
                except ValueError:
                    continue            # one bad text leaves that kind at its default
        return out
    if key == "emergency_audio":
        if not isinstance(value, dict):
            return None
        return {kind: link.strip() for kind, link in value.items() if kind in kinds + ("all_clear",) and isinstance(link, str)
                and re.fullmatch(r"https?://[^\s@\x00-\x1f]{4,480}", link.strip())}
    return None


def clean_config(values, policy=None, previous=None):
    """Settings from Talio, kept only when they make sense: numbers within their range, a time as HH:MM.
    With a sources.SourcePolicy, songs, streams, folders and announcements it refuses are left out too;
    clean_config_report() says which."""
    return clean_config_report(values, policy, previous)[0]


def clean_config_report(values, policy=None, previous=None):
    """(settings kept, list of what the source policy left out)."""
    import re
    out = {}
    for key, value in dict(values or {}).items():
        if key in RANGES:
            low, high = RANGES[key]
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                continue
        if key in EMERGENCY_SETUP_KEYS:
            value = clean_emergency_value(key, value)
            if value is None:
                continue
        if key == "stream_quality" and value not in ("best", "low", "auto"):
            continue
        if key == "stream_low_links":
            if not isinstance(value, dict):
                continue
            value = {k: v.strip() for k, v in value.items() if isinstance(k, str) and isinstance(v, str) and
                     len(v) < 2000 and re.match(r"https?://", v.strip())}
        if key in ("schedule", "announcements") and not isinstance(value, list):
            continue
        if key == "hours" and not isinstance(value, dict):
            continue
        if key in ("schedule", "announcements", "hours"):
            from .settings import clean_plan_value
            value = clean_plan_value(key, value)
        if key == "volume_bands":
            if not isinstance(value, list):
                continue
            good = []
            for band in value[:12]:
                if isinstance(band, dict) and all(isinstance(band.get(k), str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d|24:00", band.get(k))
                                                  for k in ("from", "to")) and \
                        all(isinstance(band.get(k), int) and not isinstance(band.get(k), bool) and 0 <= band[k] <= 100
                            for k in ("min", "max")) and band["min"] <= band["max"]:
                    good.append({k: band[k] for k in ("from", "to", "min", "max")})
            value = good
        if key == "daily_report_time" and not (isinstance(value, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value)):
            continue
        if key in ("email_to", "outlet_name", "business_name", "fallback_folder", "audio_output", "audio_output_name") \
                and isinstance(value, str) and len(value) > 500:
            continue
        out[key] = value
    refused = []
    if policy is not None:
        from .sources import filter_config
        out, refused = filter_config(out, policy, previous)
    return out, refused


def secure(url):
    """Talio is only reached over HTTPS (plain http only for this computer, when testing)."""
    url = (url or "").strip()
    if "://" not in url:
        url = "https://" + url
    if url.startswith("http://"):
        from urllib.parse import urlparse
        try:
            host = urlparse(url).hostname
        except ValueError:
            host = None
        if host not in ("127.0.0.1", "localhost", "::1"):       # exact names only: not localhost.example.com
            url = "https://" + url[len("http://"):]
    return url


class RefusedError(PermissionError):
    """Talio does not accept this device key: an administrator refused or deleted it."""


class JoinCodeError(PermissionError):
    """Talio did not accept the join code."""


JOIN_CODE_TEXT = "The join code was not accepted: check it in Talio › Pulse › Locations & players."


def post_json(url, token, route, body, timeout=20):
    """One POST of a JSON body to {talio}/{route} with the device token. Returns Talio's answer (a dict). Raises with a
    plain reason. Every call to Talio passes here: HTTPS only (plain http only for this computer), and never the real
    Talio during tests."""
    if (url or "").strip().rstrip("/") == OLD_DEFAULT_URL:
        url = DEFAULT_URL
    if os.environ.get("TPLAY_NO_TALIO") and secure(url).rstrip("/") == DEFAULT_URL:
        # Tests and checks of the built app never reach the real Talio, whatever button or window they use (build
        # machines kept joining it, 8 Dec 2026).
        raise ConnectionError("Talio is not used during tests and checks of the app.")
    if route not in ("sync", "wait", "ack", "raise"):
        raise ValueError("Unknown Talio route.")
    request = urllib.request.Request(secure(url).rstrip("/") + "/" + route, data=json.dumps(body).encode("utf-8"),
                                     headers={"Authorization": "Bearer " + token,
                                              "Content-Type": "application/json",
                                              # The product token stays "T-Play": it is part of the protocol that
                                              # docs/TALIO-API.md describes, and Talio may read it.
                                              "User-Agent": "T-Play/%s" % __version__})
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl_context()))
    try:
        with opener.open(request, timeout=timeout) as response:
            answer = json.loads(response.read(4 * 1024 * 1024).decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        detail, join_error = "", False
        try:
            said = json.loads(error.read(10000).decode("utf-8") or "{}")
            detail, join_error = str(said.get("detail", "")), bool(said.get("join_error"))
        except Exception:
            pass
        if error.code == 403 and join_error:
            raise JoinCodeError(JOIN_CODE_TEXT)
        if error.code == 403:
            raise RefusedError(detail or "Refused in Talio.")
        if error.code == 401:
            raise RefusedError("Talio did not accept the device token.")
        raise RuntimeError("Talio answered %d %s" % (error.code, error.reason))
    except (OSError, ValueError) as error:
        raise RuntimeError("Could not reach Talio: %s" % (getattr(error, "reason", None) or error))
    if not isinstance(answer, dict):
        raise RuntimeError("Talio sent something Pulse does not understand.")
    return answer


def sync(url, token, body, timeout=20):
    """One /sync round trip. Returns Talio's answer (a dict). Raises with a plain reason."""
    return post_json(url, token, "sync", body, timeout)


def device_info(settings, zone, skip_code=""):
    info = {"zone": zone or "Main", "outlet": settings["outlet_name"], "business_type": settings["business_type"],
            "business_name": settings["business_name"], "version": __version__, "computer": socket.gethostname(),
            "system": "%s %s" % (platform.system(), platform.release())}
    if settings["talio_join_code"] and settings["talio_join_code"] != skip_code:
        info["join_code"] = settings["talio_join_code"]      # a location's join code: joins it at once (Talio 8 Dec 2026)
    return info


def clean_code(text):
    """A join code as typed: letters and digits only, upper case, shown as ABCD-EFGH."""
    import re
    code = re.sub(r"[^A-Za-z0-9]", "", text or "").upper()[:16]
    return code[:4] + "-" + code[4:] if len(code) == 8 else code


class EmergencyChannel(QtCore.QObject):
    """The fast path of an emergency (design 4.1): a long poll, POST /wait, on its own thread. Talio answers as soon as
    the business's emergency state changes, or after 25 seconds with nothing new; then the next /wait starts at once.
    After an error it waits 2 s, 5 s, then 15 s each time (/sync still carries the same state every poll)."""

    received = QtCore.Signal(object)       # the "emergency" object of an answer (4.4), on the window's thread

    def __init__(self, parent, config, seq=None, version=None, post=None, sleeper=None):
        """config() -> (url, token) while the loop should run, or None; seq() and version() say what this zone has seen."""
        super().__init__(parent)
        self.config = config
        self.have_seq = seq or (lambda: None)
        self.have_version = version or (lambda: "")
        self.post = post or post_json
        self.stopping = threading.Event()
        self.sleeper = sleeper or (lambda seconds: self.stopping.wait(seconds))
        self.thread = None
        self.failures = 0
        self.last_error = ""
        self.paused_until = 0.0
        self.calls = 0
        self.seq = None              # the last seq this loop was told (the window's own comes later, on its thread)

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.stopping.clear()
        self.thread = threading.Thread(target=self.loop, name="emergency-wait", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()

    def running(self):
        return self.thread is not None and self.thread.is_alive() and not self.stopping.is_set()

    def backoff(self):
        return WAIT_BACKOFF_S[min(self.failures, len(WAIT_BACKOFF_S)) - 1] if self.failures else 0

    def loop(self):
        while not self.stopping.is_set():
            self.once()

    def once(self):
        """One /wait round and what follows it (a rest after an error, or after Talio turned the fast path off)."""
        where = self.config()
        if not where:
            self.sleeper(5)
            return
        url, token = where
        body = {"seq": self.seq if self.seq is not None else self.have_seq(), "setup_version": self.have_version() or ""}
        started = time.monotonic()
        try:
            answer = self.post(url, token, "wait", body, WAIT_TIMEOUT_S)
        except RefusedError as error:
            self.last_error = str(error)
            self.sleeper(WAIT_OFF_S)            # not approved (yet): /sync tells the user; asking every 2 s would be a flood
            return
        except Exception as error:
            if self.stopping.is_set():
                return
            self.failures += 1
            self.last_error = str(error)
            self.sleeper(self.backoff())
            return
        self.failures, self.last_error = 0, ""
        self.calls += 1
        if answer.get("wait") is False:
            self.sleeper(WAIT_OFF_S)            # the business turned the fast path off: /sync alone
            return
        data = answer.get("emergency")
        number = data.get("seq") if isinstance(data, dict) else answer.get("seq")
        if isinstance(number, int) and not isinstance(number, bool):
            self.seq = number
        if isinstance(data, dict):
            self.received.emit(data)
            return
        if time.monotonic() - started < 0.5:    # an answer with nothing new, but not held: do not spin
            self.sleeper(5)


class Connection(QtCore.QObject):
    """Runs the sync in the background and hands Talio's answer to the window on its own thread."""

    answered = QtCore.Signal(object, str, str)  # answer (or None), error, kind of error ("", "join_code", "refused")
    em_done = QtCore.Signal(object, bool)       # an emergency call finished (key, ok)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.no_talio = bool(os.environ.get("TPLAY_NO_TALIO"))    # a test or a check of the app, from the start
        self.ever_synced = False    # Talio has answered this zone at least once
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.sync_now)
        self.answered.connect(self.on_answer)
        self.em_done.connect(self.emergency_sent)
        self.results = []           # results of commands, sent with the next sync
        self.plays = []             # play log lines not yet sent
        self.busy = False
        self.last_ok = None         # time of the last good sync
        self.last_error = ""
        self.pending = False        # joined, waiting for an administrator's approval in Talio
        self.error_kind = ""        # "join_code": the code was wrong; "refused": Talio does not accept this device key
        self.rejected_code = ""     # a join code Talio said is wrong: not sent again until it is changed
        self.sent = {}              # settings / queue / log -> (digest, time) of what Talio has been sent
        self.failed_config = None   # (config version, time) of a config that could not be applied
        self.want = set()           # parts Talio asked for in its last answer
        self.em_queue = []          # emergency calls (/ack, /raise) not yet delivered: {"route", "body", "born"}
        self.em_busy = False
        self.em_seq = None          # the business's emergency seq this zone has seen
        self.channel = None

    def ensure_token(self):
        """Each Pulse makes its own secret device key the first time, and joins Talio with it: Talio lists it as
        waiting for approval until an administrator approves it in Pulse Controller › Players."""
        s = self.window.settings
        if s["talio_on"] and not s["talio_token"]:
            s["talio_token"] = "tp_" + secrets.token_urlsafe(32)
            s.save()

    def blocked(self):
        """Tests (and the built app's own checks) never join the real Talio."""
        s = self.window.settings
        # Remembered from the first look: a window left open after a test ends must not join when the test's
        # setting is taken away (that is how build machines kept joining Talio, 8 Dec 2026).
        if os.environ.get("TPLAY_NO_TALIO"):
            self.no_talio = True
        return getattr(self, "no_talio", False) and secure(s["talio_url"]).rstrip("/") in (DEFAULT_URL, OLD_DEFAULT_URL)

    def restart(self):
        self.timer.stop()
        s = self.window.settings
        if self.blocked():
            return
        self.ensure_token()
        if s["talio_on"] and s["talio_token"] and s["talio_url"]:
            refused = self.error_kind == "refused"
            self.timer.start((REFUSED_POLL_SECONDS if refused else POLL_SECONDS) * 1000)
            if not refused:
                QtCore.QTimer.singleShot(1500, self.sync_now)

    def note_play(self, line):
        s = self.window.settings
        if s["talio_on"] and s["talio_token"]:
            self.plays = (self.plays + [line])[-500:]        # at most 500 waiting while offline

    def trim(self, status, event):
        """Settings, queue and log (the big parts of the status) go only when they changed, when Talio asked for them
        (`want` in its answer) and at least every REPORT_EVERY_S seconds; the other syncs are small."""
        now = time.time()
        for key in BIG_KEYS:
            if key not in status:
                continue
            if event != "running":
                del status[key]
                continue
            digest = hashlib.sha1(json.dumps(status[key], sort_keys=True, default=str).encode("utf-8")).hexdigest()
            last = self.sent.get(key)
            if key in self.want or last is None or last[0] != digest or now - last[1] >= REPORT_EVERY_S:
                self.sent[key] = (digest, now)
            else:
                del status[key]
        self.want = set()
        return status

    def body(self, event="running"):
        w = self.window
        return {"event": event, "device": device_info(w.settings, w.zone, self.rejected_code),
                "status": self.trim(w.talio_status(), event),
                "plays": list(self.plays),
                "alerts": w.zones_page.current_alerts() if hasattr(w, "zones_page") else [],
                "results": list(self.results), "config_version": w.settings["talio_config_version"]}

    def sync_now(self):
        s = self.window.settings
        if self.busy or self.blocked() or not (s["talio_on"] and s["talio_url"]):
            return
        self.ensure_token()
        self.busy = True
        url, token, body = s["talio_url"], s["talio_token"], self.body()
        sent = len(self.results)
        sent_plays = len(body["plays"])

        def work():
            try:
                answer = sync(url, token, body)
                answer["_sent_results"] = sent
                answer["_sent_plays"] = sent_plays
                self.answered.emit(answer, "", "")
            except JoinCodeError as error:
                self.answered.emit(None, str(error), "join_code")
            except RefusedError as error:
                self.answered.emit(None, str(error), "refused")
            except Exception as error:
                self.answered.emit(None, str(error), "")
        QtCore.QThreadPool.globalInstance().start(work)

    def on_answer(self, answer, error, kind=""):
        self.busy = False
        if answer is None:
            self.last_error, self.error_kind = error, kind
            self.sent.clear()                  # what was sent may not have arrived: send it all next time
            if kind == "join_code":
                self.rejected_code = self.window.settings["talio_join_code"]   # not sent again until it changes
            elif kind == "refused" and self.timer.interval() != REFUSED_POLL_SECONDS * 1000:
                self.timer.start(REFUSED_POLL_SECONDS * 1000)                 # no use asking every 30 seconds
            return
        if self.error_kind == "refused" or self.timer.interval() == REFUSED_POLL_SECONDS * 1000:
            self.timer.start(POLL_SECONDS * 1000)
        self.last_error, self.error_kind, self.rejected_code = "", "", ""
        self.last_ok = QtCore.QDateTime.currentDateTime()
        self.ever_synced = True
        self.pending = bool(answer.get("pending"))
        if self.pending:
            self.sent.clear()       # Talio ignores the status of a waiting device: send it all once approved
            return                  # known to Talio, not approved yet: nothing to apply
        self.note_place(answer.get("place"), bool(answer.get("joined")))
        self.note_emergency(answer.get("place"), answer.get("emergency"))
        self.ensure_channel()
        self.flush_emergency()
        del self.results[:answer.get("_sent_results", 0)]          # Talio has them now
        del self.plays[:answer.get("_sent_plays", 0)]
        wanted = answer.get("want")
        if isinstance(wanted, list):
            self.want = {w for w in wanted if w in BIG_KEYS}
        config = answer.get("config")
        version = str(answer.get("config_version", ""))
        if isinstance(config, dict) and self.failed_config and self.failed_config[0] == version \
                and time.time() - self.failed_config[1] < 3600:
            config = None           # this version failed to apply a moment ago: not again every 30 seconds
        if isinstance(config, dict):
            try:
                self.window.apply_talio_config(config, str(answer.get("config_version", "")))
                refused = list(getattr(self.window, "talio_refused", None) or [])
                if refused:      # optional field "config_warning" (docs/TALIO-API.md): the rest was applied
                    text = "Left out: " + "; ".join(refused[:5])
                    self.results.append({"id": "config", "ok": True, "error": "", "config_warning": text[:1000]})
            except Exception as error:         # the commands in the same answer still run
                from . import applog
                applog.write("Talio settings could not be applied: %s: %s" % (type(error).__name__, error))
                self.failed_config = (version, time.time())
                text = "%s: %s" % (type(error).__name__, error)
                self.results.append({"id": "config", "ok": False, "error": text, "config_error": text})
        for command in answer.get("commands") or []:
            if isinstance(command, dict):
                self.run(command)
        poll = answer.get("poll_seconds")
        if isinstance(poll, int) and 10 <= poll <= 3600 and self.timer.interval() != poll * 1000:
            self.timer.start(poll * 1000)

    # -- emergency announcement (docs/design/emergency-announcement.md, docs/TALIO-API.md "Emergency")
    def emergency_controller(self):
        return getattr(self.window, "emergency", None)

    def note_emergency(self, place, data, via="sync"):
        """The player id Talio gave this zone, and the emergency state of an answer (/sync or /wait)."""
        controller = self.emergency_controller()
        if controller is None:
            return
        if isinstance(place, dict) and isinstance(place.get("player"), str):
            controller.state.set_player(place["player"])
        if not isinstance(data, dict):
            return
        seq = data.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            self.em_seq = seq
        try:
            controller.reconcile(data)
            setup = data.get("setup")
            version = data.get("setup_version") if isinstance(data.get("setup_version"), str) else None
            if isinstance(setup, dict):
                controller.apply_setup(dict(setup, setup_version=str(version or "")[:40]))
            elif version == "" and self.window.settings["emergency_setup_version"]:
                # The business removed its whole set-up: Talio then sends an empty version and no setup object.
                controller.apply_setup({"setup_version": ""})
        except Exception as error:         # a fault here never stops the music sync
            from . import applog
            applog.write("Emergency state from Talio could not be applied: %s: %s" % (type(error).__name__, error))

    def channel_config(self):
        s = self.window.settings
        if self.blocked() or not (s["talio_on"] and s["talio_token"] and s["talio_url"]) or self.error_kind == "refused" \
                or self.pending or not self.ever_synced or not s["emergency_on"]:
            return None
        return s["talio_url"], s["talio_token"]

    def ensure_channel(self):
        """Starts the /wait loop once this zone is approved; it runs until the window closes."""
        if self.channel is None:
            self.channel = EmergencyChannel(self, self.channel_config, lambda: self.em_seq,
                                            lambda: self.window.settings["emergency_setup_version"])
            self.channel.received.connect(lambda data: self.note_emergency(None, data, "wait"))
        if self.channel_config() is not None:
            self.channel.start()

    def emergency_ack(self, alert, state, detail="", via="talio"):
        """What this zone did with an alert (received / playing / failed / ended_here / cleared): POST /ack, later if needed."""
        ident = alert["id"] if isinstance(alert, dict) else str(alert)
        body = {"alert": ident, "state": str(state), "detail": str(detail or "")[:200], "via": str(via or "talio")[:60]}
        controller = self.emergency_controller()
        results = getattr(controller, "relay_results", None) or {}
        if results:
            body["relays"] = [{"zone": str(r.get("name", a))[:80], "outlet": "", "computer": str(a)[:120], "ok": bool(r.get("ok")),
                               "error": str(r.get("error", ""))[:120]} for a, r in list(results.items())[:20]]
        self.queue_emergency("ack", body, key=(ident, str(state)))

    def emergency_raise(self, alert):
        """An alert started on this computer: Talio records it (POST /raise)."""
        self.queue_emergency("raise", {"alert": dict(alert)}, key=("raise", alert.get("id")))

    def emergency_raise_clear(self, clear):
        self.queue_emergency("raise", {"clear": dict(clear)}, key=("clear", tuple(clear.get("ids", ()))))

    def queue_emergency(self, route, body, key=None):
        s = self.window.settings
        if not (s["talio_on"] and s["talio_token"] and s["talio_url"]) or self.blocked():
            return
        self.em_queue = [q for q in self.em_queue if q["key"] != key] + [{"route": route, "body": body, "key": key, "born": time.time()}]
        self.em_queue = self.em_queue[-100:]
        self.flush_emergency()

    def flush_emergency(self, post=None):
        """Sends the waiting emergency calls one after the other on a worker thread; what fails stays for an hour."""
        s = self.window.settings
        now = time.time()
        self.em_queue = [q for q in self.em_queue if now - q["born"] < 3600]
        if self.em_busy or not self.em_queue or self.blocked() or not (s["talio_on"] and s["talio_token"] and s["talio_url"]):
            return
        self.em_busy = True
        url, token = s["talio_url"], s["talio_token"]
        first = self.em_queue[0]
        send = post or post_json

        def work():
            try:
                send(url, token, first["route"], first["body"], 15)
                ok = True
            except RefusedError:
                ok = False
            except Exception:
                ok = False
            self.em_done.emit(first["key"], ok)
        QtCore.QThreadPool.globalInstance().start(work)

    def emergency_sent(self, key, ok):
        self.em_busy = False
        if ok:
            self.em_queue = [q for q in self.em_queue if q["key"] != key]
            self.flush_emergency()
        else:
            for q in self.em_queue:
                if q["key"] == key:
                    q["tries"] = q.get("tries", 0) + 1
            self.em_queue = [q for q in self.em_queue if q.get("tries", 0) < 6]      # the next /sync round tries again

    def reset_errors(self):
        """The device key, address or join code was changed: forget the refusal, so the next sync is at once."""
        self.error_kind, self.last_error, self.rejected_code = "", "", ""

    def join_again(self):
        """After "refused": a new device key (and the typed join code, if there is one), as a new Pulse joining."""
        s = self.window.settings
        s["talio_token"] = "tp_" + secrets.token_urlsafe(32)
        s.save()
        self.error_kind, self.last_error, self.rejected_code, self.pending = "", "", "", False
        self.ever_synced, self.last_ok = False, None
        self.sent.clear()
        self.restart()

    def note_place(self, place, joined=False):
        """The business and location Talio has for this zone (each business in its own box, 8 Dec 2026): Pulse
        shows the same names, so the computer and Talio never disagree."""
        if not isinstance(place, dict):
            return
        s, changed = self.window.settings, False
        for key, name in (("business_name", "business"), ("outlet_name", "location")):
            value = place.get(name)
            if isinstance(value, str) and value.strip() and len(value) < 200 and s[key] != value.strip():
                s[key] = value.strip()
                changed = True
        if joined and not s["setup_done"]:
            s["setup_done"] = True
            changed = True
        if changed:
            try:
                s.save()
            except OSError:
                pass
            refresh = getattr(self.window, "show_place", None)
            if refresh:
                refresh()

    def run(self, command):
        action, value, ident = str(command.get("action", "")), command.get("value"), command.get("id")
        try:
            if action not in COMMANDS:
                raise ValueError("Unknown command: %s" % action)
            if action == "restart":
                self.window.talio_restart(command)          # checks the command, starts the new copy; the old one closes after this result is queued
            else:
                self.window.run_talio_command(action, value)
            self.results.append({"id": ident, "ok": True, "error": ""})
            if action == "restart":
                self.window.finish_restart()                # closes this copy: the "ok" goes to Talio with the closing message
        except Exception as error:
            self.results.append({"id": ident, "ok": False, "error": str(error)})

    def goodbye(self):
        """Tell Talio this zone is being closed on purpose, so it is not reported as a fault."""
        s = self.window.settings
        self.timer.stop()
        if self.channel is not None:
            self.channel.stop()
        # Only a zone that has already reached Talio says goodbye: a closing window never joins by it (test windows
        # and the built app's checks did, 8 Dec 2026), and tests and checks never talk to the real Talio at all.
        if not (s["talio_on"] and s["talio_token"] and s["talio_url"]) or self.blocked() or not self.ever_synced:
            return
        try:
            sync(s["talio_url"], s["talio_token"], self.body("shutdown"), timeout=3)
        except Exception:
            pass

    def describe(self):
        text = self._describe()
        left_out = list(getattr(self.window, "talio_refused", None) or [])
        if left_out and self.window.settings["talio_on"]:
            text += ("\n\nTalio asked for things this computer does not allow, so they were left out or kept as they "
                     "were: %s. Streams on this network: allow them in Settings › Zone control; music folders: add "
                     "a song from that folder to a playlist here first." % "; ".join(left_out[:4]))
        return text

    def _describe(self):
        s = self.window.settings
        if not s["talio_on"]:
            return "Off"
        if not s["talio_token"]:
            return "Joining Talio…"
        if self.pending and not self.last_error:
            return ("Waiting for approval in Talio (Pulse Controller › Locations & players). Or type the location's "
                    "join code here.")
        if self.error_kind == "refused":
            return "%s Pulse asks again every %d minutes. Press Join again to make a new device key." % (
                self.last_error.rstrip(".") + ".", REFUSED_POLL_SECONDS // 60)
        if self.error_kind == "join_code":
            return self.last_error + " Pulse stops sending it until you change it."
        if self.last_error:
            return self.last_error
        if self.last_ok is None:
            return "Connecting…"
        return "Connected · last contact %s" % self.last_ok.toString("HH:mm:ss")
