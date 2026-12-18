# Emergency announcement: design

Status: design for the worker. Written 13 Dec 2026 by the advisor. Repos: T-Play `/home/claude/t-play`
(branch `claude/emergency-announcement`, 0.5.5, becomes **0.6.0**) and Talio `/home/claude/talio-enterprise-suite`
(branch `claude/tplay-emergency`). Nothing here is built yet.

## 0. What this is and is not (must appear everywhere)

T-Play is background-music software on ordinary computers. This feature stops the music and shows and plays a message
on T-Play computers. It is **not** a certified fire alarm, voice alarm or evacuation system (EN 54-16/-24, NFPA 72,
BS 5839-8 or local equivalents). It has no supervised wiring, no battery backup, no certified loudspeakers, and it fails
when a computer is off, asleep, muted or unplugged.

The fixed sentence, used verbatim (English) in every place listed below:

> **This does not replace the building's certified fire alarm.** In a fire, follow the building's alarm and evacuation plan.

Where it must appear: the Talio Emergency page (top, always visible, not dismissable), Talio T-Play settings › Emergency,
Talio People & roles next to the emergency role field, T-Play's Emergency panel and Settings › Emergency, the phone
remote's emergency sheet, the full-screen message (short form in the footer, see 5.4), README, TALIO-API.md,
ZONE-CONTROL.md and the new docs/EMERGENCY.md. A test in each repo greps for it (see milestones).

## 1. Decisions and rationale

