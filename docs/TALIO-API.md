# Pulse ↔ Talio Enterprise Suite: API for the Pulse module

This is what the Talio web app needs to offer so that Pulse players can be watched and set up from Talio.
Pulse is the client: it always starts the connection (outgoing HTTPS), so venues open no ports and need no
VPN. One Pulse **zone** (one Pulse window, e.g. "Lobby") is one device in Talio.

## 1. Setting up a player

1. In Talio, the Pulse module creates a device for each zone (for example *Riverside Grand → Main hotel → Lobby*)
   and shows its **device token** (a long random secret, one per zone).
2. On the venue computer, in Pulse: **Settings → Talio Enterprise Suite**, turn on
   "Manage this zone from the Talio web app", paste the device token, keep the Talio address
   (default `https://fanxtlynaooxywfgtird.supabase.co/functions/v1/talio-tplay`) and press **Connect now**.
3. From then on the zone syncs every 30 seconds (Talio can change this, see `poll_seconds`).

Talio should store only a hash of each token, allow revoking it, and identify the device by the token alone.

## 2. The one endpoint: `POST {talio address}/sync`

Headers: `Authorization: Bearer <device token>`, `Content-Type: application/json`, `User-Agent: T-Play/<version>` (the product token is kept as it was before the app was renamed Pulse, so nothing that already reads it breaks; the paths, the JSON keys and the product key `tplay` are unchanged too).
HTTPS only (Pulse refuses plain http except to 127.0.0.1/localhost for testing). Reply `401` or `403` for an
unknown or revoked token; Pulse then shows "Talio did not accept the device token" and a **Join again**
button (see "Refused devices and wrong join codes" below). Any other non-200 reply is treated as "not reached"
and retried at the next sync.

### What Pulse sends

```json
{
  "event": "running",
  "device": {
    "zone": "Lobby", "outlet": "Main hotel", "business_type": "hotel", "business_name": "Riverside Grand",
    "version": "0.4.0", "computer": "FRONTDESK-PC", "system": "Windows 11"
  },
  "status": {
    "zone": "Lobby", "outlet": "Main hotel", "version": "0.4.0",
    "state": "playing",
    "title": "Lobby radio", "artist": "Lumen Row — Glass Harbour", "kind": "stream",
    "volume": 45, "muted": false,
    "schedule": "By schedule · until 23:00",
    "playlists": ["Evening lounge", "Morning focus"],
    "streams": [["http://muxu.mewstream.com:8090/stream", "Lobby radio"]]
  },
  "alerts": [
    {"zone": "Spa", "outlet": "Main hotel", "problem": "is not connected", "since": 1796640000}
  ],
  "plays": [
    {"time": "2026-12-07T14:02:11", "title": "Glass Harbour", "artist": "Lumen Row", "kind": "file",
     "source": "D:/Music/glass-harbour.mp3", "reason": "next song"}
  ],
  "results": [
    {"id": "c-1042", "ok": true, "error": ""}
  ],
  "config_version": "v7"
}
```

| Field | Meaning |
|---|---|
| `event` | `running` for every normal sync. `shutdown` when the zone is being closed on purpose (Pulse quit, update restart) — **do not** send an offline alert for these. |
| `device` | Who this zone is. `business_type` is one of `hotel`, `business`, `retail`, `restaurant`, `spa`, `fitness`, `other` (or empty). |
| `status.state` | `playing`, `paused`, `stopped` or `reconnecting` (a stream dropped and Pulse is reconnecting). |
| `status.kind` | `stream`, `playlist` or empty when nothing is loaded. |
| `status.schedule` | One line in words: "By schedule · until 23:00", "Closed", "Changed by hand · schedule resumes at 15:00", "No schedule", … |
| `alerts` | Warnings this computer's zone controller shows about other zones (offline, reconnecting, silent during its schedule for 3 minutes). Often empty. |
| `plays` | What started playing since the last good sync (also kept in a monthly CSV on the computer). Up to 500 are kept while Talio cannot be reached. |
| `results` | Results of the commands Talio sent earlier (see §4). Sent until a sync succeeds. |
| `config_version` | The version of the Talio configuration this zone uses now ("" if none yet). |

### What Talio answers (HTTP 200, JSON)

