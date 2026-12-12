"""Talio connection: T-Play zones managed from the Talio Enterprise Suite web app.

Each T-Play zone talks to Talio with one request, every POLL seconds (see docs/TALIO-API.md):

    POST {talio_url}/sync          Authorization: Bearer {device token}
      sends: who this zone is, what it plays, alerts, results of earlier commands, its config version
      gets:  new settings to apply (playlists, schedule, limits, …) and commands to run (play, volume, …)

Only T-Play starts connections (outgoing HTTPS), so no ports need opening at the venue and no VPN is needed.
"""

import json
import os
import platform
import secrets
import socket
import urllib.error
import urllib.request

from PySide6 import QtCore

from . import __version__
from .net import ssl_context

DEFAULT_URL = "https://fanxtlynaooxywfgtird.supabase.co/functions/v1/talio-tplay"   # the talio-tplay function of Talio Enterprise Suite
OLD_DEFAULT_URL = "https://talioenterprisesuite.cloud/api/tplay/v1"   # never existed; saved by copies set up before 8 Dec 2026
POLL_SECONDS = 30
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
            "resume_schedule")
MAX_REPORTED_BYTES = 400_000     # the settings report leaves out the playlists if they are bigger than this
RANGES = {"volume": (0, 100), "max_volume": (0, 100), "crossfade_s": (0, 12), "announce_duck": (0, 100),
          "cache_limit_gb": (1, 500), "download_ahead": (0, 20), "noise_range": (0, 40),
          "stream_backup_minutes": (60, 1440),
          "stream_delay_minutes": (2, 120), "stream_buffer_s": (0, 120)}


def clean_config(values):
    """Settings from Talio, kept only when they make sense: numbers within their range, a time as HH:MM."""
    import re
    out = {}
    for key, value in dict(values or {}).items():
        if key in RANGES:
            low, high = RANGES[key]
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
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
    return out


def secure(url):
    """Talio is only reached over HTTPS (plain http only for this computer, when testing)."""
    url = (url or "").strip()
    if "://" not in url:
        url = "https://" + url
    if url.startswith("http://") and not url.startswith(("http://127.0.0.1", "http://localhost")):
        url = "https://" + url[len("http://"):]
    return url


