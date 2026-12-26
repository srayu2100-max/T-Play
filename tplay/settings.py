"""Settings stored as JSON in the user's config folder."""

import json
import os
import stat
import sys

DEFAULTS = {
    "start_at_login": False,      # open Pulse when the user logs in
    "autoplay_on_start": True,    # start playing as soon as Pulse opens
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
    "control_on": False,          # let other Pulse computers control this window (needs network_key)
    "network_key": "",            # the same key on every Pulse computer of the business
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
    "control_bind": "",           # the network card address zone control and the phone remote listen on ("" = every card)
    "zone_id": "",                # this zone's own id for signed zone-control requests (made once; never exported)
    "staff_pin": "",              # staff: play/pause, next, volume (within the limit)
    "manager_pin": "",            # manager: everything, including music and the schedule switch
    "stream_backup_on": False,    # record live streams to play when the internet drops (licence must allow it)
    "stream_backup_minutes": 700, # minutes of each stream kept (owner: 700)
    "stream_quality": "best",     # live streams: "best" (the stream's own link), "low" (its low-data link), "auto"
    "stream_low_links": {},       # a stream's low-data link (lower kbit/s, same format), by the stream's own link
    "stream_delay_on": False,     # delay mode: play live streams a few minutes behind, from the recording
    "stream_delay_minutes": 3,    # how far behind (2-120): drops shorter than this are never heard
    "volume_bands": [],           # [{"from": "18:00", "to": "23:00", "min": 30, "max": 80}]: limits by time of day
    "volume_before_closed": -1,   # the volume from before quiet closing music (-1: none); kept so a restart cannot lose it
    "keep_awake": True,           # the computer does not go to sleep while the music plays (the screen may turn off)
    "stream_buffer_s": 30,        # live streams play this many seconds behind, from memory: shorter drops are never
                                  # heard (0 = off; nothing is saved on disk, so no licence question; 8 Dec 2026)
    "noise_on": False,            # follow the room's noise with a microphone
    "noise_device": "",
    "noise_range": 15,            # at most this many volume points up or down
    "talio_on": True,             # managed from the Talio Enterprise Suite web app (joins by itself, then waits for approval)
    "talio_url": "https://fanxtlynaooxywfgtird.supabase.co/functions/v1/talio-tplay",
    "talio_token": "",            # this zone's device token from Talio (never exported)
    "talio_config_version": "",   # the last settings version received from Talio
    "allow_private_streams": False,   # Talio and controllers may start streams from this network's own addresses (see sources.py)
    "update_blocked_version": "",     # a release this copy cannot install by itself (needs an administrator): not downloaded again
    "talio_join_code": "",        # the location's join code from Talio: joins that location at once, already approved
    # Emergency announcement (docs/EMERGENCY.md). Not a certified fire alarm.
    "emergency_on": True,         # receive emergency messages (only this computer's owner can switch it off)
    "emergency_volume": 85,       # percent; ignores the volume limit, volume bands, room noise and ducking
    "emergency_outputs": "all",   # "all" sound outputs, "zone" (this zone's own output) or a list of output ids
    "emergency_texts": {},        # kind -> {"title", "text", "text2"} from Talio
    "emergency_audio": {},        # kind -> https link of the recording, from Talio
    "emergency_sounds": {},       # kind -> file name of the cached recording (managed by Pulse)
    "emergency_hold_ms": 2000,    # how long "Hold to send" is held (1000-5000)
    "emergency_send_pin": "auto", # ask for a PIN before sending from this computer: "auto", "pin" or "none"
    "emergency_pin": "",          # separate PIN (6-8 digits) for the phone remote's emergency role and End here
    "emergency_inputs": [],       # relay, serial, GPIO, UDP and network inputs (see emergency_inputs.py)
    "emergency_trigger_keys": {}, # input id -> {"name", "key", "plain"}: never sent to Talio, never exported
    "emergency_udp_port": 47801,
    "remote_staff_emergency": False,   # the phone remote's staff PIN may also send an emergency message
    "emergency_setup_version": "", # the emergency set-up version last received from Talio
}


def private_dir(path):
    """Make the folder (owner only on Linux and macOS: the settings hold the network key, PINs and tokens)."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.name != "nt":
        try:
            if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
                os.chmod(path, 0o700)
        except OSError:
            pass


def open_private(path, mode="w", **kwargs):
    """Open path for writing, created readable by its owner only (0600) on Linux and macOS."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    handle = os.open(path, flags, 0o600)
    try:
        if os.name != "nt":
            os.fchmod(handle, 0o600)
    except OSError:
        pass
    return os.fdopen(handle, mode, **kwargs)


