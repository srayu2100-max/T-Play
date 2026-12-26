# Emergency announcement (Pulse 0.6.0)

> **This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan.**

## What it is, and what it is not

It is a way to put a clear message on the screens and speakers of the Pulse computers in a venue, at once, and to stop
the music while it is shown: "Fire - evacuate now", "Shelter in place", "Severe weather warning", or a custom text, and
the All clear after it.

It is **not** a fire alarm, a voice-alarm system or a life-safety system. It is not certified to any standard (EN 54,
NFPA 72, BS 5839-8, UL 2572 or any other). It has no supervised wiring, no battery backup and no guaranteed delivery time.
It cannot detect a fire. It does nothing on a computer that is off, asleep, closed, muted or unplugged, on speakers that are
not connected to a Pulse computer, on an amplifier that is off, or on a screen that is not on. It cannot appear over the
Windows lock screen or the macOS login window (the sound still plays). Keep your certified alarm, your evacuation plan and
your trained staff: this is an extra, for the announcements the building system does not make.

## Set-up in ten minutes

1. Update every Pulse computer to 0.6.0 (a computer on an older version cannot show emergencies; Talio says so).
2. Settings, **Emergency**: leave "Receive emergency messages on this computer" on, set the emergency volume, choose the
   sound outputs (all outputs is the default and the safe choice), press **Play test sound on all outputs**.
3. Optional recordings: choose your own file for each kind (WAV, MP3, OGG, FLAC, M4A, up to 15 MB). Without one a plain
   two-tone chime plays. Pulse copies the file, so a USB stick that goes away later does not matter.
4. Make an **emergency PIN** (6 to 8 digits, different from the staff and manager PINs) for the people who must be able to
   send a message from a phone, and nothing else. Settings, Zone control, turn on the phone remote.
5. Same **network key** on every computer, so they can send to each other (Settings, Zone control). Zones appear in the
   Zone controller list by themselves; add other buildings by address.
6. Press **Emergency...** (Ctrl+Shift+E, Cmd+Shift+E on macOS) and send a **Test / drill** to the network. Check every screen
   and speaker. Write down who heard nothing.
7. If you use Talio: turn on the emergency page in Talio, Pulse, and check the Talio overview shows every zone as ready.

Sending: hold the red button for 2 seconds (1 to 5 in Settings) or use the confirm step; ask for a PIN first when the
setting says so. **End here** ends the message on one computer only (hold 3 seconds, then a manager or emergency PIN when
one is set). The **All clear** ends it everywhere and shows "ALL CLEAR" for a few seconds; the music then goes back to its
schedule (or what played before). While a message is active, the music, the schedule, announcements and updates are held
and the Pulse window cannot be closed or quit.

## Per-platform checklist

Do this once per computer, and again after an operating-system update.

| Check | Windows 10/11 | macOS 12+ | Linux, Raspberry Pi OS |
|---|---|---|---|
| Never sleeps | Power plan: sleep Never; Pulse keep awake on | Energy: prevent sleep | `systemd-inhibit` works; suspend off in desktop settings |
| Screen stays on during an alert | Pulse asks for it (`ES_DISPLAY_REQUIRED`) | Pulse runs `caffeinate -d` | `xdg-screensaver reset`; screen blanking off for a kiosk |
| On top, full screen | works; not above the lock screen, UAC or exclusive full-screen games | floating level; not above another app's full-screen Space unless the best-effort call works; not above the login window | X11: works with common window managers. Wayland: apps cannot force "on top"; full screen usually works. For a kiosk use an X11 session or `cage` |
| Several monitors | one window per screen | one per screen | one per output; Wayland may ignore placement |
| All outputs listed | Settings, Emergency lists them; press Play test sound on all outputs | same | PipeWire/Pulse: suspended sinks are fine; HDMI per port |
| OS volume not muted, fixed level | Sound mixer; Communications tab "Do nothing" | Sound output volume | `pactl` or `wpctl` default volume |
| Pulse starts at login | "Open Pulse when I log in" | login item | autostart entry |
| Input hardware | COM port in Device Manager | `/dev/cu.usbserial-*` | `/dev/ttyUSB*` (user in `dialout`); `gpioget` installed |

Emergency sound goes to every output the operating system lists: USB, HDMI/DisplayPort, built-in, Bluetooth, and network
outputs the system exposes as an output device (AirPlay on macOS, PipeWire or Pulse network sinks, Dante Virtual
Soundcard, vendor drivers). Pulse speaks no network-audio protocol itself. The emergency volume ignores the volume
limit, the volume bands, room noise and announcement ducking, so check that it is loud enough, not too loud.

## Connecting a relay contact (serial port or Raspberry Pi pin)

Use this only with a **free volt-free relay output** (or an auxiliary relay module) that the **fire panel's certified
installer** connects as a non-safety auxiliary output. **Pulse must never be wired into a detection or sounder circuit,**
and you must not wire anything yourself to a fire panel.