def sync(url, token, body, timeout=20):
    """One round trip. Returns Talio's answer (a dict). Raises with a plain reason."""
    if (url or "").strip().rstrip("/") == OLD_DEFAULT_URL:
        url = DEFAULT_URL
    if os.environ.get("TPLAY_NO_TALIO") and secure(url).rstrip("/") == DEFAULT_URL:
        # Every call to Talio passes here: tests and checks of the built app never reach the real Talio, whatever
        # button or window they use (build machines kept joining it, 8 Dec 2026).
        raise ConnectionError("Talio is not used during tests and checks of the app.")
    request = urllib.request.Request(secure(url).rstrip("/") + "/sync", data=json.dumps(body).encode("utf-8"),
                                     headers={"Authorization": "Bearer " + token,
                                              "Content-Type": "application/json",
                                              "User-Agent": "T-Play/%s" % __version__})
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl_context()))
    try:
        with opener.open(request, timeout=timeout) as response:
            answer = json.loads(response.read(4 * 1024 * 1024).decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = str(json.loads(error.read(10000).decode("utf-8") or "{}").get("detail", ""))
        except Exception:
            pass
        if error.code == 403:
            raise PermissionError(detail or "Refused in Talio.")
        if error.code == 401:
            raise PermissionError("Talio did not accept the device token.")
        raise RuntimeError("Talio answered %d %s" % (error.code, error.reason))
    except (OSError, ValueError) as error:
        raise RuntimeError("Could not reach Talio: %s" % (getattr(error, "reason", None) or error))
    if not isinstance(answer, dict):
        raise RuntimeError("Talio sent something T-Play does not understand.")
    return answer


def device_info(settings, zone):
    info = {"zone": zone or "Main", "outlet": settings["outlet_name"], "business_type": settings["business_type"],
            "business_name": settings["business_name"], "version": __version__, "computer": socket.gethostname(),
            "system": "%s %s" % (platform.system(), platform.release())}
    if settings["talio_join_code"]:
        info["join_code"] = settings["talio_join_code"]      # a location's join code: joins it at once (Talio 8 Dec 2026)
    return info


def clean_code(text):
    """A join code as typed: letters and digits only, upper case, shown as ABCD-EFGH."""
    import re
    code = re.sub(r"[^A-Za-z0-9]", "", text or "").upper()[:16]
    return code[:4] + "-" + code[4:] if len(code) == 8 else code


class Connection(QtCore.QObject):
    """Runs the sync in the background and hands Talio's answer to the window on its own thread."""

    answered = QtCore.Signal(object, str)       # answer (or None), error

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.no_talio = bool(os.environ.get("TPLAY_NO_TALIO"))    # a test or a check of the app, from the start
        self.ever_synced = False    # Talio has answered this zone at least once
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.sync_now)
        self.answered.connect(self.on_answer)
        self.results = []           # results of commands, sent with the next sync
        self.plays = []             # play log lines not yet sent
        self.busy = False
        self.last_ok = None         # time of the last good sync
        self.last_error = ""
        self.pending = False        # joined, waiting for an administrator's approval in Talio

    def ensure_token(self):
        """Each T-Play makes its own secret device key the first time, and joins Talio with it: Talio lists it as
        waiting for approval until an administrator approves it in T-Play Controller › Players."""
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
            self.timer.start(POLL_SECONDS * 1000)
            QtCore.QTimer.singleShot(1500, self.sync_now)

    def note_play(self, line):
        s = self.window.settings
        if s["talio_on"] and s["talio_token"]:
            self.plays = (self.plays + [line])[-500:]        # at most 500 waiting while offline

    def body(self, event="running"):
        w = self.window
        return {"event": event, "device": device_info(w.settings, w.zone), "status": w.talio_status(),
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
                self.answered.emit(answer, "")
            except Exception as error:
                self.answered.emit(None, str(error))
        QtCore.QThreadPool.globalInstance().start(work)

    def on_answer(self, answer, error):
        self.busy = False
        if answer is None:
            self.last_error = error
            return
        self.last_error = ""
        self.last_ok = QtCore.QDateTime.currentDateTime()
        self.ever_synced = True
        self.pending = bool(answer.get("pending"))
        if self.pending:
            return                  # known to Talio, not approved yet: nothing to apply
        self.note_place(answer.get("place"), bool(answer.get("joined")))
        del self.results[:answer.get("_sent_results", 0)]          # Talio has them now
        del self.plays[:answer.get("_sent_plays", 0)]
        config = answer.get("config")
        if isinstance(config, dict):
            self.window.apply_talio_config(config, str(answer.get("config_version", "")))
        for command in answer.get("commands") or []:
            if isinstance(command, dict):
                self.run(command)
        poll = answer.get("poll_seconds")
        if isinstance(poll, int) and 10 <= poll <= 3600 and self.timer.interval() != poll * 1000:
            self.timer.start(poll * 1000)

    def note_place(self, place, joined=False):
        """The business and location Talio has for this zone (each business in its own box, 8 Dec 2026): T-Play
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
            self.window.run_talio_command(action, value)
            self.results.append({"id": ident, "ok": True, "error": ""})
        except Exception as error:
            self.results.append({"id": ident, "ok": False, "error": str(error)})

    def goodbye(self):
        """Tell Talio this zone is being closed on purpose, so it is not reported as a fault."""
        s = self.window.settings
        self.timer.stop()
        # Only a zone that has already reached Talio says goodbye: a closing window never joins by it (test windows
        # and the built app's checks did, 8 Dec 2026), and tests and checks never talk to the real Talio at all.
        if not (s["talio_on"] and s["talio_token"] and s["talio_url"]) or self.blocked() or not self.ever_synced:
            return
        try:
            sync(s["talio_url"], s["talio_token"], self.body("shutdown"), timeout=3)
        except Exception:
            pass

    def describe(self):
        s = self.window.settings
        if not s["talio_on"]:
            return "Off"
        if not s["talio_token"]:
            return "Joining Talio…"
        if self.pending and not self.last_error:
            return ("Waiting for approval in Talio (T-Play Controller › Locations & players). Or type the location's "
                    "join code here.")
        if self.last_error:
            return self.last_error
        if self.last_ok is None:
            return "Connecting…"
        return "Connected · last contact %s" % self.last_ok.toString("HH:mm:ss")