```json
{
  "config_version": "v8",
  "config": {
    "playlists": {
      "Lobby day": [
        {"source": "https://muxu.mewstream.com/proxy/rpvpoo?mp=/stream", "title": "Lobby radio"},
        {"source": "https://cdn.example.com/music/track01.mp3", "title": "Morning Light", "artist": "Halden"}
      ]
    },
    "schedule": [
      {"id": 1, "kind": "playlist", "source": "Lobby day", "name": "Lobby day", "days": [0,1,2,3,4,5,6],
       "date": "", "start": "07:00", "end": "17:00", "volume": 45, "shuffle": false},
      {"id": 2, "kind": "stream", "source": "http://muxu.mewstream.com:8090/stream", "name": "Lobby radio",
       "days": [4,5], "date": "", "start": "17:00", "end": "24:00", "volume": null, "shuffle": false}
    ],
    "schedule_on": true,
    "use_hours": true,
    "hours": {"0": ["07:00", "23:00"], "5": ["08:00", "24:00"], "6": null},
    "closed_mode": "silent",
    "max_volume": 70,
    "volume": 45,
    "crossfade_s": 4
  },
  "commands": [
    {"id": "c-1043", "action": "play_stream", "value": "https://muxu.mewstream.com/proxy/rpvpoo?mp=/stream"}
  ],
  "poll_seconds": 30
}
```

All fields are optional: `{}` means "nothing new".

* Send `config` **only when it changed** (when `config_version` in the request differs from the newest one).
  Pulse applies it, saves `config_version`, makes a backup of the old settings first, and reports nothing
  else — the next sync carries the new `config_version`, which is the confirmation.
* `poll_seconds` (10–3600) changes how often this zone syncs.

## 3. Configuration keys Talio may set

Anything else in `config` is ignored (Talio cannot change the network key, sound card, passwords, …).

| Key | Type | Notes |
|---|---|---|
| `playlists` | object: name → list of tracks | Track: `{"source": file path or http(s)/udp/rtp link, "title", "artist", "album"}`. Replaces all playlists of the zone. Play URLs go here. |
| `schedule` | list of items | Item: `id` (int), `kind` (`playlist` / `stream` / `folder`), `source` (playlist name, stream link or folder path), `name`, `days` (0 = Monday … 6 = Sunday), `date` ("YYYY-MM-DD" for a one-off event, else ""), `start` / `end` ("HH:MM", end "24:00" = midnight; end before start runs past midnight), `volume` (0–100 or null), `shuffle` (bool). One-off events win over weekly items; otherwise the item added last wins. |
| `schedule_on` | bool | Switch music by the schedule. |
| `use_hours`, `hours`, `closed_mode` | bool; object "0"–"6" → ["HH:MM","HH:MM"] or null (closed); "silent" or "quiet" | Operating hours. |
| `fallback_folder` | string | Folder on that computer played when every link fails. |
| `max_volume`, `volume` | int 0–100 | Volume limit and current volume. |
| `crossfade_s` | int 0–12 | Seconds songs overlap (0 = off). |
| `level_loudness` | bool | Play loud songs quieter. |
| `announcements` | list | Announcement: `{"id", "name", "source" (sound file or link), "days" [0–6], "date" ("" or "YYYY-MM-DD"), "times": ["HH:MM", …]}`. Played over the music at those times (not while closed). |
| `announce_duck` | int 0–100 | Music volume while an announcement plays. |
| `outlet_name`, `business_type`, `business_name` | string | Shown in Pulse's zone controller. |
| `zone_alerts`, `play_log` | bool | Warnings about silent zones; keeping the play log. |

## 4. Commands

Each command: `{"id": "<your id>", "action": "<name>", "value": <depends>}`. Pulse runs them in order and
returns `{"id", "ok", "error"}` in the next sync's `results`.

