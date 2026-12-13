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

## After the advisor's review (docs/design/emergency-review-tplay.md)

19. **All clear (C1, H4).** A person's All clear (panel, full screen, phone) ends only alerts whose source is `local` or `lan`.
    For an alert from Talio it says "Give the All clear in Talio, or use End here on this computer". A signed `emergency_clear`
    from another computer also leaves Talio-source alerts alone. Only the ids really ended are relayed; only alerts raised
    on this computer are sent to Talio's `/raise`. The panel and the full-screen "All clear for everyone" need a hold
    (3 s with a PIN set, 5 s without) and then the PIN by the rule for sending. The phone page needs a 2 s hold; the phone's login PIN
    is its PIN. The wire format is unchanged.
20. **End here (H1-H3).** It ends every zone on this computer (markers for every id in the shared active files). The PIN is typed
    on the full-screen message itself; the panel's dialog is always on top and a child of the panel. The 2-second timer only raises
    the window (never activates it) and does nothing while a hold or PIN entry is going on. A mouse hold is not cancelled by a focus
    change; a keyboard hold still is.
21. **Presenter lock (M1)** uses `setStaleLockTime(0)`: it is stale only when its process is gone, never by the clock. A removed lock
    file is taken again by the holder.
22. **Business wording (M2)** from Talio is used for alerts raised on site and in the panel preview. The phone sheet still shows
    the built-in names on its buttons (the computer uses the business wording for the message itself).
23. **UDP (M3):** no lock per address (source addresses can be forged), only 50 checks per second on the whole port. HTTP keeps its lock.
24. **Removed recording (M4):** a recording that came from Talio (listed in `sounds.json`) is deleted when the set-up no longer lists
    it; the owner's own recordings stay. A delivered set-up is complete: texts it no longer lists are cleared.
    **Open contract question for the Talio worker:** when the business removes its whole set-up, `setup_version` becomes `""` and
    the function sends no `setup` object (`if (s.version && ...)`). T-Play copes (an answer with `setup_version: ""` and no `setup`
    when it has a version stored is read as an empty set-up), but Talio could send `setup: {}` with the empty version instead.
25. **Music after All clear (M5):** a stream that was reconnecting, or the fallback folder, counts as "was playing".
26. **Contacts (M6):** the alert an input raised is kept in `state.json` (`inputs`), so after a restart the closed contact does not
    start a second alert and its release or `clear` ends the restored one.
27. **Low items:** L1 (README wording), L2 (full sentence on the input dialog), L3 (Windows serial: declared ctypes types,
    `use_last_error`; not runnable here), L5 and L6 (written in docs/EMERGENCY.md) and L7 (the "did not happen" tests no longer rely on
    a fixed sleep) are done. **L4 skipped:** resolving a public name to check for a LAN address would need a DNS lookup in the policy
    that streams share; it is the same accepted limit as for streams, so it is left as it is.

## Round 2

28. **`--end-emergency` (R2-1).** With T-Play closed it ends every alert in every zone's `emergency/state.json` (kept as ended for
    24 hours, so Talio listing it again does not bring it back), removes the shared `active`, `allclear` and `relayed` files and
    `presenter.lock`, and changes nothing else. While T-Play runs it refuses with a message; `--stop-first` sends each running
    T-Play the message `end-and-quit` (End here with how `command line`, reported as `ended_here`, then it closes). The
    "last resort" steps per platform are in docs/EMERGENCY.md and the README. The screen text says an alert ended here stays
    ended for 24 hours.
29. **UDP (R2-2).** The per-port cap is gone. A signed datagram is always checked. More than 200 rejected datagrams in a second
    show `fault: flooded` on the UDP inputs (cleared by the next good datagram); nothing is dropped.
30. **Round 2 lows.** R2-L1 (ended markers 1 hour; the End here button says what it does), R2-L2 (a busy PIN bar on one monitor stops
    every monitor re-raising; the PIN bar closes after 60 s; **not tried on a real two-monitor Windows machine**), R2-L3 (a presenter
    that finds the lock file removed or owned by another process gives way, without deleting that file; the same-process case
    cannot be told apart, so the test fakes the foreign owner), R2-L4 (a contact whose alert is still active starts as "fired", so a
    release after a power cut clears it), R2-L5 (the phone's All clear uses `perform_all_clear`, so other zones' LAN alerts end too).
    None skipped.
31. **Contract (Talio worker).** T-Play reads `setup_version: ""` with no `setup` as an empty set-up. Talio must always send
    `setup_version` as a string in every `emergency` object (and may send `setup: {}` when it goes from a version to `""`).