Serial port (any RS-232 port or USB-serial adapter that exposes the modem lines; DB9 adapters do, many bare TTL adapters
do not). Pulse raises DTR and reads CTS, DSR, DCD or RI every 250 ms, so a contact between DTR and one of those lines
shows as "closed":

```
 DB9 adapter                 fire panel / BMS relay (volt-free, normally open)
 pin 4  DTR  ----------------+
                             |   relay contact  (closes in alarm)
 pin 8  CTS  ----------------+
 pin 5  GND  (not needed for a dry contact)
```

In Settings, Emergency, Inputs, **Add**: type "Relay contact on a serial (COM) port", device `COM4` (Windows),
`/dev/ttyUSB0` (Linux, the user must be in the `dialout` group) or `/dev/cu.usbserial-1410` (macOS), line `CTS`, "Contact
closes", steady for 2000 ms (the line must stay that way this long before anything starts, which ignores a dirty
contact), the message kind, and what a release does ("Nothing" is the default: a person gives the All clear).

Raspberry Pi pin: install the libgpiod tools (`sudo apt install gpiod`), wire the contact between the pin and ground,
device `gpiochip0:17`. Pulse runs `gpioget` with the pull-up on (a closed contact reads low). Version 1 and 2 of the tools
are both understood. Without `gpioget` the input shows `fault: install gpiod`.

Faults are visible: a missing device (`fault: device not found`, tried again every 5 seconds, and it recovers by itself),
a line that changes more than 10 times a minute (`fault: unstable`, ignored until steady for 30 seconds), and, for
network inputs with a heartbeat, `fault: no signal for N min`. A fault shows in the main window's status bar, in Settings,
once in the log, and in Talio's problem list. Pulse cannot tell a cut wire from an open contact: this is not a supervised
input.

## A building system starts a message (signed network message)

Settings, Emergency, Inputs, **Add**: type HTTP or UDP, then **New key**. The key is shown **once**; copy it into the
building system. Anyone with the key can start the message of that input, so keep it secret. The key only starts and
clears that one input (it cannot control music), and a sender chooses only the action: the kind, the text and the reach
come from the input.

`POST http://<computer>:<zone control port>/trigger` (or the same JSON as one UDP datagram to the UDP port, default 47801;
UDP is never answered). The signature is `HMAC-SHA256(key, "TPlayTrigger1\n<input>\n<action>\n<ts>\n<nonce>")`; the
timestamp must be within 5 minutes of the computer's clock. Python:

```python
import hashlib, hmac, json, secrets, time, urllib.request

def trigger(host_port, input_id, key, action="start"):
    ts, nonce = int(time.time()), secrets.token_hex(12)
    text = "TPlayTrigger1\n%s\n%s\n%s\n%s" % (input_id, action, ts, nonce)
    sig = hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()
    body = json.dumps({"v": 1, "input": input_id, "action": action, "ts": ts, "nonce": nonce, "sig": sig}).encode()
    request = urllib.request.Request("http://%s/trigger" % host_port, body, {"Content-Type": "application/json"})
    return urllib.request.urlopen(request, timeout=5).read()

trigger("192.168.1.20:47812", "in1", "KEY-SHOWN-ONCE", "heartbeat")      # a heartbeat every few minutes is "supervision"
```

`action` is `start`, `clear`, `test` or `heartbeat`. Set a "heartbeat" time on the input and Pulse shows
`fault: no signal for N min` when the system goes quiet. Limits: 10 accepted actions per minute per input; 5 wrong
signatures per minute from one address lock that address for a minute (HTTP only: a UDP source address can be forged, so a
UDP datagram is never locked out by address; if more than 200 bad datagrams arrive in a second the input shows `fault: flooded`,
and good signed datagrams are still accepted). On a shared network prefer the HTTP trigger or a relay contact.

Use a different key on every computer: the signature covers the input, action, time and a one-use number, but not which
computer it is for, so one key copied to two computers lets a captured message be replayed to the other within 5 minutes.
If two zones run on one computer, give only one of them a UDP input: both would open the same UDP port, and the second
shows a fault.

A system that can only send a fixed header may use a "plain" key (`Authorization: Bearer <key>`); it can start and test
but **never clear**, and plain keys are refused over UDP. Prefer signed.

## Talio: web page, webhooks in and out

In Talio, Pulse, Emergency: choose the business set-up (texts, recordings, volume, outputs), send, and watch each zone
move from "queued" to "playing" (or "offline, will show it when it reconnects"). A zone that is offline gets the alert as
soon as it is back if it is still active. If the internet is down at the venue, use the Pulse button or the phone remote:
the venue network path does not need Talio.

**Webhook into Talio** (`POST {talio}/hook/<hook id>`): a signed call from a building system. The signature is
`v1=<hex HMAC-SHA256(secret, "v1\n<timestamp>\n<hook id>\n<sha256 hex of body>")>` in `X-Talio-Signature`, with
`X-Talio-Timestamp` (unix seconds, within 5 minutes) and, optionally, `X-Talio-Event-Id` (a repeat does nothing). The
secret is shown once. A hook in plain mode (`Authorization: Bearer <secret>`) can start but never clear.