| action | value | Does |
|---|---|---|
| `play` / `pause` | — | Play or pause (pausing counts as "changed by hand": the schedule resumes at its next change). |
| `next` / `previous` | — | Next or previous song. |
| `volume` | 0–100 | Set the volume (never above `max_volume`). |
| `mute` | — | Mute, or unmute to the earlier volume. |
| `play_playlist` | playlist name | Play one of the zone's playlists now. |
| `play_stream` | link | Play a stream or file link now. |
| `set_plan` | object with `schedule`, `schedule_on`, `use_hours`, `hours`, `closed_mode` | Replace the schedule only. |
| `announce` | announcement name or id, or a sound file / link | Play it now over the music. |
| `check_update` | — | Look for a new Pulse release now (installs it if automatic updates are on). |
| `backup_now` | — | Copy the settings of every zone on that computer to its backups folder. |
| `restart` | — | Close Pulse on that computer cleanly (stop playing, save, free the one-copy lock) and start it again as a new process, playing again. Music stops for about a minute. Only this zone's window restarts. It cannot start a closed or sleeping computer. Add `"at"` (ISO time the command was made) to the command: a restart older than 5 minutes, one already handled (same `id`), or one within 2 minutes of an earlier restart is refused with `"ok": false`, so a restart can never loop. The `"ok"` result goes to Talio in the closing (`shutdown`) message. Needs Pulse 0.6.1 or newer (Talio disables the button for older versions). |

Unknown actions come back with `"ok": false`.

## 5. Offline e-mail (done by Talio)

* Remember the time of each zone's last sync.
* A zone is **offline** when there has been no sync for **3 × poll_seconds** (90 s by default) and its last
  `event` was not `shutdown`. Send the e-mail once when it goes offline and once when it comes back.
* `event: "shutdown"` followed by no syncs means it was closed on purpose (or is updating; it comes back
  within about a minute). Talio may still want a softer notice if it does not come back within, say, 15 minutes.
* Also useful to e-mail: `status.state == "reconnecting"` for several syncs in a row, or `status.state` not
  `playing` while `status.schedule` starts with "By schedule".

## 6. Testing

Pulse's tests run against a pretend Talio server (`tests/test_talio.py`). For Talio's own testing, a zone
can point at `http://127.0.0.1:<port>/…` (plain http is accepted only for this computer).

## Full control of the app (since 0.4.1)

Every setting below can be sent in `config`, as well as the ones above. Numbers outside their range and badly
formed times are ignored. Secrets and the computer itself are never changed from Talio: start at login, the
phone-remote PINs, the mail password, LINE/Telegram tokens and the Talio key stay set on the computer.

| Key | Kind |
| --- | --- |
| `offline`, `repeat`, `shuffle`, `auto_update`, `autoplay_on_start`, `noise_on`, `remote_on`, `email_on`, `daily_report_on` | true/false |
| `cache_limit_gb` (1–500), `download_ahead` (0–20), `noise_range` (0–40) | whole number |
| `email_to`, `audio_output`, `audio_output_name` | text |
| `daily_report_time` | "HH:MM" |
| `stream_backup_on` | true/false: record live streams and play the recording when the internet drops (only where the licence allows it) |
| `stream_backup_minutes` | 60–1440 minutes kept (700 by default) |
| `stream_delay_on` | true/false: delay mode, the live stream played a few minutes behind from the recording (needs `stream_backup_on`) |
| `stream_delay_minutes` | 2–120 minutes behind (3 by default) |
| `stream_quality` | "best", "auto" or "low" |
| `stream_low_links` | {stream link: its low-data link}, http(s) only |
| `keep_awake` | true/false: the computer does not go to sleep while the music plays (true by default) |
| `stream_buffer_s` | 0–120: live streams play this many seconds behind live from a buffer in memory, so shorter drops are never heard (30 by default, 0 = off; nothing is saved on disk) |

### Join codes and the zone's place (0.5.0)

`device.join_code` (optional) is a location's join code from Talio › Pulse › Locations & players, e.g. `K7QF-2M9X`.
With it, a Pulse whose device key Talio does not know yet becomes a zone of that location at once, already
approved. A wrong code is answered `403` with `"join_error": true`.

Every answer to an approved zone holds `place`: `{"business": "Riverside Hotel", "location": "Main building"}`.
Pulse shows these names (its business name and outlet follow Talio). The first answer after joining with a code
also holds `joined` with the same two names.

The `status` also holds `smooth`: `{"on", "seconds", "playing", "state", "depth", "drops_hour"}` for the buffer.

New commands: `resume_schedule` (back to the schedule after a change by hand, 0.5.2), `shuffle` and `repeat` (value true/false), `play_track` (value: position in the queue, from 0).

