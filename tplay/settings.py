"""Settings stored as JSON in the user's config folder."""

import json
import os
import sys

DEFAULTS = {
    "start_at_login": False,      # open T-Play when the user logs in
    "autoplay_on_start": True,    # start playing as soon as T-Play opens
    "offline": True,              # save songs to disk for offline play
    "cache_limit_gb": 5,
    "download_ahead": 3,          # songs to download before they are needed
    "fallback_folder": "",        # played when every link in the queue fails
    "repeat": True,
    "shuffle": False,
    "volume": 70,
    "queue": [],
    "playlists": {},              # name -> list of saved tracks
    "auto_update": True,          # install new releases automatically
    "zone_name": "",              # set for a zone window (started with --zone)
    "schedule": [],               # music schedule items (see schedule.py)
    "schedule_on": True,          # switch music by the schedule
    "use_hours": False,           # play the schedule only within operating hours
    "hours": {str(d): ["07:00", "23:00"] for d in range(7)},
    "closed_mode": "silent",      # when closed: "silent" or "quiet" (fallback folder at 20%)
    "control_on": False,          # let other T-Play computers control this window (needs network_key)
    "network_key": "",            # the same key on every T-Play computer of the business
    "outlet_name": "",            # e.g. "Main hotel"; zones are grouped by outlet in the zone controller
    "remote_outlets": [],         # zone addresses typed in by hand ("10.8.0.5:47810"), e.g. over a VPN
    "zone_alerts": True,          # warn on the zone controller computer when a zone goes silent or offline
    "email_on": False,            # also email those warnings
    "email_to": "",               # who gets them (several: separate with commas)
    "email_provider": "talio",    # "talio", "gmail", "outlook" or "other" (see mailer.PROVIDERS)
    "smtp_host": "smtp.mx.cloudflare.net",
    "smtp_port": 465,
    "smtp_security": "ssl",       # "starttls" (587), "ssl" (465) or "none"
    "smtp_user": "api_token",     # user name for the mail server
    "smtp_from": "noreply@talioenterprisesuite.cloud",   # the address the alerts come from
    "smtp_password": "",          # password, app password or API token (typed on each computer, never exported)
    "audio_output": "",           # sound output device id; "" = the system's default
    "audio_output_name": "",      # its name, shown if the device is unplugged
    "current": 0,
    "business_type": "",          # Talio Enterprise Suite business type (see business.py)
    "business_name": "",
    "setup_done": False,          # the business setup was shown (finished or skipped)
    "level_loudness": True,       # play loud songs quieter so every song sounds about as loud
    "max_volume": 100,            # volume limit for this zone (staff and remotes cannot go above it)
    "crossfade_s": 4,             # seconds songs overlap (0 = off); not for live streams
    "play_log": True,             # write what plays to a monthly CSV file
    "announce_duck": 20,          # music volume (%) while an announcement plays
    "announcements": [],          # scheduled announcements and jingles (see schedule.clean_announcement)
    "telegram_on": False,
    "telegram_token": "",         # bot token from @BotFather (never exported)
    "telegram_chat": "",          # chat or group id
    "line_on": False,
    "line_token": "",             # LINE Messaging API channel access token (never exported)
    "line_to": "",                # user, group or room id that gets the messages
    "daily_report_on": False,     # a daily message with every zone's status
    "daily_report_time": "09:00",
    "daily_report_last": "",      # date the daily message last went out (YYYY-MM-DD)
    "remote_on": False,           # phone remote: a web page on the local network
    "staff_pin": "",              # staff: play/pause, next, volume (within the limit)
    "manager_pin": "",            # manager: everything, including music and the schedule switch
    "stream_backup_on": False,    # record live streams to play when the internet drops (licence must allow it)
    "stream_backup_minutes": 700, # minutes of each stream kept (owner: 700)
    "noise_on": False,            # follow the room's noise with a microphone
    "noise_device": "",
    "noise_range": 15,            # at most this many volume points up or down
    "talio_on": True,             # managed from the Talio Enterprise Suite web app (joins by itself, then waits for approval)
    "talio_url": "https://fanxtlynaooxywfgtird.supabase.co/functions/v1/talio-tplay",
    "talio_token": "",            # this zone's device token from Talio (never exported)
    "talio_config_version": "",   # the last settings version received from Talio
}


def config_dir():
    """Folder that holds settings.json and the offline cache."""
    override = os.environ.get("TPLAY_HOME")
    if override:
        return override
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        return os.path.join(os.environ.get("APPDATA", home), "T-Play")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", "T-Play")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config")), "t-play")


# What makes up a zone's schedule: planned from another computer and copied between zones.
PLAN_KEYS = ("schedule", "schedule_on", "use_hours", "hours", "closed_mode", "announcements")
# Left out of an exported settings file: they belong to one computer (sound card, zone window, startup).
NOT_EXPORTED = ("audio_output", "audio_output_name", "zone_name", "start_at_login", "smtp_password",
                "telegram_token", "line_token", "noise_device", "talio_token", "talio_config_version")


def accepts(key, value):
    """True if value can be stored under key (known key, right kind of value)."""
    return key in DEFAULTS and isinstance(value, type(DEFAULTS[key])) and \
        not (isinstance(value, bool) != isinstance(DEFAULTS[key], bool))


class Settings:
    def __init__(self, directory=None):
        self.directory = directory or config_dir()
        self.path = os.path.join(self.directory, "settings.json")
        self.data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        if isinstance(saved, dict):
            for key in DEFAULTS:
                if key in saved and isinstance(saved[key], type(DEFAULTS[key])):
                    self.data[key] = saved[key]

    def save(self):
        os.makedirs(self.directory, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        if key not in DEFAULTS:
            raise KeyError(key)
        self.data[key] = value

    def update(self, values, keys=None):
        """Take the values that fit (only keys, if given). Returns the keys taken."""
        taken = []
        for key, value in (values or {}).items():
            if (keys is None or key in keys) and accepts(key, value):
                self.data[key] = value
                taken.append(key)
        return taken

    def export_data(self):
        return {key: value for key, value in self.data.items() if key not in NOT_EXPORTED}

    @property
    def cache_dir(self):
        return os.path.join(self.directory, "cache")