def harden_file(path):
    """Take away what other users of this computer may do with a file of ours (Linux, macOS)."""
    if os.name != "nt":
        try:
            if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
                os.chmod(path, 0o600)
        except OSError:
            pass


def harden(directory):
    """Fix the permissions of what an older Pulse left readable by every user of this computer (Linux, macOS)."""
    if os.name == "nt" or not os.path.isdir(directory):
        return
    private_dir(directory)
    for folder in (os.path.join(directory, "backups"), os.path.join(directory, "stream-backup")):
        if os.path.isdir(folder):
            private_dir(folder)
    candidates = [os.path.join(directory, "settings.json"), os.path.join(directory, "settings.bak.json"),
                  os.path.join(directory, "stream-backup", "key")]
    try:
        candidates += [os.path.join(directory, "backups", n) for n in os.listdir(os.path.join(directory, "backups"))]
    except OSError:
        pass
    for path in candidates:
        try:
            if os.path.isfile(path) and stat.S_IMODE(os.stat(path).st_mode) & 0o077:
                os.chmod(path, 0o600)
        except OSError:
            pass


def config_candidates(platform=None, home=None, environ=None):
    """(new folder, old folder) for settings on this system. The new folder is named Pulse; the old one keeps the
    name the app had before it was renamed (T-Play), and is where every computer installed earlier keeps its
    settings, playlists, schedule, cache and recordings."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    home = home or os.path.expanduser("~")
    if platform == "win32":
        base = environ.get("APPDATA", home)
        return os.path.join(base, "Pulse"), os.path.join(base, "T-Play")
    if platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
        return os.path.join(base, "Pulse"), os.path.join(base, "T-Play")
    base = environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config"))
    # Not "pulse": ~/.config/pulse is PulseAudio's own folder, which people delete to fix sound problems.
    return os.path.join(base, "pulse-player"), os.path.join(base, "t-play")


def config_dir(platform=None, home=None, environ=None):
    """Folder that holds settings.json and the offline cache.

    A computer that already has the old folder (named T-Play, from before the app was renamed Pulse) keeps using
    it: nothing is moved or copied, so an update can never lose or split someone's settings, and the old and the new
    program (and a zone started by either) always see the same files. Only a computer with no old folder gets the
    Pulse folder. If both exist, the one that has a settings.json is used (the Pulse one when both have one: it can
    only have been made on purpose)."""
    environ = os.environ if environ is None else environ
    override = environ.get("TPLAY_HOME")
    if override:
        return override
    new, old = config_candidates(platform, home, environ)
    if os.path.isdir(old) and not os.path.isfile(os.path.join(new, "settings.json")):
        return old
    return new


# What makes up a zone's schedule: planned from another computer and copied between zones.
PLAN_KEYS = ("schedule", "schedule_on", "use_hours", "hours", "closed_mode", "announcements")
# Left out of an exported settings file: they belong to one computer (sound card, zone window, startup).
NOT_EXPORTED = ("audio_output", "audio_output_name", "zone_name", "start_at_login", "smtp_password",
                "telegram_token", "line_token", "noise_device", "talio_token", "talio_config_version",
                "talio_join_code", "volume_before_closed", "staff_pin", "manager_pin", "update_blocked_version", "zone_id",
                "emergency_pin", "emergency_inputs", "emergency_trigger_keys", "emergency_sounds", "emergency_setup_version")
# A settings file is passed around between venues, so a crafted one must not be able to point this computer at
# another Talio (the device token would follow), switch on remote control with a key or PIN it knows, or send mail
# (and the saved password) to another server. These are taken from a file only when the owner agrees to each group
# in the import dialog (default: no), and a new Talio address starts with a new device key.
NEVER_IMPORTED = ("talio_url", "talio_on", "control_on", "control_bind", "network_key", "remote_on", "staff_pin",
                  "manager_pin", "allow_private_streams", "start_at_login", "email_provider", "smtp_host", "smtp_port",
                  "smtp_security", "smtp_user", "smtp_from", "emergency_on", "emergency_pin", "emergency_inputs",
                  "emergency_trigger_keys", "emergency_udp_port", "remote_staff_emergency", "emergency_send_pin")


def accepts(key, value):
    """True if value can be stored under key (known key, right kind of value)."""
    return key in DEFAULTS and isinstance(value, type(DEFAULTS[key])) and \
        not (isinstance(value, bool) != isinstance(DEFAULTS[key], bool))


def clean_plan_value(key, value):
    """The schedule, announcements and opening hours from Talio or an imported file, with every item checked: an item
    with a missing or odd field is dropped, so it can never stop the scheduler."""
    from . import schedule
    if key == "schedule":
        return schedule.clean_items(value)
    if key == "announcements":
        return schedule.clean_announcements(value)
    if key == "hours":
        return schedule.clean_hours(value)
    return value


def _read(path):
    """The settings saved in path (a dict), or None if missing; raises ValueError if the file is damaged."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    saved = json.loads(text)
    if not isinstance(saved, dict):
        raise ValueError("not a settings file")
    return saved