The `status` each zone reports now also holds `shuffle`, `repeat`, `queue` (up to 300 songs: title, artist, live),
`queue_size`, `current`, `outputs` (`[id, name]` of each sound output), `remote` (`on`, `pins`, `link`),
`email_ready`, `start_at_login`, `delay` (`on`, `playing`, `minutes`), `settings_file`, `log` (the last lines of t-play.log), `backup` (`on`, `state`: off / recording / offline / unsupported, `playing`,
`saved_minutes`, `kbps`, `drops_hour`, `drops_today`, `low_data`), `recording_line` (the status line shown in the app), and `settings`: the current value on the computer of every key Talio can set (the
playlists are left out when they are very large).

## Changes in 0.5.4 (the "fix all errors" release)

### Big parts of `status` are sent only when they change

`status.settings`, `status.queue` and `status.log` are no longer in every sync (the settings could be 400 KB, about
1 GB a day per zone). Pulse sends each of them in the **first** sync after it starts, whenever it **changes**, at
least every **10 minutes**, and when Talio **asks** for it: add `"want": ["settings", "queue", "log"]` (any of the
three) to the answer and the next sync carries them. After a failed sync (Talio not reached) Pulse sends all three
again. **Talio must keep the last value it received** for each of the three and show that when the field is missing.
`status.queue_size` and `status.current` are still in every sync. `event: "shutdown"` carries none of the three.

### Refused devices and wrong join codes

* `403` with `"join_error": true` means the **join code** was not accepted. Pulse shows that, and **stops sending
  `device.join_code`** until the user types a different code. (Any other `403`, and every `401`, means the device key
  is refused or unknown.)
* After a `401` or other `403` Pulse asks again only every **10 minutes** (not every 30 seconds). Settings shows
  "Refused in Talio" with a **Join again** button that makes a new device key (and uses the typed join code, if
  there is one). The first good answer puts the sync back to `poll_seconds`.

### Results of settings that could not be applied

If Pulse fails to apply `config`, it still runs the `commands` of the same answer and adds one entry to the next
sync's `results`: `{"id": "config", "ok": false, "error": "…", "config_error": "…"}`.

### Schedule, announcements and hours are checked

Every schedule item, announcement and day of the opening hours in `config` is checked before it is saved. Items
that are not well formed are dropped (not an error): a `days` or `times` that is not a list counts as empty, an `id`
that is not a number counts as 0, and a time must be `HH:MM` with hours 00–23 and minutes 00–59 (`24:00` is allowed
as an end). `"07:75"` and `"7:5"` are refused. A one-off event may send `"days": null` or `[]` when it has a `date`.

### Volume bands with the same `from` and `to`

A band with `from` equal to `to` (for example `"00:00"` to `"00:00"`) applies **all day**, as in the schedule.

### Why something did not work (`error` fields)

The `status` now says why a part failed, so a venue can be diagnosed from Talio: `status.smooth.error` and
`status.backup.error` (why the live stream could not be read or recorded; empty when fine), `status.awake`
(`{"on", "error"}`: keeping the computer awake) and `status.download_error` (the last failed download). The same
reasons are written once each to `t-play.log`.

## Changes in the security fixes (after 0.5.4)

Nothing here changes the request or the answer format. Every old Talio keeps working; a few values Pulse used to
accept are now refused, and one optional field tells Talio what was left out.

### Which sources Pulse accepts from Talio (`config` and commands)

One check (`tplay/sources.py`) is used for everything that can make the zone play something: `config.playlists[*][*].source`,
`config.schedule[*].source` (kinds `stream` and `folder`), `config.announcements[*].source`, `config.fallback_folder`,
`config.stream_low_links`, and the commands `play_stream` and `announce` (when `value` is a file or link, not a name).

* **Links:** only `http`, `https`, `udp` and `rtp`. A link to an address on the zone's own network (`10.x`, `192.168.x`,
  `127.x`, `169.254.x`, `localhost`, …) is refused, unless the owner allowed it on that computer (Settings → Zone
  control) or the very same link is already set up on that computer.
* **Files and folders:** only inside a folder the computer already uses for music (a playlist's folder, the fallback
  folder, the folder of an announcement). Talio cannot name a new folder; the owner chooses it once on the computer.
  Paths with `..`, `\\host\share`, `//host/share`, `\\?\…`, `file:` and `tplay-backup:` are always refused.
