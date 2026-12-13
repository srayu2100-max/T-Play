# Emergency announcement: worker notes (T-Play side)

Where the design (`emergency-announcement.md`) was ambiguous, or T-Play does something it does not spell out. Each
item says what was chosen and why. None of them changes the wire format of section 3.

1. **`/raise` and `/ack` bodies.** The design names the routes but not the bodies. T-Play sends `{"alert": <alert>}` and
   `{"clear": <clear>}` to `/raise`, and `{"alert", "state", "detail", "via", "relays": [...]}` to `/ack`. This matches the
   Talio function (`supabase/functions/talio-tplay/index.ts`), read on 13 Dec 2026.
2. **Shelter colour is `#854700`**, not `#8A4B00`. `#8A4B00` gave 6.80:1 against white text; 7:1 is required, and the design
   says to darken the colour, not change the text.
3. **UDP triggers are signed only.** Plain (Bearer) keys are not supported over UDP, because a key in a datagram on the
   venue network would leak. Nothing is ever sent back.
4. **Staff phone role.** With "staff may send" on, staff get `emergency_start` and `emergency_status`, never
   `emergency_clear` (the All clear is for the manager or emergency PIN).
5. **Which zones a LAN alert is for.** A relayed alert that names `players` is applied only when this zone's own player id
   (`place.player`) is in the list, and its source becomes `talio`. An alert with an empty `players` list is a venue-network
   alert (source `lan`) and is applied by every zone that receives it.
6. **Absence rule is guarded.** A Talio-source alert missing from `active` is ended only when the answer's `seq` is at least
   the alert's own `seq` (a stale answer from a slow `/wait` or `/sync` cannot end an alert).
7. **Unknown `origin` becomes `web`**, so an alert is never refused over a label. Known origins include `webhook`.
8. **Presenter lock.** The zone holding the presenter lock keeps presenting until the union of all zones' alerts is empty.
   T-Play touches the lock file's modification time each refresh, because Qt treats an old lock as stale even when its
   process is alive.
9. **Reduced motion** detection is best effort (Windows ctypes, macOS `defaults`, GNOME `gsettings`) plus the
   `TPLAY_REDUCED_MOTION` override.
10. **`mac_pin_window`** (above other Spaces on macOS) is best effort and could not be tested here.
11. **Serial lines use the standard library only** (`fcntl`/`termios`; `ctypes` on Windows). No pyserial dependency was
    added, and no other new dependency. GPIO uses the `gpioget` command (libgpiod tools) only when a GPIO input exists; a
    missing tool is `fault: install gpiod`.
12. **Recording links.** The set-up's `emergency_audio` links go through `SourcePolicy.check` (http or https only; a private
    host is refused unless the owner allowed private streams) and every redirect is checked. T-Play accepts `http(s)` here
    although Talio only sends `https`, so the policy (not the client filter) decides; this also lets tests use 127.0.0.1.
13. **`/trigger` is verified and run in two steps**: the signature check runs on the web server's thread, the action runs on
    the window's thread (Qt objects are never touched from the server thread).
14. **`/wait` seq.** The loop keeps the last `seq` it was told in its own thread, so the next `/wait` does not repeat an
    answer while the window is still handling the previous one. A not-approved device (401/403) rests the loop 10 minutes.
15. **Failed `/ack` and `/raise` calls** are kept in a queue for one hour and retried after the next successful call or sync,
    in order. A call that fails 6 times is dropped. They are never sent when Talio is off or the test guard is on.
16. **A closing contact while its alert is still active starts nothing new** (one alert per input at a time), so a chattering
    or repeated relay does not stack alerts. A contact that is already closed when T-Play starts counts as a closing.
17. **Unstable line.** After more than 10 changes in a minute the line is ignored until steady for 30 s; when it is steady
    in the active state it then starts the message (the safe side).
18. **Device names for serial inputs** must match COM*n*, `/dev/<name>` or `\\.\COM*n*`, and must not contain `..`; on POSIX
    the opened file must be a character device, or T-Play refuses it (nothing else is ever toggled).

## What was not verified here

Windows and macOS (modem lines, caffeinate, window levels, multi-monitor, reduced-motion), a real relay and serial adapter,
a real Raspberry Pi with libgpiod v1 and v2 (both are parsed from fake output), real audio devices and real sound output,
Wayland behaviour, and a real Talio (the fake Talio mirrors the function's routes).