class Settings:
    """A zone's settings, in settings.json.

    Saved so nothing is lost on a venue computer (owner, 8 Dec 2026: "after restarting it asks to set up again"):
    the file is written in full and flushed to the disk before it replaces the old one; when Windows holds the
    file for a moment (antivirus, search indexing) the save tries again; a second copy (settings.bak.json) is kept;
    and if settings.json is missing or damaged, the second copy or the newest daily backup is used instead."""

    def __init__(self, directory=None):
        self.directory = directory or config_dir()
        self.path = os.path.join(self.directory, "settings.json")
        self.spare = os.path.join(self.directory, "settings.bak.json")
        self.data = dict(DEFAULTS)
        self.load_result = ""
        harden(self.directory)
        self.load()

    def load(self):
        from . import applog
        candidates = [(self.path, "")]
        candidates.append((self.spare, "the second copy"))
        try:
            from . import backup
            candidates += [(path, "the backup of %s" % when.strftime("%d %b %Y %H:%M")) for path, when, _r in
                           backup.listing(self.directory)]
        except Exception as error:
            applog.write("the settings backups could not be listed: %s" % error, self.directory)
        problems = []
        for path, name in candidates:
            try:
                saved = _read(path)
            except (OSError, ValueError) as error:
                problems.append("%s: %s" % (os.path.basename(path), error))
                continue
            if saved is None:
                continue
            for key in DEFAULTS:
                if key in saved and isinstance(saved[key], type(DEFAULTS[key])):
                    self.data[key] = saved[key]
            if name:
                self.load_result = "restored from %s" % name
                applog.write("settings.json %s; restored from %s" % ("; ".join(problems) or "missing", name),
                             self.directory)
                try:
                    self.save()
                except OSError:
                    pass
            else:
                self.load_result = "ok"
            return
        self.load_result = "damaged: " + "; ".join(problems) if problems else "new"
        if problems:
            applog.write("settings could not be read: " + "; ".join(problems), self.directory)

    def save(self):
        private_dir(self.directory)
        text = json.dumps(self.data, indent=2)
        error = self._write(self.path, text)
        if error is None:
            self._write(self.spare, text)
            return
        from . import applog
        applog.write("settings.json could not be replaced (%s); written in place" % error, self.directory)
        try:                                     # last resort: write straight into the file
            with open_private(self.path, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
        except OSError as last:
            applog.write("settings.json could not be saved: %s" % last, self.directory)
            raise
        self._write(self.spare, text)

    @staticmethod
    def _write(path, text):
        """Write text to path safely. None when done, else the error."""
        import time
        tmp = path + ".tmp"
        try:
            with open_private(tmp, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())          # on the disk before it replaces the old file (power cuts)
        except OSError as error:
            return error
        last = None
        for attempt in range(12):             # Windows may hold either file for a moment (antivirus, indexing)
            try:
                os.replace(tmp, path)
                return None
            except PermissionError as error:
                last = error
                time.sleep(0.05 * (attempt + 1))
            except OSError as error:
                return error
        return last

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        if key not in DEFAULTS:
            raise KeyError(key)
        self.data[key] = value

    def update(self, values, keys=None):
        """Take the values that fit (only keys, if given). Returns the keys taken."""
        from .talio import RANGES
        taken = []
        for key, value in (values or {}).items():
            if key in RANGES and accepts(key, value) and not RANGES[key][0] <= value <= RANGES[key][1]:
                continue                  # volume 900, a crossfade of a day, ...: never stored (accepts() checked the kind)
            if (keys is None or key in keys) and accepts(key, value):
                self.data[key] = clean_plan_value(key, value)
                taken.append(key)
        return taken

    def export_data(self):
        return {key: value for key, value in self.data.items() if key not in NOT_EXPORTED}

    @property
    def cache_dir(self):
        return os.path.join(self.directory, "cache")