**Webhook out of Talio** (to your own system): Talio posts `{"event": "emergency.started" | "emergency.cleared" |
"emergency.test", "alert_id", "business", "kind", "title", "text", "test", "false_alarm", "scope", "at", "by"}` and signs
it. Always verify the signature and reject old timestamps:

```python
import hashlib, hmac, time

def verify(secret, headers, body: bytes) -> bool:
    ts = headers.get("X-Talio-Timestamp", "")
    got = headers.get("X-Talio-Signature", "")
    if not ts.isdigit() or abs(time.time() - int(ts)) > 300:
        return False                                   # missing or older than 5 minutes
    text = "v1\n%s\n%s" % (ts, hashlib.sha256(body).hexdigest())
    want = "v1=" + hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(got, want)
```

Return a 2xx within 5 seconds. Talio does not follow redirects (a redirect counts as a failure) and retries at 5 s, 30 s,
2 min, 10 min and 30 min, then shows the delivery as failed in Talio and the problem list.

### MQTT (through a bridge)

MQTT is not built in. A bridge that already speaks MQTT (Node-RED, Home Assistant) subscribes to the topic and calls the
signed trigger above. Node-RED flow in words: `mqtt in` (topic `building/alarm/fire`) -> `function` (build the JSON and
HMAC with the `crypto` module, as in the Python above) -> `http request` (POST to `/trigger`) -> `debug`. Add an `inject`
node every 5 minutes sending `heartbeat`, and set the heartbeat time on the input, so a stopped bridge is noticed.

## Ending a message when nothing else works

A message is meant to be ended by the people who sent it. If it cannot be, use these in this order.

1. **Talio's All clear**, or the **All clear for everyone** button on the message (hold it, then the PIN where one is set).
   A message that came from Talio can only be cleared in Talio.
2. **End here on this computer** (hold it; 3 seconds then the manager or emergency PIN, or 5 seconds with no PIN set). It
   ends the message on every zone of this computer and keeps it ended for 24 hours, even if Talio still lists it. Other
   computers and Talio are not told it is over. Use this when Talio cannot be reached.
3. **Nobody knows the PIN.** The administrator of the computer (someone who can sign in to it) runs, with Pulse closed:
   the Pulse program with `--end-emergency` (from source: `python -m tplay --end-emergency`). It ends every alert of every zone on this
   computer, removes the shared files and the presenter lock, and changes nothing else. If Pulse is running it refuses and
   says so; add `--stop-first` to end the message in each running Pulse and close it. Then start Pulse again.
4. **Last resort by hand**, if the command cannot be used: close Pulse (Task Manager on Windows, Activity Monitor on macOS,
   `kill` on Linux), then delete these files and start Pulse:
   - `emergency/state.json` in the settings folder and in every `zones/<zone name>/emergency/` folder;
   - every file in `emergency/active/` and the file `emergency/presenter.lock` in the settings folder.

   The settings folder is `%APPDATA%\Pulse` on Windows, `~/Library/Application Support/Pulse` on macOS and
   `~/.config/pulse-player` on Linux (`$XDG_CONFIG_HOME/pulse-player` if that is set). A computer set up before the app was
   renamed from T-Play keeps its old folder instead: `%APPDATA%\T-Play`, `~/Library/Application Support/T-Play`,
   `~/.config/t-play`.

Deleting state means the computer forgets that it ended the message: if Talio still lists the alert, it comes back at the next
contact. Give the All clear in Talio first when you can.

## Drills and tests

* Use **Test / drill** (the TEST banner is shown and sounds are the same). A test is refused while a real alert is
  active, and a real alert ends tests.
* Run a drill after every change to the network, the computers or the speakers, and at least once a month. Walk through
  the venue and note every room where the message was not seen or heard.
* Press **Play test sound on all outputs** in Settings, Emergency to check outputs without sending anything. Each zone shows a readiness row
  (recording, outputs, inputs) in Talio and in the panel.
* An input can be tested with **Test input** in Settings: it starts a TEST on this computer only.
* Tell staff in advance. A drill that nobody was told about is an incident.

## When things go wrong

| What | What happens | What to do |
|---|---|---|
| A zone is offline or asleep | it gets nothing; it shows the alert when it is back if still active | keep computers awake; use the checklist |
| The internet is down | Talio cannot send; the venue network and the local button still work | send from the Pulse button or the phone remote |
| An All clear is lost | the zone keeps the alert (the safe side); it asks the zone that sent it every 30 seconds | use **End here** with the manager PIN if the danger is over |
| No sound output works | the screen still shows the message | fix the output; the status bar says "Screen only" |
| A recording is broken | the chime plays instead | Settings shows why |
| Two people send at once | the higher priority is shown (fire, shelter, weather, custom); "+1 more active alert" is shown | - |
| An input has a fault | that input cannot start a message | see the fault text in Settings and fix the wire, port or system |

Remember: **This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan.**