* A source that is **already in the zone's own settings** (set up there by hand) stays valid when Talio sends it back
  unchanged, so editing a playlist in Talio never drops what was added on the computer.
* A **name** (a saved playlist, an announcement's name or id) is not a source and is not checked.
* Out-of-range numbers (`volume`, `max_volume`, `crossfade_s`, … see §3) were already dropped in `config`; they are
  now also dropped in files the owner imports.

A refused item in `config` is left out and the rest is applied. A refused `play_stream` or `announce` command comes
back with `"ok": false` and the reason in `error`.

### Optional `config_warning` in `results`

When part of `config` was left out for this reason, the next sync's `results` has one entry
`{"id": "config", "ok": true, "error": "", "config_warning": "Left out: song \\\\h\\s\\a.mp3 (network shares are not allowed); …"}`
(at most 1,000 characters). Talio may show it next to the zone. Old Talio functions ignore the extra field.

### `status.blocked`

Every sync's `status` has `blocked`: a list of short texts about what Talio's last `config` asked for and the computer
did not allow (also `[]`). A refused schedule item or announcement that already exists on the computer (same `id`) stays
as it was; a playlist, schedule or announcement list that would end up empty because of refusals keeps what it had, so
a refusal never turns into silence.

### `set_plan` answers

The answer to `set_plan` (the zone's plan) has an extra `refused` list when items were left out for the same reason.

### Zone control between Pulse computers (not Talio)

Changed in the same release and **not backward compatible with 0.5.4 or older computers on the same network**: the
network key no longer travels, requests are signed. See `docs/ZONE-CONTROL.md`. A venue with mixed versions must update
all its computers (they update themselves).


## Emergency (0.6.0)

> **This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan.**

An emergency announcement stops the music on Pulse computers and shows and plays a message. It is software on ordinary
computers: it has no supervised wiring and no battery backup, and it does not work on a computer that is off, asleep,
muted or unplugged. The design is `docs/design/emergency-announcement.md`; venues read `docs/EMERGENCY.md`.

An emergency is a **state** (the alerts that are active for a zone), not a command, so it cannot be lost by a missed
poll: Talio always answers with the whole state, and Pulse makes itself agree with it. Three paths reach a zone and are
merged by alert id: Talio (this page), signed zone control on the venue network (`ZONE-CONTROL.md`), and the local
button and inputs.

### Support is announced in `status.emergency`

Every `/sync` from 0.6.0 carries `status.emergency` (its `setup_version` is the last business set-up the zone applied):

```json
"emergency": {
  "supported": 1,
  "active": [ { "id": "ea_8f3k2m9q4x7c1v5b", "kind": "fire", "test": false, "since": "2026-12-14T09:01:12Z",
                "source": "talio", "state": "playing", "outputs_ok": 2, "outputs_failed": [], "screens": 1 } ],
  "ended_here": [ "ea_…" ],
  "sounds": { "fire": "tone", "shelter": "ready", "weather": "tone", "custom": "tone", "all_clear": "tone" },
  "outputs": { "ok": 2, "failed": [] },
  "inputs": [ { "id": "in1", "name": "Fire panel relay", "type": "serial", "state": "ok", "line": "open",
                "last_signal": "", "last_change": "…", "error": "" } ],
  "setup_version": "e5"
}
```

`active[].state` is `received`, `playing`, `failed` (neither the screen nor any output could start), `ended_here` or
`cleared`. `sounds` values are `tone`, `ready`, `downloading` or `error: <why>` (the chime plays in that case).
`inputs[].state` is `ok`, `off` or `fault: <why>` (`device not found`, `install gpiod`, `unstable`,
`no signal for N min`, ...). An older Pulse has no `status.emergency`; Talio shows it as "Needs a Pulse update".
While an alert is active, `status.state` is `"emergency"` and the music commands below are refused.

### `place.player`

`/sync` answers carry `place.player`: the id of this player in Talio. A zone uses it to know which alerts name it
(`alert.players`). A LAN alert with a `players` list is applied only if the zone's own id is in it.

### The `emergency` object in an answer

`/sync` answers (always) and `/wait` answers (when something changed) carry:

```json
"emergency": {
  "seq": 17,
  "active": [ <alert>, ... ],
  "cleared": [ { "id": "ea_...", "at": "...", "by": "...", "text": "...", "false_alarm": false, "test": false } ],
  "setup_version": "e5",
  "setup": { ... }
}
```

* `seq` is the business's emergency counter. `active` holds only alerts that name this zone. `cleared` holds this zone's
  All clears of the last 24 hours (at most 20). `setup` is present only when `setup_version` differs from the one the
  request carried.
* An **alert** is `{"v": 1, "id": "ea_<8-32 letters or digits>", "kind": "fire|shelter|weather|custom", "title" (60),
  "text" (280), "text2" (280), "test", "at", "by" (80), "origin", "business", "players": [...], "seq",
  "source_zone"?: {"zone_id", "port", "computer"}}`. Pulse checks every field and removes control and bidirectional
  characters; an alert it cannot read is refused and logged, never half shown.
* Pulse starts every active alert it does not have, unless it was already ended or cleared here (it never starts late).
  It ends an alert that came from Talio when the alert is in `cleared`, or is missing from `active` in an answer whose
  `seq` is at least the alert's own (an older answer cannot end it). It never ends an alert that came from the local
  network or was raised on site because Talio does not list it, unless Talio lists it in `cleared`.
* Priority: fire 4, shelter 3, weather 2, custom 1, any test 0; ties go to the newest. A test is refused while a real
  alert is active, and a real alert ends tests. While alerts are active the answer's `poll_seconds` is at most 10.

### `POST /wait` (fast path)

`Authorization: Bearer <device token>`, body `{"seq": <last seq seen or null>, "setup_version": "<last>"}`. Each
approved zone with emergency receiving on runs this call in a loop on its own thread, client timeout 40 s.
Talio holds the request up to 25 s and answers `{"emergency": {...}}` as soon as `seq` differs, or
`{"emergency": null, "seq": n}` at the end. Pulse sends the next `/wait` at once. After an error it waits 2 s, then 5 s,
then 15 s each time; `/sync` carries the same state, so a broken `/wait` costs at most one poll period. `{"wait": false}`
means the business turned the fast path off: Pulse stops the loop for 10 minutes. A 401/403 (not approved) also rests
the loop for 10 minutes.

### `POST /ack`

Body `{"alert": "ea_...", "state": "received|playing|failed|ended_here|cleared", "detail": "<=200 chars", "via":
"talio|lan|...", "relays": [ {"zone", "outlet", "computer", "ok", "error"} ] }`. Sent when the state of one alert on the
zone changes. Calls that cannot be delivered are kept for an hour and retried. Talio answers `{"ok": true}`; an alert
that does not name this zone is ignored.

### `POST /raise`

An alert started on site is recorded in Talio with `{"alert": <alert>}` (origin `app`, `phone`, `contact`,
`lan_trigger` or `udp`); its All clear with `{"clear": {"v": 1, "ids": [...], "at", "by", "text", "false_alarm",
"test"}}`. Talio fans it out to the location only if the business allows it. With no internet or no Talio the local and
LAN paths are unchanged.

### Set-up from the business (`emergency.setup`)

`{"emergency_texts": {kind: {"title", "text", "text2"}}, "emergency_audio": {kind or "all_clear": <link>},
"emergency_volume" 30-100, "emergency_outputs": "all"|"zone", "emergency_hold_ms" 1000-5000}`. Pulse cleans these
with the rules of `config` (a value out of range is ignored, not clamped), downloads recordings **at set-up time** (not at
alarm time) through the same source policy as every other link (`sources.py`; redirects are checked too), accepts only
audio files up to 15 MB whose first bytes fit their extension, and reports a refused or unusable recording in
`status.blocked` (the chime plays instead). The zone's own settings keys `emergency_on`, `emergency_pin`,
`emergency_inputs` and the trigger keys can never be set by Talio.

### What is refused during an emergency

While any alert is active, `play`, `pause`, `next`, `previous`, `volume`, `mute`, `play_playlist`, `play_stream`,
`announce` and the other music commands, schedules, announcements and updates that would restart the player are refused
(`{"ok": false, "error": "An emergency message is active on this computer."}`). They are not queued. After the All clear,
or **End here**, the zone follows its schedule again (or resumes what was playing).