| # | Decision | Why |
|---|---|---|
| D1 | Emergency is a **state** (active alerts per zone), not a one-shot command in `tplay_cmds`. Talio sends the full current state in every answer; the zone reconciles. | `tplay_cmds` are marked `sent` when handed out, so a lost answer loses the command. A state survives lost packets, offline periods and restarts, and an All clear cannot be "missed" for longer than one successful contact. |
| D2 | Three delivery paths, all used at once, deduplicated by alert id: (a) Talio fast path (HTTPS long-poll `/wait`) plus the normal `/sync`; (b) LAN relay with signed zone control; (c) the local computer's own button and inputs. | No single path is reliable enough; the LAN and local paths work with no internet. |
| D3 | Fast path = **HTTPS long-poll** to the existing edge function. | Keeps T-Play's rule "outgoing HTTPS only, no open ports". Supabase Realtime would need a Supabase user session or a new auth model on the device and a WebSocket library; long-poll needs neither. |
| D4 | Senders are allowed by a **per-business allow-list of job roles**: administrators always; IT technician, duty manager/front office, security selectable; default all four on. Enforced in SQL (`tplay_emergency_start` RPC) and in the edge function, not only in the UI. | Owner ticked contradicting options; the list lets each business choose. **Owner must confirm** (see summary). |
| D5 | Job roles are a new field `emergency` on `tplay_access/<username>` (`""`, `"it"`, `"duty"`, `"security"`). Staff with no access record, or with `emergency: ""`, cannot send. | Talio has no job roles; `tplay_access` is already company-checked (finding 7) and per-person. Deny by default. |
| D6 | Message audio is **pre-staged on every computer** (owner's recording per type, downloaded ahead and cached; else a generated chime). Nothing is streamed at alarm time. | Works with no internet; no copyrighted or synthetic speech shipped. |
| D7 | Emergency audio plays on **all sound outputs** of the computer, at `emergency_volume` (default 85), ignoring `max_volume`, volume bands, room-noise and ducking. One presenter per computer even with several zones. | Owner requirement; avoids several zone windows playing the same message over each other. |
| D8 | Music is blocked at the lowest level: `Player.set_emergency_hold(True)` makes `play`, `resume` and `announce` refuse. | One choke point instead of guarding every schedule/remote/Talio path; nothing can start music by accident. |
| D9 | Integration inputs carry only an **action** (`start`, `clear`, `test`, `heartbeat`); message type, text and scope come from the input's configuration. Signed (HMAC) mode is the default; a plain-key mode exists for devices that cannot sign and may never send `clear`. | Vendor-neutral and simple for any panel/BMS; a stolen plain key can at worst raise an alarm, never silence one. |
| D10 | A test/drill is an alert with `test: true`. It is shown with a striped "TEST – DRILL" band, logged as test, has lowest priority, can never replace a real alert, and is ended by a real alert. | Owner requirement; drills must never mask a real event. |
| D11 | Ending: the sender side's **All clear** ends an alert everywhere; on a zone computer only **"End here"** (press-and-hold 3 s, then manager or emergency PIN; 5 s hold if no PIN is set) ends it for that computer only, and is reported. | Owner requirement: not dismissable by a casual click. |
| D12 | Clicking a message type never sends. Sending needs **hold 2 s** (configurable 1–5 s) or, for people who cannot hold, a two-step confirm dialog. All clear needs one confirm (fast). | False-alarm protection without slowing a real alarm much. |
| D13 | Priority when several alerts are active on one zone: real fire 4 > shelter 3 > weather 2 > custom 1 > any test 0; ties: newest. Screen shows the top one and "+N more". | Two senders at once must have a defined result. |

## 2. Component map

```
Talio web (TPlay.tsx: Emergency page, banner, settings, people roles)
   | supabase-js rpc: tplay_emergency_start / tplay_emergency_clear / tplay_hook_*      (SQL checks rights)
   v
Postgres talio.doc: tplay_alerts, tplay_alert_rx, tplay_live, tplay_hooks, tplay_outbox (+ talio.tplay_hook_secret)
   ^                                                     |
   | /sync /wait /ack /raise (device token)              | /hook/<id> (inbound), outbox delivery (outbound)
Edge function talio-tplay  <--------------------------- building systems (BMS, PA, signage, scripts) over HTTPS
   | HTTPS long-poll (outgoing from T-Play)
   v
T-Play zone (each window/process)
   emergency.py (state, priorities, persistence)      talio.py EmergencyChannel (/wait, /ack, /raise)
   player.py hold + EmergencyPlayer (all outputs)     emergency_ui.py (full screen per monitor, panel, hold button, PIN)
   netcontrol.py /command emergency_*, /trigger, phone remote roles      emergency_inputs.py (serial lines, GPIO, UDP)
   ^  signed LAN (network key)                         ^ dry contact / network I/O module / script
   +-- other T-Play computers, phone remote (PIN)      +-- fire panel free relay output, BMS
```

New files: T-Play `tplay/emergency.py`, `tplay/emergency_ui.py`, `tplay/emergency_inputs.py`, `docs/EMERGENCY.md`,
tests listed in section 12. Talio `supabase/sql/2026-12-14_tplay_emergency.sql`, `src/tplay/Emergency.tsx`.
Changed: T-Play `player.py`, `ui.py`, `netcontrol.py`, `remote_page.py`, `talio.py`, `settings.py`, `sources.py`,
`awake.py`, `zones_ui.py` (relay targets), `__init__.py` (0.6.0), README, TALIO-API.md, ZONE-CONTROL.md. Talio
`supabase/functions/talio-tplay/index.ts`, `src/tplay/TPlay.tsx`, `src/suite/systems.ts`, `src/i18n/{la,th,fr,zh}.ts`,
`src/lib/sbhost.ts` (generic `rpc` export if none), `tests/mock.js`, tests.

## 3. Shared types (wire format)

### 3.1 Alert

Same JSON on every path (Talio answer, LAN `/command`, phone remote, local state file):

```json
{
  "v": 1,
  "id": "ea_8f3k2m9q4x7c1v5b",
  "kind": "fire",
  "title": "FIRE – EVACUATE NOW",
  "text": "Leave the building by the nearest exit. Do not use the lifts.",
  "text2": "",
  "test": false,
  "at": "2026-12-14T09:02:11Z",
  "by": "Somchai K. (Security)",
  "origin": "web",
  "business": "Riverside Grand",
  "players": ["j3k9...", "lb72..."],
  "seq": 17
}
```

| Field | Rule |
|---|---|
| `id` | `^ea_[A-Za-z0-9]{8,32}$`. Made by whoever starts it (Talio RPC, or T-Play with `secrets.token_hex(8)`). |
| `kind` | `fire`, `shelter`, `weather`, `custom`. (`all_clear` is not an alert kind; see 3.2.) |
| `title` | ≤ 60 chars, one line. Default from the business's texts for that kind; `custom` uses "ATTENTION" unless given. |
| `text`, `text2` | ≤ 280 chars each, control characters removed (same `clean` as the function). `text2` = second language line, optional. |
| `test` | bool. |
| `at` | ISO UTC time it was started. Receivers display it in local time. |
| `by` | ≤ 80 chars: person and role, or "Fire panel input (FRONTDESK-PC)", "Webhook: BMS". |
| `origin` | `web`, `app`, `phone`, `contact`, `lan_trigger`, `udp`, `webhook`. |
| `players` | Talio player ids in scope. `[]` = LAN alert: every zone that receives it. |
| `seq` | Talio only: the business's emergency sequence number at the time (monotonic). Absent for LAN/local alerts. |

LAN/local alerts also carry `"source_zone": {"zone_id": "<netcontrol zone id>", "port": 47812, "computer": "FRONTDESK-PC"}`
so receivers can check back with the sender (10.3).

### 3.2 Clear

```json
{"v": 1, "ids": ["ea_8f3k2m9q4x7c1v5b"], "at": "2026-12-14T09:40:00Z", "by": "Anna (Duty manager)",
 "text": "All clear. You may return to the building.", "false_alarm": false, "test": false}
```

On receipt each zone ends the named alerts, shows a green "ALL CLEAR" screen with `text` and the time for 15 s, plays
the All clear recording (or a single rising chime) once, then removes the screen and lets music return (5.6).

### 3.3 Zone emergency status (T-Play → Talio and controllers)

`status.emergency` in every `/sync`, and the reply to the LAN action `emergency_status`:

```json
{
  "supported": 1,
  "active": [{"id": "ea_…", "kind": "fire", "test": false, "since": "2026-12-14T09:02:13Z", "source": "talio",
              "state": "playing", "outputs_ok": 2, "outputs_failed": ["HDMI 2: device lost"], "screens": 2}],
  "ended_here": ["ea_…"],
  "sounds": {"fire": "ready", "shelter": "tone", "weather": "ready", "custom": "tone", "all_clear": "error: not an audio file"},
  "outputs": 3,
  "inputs": [{"id": "in1", "name": "Fire panel relay", "type": "serial", "state": "ok", "line": "open",
              "last_signal": "2026-12-14T08:59:00Z", "last_change": "2026-12-13T10:00:00Z", "error": ""}],
  "setup_version": "e5"
}
```

`state` per alert: `received` (known, screen/audio starting), `playing` (screen shown or audio started on ≥ 1 output),
`failed` (neither could start; `error` says why), `ended_here` (ended by local PIN), `cleared`.
`sounds[kind]`: `ready` (owner recording cached), `tone` (no recording: generated chime), `downloading`, `error: …`.

## 4. Delivery paths and latency

### 4.1 Talio → zones: fast path (long-poll) plus `/sync`

* Each approved zone with Talio on runs an `EmergencyChannel` (new class in `talio.py`) on its own thread: a loop of
  `POST {talio}/wait` with the device token, body `{"seq": <last business seq seen>, "setup_version": "…"}`, client
  timeout 40 s.
* The function holds the request up to `WAIT_HOLD_MS` = **25 000** ms (env `TPLAY_WAIT_MS` overrides, for tests), reading
  `tplay_live/h<company>` (primary-key lookup of one small row) every **1 000 ms**. As soon as `seq` differs from the
  request's, it answers `{"emergency": {…}}` (4.4); at the hold time it answers `{"emergency": null, "seq": n}`.
  25 s keeps under venue proxies that drop idle HTTPS after 30–60 s and far under Supabase's 150 s request limit.
* On an answer T-Play immediately sends the next `/wait`. On an error: retry after 2 s, 5 s, then every 15 s, and
  `/sync` runs as before.
* The normal `/sync` answer also carries `emergency` (same object), so a broken `/wait` costs at most one poll period.
  While any alert is active for a zone, the function answers that zone with `poll_seconds: 10`.
* Business setting `emergency.fast` (default on) turns `/wait` on or off for that business: the function answers
  `/wait` with `{"wait": false}` when off, and T-Play then stops the loop for 10 minutes.
* Cost: about 3 500 `/wait` calls per zone per day, ~105 000 per month (Supabase counts edge-function invocations; check the
  current plan's included amount and price). Each call spends some CPU on up to 25 tiny queries; measure on staging that a
  call stays well under the function CPU limit, and raise the interval to 2 s if not.

Latency (from the RPC commit to music stopping on the zone):

| Situation | Typical | Worst case |
|---|---|---|
| Zone online, `/wait` healthy | 1–3 s | ~3 s (1 s check + HTTPS answer + processing) |
| `/wait` just failed (network blip) | < 15 s | 15 s retry + 1 s, or the next `/sync`: **≤ ~35 s** (30 s poll + request) |
| Function or Supabase down | not delivered by Talio | until it recovers; the LAN and local paths still work; the web page says so (10) |
| Zone offline, asleep, T-Play closed | not delivered | when it comes back, if the alert is still active it starts at once, showing the original start time |

Music stops within 0.2 s of receipt; the screen appears within ~0.5 s; the generated chime starts within ~0.5 s and a
cached recording within ~1 s.

### 4.2 LAN: signed zone control

* New `/command` actions on `netcontrol.ControlServer`, signed exactly as today (TPlay3, network key, zone id, nonce,
  5-minute window): `emergency_start` (value: alert), `emergency_clear` (value: clear), `emergency_status` (value: null).
  They return the zone's emergency status (3.3), not the music status.
* **Relay:** the computer where an alert starts (local button, phone remote, input, LAN trigger) and the **first** zone
  on a computer that receives a Talio alert send `emergency_start` to every address its Zones page knows (discovered
  and typed), in parallel (ThreadPool of 16 workers, timeout 3 s, retries at 3 s and 10 s for failures). Relayed values
  carry `"relayed": true`; a receiver never relays again (one hop, no storms). Requires zone control on and a network key;
  without them the panel says "Other computers are not reached: turn on Zone control in Settings" (one line, not an error).
* For Talio alerts a receiver applies a relayed alert only if its own Talio player id is in `players` (the id now comes
  in `place.player`, 6.3). A zone not linked to Talio applies only LAN alerts (`players: []`).
* The relaying computer reports the relay results to Talio with `/ack` (`relays`), so Talio can show "received via
  venue network from FRONTDESK-PC" for zones whose own Talio path is slow.
* Typical LAN delivery < 1 s per zone (one extra round trip when a zone's clock differs). Unreachable zones are listed
  as failed in the sender's panel.

### 4.3 Local app

Emergency button and Ctrl+Shift+E (Cmd+Shift+E on macOS) in the T-Play window open the Emergency panel (5.7). Sending
starts the alert locally at once, relays it on the LAN (4.2) and, if Talio is on, sends `POST /raise` so Talio records it
(and, only if the business allows it, fans it out to the location, 6.3). With no internet or no Talio, the local and LAN
paths are unchanged.

### 4.4 The `emergency` object in Talio answers

```json
"emergency": {
  "seq": 17,
  "active": [ <alert>, … ],                   // only alerts whose players contain this zone's id
  "cleared": [ {"id": "ea_…", "at": "…", "by": "…", "text": "…", "false_alarm": false, "test": false} ],   // this zone's, last 24 h, ≤ 20
  "setup_version": "e5",
  "setup": { … }                              // only when setup_version differs from the request's (6.5)
}
```

T-Play reconciles: start every active alert it does not have (unless its id is in its "ended or cleared" memory);
clear every alert it holds with `source: "talio"` that is in `cleared`, or that is missing from `active` while the
answer is complete (it always is). It never clears LAN/local alerts because Talio does not list them, unless Talio lists
them in `cleared` (an All clear given in Talio for an alert raised on site).

## 5. T-Play (desktop app)

### 5.1 `tplay/emergency.py` (no Qt, fully unit-testable)

* `KINDS`: per kind `priority`, `colour` (background), `icon` (shape name), `default_title`, `default_text`:
  fire `#A50E0E` triangle "FIRE – EVACUATE NOW" / "Leave the building by the nearest exit. Do not use the lifts.";
  shelter `#8A4B00` square "SHELTER IN PLACE" / "Stay inside. Move away from windows and wait for instructions.";
  weather `#0B3D91` circle "SEVERE WEATHER WARNING" / "Stay indoors and away from windows until the all clear.";
  custom `#4A148C` diamond "ATTENTION"; all clear `#1B5E20` check "ALL CLEAR" / "The emergency is over.".
  White text on each; a test asserts WCAG contrast ≥ 7:1 (darken the colour if a test fails, do not change the text colour).
* `clean_alert(value) -> dict` (raises `ValueError`) and `clean_clear(value)`: validate every field of 3.1/3.2.
* `class EmergencyState`: `start(alert, source) -> bool`, `clear(ids, info) -> list`, `end_here(id, how)`,
  `active()`, `current()` (by D13), `remembered(id)`; refuses a test while a real alert is active (returns False with
  reason) and ends active tests when a real one starts. Keeps ended/cleared ids for 24 h. Persists to
  `<zone settings dir>/emergency/state.json` (private file via `settings.open_private`) so a restart or crash during an
  emergency comes back in emergency. On load, LAN/local alerts older than 24 h are dropped with a log line;
  Talio alerts are kept until Talio's answer says otherwise.
* Writes the active list of this zone to `<base_dir>/emergency/active/<safe zone name>.json` for the presenter (5.3).
* `make_tone(path, kind)`: stdlib `wave` + `math`; 44.1 kHz 16-bit mono, -6 dBFS, 10 ms fades:
  alert chime = 880 Hz 0.4 s, 660 Hz 0.4 s, 2.0 s silence; all clear = 660 Hz then 880 Hz once. Deliberately not the
  ISO 8201 evacuation pattern, so it is never mistaken for the building's fire alarm.
* `sound_for(kind, settings_dir) -> (path, "ready"|"tone")`.

### 5.2 Player changes (`tplay/player.py`)

* `Player.set_emergency_hold(on)`: on → stop and clear both decks and the announcer, stop fade/announce timers,
  `_announcing = False`, `_duck = 1.0`; while held `play`, `resume`, `announce` return False and do nothing.
  `is_playing()` is False. Off → nothing starts by itself (the window decides, 5.6).
* New class `EmergencyPlayer(outputs="all", ids=())`: one `QMediaPlayer` + `QAudioOutput` per selected device from
  `QMediaDevices.audioOutputs()`, deduplicated by device id, skipping devices whose description is "Dummy Output"; if the
  list is empty (offscreen, headless) one player on the default device. Methods: `play_loop(path, volume_percent,
  gap_ms=3000)` (plays, waits `gap_ms` after EndOfMedia, repeats until `stop()`; no `setLoops`, which differs between Qt
  versions), `play_once(path, volume)`, `stop()`, `report() -> {"ok": n, "failed": ["<name>: <error>"]}`. Connects
  `QMediaDevices.audioOutputsChanged` to add new outputs during an emergency. Volume = `emergency_volume / 100`, no
  bands, no gain, no duck.
* The tests' `FakePlayer` gets `set_emergency_hold`; `MainWindow` takes an `emergency_player_factory` argument
  (default `EmergencyPlayer`) so tests inject a fake.

### 5.3 One presenter per computer

Several zones on one computer are separate processes. Each zone stops its own music (hold) for its own alerts. Only one
process **presents** (full screen + audio on all outputs): the one holding `QLockFile(<base_dir>/emergency/presenter.lock)`
(stale lock time 10 s, which QLockFile checks by process id). Every zone with an active alert tries `tryLock(0)` every
2 s; the holder reads all files in `<base_dir>/emergency/active/` every 1 s and presents the top alert of the union
(D13), and releases the lock when the union is empty. If the presenter crashes, another zone with an alert takes over
within ~2 s.

### 5.4 Full-screen message (`tplay/emergency_ui.py: EmergencyScreen`)

* One frameless window per `QGuiApplication.screens()`, flags `Qt.Window | Qt.FramelessWindowHint |
  Qt.WindowStaysOnTopHint`, `windowHandle().setScreen(screen)`, `showFullScreen()`, `raise_()`, `activateWindow()`.
  `screenAdded`/`screenRemoved` add/remove windows. Re-raised every 2 s while active.
* Content: icon shape + title (bold, ≥ 7 % of screen height, min 48 px), `text` (≥ 4 %, min 32 px), `text2` below,
  "Sent 09:02 · 3 min ago · by Somchai K. (Security)", "+1 more active alert: Severe weather" when relevant. Test: a
  diagonal-striped band top and bottom reading "TEST – DRILL – NO ACTION NEEDED" and "TEST" before the title.
  Background colour of the kind; optional slow pulse (1 Hz, never faster than 3 flashes/s) off when the OS asks for
  reduced motion. Footer, small: "Follow the building's fire alarm and staff instructions. This screen does not replace the fire alarm."
* `closeEvent` ignored, Escape/Alt+F4/Cmd+W/Cmd+Q swallowed while active (the OS can still force-quit; that is fine and
  the zone comes back in emergency from `state.json` when restarted).
* One control: "End here" (bottom corner, 48 px): `HoldButton` 3 s (5 s when this computer has no manager or emergency
  PIN), then a PIN dialog if a PIN exists. Ends the alert(s) on this computer only (D11), reports `ended_here`,
  removes the screen, stops the audio. Music may resume (5.6).
* Platform specifics in 8.2.

### 5.5 What an active alert overrides on a zone

On `start`: `player.set_emergency_hold(True)`; remember `was_active`, `current`, `on_fallback` (for resume); retry and
fallback timers stopped; `KeepAwake.set(True, display=True)` (5.9); presenter logic (5.3). While active:

* `run_schedule`, `run_announcements`, `close_for_now`, `restore_from_fallback`, autoplay, stream retry and auto-next do
  nothing (each starts with `if self.emergency.active(): return`; the hold is the safety net).
* `control_command` (LAN, phone remote, Talio commands) refuses `play`, `pause`, `next`, `previous`, `volume`, `mute`,
  `play_playlist`, `play_stream`, `play_track`, `announce`, `resume_schedule`, `shuffle`, `repeat` with
  `PermissionError("Emergency active: music is off until All clear.")`. `get_plan`, `set_plan`, `check_update` (does not
  install while active), `backup_now` and the `emergency_*` actions still work.
* Quiet hours, closed mode, schedules, volume limits, volume bands, room noise and ducking do not apply to the emergency
  audio.
* `status.state` reports `"emergency"` (new value; TALIO-API.md).

### 5.6 After All clear (or End here)

Show the green ALL CLEAR screen 15 s (not for End here), play the All clear sound once at `emergency_volume`, then
`set_emergency_hold(False)` and: if `schedule_on` → `run_schedule(force=True)` (stays silent if the venue is closed now);
else if `was_active` → `play_index(current)` (or restore the fallback queue); else stay stopped. The music volume was
never changed, so it returns to what it was.

### 5.7 Emergency panel and button (main window)

* A red "Emergency" button at the right of the header (always visible, also when narrow) and a tray menu entry
  "Emergency…". Ctrl+Shift+E (QKeySequence with `Qt.ControlModifier`, which Qt maps to Cmd on macOS) opens the panel; it
  never sends by itself.
* Panel (modal dialog): the honesty sentence (0); four big buttons Fire/evacuate, Shelter in place, Severe weather,
  Custom (custom shows a 280-char text field); "Test / drill" checkbox (off by default); scope: "This computer only",
  "All zones on this network" (default when zone control is on), or ticked zones from the Zones page; a preview strip in
  the kind's colour; `HoldButton` "Hold to send" (`emergency_hold_ms`, default 2000), plus a "Send with a confirm step"
  link (dialog: "Send FIRE – EVACUATE NOW to 6 zones? [Send now] [Cancel]").
* If `emergency_send_pin` is `"pin"` (default when a manager or emergency PIN exists), a PIN prompt comes after the hold.
* While an alert is active the panel shows it, per-zone results (from relay answers and `emergency_status` polls every
  5 s), "All clear" (one confirm, checkbox "This was a false alarm") and "End here".
* `HoldButton` (new widget in `emergency_ui.py`, used by panel and screen): progress ring, works with mouse, touch and
  keyboard (holding Space or Enter), accessible name "Hold for 2 seconds to send Fire – evacuate", releasing early cancels.

### 5.8 Settings › Emergency (new page in `SettingsDialog`)

Honesty sentence; on/off (`emergency_on`, default on: receiving can only be switched off on the computer itself);
emergency volume slider 30–100; outputs: "All sound outputs (recommended)" or tick list (`emergency_outputs`); a
"Play test sound on all outputs" button (5 s chime, plays even while music plays, with a 2 s duck of the music; logged);
per-kind recording: shows `ready`/`tone`, "Choose file…" (copied into the emergency folder) and "Use the chime";
emergency PIN (6–8 digits, separate from staff/manager PINs); "Ask for a PIN before sending from this computer";
hold time; inputs (5.10) with live line state, "last signal", "Test input" button; trigger keys (5.10) with Make/Show
once/Revoke.

### 5.9 Keep awake (`awake.py`)

`KeepAwake.set(wanted, display=False)`: with `display=True` also keep the screen on: Windows adds `ES_DISPLAY_REQUIRED`;
macOS runs `caffeinate -d -i -w <pid>`; Linux `systemd-inhibit --what=idle:sleep` (already) and, every 30 s while
active, `xdg-screensaver reset` when present. Errors are logged once, never raised.

### 5.10 Integration inputs on a T-Play computer (`tplay/emergency_inputs.py`)

Each input: `{"id": "in1", "name": "Fire panel relay", "type": "serial|gpio|udp|http", "device": "COM4" | "/dev/ttyUSB0" |
"gpiochip0:17", "line": "cts|dsr|dcd|ri", "active": "closed|open", "steady_ms": 2000, "kind": "fire", "text": "",
"test": false, "scope": "lan|self", "on_release": "nothing|clear", "heartbeat_min": 0}`. Stored in settings key
`emergency_inputs` (never sent from Talio, never exported with secrets). One computer per venue normally has the inputs;
`scope: "lan"` relays to every zone (4.2).

* **serial**: dry contact between an output line and an input line of any RS-232 port or USB-serial adapter that exposes
  modem lines (DB9 adapters do; many bare TTL adapters do not). T-Play raises DTR and reads CTS/DSR/DCD/RI every 250 ms:
  POSIX `fcntl.ioctl(fd, termios.TIOCMGET)` / `TIOCMBIS`; Windows `CreateFileW` + `EscapeCommFunction(SETDTR)` +
  `GetCommModemStatus` via `ctypes`. Standard library only, so any chip brand (FTDI, CP210x, CH340, PL2303, built-in
  COM ports) works. Port missing or unreadable → state `fault: device not found` (retry every 5 s).
* **gpio** (Raspberry Pi-class Linux): `gpioget` from libgpiod tools (detect v1 `gpioget -B pull-up chip line` vs v2
  `gpioget --bias=pull-up -c chip line`), contact between the pin and ground; tool missing → `fault: install gpiod`.
* **udp** (port `emergency_udp_port`, default 47801, bound like zone control: `control_bind`): one JSON datagram ≤ 1 KB,
  see 7.3.
* **http**: `POST /trigger` on the zone-control web service, see 7.3.
* Contact logic: the line must be in the `active` state for `steady_ms` (500–10 000) before `start`; release → nothing
  (default; a person gives All clear) or `clear` if `on_release: "clear"`. A line that changes more than 10 times in a
  minute is reported `fault: unstable` and ignored until steady for 30 s.
* Supervision: `heartbeat_min` > 0 (udp/http) → `fault: no signal for N min` when no message or heartbeat arrives in time.
  Every fault shows in the main window's status bar and Settings, is written once to the log, and goes to Talio in
  `status.emergency.inputs`, where it appears in the overview's problem list.

### 5.11 Phone remote (`remote_page.py`, `netcontrol.py`)

* New PIN role `"emergency"` from `settings["emergency_pin"]` (`pins()` returns it beside staff and manager).
  `EMERGENCY_ACTIONS = ("emergency_start", "emergency_clear", "emergency_status")`; `MANAGER_ACTIONS` gains them; the
  emergency role has only them; the staff role has only `emergency_status` (unless `remote_staff_emergency` is on).
* `remote_command` for `emergency_start` cleans the alert, forces `origin: "phone"`, `by: "Phone remote (<role>)"`,
  takes kind/text/test/scope `"lan"|"self"` from the request and nothing else (no links, no files).
* Page: a red "EMERGENCY" button at the top for manager/emergency roles; a sheet with the honesty sentence, the four
  types, custom text (manager only), "Test / drill" switch, scope (this zone / all zones on this network), and a hold
  button (pointerdown/up 2 s, keyboard hold, `aria-live` progress), or "Confirm" for people who cannot hold. During an
  alert every role sees a full-width coloured banner with title, text, time and TEST band, the per-zone results and
  (manager/emergency) "All clear". The emergency role sees only the emergency part of the page.

### 5.12 Settings keys (`settings.py` DEFAULTS)

| Key | Default | Talio may set |
|---|---|---|
| `emergency_on` | True | no |
| `emergency_volume` | 85 (30–100) | yes |
| `emergency_outputs` | `"all"` or list of device ids | yes (`"all"`/`"zone"` only) |
| `emergency_texts` | `{}` kind → `{"title","text","text2"}` | yes (6.5) |
| `emergency_audio` | `{}` kind → https link | yes (6.5) |
| `emergency_sounds` | `{}` kind → cached file name (managed by T-Play) | no |
| `emergency_hold_ms` | 2000 (1000–5000) | yes |
| `emergency_send_pin` | `"auto"` (`"auto"`, `"pin"`, `"none"`) | no |
| `emergency_pin` | `""` | no |
| `emergency_inputs` | `[]` | no |
| `emergency_trigger_keys` | `{}` id → `{"name","key","plain": false}` | no, never exported |
| `emergency_udp_port` | 47801 | no |
| `remote_staff_emergency` | False | no |
| `emergency_setup_version` | `""` | (set from Talio) |

### 5.13 Sounds and `sources.py`

* Talio sends links in `emergency_audio`; each passes `SourcePolicy.check(url, "emergency sound")` (http/https only for
  this purpose; private addresses refused unless already allowed, as for streams). T-Play downloads each into
  `<zone dir>/emergency/<kind>-<sha256[:8]>.<ext>` at once (not at alarm time), max 15 MB, 60 s timeout, extension in
  mp3/m4a/aac/wav/ogg/opus/flac and matching magic bytes (`ID3`/MPEG frame sync, `RIFF…WAVE`, `OggS`, `fLaC`, `ftyp`);
  the old file stays until the new one is valid; result in `status.emergency.sounds`.
* New `sources.emergency_file_ok(path, folder)`: True only for a regular file inside the emergency folder with an
  allowed extension (no `..`, no links out). `EmergencyPlayer` only plays files that pass it, or the generated tone.
* Local "Choose file…" copies the file into the folder (same checks), so a later network path or USB stick being gone
  never breaks the alarm sound.

## 6. Talio

### 6.1 Records (in `talio.doc`, new SQL file `supabase/sql/2026-12-14_tplay_emergency.sql`)

| Path | Data | Read | Written by |
|---|---|---|---|
| `tplay_alerts/<alert id>` | alert (3.1) + `hotel`, `scope` (as requested: `{"type":"business"}`, `{"type":"locations","locs":[…]}`, `{"type":"zones","zones":[…]}`, `{"type":"lan","computer":…}`), `state` (`active`/`cleared`), `by_user`, `by_role` (`admin`/`it`/`duty`/`security`/`device`/`hook`), `request` (client request id), `cleared_at`, `cleared_by`, `cleared_text`, `false_alarm`, `replaced` (ids it replaced) | company (rd interact, `tplay_ok` company check) | RPC / function only |
| `tplay_alert_rx/<alert id>_<player id>` | `{alert, player, playerName, hotel, state, detail, via ("talio"/"lan:<computer>"), at, history: [[state, at], …≤ 20]}` — `state` ∈ `queued`, `received`, `playing`, `failed`, `ended_here`, `cleared`, `unsupported`, `offline` (`offline` is computed in the UI, not stored, see 6.6) | company | RPC (queued) / function (others) |
| `tplay_live/h<company>` | `{hotel, seq, active: [alert…], cleared: [clear-info…, last 24 h, ≤ 50]}` | company | RPC / function only |
| `tplay_hooks/<id>` | `{hotel, name, dir: "in"|"out", mode: "signed"|"plain", kind, text, test, scope, actions: ["start","test","heartbeat","clear"], url (out), heartbeat_min, off, made, made_by, last_signal_at, last_result, last_error, deliveries_failed}` | company admins (lvl ≥ 3) | admins through RPCs `tplay_hook_save`, `tplay_hook_revoke`; function updates `last_*` |
| `talio.tplay_hook_secret` (table) | `(id text pk, hotel int, secret text, made timestamptz)` RLS on, revoke all from public/anon/authenticated | nobody but the function (owner connection) | RPC `tplay_hook_new_secret` returns the secret once |
| `tplay_outbox/<id>` | `{hotel, hook, alert, event, body, attempts, next_at, state: "waiting"|"done"|"failed", last_error}` | company admins | RPC / function |
| `tplay_settings/h<company>.emergency` | `{senders: ["it","duty","security"], texts, audio, volume, outputs, hold_ms, fast: true, device_fanout: "none"|"location", retention_days: 730}` | as today | admins (lvl ≥ 3) via `talio_set` as today |
| `tplay_access/<username>.emergency` | `""`/`"it"`/`"duty"`/`"security"` | as today | admins as today |

`talio.rule` rows: `tplay_alerts`, `tplay_alert_rx`, `tplay_live` (rd `interact`, wr `admin`, sys `tplay`);
`tplay_hooks`, `tplay_outbox` (rd `admin`, wr `admin`). In the **latest** `public.talio_set`, `public.talio_update` and
`public.talio_delete` (copy the bodies from `2026-12-13_tplay_security.sql`, add one line before anything else):
`if p_path ~ '^tplay_(alerts|alert_rx|live|hooks|outbox)/' then perform talio.no(); end if;` — nobody, administrators
included, writes these through the generic calls, so the audit log cannot be edited from the web. `talio.tplay_company`
already uses `rec_hotel` (`hotel` field) for these records. Retention: `talio.tplay_watch()` deletes alerts and their rx
rows older than `retention_days` and done outbox rows older than 30 days.

### 6.2 Permissions (SQL, security definer, `set search_path = ''`)

`talio.tplay_emergency_role(p_hotel int) returns text` — the caller's role for sending in that company, or null:
* `talio.lvl() >= 4` (owner, central administrators): `'admin'` for any company.
* `talio.lvl() = 3`: `'admin'` if `talio.my_company() = p_hotel`.
* `talio.lvl() = 2` and `talio.member.level = 'interact'`: `a := talio.tplay_my_access()` (already company-checked);
  if `talio.my_company() = p_hotel` and `a ->> 'emergency'` ∈ the company's `senders` (missing setting → all three) →
  that role.
* anything else (view accounts, staff without the tag, other company): null.

`talio.tplay_emergency_reach(p_hotel int, p_scope jsonb) returns text[]` — resolves the scope to player ids of that
company (`tplay_players` with `hotel = p_hotel`, filtered by `locs`/`zones`); for a lvl-2 caller with an access record
every id must pass `talio.tplay_zone_ok(a, id)`, otherwise raise `not_your_zone` (never narrow silently). Empty →
raise `no_zones`. Ids of another company → raise `not_your_zone`.

### 6.3 RPCs and function routes

`public.tplay_emergency_start(p_hotel int, p_kind text, p_title text, p_text text, p_text2 text, p_test boolean,
p_scope jsonb, p_replace boolean, p_request text) returns jsonb`:
1. role := `tplay_emergency_role(p_hotel)`; null → `talio.no()`.
2. Validate kind/lengths; `p_request` ≤ 40 chars `[A-Za-z0-9_-]`; an alert with the same `request` and `by_user` in the
   last 10 minutes → return it (double click, retry).
3. Rate limits in `talio.tplay_rate`: per user 5 starts/minute and 30/hour, per company 10/minute; tests separately
   10/hour per company. Over → raise `too_many` (UI: "Too many emergency messages in a short time. Use the phone remote or
   the T-Play button on site if this is real.").
4. `select … from talio.doc where path = 'tplay_live/h'||p_hotel for update` (create if missing): serialises senders.
5. players := reach. Active real alerts overlapping players: if `p_test` → raise `real_alert_active`; if not
   `p_replace` → return `{"conflict": [those alerts]}` without writing. Active **test** alerts overlapping are ended
   ("replaced by a real alert").
6. Write `tplay_alerts/<id>` (id `ea_` + 16 random base32), one `tplay_alert_rx` row per player (`queued`;
   `unsupported` when `tplay_state.status.version` < 0.6.0 or has no `emergency`), update `tplay_live` (`seq + 1`,
   active list), one `tplay_outbox` row per active outgoing hook of the company.
7. Return `{"id", "seq", "players": n, "unsupported": n}`.

`public.tplay_emergency_clear(p_ids text[], p_text text, p_false_alarm boolean, p_request text) returns jsonb`: for each
id the caller needs `tplay_emergency_role(alert.hotel)` and every player of the alert in reach (admins always); marks
cleared, rx rows → `cleared` pending device confirmation (`detail: "sent"`), moves the alert from `active` to `cleared`
in `tplay_live` (`seq + 1`), outbox rows. Limit 30/minute per user. Clearing an alert raised on site (`scope.type = lan`)
is allowed for admins and senders of that company.

`public.tplay_hook_save(p_id text, p_data jsonb)`, `tplay_hook_new_secret(p_id text) returns text`,
`tplay_hook_revoke(p_id text)`, `tplay_hook_test(p_id text)` — lvl ≥ 3 of that company (or ≥ 4). Out URLs must be
`https://`, ≤ 500 chars, host not an IP literal in private/loopback/link-local ranges and not `localhost`.

Edge function `talio-tplay` (same file, new routes; the existing `/sync` path check becomes a small router):

| Route | Auth | Does |
|---|---|---|
| `POST /sync` | device token | as today, plus `place.player` (the player id), `emergency` (4.4) when the request's `status.emergency.supported` is present or always (old T-Play ignores it), `poll_seconds: 10` while active for this zone, and moves this zone's `queued` rx rows to `received`/`playing`/`failed` from `status.emergency`. |
| `POST /wait` | device token (approved keys only; unknown/pending → 401 at once, counted with the existing `hm:` limit) | long-poll (4.1). 10 calls/minute per device. Before waiting it drains up to 2 due outbox rows of the company (6.4). |
| `POST /ack` | device token | body `{"alert", "state", "detail", "via", "relays": [{"zone", "outlet", "computer", "ok", "error"}]}`; updates only `tplay_alert_rx/<alert>_<this player>` when this player is in the alert's players (or the alert came from this device), appends to `history`; relays stored as `detail` lines on the sender's row. 60/minute per device. |
| `POST /raise` | device token | an alert started on site (origin `app`/`phone`/`contact`/`lan_trigger`/`udp`): stored with `scope.type = "lan"`, `by_role: "device"`, players = [this player]; if the company's `emergency.device_fanout` is `"location"` and the alert is not a test, also set players to every zone of this player's location (then it reaches them by `/wait`). 6/minute and 30/hour per device. Clears from site: `{"clear": {…}}` for alerts this device raised. |
| `POST /hook/<id>` | hook secret (7.1) | inbound integration. |
| `POST /kick` | none | drains up to 5 due outbox rows (any company); 30 calls/minute overall; answers `{}`. The web page calls it right after start/clear so outbound hooks go out at once even if no zone is polling. |

### 6.4 Outbound webhooks (Talio tells other systems)

Event body (JSON): `{"event": "emergency.started" | "emergency.cleared" | "emergency.test", "alert_id", "business",
"kind", "title", "text", "test", "false_alarm", "scope": "Whole business" | location/zone names, "at", "by"}`.
Headers: `Content-Type: application/json`, `User-Agent: Talio-TPlay/1`, `X-Talio-Event-Id: <outbox id>`,
`X-Talio-Timestamp: <unix s>`, `X-Talio-Signature: v1=<hex HMAC-SHA256(secret, "v1\n<timestamp>\n<sha256 hex of body>")>`.
Delivery: 5 s timeout, `redirect: "manual"` (a redirect counts as failure), success = 2xx. Retries at +5 s, +30 s, +2 min,
+10 min, +30 min, then `failed` (shown on the settings page and in the overview problem list). Delivery runs in `/kick`
and piggy-backs on `/wait` and `/sync` (at most 2 rows per call), so no pg_net or cron HTTP is needed. Receivers verify
the signature and reject timestamps older than 5 minutes; docs/EMERGENCY.md gives a 15-line verification example.

### 6.5 Emergency set-up sent to zones

The business's `emergency` settings reach zones as `emergency.setup` in `/sync` (only when `setup_version`, a short hash
of texts/audio/volume/outputs/hold_ms, differs from the zone's): `{"emergency_texts", "emergency_audio",
"emergency_volume", "emergency_outputs", "emergency_hold_ms"}`. T-Play cleans them with the same rules as `config`
(`talio.clean_config_report` gets these keys) and reports refusals in `status.blocked`. Per-zone `config` is not used for
this, so changing the business set-up never bumps every zone's music config version.

### 6.6 Web UI (`src/tplay/Emergency.tsx`, `TPlay.tsx`, `systems.ts`)

* `systems.ts`: first page of the Music section `P("Emergency", { view: "tplay:emergency", note: "Stop the music and show
  an emergency message on T-Play computers" })`, visible to every T-Play user (what they can do depends on rights).
* A red "Emergency" button in the Music zones (Dashboard) header goes there. While `tplay_live/h<current business>` has
  active alerts, every T-Play page shows a full-width banner (`role="alert"`) in the kind's colour with title, time,
  sender, "N of M zones playing" and "Open".
* Page, top to bottom: honesty sentence (0); the business (BizBar, locked for staff; a central administrator must pick a
  business first, there is no "all businesses" send); if the caller has no right: "You are not on this business's
  emergency list. Ask an administrator." and the active alerts read-only. Otherwise:
  1. Four large buttons (min 96 px high, icon + text + colour): Fire / evacuate, Shelter in place, Severe weather,
     Custom message (textarea, 280 chars, counter). Selecting shows the preview as the zones will show it.
  2. "Test / drill" switch with the text "Zones show TEST and the log marks it as a test."
  3. Scope: Whole business (default) / Locations (checkboxes) / Zones (grouped by location); "12 zones: 10 online,
     1 offline, 1 needs a T-Play update" computed from `tplay_state` and versions; staff see only their zones.
  4. `HoldToSend` (2 s, from the business's `hold_ms`; pointer and keyboard; `aria-describedby` explains) labelled
     "Hold to send FIRE – EVACUATE NOW to 12 zones" (or "…TEST…"), and "Use a confirm step instead" (dialog).
     Sends `rpc("tplay_emergency_start", …)` with a fresh request id, then `fetch(<talio address>/kick)` (fire and forget).
     A `conflict` answer opens "Fire – evacuate is already active (by Anna, 09:02). Replace it / Cancel".
  5. Active alert card(s): title, time, sender, TEST band; per-zone table (zone, location, state chip with icon + word:
     Queued, Received, Playing, Ended on site, Failed + reason, No answer yet (queued > 15 s), Offline (zone offline by
     `onlineOf`), Needs update, Cleared); counters; "All clear" (green, one confirm dialog with optional text and "This was
     a false alarm"); `rpc("tplay_emergency_clear")` then `/kick`.
  6. History: alerts of the business, newest first, filter real/test, each opens its per-zone results; "Download CSV"
     for administrators.
* T-Play settings › Emergency (admins): honesty sentence; senders (Administrators: always, checked and disabled;
  IT technicians; Duty manager / front office; Security); texts per kind (title, text, second-language text) with
  defaults; recording link per kind (https; same validation as library announcements) and the All clear recording;
  volume; outputs; hold time; fast alerts on/off with the cost line; "Alerts started on site reach: this computer's
  network only / the whole location"; retention; readiness table per zone (version ≥ 0.6.0, sounds ready, outputs,
  inputs, last contact); integrations (incoming hooks: create, show secret once, URL to copy, mode, kind, scope, actions,
  heartbeat, last signal, "Send test", revoke; outgoing hooks: URL, secret once, "Send test", last delivery, revoke).
* People & roles: per person "Emergency role": None / IT technician / Duty manager – front office / Security (writes
  `tplay_access.emergency`), with the honesty sentence and a note when that role is not on the business's list.
* Live updates use the existing `useCol` subscriptions (`tplay_alerts`, `tplay_alert_rx`, `tplay_live`, `tplay_state`).
* `sbhost.ts`: export `rpc(name, args)` if there is no generic one; `tests/mock.js` implements the new RPCs in memory with
  the same rules the UI needs (rights from the seeded access records, conflict, request id).

## 7. Integration inputs (any make of building system)

Only open, documented interfaces: HTTPS + HMAC-SHA256, plain UDP/HTTP with HMAC on the venue network, and a volt-free
relay contact. No vendor protocol (no BACnet/Modbus/KNX/vendor fire-panel bus) is built in; a site gateway (Node-RED,
Home Assistant, a BMS's own HTTP action) converts those to the inputs below.

### 7.1 Signed HTTPS webhook into Talio (per business, per integration)

`POST {talio}/hook/<hook id>`, body ≤ 4 KB JSON `{"action": "start"|"clear"|"test"|"heartbeat", "kind"?: …,
"text"?: …}` (`kind`/`text` used only if the hook allows overrides; else the hook's configured kind/text/scope).
* Signed mode (default): headers `X-Talio-Timestamp` (unix s, within ±300 s) and `X-Talio-Signature:
  v1=<hex HMAC-SHA256(secret, "v1\n<timestamp>\n<hook id>\n<sha256 hex of body>")>`, optional `X-Talio-Event-Id`
  (≤ 80 chars; seen ids are kept 24 h in `tplay_rate` keys; a repeat → 200 `{"duplicate": true}`, nothing done).
  A signed request older than 300 s or with a used event id never acts.
* Plain mode (for systems that can only send a fixed header): `Authorization: Bearer <secret>` over HTTPS; only
  `start`, `test` and `heartbeat` are accepted, never `clear` (D9).
* Secret: 32 random bytes, base64url, shown once; revoking deletes it and sets `off`.
* Limits: per hook 6 actions/minute and 30/hour (heartbeats: 1/minute counted separately); bad signature or unknown hook:
  20 per 10 minutes per address → 429 (same `clientIp` rules as the function). Every call (accepted or not, without the
  secret) updates `last_signal_at`/`last_result`; accepted actions create alerts exactly like the RPC, with
  `origin: "webhook"`, `by: "Webhook: <hook name>"`, `by_role: "hook"`.
* `heartbeat_min` > 0: `talio.tplay_watch()` marks the hook `fault` when silent too long; the overview problem list and
  the offline e-mail addresses get "Integration <name> sent no signal for N minutes".

### 7.2 Dry contact (relay) on a T-Play computer

See 5.10. Works with any fire panel, BMS or alarm that has a **free volt-free relay output** (or an auxiliary relay
module added by its installer). The connection to a fire panel must be made by the panel's certified installer as a
non-safety auxiliary output; T-Play must never be wired into a detection or sounder circuit.

### 7.3 Signed local network trigger

* HTTP: `POST http://<computer>:<zone-control port>/trigger`, JSON `{"v": 1, "input": "<input id>", "action":
  "start"|"clear"|"test"|"heartbeat", "ts": <unix s>, "nonce": "<16–48 hex>", "sig": "<hex>"}` with
  `sig = HMAC-SHA256(trigger key, "TPlayTrigger1\n<input>\n<action>\n<ts>\n<nonce>")`. Same 5-minute window and nonce
  memory as zone control. Plain mode (`Authorization: Bearer <trigger key>`, body `{"input","action"}`) only when that
  key has `plain: true`, and never for `clear`.
* UDP: the same JSON as one datagram to `emergency_udp_port`; no answer is sent (so the port cannot be used to reflect
  traffic); results are visible in the app and Talio.
* The input id selects kind/text/test/scope; the key is per input (`emergency_trigger_keys`), separate from the network
  key, so a BMS never holds the key that controls the music. 10 accepted actions per minute per input; wrong signatures
  are counted like wrong PINs (5 per minute per address locks it 1 minute).
* MQTT: not built in this release (it needs a client library and a broker set-up). A broker-side bridge (Node-RED,
  Home Assistant) subscribes and calls the HTTP trigger; docs/EMERGENCY.md shows a flow. Native MQTT is a later option.

### 7.4 Outbound

6.4. Plus, on the LAN, nothing new: other systems poll nothing from T-Play (no open ports added beyond zone control).

### 7.5 Not possible without hardware or a person

* A fire panel with no free relay output and no network output cannot trigger T-Play; it needs an auxiliary relay
  module fitted by its installer, or a person presses Emergency.
* T-Play does not listen for the alarm sound and cannot detect a fire.
* A computer that is off, asleep, hibernating, or whose T-Play is closed, cannot be woken or started remotely
  (Wake-on-LAN is not built); it gets the alert when it is back.
* Speakers not connected to a T-Play computer, an amplifier that is off or turned down, a muted OS volume, a
  disconnected Bluetooth speaker or HDMI screen without speakers cannot be controlled by T-Play.
* T-Play's window cannot appear over the Windows lock screen, UAC prompts or the macOS login window (audio still plays).

### 7.6 Integration failures are visible

Each input/hook has `state` (`ok`/`fault: …`/`off`), `last_signal`, `last_change`, a "Test" action (sends `test`:
TEST alert on this computer only for local inputs; TEST alert per hook scope for Talio hooks, unless "test only the
connection" is chosen, which updates `last_signal` and does nothing else). Faults: status bar + Settings in T-Play,
`status.emergency.inputs` and overview problem list in Talio, outbox failures on the settings page.

## 8. Any computer, any audio hardware

### 8.1 Rules

* No new dependency: Qt (PySide6) for windows/audio, Python standard library for tone, serial lines, UDP, HMAC.
  `gpioget` only on Linux and only when a GPIO input is configured.
* Same behaviour on Windows 10/11 (x64, ARM64), macOS 12+ (Intel and Apple Silicon), Linux x64/ARM64 (Ubuntu/Debian,
  Raspberry Pi OS 64-bit on Pi 4/5).
* Emergency audio goes to every output Qt lists: USB, HDMI/DisplayPort, built-in, Bluetooth, and network outputs
  that the OS exposes as an output device (AirPlay on macOS, PipeWire/Pulse network sinks, Dante Virtual Soundcard,
  vendor drivers). T-Play speaks no network-audio protocol itself.

### 8.2 Per-platform checks (docs/EMERGENCY.md checklist, also the "Readiness" row per zone)

| Check | Windows | macOS | Linux / Raspberry Pi |
|---|---|---|---|
| Never sleeps | Power plan: sleep Never; T-Play `keep_awake` on | Energy: prevent sleep; `caffeinate` (T-Play) | `systemd-inhibit` present; disable suspend in the desktop settings |
| Screen stays on during an alert | `ES_DISPLAY_REQUIRED` | `caffeinate -d` | `xdg-screensaver reset`; blanking off in kiosk set-ups |
| On top, full screen | topmost works; not above lock screen/UAC or exclusive full-screen games | floating level; not above other apps' full-screen Spaces unless the ctypes `collectionBehavior` call (best effort, `emergency_ui.mac_pin_window`) succeeds; not above the login window | X11: works with common WMs. Wayland (GNOME, Pi OS labwc/wayfire): apps cannot force "on top" or focus; full screen usually works. For kiosk use an X11 session or `cage`. |
| Several monitors | one window per screen | one per screen (each Space) | one per output; Wayland may ignore placement |
| All outputs listed | Settings › Emergency lists them; play test sound | same | PipeWire/Pulse: suspended sinks are fine; HDMI per port |
| OS volume not muted, fixed level | Sound mixer; Communications tab "Do nothing" | Sound output volume | `pactl`/`wpctl` default volume |
| T-Play starts at login | `start_at_login` on | login item | autostart entry |
| Input hardware | COM port in Device Manager | `/dev/cu.usbserial-*` | `/dev/ttyUSB*` (user in `dialout`), `gpioget` installed |

## 9. SECURITY CHECKLIST

1. Every start/clear from the web goes through `tplay_emergency_start`/`tplay_emergency_clear`; `talio_set`,
   `talio_update`, `talio_delete` refuse `tplay_(alerts|alert_rx|live|hooks|outbox)/` for every level.
2. Sender rights are checked in SQL from the caller's own `talio.member`, `logins` and company-checked `tplay_access`;
   the business allow-list is read server-side; missing tag → denied.
3. Scope is resolved server-side to player ids of one company; any zone outside the caller's company or reach →
   error, never narrowed silently. A central administrator sends to one business at a time.
4. Reads of alerts, rx rows and live state are company-scoped by `tplay_ok`; tests prove a person of business A reads
   nothing of business B.
5. Devices act only on their own company: `/wait`, `/sync` and `/ack` use the device token → player → company;
   `/ack` writes only that player's row of an alert that names it; `/raise` makes alerts only for the device's company.
6. Hook secrets live in `talio.tplay_hook_secret` (no RLS access for any client role), shown once, revocable; signed
   mode default; plain mode cannot clear.
7. Replay: LAN uses the existing nonce + 5-minute window; triggers the same; hooks use timestamp + event id; Talio
   state is idempotent (ids, seq); a cleared or ended id is remembered 24 h on each zone and never restarts.
8. Floods: per-user, per-company, per-device, per-hook, per-input and per-address limits (6.3, 7.1, 7.3); `/wait`
   10/minute per device; `/kick` bounded work.
9. False alarms: hold or confirm step; preview of exactly what and where; test flag; steady time on contacts; plain
   keys cannot clear; request ids stop double sends; false-alarm flag on All clear.
10. Tests cannot mask real alerts (refused while one is active; ended by a real one).
11. Inputs carry only an action; kind/text/scope come from configuration on the computer or in Talio.
12. Outbound URLs https only, no private/loopback literals, no redirects followed, 5 s timeout, signed bodies.
13. Sounds: links pass `sources.py`; files are copied into the emergency folder and checked by extension and magic
    bytes; the player plays nothing else.
14. Text from any sender is cleaned (one line, no control characters, length limits) before display, storage and
    e-mail; the full-screen labels use plain text (`Qt.PlainText`), the web escapes as React does.
15. The emergency PIN, trigger keys and inputs are local secrets: never sent to Talio, never in exports, files private.
16. "End here" needs a long hold and a PIN when one exists, and is logged locally and in Talio.
17. Audit: who, role, when, scope, message, test/real, replace, per-zone result history, clear and false-alarm,
    kept `retention_days`; not editable from the web.
18. The honesty sentence is on every sender/config screen and doc (grep tests).

## 10. Failure modes and what the UI says

| Failure | Behaviour | Talio page says | T-Play / phone says |
|---|---|---|---|
| Zone offline at send | rx stays `queued`; starts when it returns if still active | "Offline – will show it when it reconnects (last contact 09:01)" | — |
| Zone online but no answer after 15 s | `/sync` fallback | "No answer yet" | — |
| T-Play version < 0.6.0 | not delivered | "Needs a T-Play update – cannot show emergencies" | — |
| Internet down at venue | Talio path fails; LAN/local work | sender: "Talio could not be reached by N zones" (rx queued) | sender panel shows LAN results |
| Talio/Supabase down | RPC fails | "Talio could not send this. Use the Emergency button in T-Play or the phone remote on site." | — |
| T-Play closed / computer asleep | nothing plays | "Offline" | — |
| Some audio output fails | others play | "Playing (1 output failed: HDMI 2)" | screen line in panel |
| No audio output at all / muted OS | screen only | "Screen only – no sound output" | status bar |
| Recording missing or broken | chime + text | readiness: "Fire: chime (recording not usable: …)" | Settings shows why |
| Two senders at once | serialised; second gets "already active – replace?"; devices show highest priority | conflict dialog | "+1 more active alert" |
| All clear lost | zone keeps the alert (safe side) until next contact; Talio alerts reconcile on `/sync`; LAN alerts: receiver asks the sender zone `emergency_status` every 30 s | "Clear sent – waiting for N zones" | if the sender cannot be reached: "Cannot reach FRONTDESK-PC, which sent this. If the danger is over, use End here with the manager PIN." |
| Presenter process crashes | another zone takes over in ~2 s; restart restores from `state.json` | — | — |
| Clock wrong on a zone | LAN signing already handles skew; display times use `at` from sender converted locally | — | — |
| Input fault | alert not possible from that input | problem list "Input … fault" | status bar + Settings |
| Outbound hook fails | retried 5 times then failed | settings: "Last delivery failed: 503" | — |

## 11. Accessibility and languages

* Colour is never the only signal: each kind has its own word, icon shape and position; TEST has a striped band and
  the word. Contrast ≥ 7:1 (tested). Large text (5.4); no flashing faster than 3 per second; reduced motion respected.
* Hold buttons work by keyboard and give a confirm-step alternative; all controls have accessible names; touch targets
  ≥ 48 px; web banner `role="alert"`, status table `aria-live="polite"`.
* Audio and screen together, so deaf and blind people each get one of them; the second-language line (`text2`) lets a
  venue show its local language and English.
* T-Play has no translation system (its UI is English); the message texts are the owner's own and can be in any
  language (Qt renders Lao, Thai, Chinese with system fonts; the full-screen uses the bundled fonts first, then the
  system's). Talio: add every new fixed English phrase to `src/i18n/{la,th,fr,zh}.ts` (dom.ts translates the DOM); mark
  message previews and typed texts `data-notx` so the translator never alters them. Translations are drafts to be read
  by native speakers, as for the rest of Talio.

## 12. Milestones and acceptance tests

Run T-Play tests with `QT_QPA_PLATFORM=offscreen python -m pytest -q` (all must pass, no network, no audio device).
Talio: `npm run bundle` then `CHROME=/opt/pw-browsers/chromium-1243/chrome-linux64/chrome node tests/tplay.mjs` (and the
new `tests/tplay_emergency.mjs`, picked up by `run-all.mjs`); SQL `psql -q -At -f tests/tplay_security.sql | grep -c FAIL`
→ 0 on the scratch Postgres described in that file with the new SQL file loaded last; function
`TPLAY_PG_SOCKET=… node --experimental-strip-types tests/tplay_function.mjs` (set `TPLAY_WAIT_MS=1500`).

**M1 – T-Play core** (`emergency.py`, player hold, `EmergencyPlayer`, settings keys, tone). `tests/test_emergency.py`:
clean_alert accepts 3.1 and refuses bad id/kind/oversize text; priorities and newest-wins; test refused while real
active, real ends test; ended ids remembered and restart refused; state survives reload; tone files are valid WAV with
the expected length; colour contrast ≥ 7:1 for every kind; `Player.set_emergency_hold` makes play/resume/announce
return False (FakePlayer and the real Player with `available` False path); `EmergencyPlayer` with fake device list
plays on every distinct id and reports a failing one.

**M2 – Window behaviour and full screen** (`emergency_ui.py`, ui.py hooks). `tests/test_emergency_ui.py` (offscreen):
starting an alert stops music, refuses `control_command("play")` with the emergency message, `run_schedule` and
`run_announcements` do nothing, volume limits/bands not applied to the emergency volume; one `EmergencyScreen` per
screen, `close()` and Escape do not close it; "End here" needs the hold and the PIN when set; All clear resumes per
schedule (closed hours → stays silent), or the earlier music; Ctrl+Shift+E opens the panel and does not send; hold
released early sends nothing; presenter lock: two windows of two zones (two settings dirs, same base) → only one
presents, the other takes over when the first releases; honesty sentence present in panel and settings.

**M3 – LAN and phone remote** (`netcontrol.py`, `remote_page.py`, relay). `tests/test_emergency_net.py`: signed
`emergency_start` to two `ControlServer`s on 127.0.0.1 starts both; unsigned or replayed → 401; relayed value is not
relayed again; Talio alert with `players` not containing the zone's id is ignored; remote roles: staff cannot start,
manager and emergency PIN can, emergency role cannot pause music; `/trigger` signed ok, wrong sig counted and locked,
plain key can start but not clear; UDP datagram starts; status returns 3.3 shape; receiver asks the sender's status and
clears when the sender says cleared.

**M4 – Talio SQL** (`2026-12-14_tplay_emergency.sql`). New section in `tests/tplay_security.sql`: owner, central, admina
(company 0) may start for 0; admina not for 1; staff without tag denied; staff `security` allowed, denied when the
business removes `security`; viewer denied; staff with zone limits cannot include another zone (error, no rows);
scope with business B zone denied for A; `talio_set`/`talio_update`/`talio_delete` on each new prefix denied for every
level; staffa reads no business-B alert; 6th start in a minute denied; test refused while real active; conflict without
replace writes nothing; same request id returns the same alert; clear by an allowed sender works, by business B admin
denied; retention deletes old alerts.

**M5 – Talio function** (`/sync` emergency, `/wait`, `/ack`, `/raise`, `/kick`, outbox). `tests/tplay_function.mjs`:
`/wait` answers within 2.5 s after a start (hold 1.5 s env) and with `null` when nothing happens; zone of business B
gets nothing; `/sync` carries `emergency` and `place.player`, `poll_seconds` 10 while active; `/ack` from another player
is ignored; `/raise` stores a lan alert, rate limited at 7th/minute, fans out only with `device_fanout: location`;
outbox posts to a local `http.createServer` with a valid `v1` signature (allow http://127.0.0.1 only under a test env
flag), retries on 500, private URL refused at save.

**M6 – T-Play Talio client** (`talio.py` EmergencyChannel, reconcile, ack, raise, setup). `tests/test_emergency_talio.py`
with the `FakeTalio` pattern of `tests/test_talio.py`: a `/wait` answer starts the alert and sends `/ack playing`;
missing from `active` clears it; LAN alert not cleared by Talio's absence; setup with a link downloads and validates the
sound (local test server), a non-audio file is refused and the chime is kept; refused link reported in `status.blocked`;
`/wait` errors back off 2/5/15 s; old function answer without `emergency` changes nothing.

**M7 – Talio web UI** (`Emergency.tsx`, banner, settings, people & roles, i18n). `tests/tplay_emergency.mjs`: page
shows the honesty sentence; a staff login without a role sees read-only text and no send controls; hold < 2 s sends
nothing, full hold calls the RPC once with the chosen scope; confirm-step path works by keyboard only; conflict dialog;
active banner on Music zones; per-zone chips including Offline and Needs update; All clear with false-alarm flag; a
business-A login never sees business-B alerts (mock); settings save senders (Administrators disabled and checked);
people & roles saves the emergency role; phrases exist in the four language files.

**M8 – Integrations** (Talio `/hook`, T-Play inputs). Function tests: signed hook starts, bad signature 401, old
timestamp refused, repeated event id does nothing, revoked 401, plain mode cannot clear, 7th action/minute 429,
heartbeat updates `last_signal_at`, missed heartbeat marks fault (`tplay_watch`). T-Play `tests/test_emergency_inputs.py`:
serial input with an injected line reader: steady time respected, chattering → fault, release with `nothing` keeps the
alert, `clear` clears; missing device → fault and recovery; gpio backend parses both libgpiod CLI versions (fake
runner); heartbeat fault after the interval (moved clock).

**M9 – Docs and release**: TALIO-API.md section "Emergency (0.6.0)" (4.1, 4.4, 3.x, `/wait`, `/ack`, `/raise`,
`status.emergency`, `status.state = "emergency"`, `place.player`, new keys, refused commands during an emergency);
ZONE-CONTROL.md section (actions, relay, roles, `/trigger`, UDP, keys); README section; new docs/EMERGENCY.md for venues
(what it is not, set-up, per-platform checklist 8.2, wiring a relay to a serial adapter with a diagram in text, webhook
and outbound verification examples, MQTT bridge flow, drills); version 0.6.0. Tests: a T-Play test and a Talio test grep
README/TALIO-API.md/ZONE-CONTROL.md/EMERGENCY.md and the Emergency page for the honesty sentence.

Order: M1 → M2 → M3 (T-Play usable on site without Talio) and M4 → M5 in parallel; then M6, M7, M8, M9.

## 13. Out of scope

* Certification of any kind (EN 54, NFPA 72, BS 5839-8, UL 2572); supervised wiring; battery backup; voice alarm
  zoning rules; guaranteed delivery times.
* Text-to-speech, shipped speech recordings, the ISO 8201 evacuation tone.
* Waking or starting computers remotely (Wake-on-LAN), controlling amplifiers, OS master volume or mute.
* Native MQTT, BACnet, Modbus, KNX, SIA/Contact ID or any vendor fire-panel protocol (use a gateway, 7.3).
* Showing above lock screens/login windows; mobile push notifications; SMS/phone calls (Talio's e-mail of problems is
  unchanged; e-mailing alert starts is a possible later addition).
* Global (system-wide) hotkeys; HID keyboard-emulating contact boxes.
* Supabase Realtime/WebSocket delivery (possible later replacement of `/wait`).
* TLS on the venue LAN (unchanged from ZONE-CONTROL.md).

## 14. Owner decisions to confirm

1. Who may send: administrators always; IT technician, duty manager/front office, security on by default per business
   (the form's "Administrators only" contradicted the other ticks).
2. Phone remote: manager PIN and a new optional emergency PIN may send; staff PIN may not (switchable per computer).
3. Desktop app: PIN asked after the hold when the computer has a manager/emergency PIN.
4. "End here" on a zone computer ends the emergency for that computer only (hold + PIN); music may then return there.
5. Alerts raised on site (app, phone, contact) reach the venue network only, or also the whole location via Talio.
6. Fast alerts cost about 105 000 edge-function calls per zone per month; on by default.
7. Release of a contact input does nothing (a person gives All clear) unless set otherwise.
8. Audit kept 2 years.
