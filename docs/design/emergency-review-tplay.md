# Review: emergency announcement, T-Play side

Reviewer: advisor. Reviewed 13 Dec 2026, read-only apart from this file. Branch `claude/emergency-announcement`,
commits 8a72929..bf1b4a7 (0.6.0). I read the code against `emergency-announcement.md` and the worker's notes
(`emergency-worker-notes.md`).

## Verdict

**Ready after fixes.** The core holds up well: the player hold blocks music, the alert checks are sound, the LAN is
signed, and the Talio reconcile is correct. But five problems can leave a venue unable to end a message properly, or
let a casual user silence a real one. They must be fixed first: C1 and H1–H4. M1–M6 should be fixed before the
release goes to venues.

Counts: Critical 1, High 4, Medium 6, Low 7.

## Test results (run by the reviewer)

- `QT_QPA_PLATFORM=offscreen python -m pytest -q` (full suite): **666 passed, 2 skipped in 199 s**, exit 0.
- The six `tests/test_emergency*.py` files were run three more times in a row: 130 passed, 1 skipped, each time (no flakes seen).
- Two probe tests were written in `/tmp` and deleted afterwards. They used the real `MainWindow`, `EmergencyController`
  and `EmergencyPanel` with the suite's fakes, and confirmed C1 and H1 as described below.

---

## Critical

### C1. The panel's "All clear" needs no PIN and no hold, and it silences a Talio emergency on every LAN zone

- **Where:**
  - `tplay/emergency_ui.py:1544-1555` (`EmergencyPanel.give_all_clear`): one confirm box only.
  - `:957-970` (`clear_alerts`): clears every active alert of the zone, whatever its source, relays
    `emergency_clear` to every known LAN address, and emits `clear_raised`.
  - `:1094-1134` (`reconcile`): skips ids that are remembered.
- **Scenario:**
  1. Talio starts a fire alert for the hotel.
  2. At any zone computer, someone presses Ctrl+Shift+E (or Emergency, or the tray item), then "All clear", then confirms.
  3. No PIN is asked, even when the computer has a manager PIN. Sending, by contrast, asks for one: `needs_send_pin`.
  4. The alert ends there and on every LAN zone, through a signed `emergency_clear`.
  5. Each of those zones now remembers the id as cleared for 24 h. When Talio's next answers still list it as active,
     it is **not** started again.
  - **Probe result:** `ASKED_PIN []`, active list empty, and still empty after a Talio answer that lists the alert.
  - This defeats owner decision 1 ("not dismissable by a casual click … only the sender's All clear or a local manager
    PIN/long-press"). Talio's page keeps showing it as active while the building is silent.
  - The phone remote has the same issue for Talio alerts: `ui.py:2311-2334`, `remote_emergency` with `emergency_clear`
    from a manager PIN clears Talio-source alerts on the whole LAN. That role is allowed to clear, but it should not end
    Talio's alert without Talio.
- **Required fix:**
  1. A local All clear (panel, phone, and the new screen control in H4) may end only alerts whose source is `local` or
     `lan`. For alerts with source `talio`, show "Give the All clear in Talio (or use End here on this computer)" and offer
     End here instead.
  2. The panel's All clear asks for the PIN by the same rule as sending (`needs_send_pin`). With no PIN set, it needs a
     hold of `end_hold_s()`.
  3. `clear_alerts` relays only ids that it actually ended locally, and never ids with source `talio`.
     `emergency_raise_clear` is sent only for alerts this computer raised.
  4. Tests:
     - a Talio alert cannot be cleared from the panel or the phone;
     - a local alert's All clear asks for the PIN when there is one;
     - a wrong PIN changes nothing.

## High

### H1. "End here" on a computer with several zones does nothing when the alert on screen belongs to another zone

- **Where:** `emergency_ui.py:1010-1038` (`end_here` / `request_end_here`), together with `Presenter.present`
  (`:587-600`), which shows the top alert of the **union** of all zones.
- **Scenario:**
  1. Zones Lobby and Spa run on one computer. Lobby holds the presenter lock with a weather alert; Spa has a fire alert
     with a different id (different Talio scopes, or two LAN alerts).
  2. The screen shows Spa's fire alert.
  3. Someone holds End here and types the right PIN. Lobby ends only its own alerts and writes `ended` markers for them.
  4. Spa's alert stays, so the full screen and siren stay.
  - **Probe result:** `PRES_ACTIVE [] OTHER_ACTIVE ['ea_bbbb…'] SCREENS 1 TOP ea_bbbb…`.
  - The person sees the PIN accepted and nothing happening.
- **Required fix:**
  - `request_end_here` (when called from the screen) writes an `ended` marker for **every id in
    `em.read_active(base_dir)`**, plus its own, then refreshes. The other zones' housekeeping already ends marked ids.
  - Test: two zones with different alert ids; End here on the presenter ends both, and the screens go.

### H2. The End-here PIN dialog opens behind the always-on-top full screen, and the screen takes focus back every 2 s

- **Where:**
  - `emergency_ui.py:670-675` (`ask_pin_dialog`), `:761-764` (`ask_pin` passes `self.window`, the main window, as parent).
  - `:443-452` (`EmergencyScreen.on_timer`: `raise_()` and `activateWindow()` every 2 s).
- **Scenario:**
  - On Windows and on X11, the `QInputDialog` is a child of a normal (not topmost) main window, so it appears under the
    topmost full-screen window.
  - Even when it shows, the screen re-activates itself every 2 s and takes the keyboard.
  - The PIN cannot be typed, so End here is impossible and the computer stays full-screen. Offscreen tests cannot see this.
- **Required fix:**
  - Ask for the PIN **inside the EmergencyScreen** (an inline password field and OK, shown after the hold). If a dialog
    is kept, parent it to the requesting screen, give it `WindowStaysOnTopHint`, and pause the re-raise timer while it is
    open.
  - Test: after a completed hold, a PIN entry widget is visible on the screen itself and accepts the right PIN.

### H3. With two or more monitors, the re-activation timer releases the End-here hold

- **Where:** `emergency_ui.py:443-452` (every screen calls `activateWindow()` every 2 s) and `:202-204`
  (`HoldButton.focusOutEvent` releases the hold).
- **Scenario:**
  - Each monitor's window activates itself every 2 s, out of step with the others, so focus moves between the windows
    about every second.
  - Each move sends focus-out to the HoldButton being held, even a mouse hold.
  - A 3 s hold (5 s without a PIN) can never finish on a two-monitor front desk, unless reduced motion is on (the timer
    then never starts).
- **Required fix:**
  - The timer calls only `raise_()`. `activateWindow()` runs once, when the screen is placed, and never while a hold or a
    PIN entry is in progress.
  - A mouse or touch hold is not released by a focus change, only by release or leaving the button.
  - Test: `two_screens()` with the timers running; a mouse hold of 3 s ends the message.

### H4. No venue-wide All clear can be reached from any T-Play computer during a LAN emergency

- **Where:** the panel is under the full screen on every computer that shows the message, including the sender's
  (`raise_alert` starts the alert locally first). Also `check_senders` (`:1177-1201`): the sender's `ended_here`
  counts as "still active".
- **Scenario:**
  1. The front desk sends "Fire" to all zones on the network.
  2. Every computer, including the front desk, goes full screen, and the panel with All clear is behind it.
  3. With the phone remote off, staff must walk to every computer and End here with the PIN.
  4. Receivers that cannot be visited keep the alert, because the sender reports the id in `ended_here`, which
     `check_senders` treats as active.
  - This leaves computers stuck full-screen after the danger is over.
- **Required fix:**
  - Add a second control to the EmergencyScreen, "All clear for everyone", shown only for alerts with source
    `local`/`lan`. It uses the same hold, then PIN, rules as C1, and calls `clear_alerts` (relayed).
  - Keep "End here on this computer" separate and clearly labelled.
  - Test: from the sender's screen, All clear for everyone ends the alert on a second LAN zone.

## Medium

### M1. A system clock jump can make two presenters (double audio), and the first then deletes the second's lock

- **Where:** `emergency_ui.py:509-528` (`setStaleLockTime(10000)`, `os.utime` every refresh) and `:518-528`
  (`try_lock` never checks the lock again once `holding` is True).
- **Scenario:**
  - Qt calls a lock stale when the file's mtime is more than 10 s from "now". An NTP correction, or a manual clock
    change of more than 10 s, makes the live lock look stale.
  - A second zone takes it, and both present: two full-screen sets and the siren twice on every output.
  - When the first releases, `unlock()` removes the second zone's lock file.
- **Required fix:**
  - `setStaleLockTime(0)`, so the lock goes stale only when its process is gone, and remove the `utime` call. Or check
    `getLockInfo()` against `os.getpid()` on every refresh and stop presenting when the lock is not ours.
  - Test: a fake clock jump does not give a second presenter.

### M2. The business's emergency texts from Talio are never used on site

- **Where:** `talio.py:69-84` stores `emergency_texts`. `emergency_ui.py:914-933` (`raise_alert`) and the panel preview
  use only the built-in English defaults.
- **Scenario:** the owner sets Lao and English texts in Talio. Alerts from the T-Play button, the phone remote, relays
  and inputs still show the English default with no second line.
- **Required fix:**
  - Default title, text and text2 come from `settings["emergency_texts"][kind]` when they are set, both in `raise_alert`
    and in the panel and phone previews.
  - Test: a set-up text appears in a locally raised alert.

### M3. A spoofed UDP source address can lock out the real building system's trigger

- **Where:** `emergency_inputs.py:73-112` (`TriggerGate.fail` / lock per address); UDP use at `:159-164`.
- **Scenario:**
  - UDP source addresses can be forged on the LAN.
  - Five unsigned datagrams per minute "from" the BMS's address lock that address for a minute, again and again, so the
    real signed trigger gets 429 and is dropped silently.
- **Required fix:**
  - For UDP, do not lock per address: the HMAC check is cheap, so keep only a global cap on checks per second. HTTP
    (TCP) may keep the per-address lock.
  - Test: bad datagrams from address X do not block a good one from X.

### M4. Removing a recording in Talio keeps the old cached recording in use

- **Where:** `emergency_ui.py:1243-1262` (`apply_setup`) and `:1264-1296` (`fetch_sounds`): only new links are
  downloaded, and `emergency_sounds[kind]` is never removed.
- **Scenario:** the owner removes a wrong or outdated fire recording in Talio; the zones keep playing it.
- **Required fix:**
  - When a set-up arrives, a kind missing from `emergency_audio` loses its `emergency_sounds` entry and its file, so the
    chime is used.
  - Test for that.

### M5. Music may never come back after the All clear if a stream was reconnecting when the alert began

- **Where:** `emergency_ui.py:817-835` (`was_playing = w.active and w.player.is_playing()`) and `:1047-1092`.
- **Scenario:**
  - A stream drops (`retry_timer` running) or plays from the fallback folder just when the alert starts, so
    `was_playing` is False.
  - With no schedule, the zone stays silent after the All clear until someone presses Play.
- **Required fix:**
  - `was_playing = w.active or w.retry_timer.isActive() or w.on_fallback`, taken before `retry_timer.stop()`.
  - Test for that.

### M6. A contact input raises a second alert after a restart, and its "clear" cannot end the first

- **Where:** `emergency_inputs.py` `live_alert` / `handle_action`, and `controller.raised_by` (memory only,
  `emergency_ui.py:709`).
- **Scenario:**
  1. The fire panel's relay is still closed when T-Play restarts.
  2. The restored alert is active, but `raised_by` is empty and the new `ContactLogic` counts the closed contact as a
     closing, so a second fire alert with a new id starts and is relayed again.
  3. A later `on_release: clear` or signed `clear` ends only the new one; the restored alert stays.
- **Required fix:**
  - Persist `raised_by` in `state.json`, or put `input` into the alert entry, and rebuild it on load.
  - Test: restart with the contact closed gives one alert, and the release clears it.

## Low

- **L1.** `README.md:35` says "a **siren-like** chime". The design chose a chime that is deliberately not alarm-like, so
  it is never mistaken for the fire alarm. Write "a two-tone chime".
- **L2.** `emergency_ui.py:1657` (InputDialog) shows the short honesty line on a configuration screen. The design asks
  for the full sentence verbatim on configuration screens.
- **L3.** Windows serial input (`emergency_inputs.py`, `_open_windows` / `_read_windows`) needs hardening:
  - `EscapeCommFunction`, `GetCommModemStatus` and `CloseHandle` are called without `argtypes`/`restype`, with a HANDLE
    passed as a Python int;
  - `ctypes.GetLastError()` is read without `use_last_error=True`.
  - Use `ctypes.WinDLL("kernel32", use_last_error=True)`, declare `HANDLE`/`DWORD` argtypes, and use
    `ctypes.get_last_error()`.
- **L4.** `fetch_sound`, through `SourcePolicy`, refuses private addresses only when they are written literally. A
  public DNS name that resolves to a LAN address passes, as for streams. Acceptable, but resolve and check if cheap.
- **L5.** The trigger signature covers input, action, time and nonce, but not the target computer. If the owner reuses
  one input id and key on two computers, a captured datagram can be replayed to the other within 5 minutes. Say in
  docs/EMERGENCY.md: one key per computer (the UI makes a new key per input, so this only happens by copying).
- **L6.** Two zones on one computer that both configure a UDP input both bind `emergency_udp_port` 47801, and the second
  shows a fault. Document it ("UDP inputs on one zone per computer"), or skip the bind when another zone already has it.
- **L7.** Portability of the tests:
  - Several tests assert that something did **not** happen after a fixed `time.sleep(0.3)` (`test_emergency_net.py:192`,
    `test_emergency_talio.py:223, 337`). These can pass falsely, or flake, on a slow Windows or macOS machine; prefer
    waiting on an event or a counter.
  - The net tests use the real zone-control port range (47810–47909), as the older tests do.
  - The pty tests are skipped correctly on Windows and macOS.
  - I found no hard-coded `/` paths, unix sockets or bash in the new tests.

## Checked and found right (no change needed)

- **Music stopped and kept off.**
  - `Player.set_emergency_hold` empties both decks and the announcer; `play`, `resume` and `announce` refuse.
  - `play_index`, `run_schedule`, `close_for_now`, `run_announcements`, `retry_stream`, `restore_from_fallback` and
    `toggle_play` return early.
  - `control_command` refuses every music action with the emergency text, for LAN, phone and Talio.
  - Quiet hours, closed mode and volume limits do not reach the emergency player, which uses its own volume
    (`emergency_volume`).
  - Updates do not restart during an emergency, and Quit or close is refused.
- **Full screen:**
  - frameless, stays on top, one window per `QScreen`, `screenAdded`/`screenRemoved` handled;
  - `closeEvent` is ignored, and Escape/Alt+F4/Cmd+W/Cmd+Q are swallowed;
  - the text is `Qt.PlainText`, with control and bidi characters removed;
  - the TEST band and the "+N more" line are there.
- **macOS:** `mac_pin_window` (level 1000, collectionBehavior 1|16|256) is coded correctly through objc_msgSend;
  `caffeinate -d -i -w` is right.
- **All outputs:** one deck per distinct device id; "Dummy Output" is skipped; there is a default fallback; new outputs
  join during an alert; per-output failures are reported.
- **LAN:** `emergency_*` runs over the existing TPlay3 signing with zone-id binding, nonce and 5-minute window, and the
  clock-proof handling is unchanged. A receiver never relays. A Talio alert received over the LAN applies only when
  `place.player` is in `players`. One relay per computer (`claim_relay`).
- **Phone:**
  - the emergency role sees only the emergency part;
  - the server sets `_role` and overwrites anything the client sends;
  - staff send only when allowed and never clear;
  - the emergency PIN shares the existing PIN lockout;
  - the page uses `textContent` throughout.
- **`/trigger`:** an HMAC over input/action/ts/nonce, constant-time compare, nonce memory, a plain key that can never
  clear, and a rate limit per input; it runs on the window thread through the bridge.
- **Talio client:**
  - the `/wait` back-off is 2/5/15 s, a refusal rests it 10 min, and `{"wait": false}` is honoured;
  - the `/ack` and `/raise` queue keeps its order and has an hour's lifetime;
  - the absence rule (`seq >= alert.seq`) is guarded;
  - an old Talio answer without `emergency` changes nothing;
  - sounds go through `SourcePolicy.check` on every redirect, with size, extension and magic-byte checks, and
    `emergency_file_ok` decides what may be played.
- **State and files:**
  - `state.json` and the shared active files are written privately (`open_private`) and atomically;
  - ended and cleared ids are remembered for 24 h;
  - LAN alerts older than 24 h are dropped on load;
  - a restart during an emergency comes back in emergency;
  - a stale shared file (more than 30 s old) is ignored.
- **Inputs:** steady time; chattering becomes a fault and is ignored until steady for 30 s; release does nothing by
  default; a missing device is a visible fault that is retried; a missed heartbeat is a fault; serial device names are
  checked, and the device must be a character device on POSIX.
- **Honesty sentence:** present on the panel, Settings › Emergency, the inputs section, the phone sheet and banner,
  README, TALIO-API.md, ZONE-CONTROL.md and EMERGENCY.md, with a grep test (`tests/test_emergency_docs.py`).

---

# Round 2: re-review of commit 4f8bf8f

Re-reviewed 13 Dec 2026. I read every fix in the code; I did not rely on the worker's notes 19–27.

**Tests (run by the reviewer):** `QT_QPA_PLATFORM=offscreen python -m pytest -q` gave **683 passed, 2 skipped in 208 s**,
exit 0.

I also ran a separate check of the lock change. A process took a `QLockFile`, was killed with SIGKILL, and a second
process with `setStaleLockTime(0)` then got the lock. So a crash still frees the presenter lock, now by process id only.

## Verdict (round 2)

**Ready to merge after two small changes: R2-1 (documentation, plus one optional small change of code) and R2-2
(a few lines of code).** Every Critical, High and Medium finding of round 1 is fixed. The fixes added no Critical or High
problem.

Counts: Critical 0, High 0, Medium 2, Low 5.

## The round 1 findings

| Finding | Status | Checked in |
|---|---|---|
| C1 | **Fixed** | `clear_alerts` ignores Talio-source ids. `receive_clear` ignores them too. Only ids really ended are relayed, and only `local` ids go to `/raise`. The panel needs a hold, then the PIN by the sending rule. Phone: hold, and `all_clear_problem` refuses when only Talio alerts are active. |
| H1 | **Fixed** | `end_here_everywhere` writes `ended` markers for every id in the shared active files. The other zones end those ids in `housekeeping`. |
| H2 | **Fixed** | The PIN is typed on the full screen (`EmergencyScreen.ask_pin`, `PinField`). The panel's dialog stays on top and belongs to the panel. |
| H3 | **Fixed** | The timer only calls `raise_()`, and not while `busy()`. A mouse hold is no longer cancelled by losing focus. |
| H4 | **Fixed** | "All clear for everyone" on the full screen, shown only when a non-Talio alert is active. Same hold and PIN rules. Relayed. |
| M1 | **Fixed** | `setStaleLockTime(0)`. The `utime` call is gone (see R2-L3 for a small leftover). |
| M2 | **Fixed** | `kind_text` gives on-site alerts and the panel preview the business wording, including `text2`. |
| M3 | Fixed, **but the remedy brings a new problem** (R2-2) | |
| M4 | **Fixed** | `drop_removed_sounds` deletes only the recordings listed in `sounds.json` (the ones that came from Talio). |
| M5 | **Fixed** | `was_playing` now also counts a running `retry_timer` and `on_fallback`. |
| M6 | **Fixed** | `state.inputs` is saved in `state.json`, filtered to alerts that are still active. |
| L1, L2, L3, L5, L6, L7 | **Fixed** | Docs and code read. |
| L4 | Skipped | Accepted: it is the same limit as for streams. |

## Medium

### R2-1. A forgotten PIN, or a Talio alert while Talio cannot be reached, has no documented way out

- **Where:** `emergency_ui.py`:
  - `screen_end_requested`: with a PIN set, End here needs that PIN.
  - `quit()` and `closeEvent`: T-Play refuses to close during an emergency.
  - `EmergencyState.load`: Talio alerts are kept across a restart with no age limit.
  - The `IN_TALIO` text.
- **Scenario:**
  1. Talio sends a fire alert, then the internet goes down. Talio's All clear cannot arrive.
  2. A local All clear correctly refuses Talio alerts (C1), and the phone remote refuses too.
  3. End here works, but only with the manager or emergency PIN.
  4. If nobody on duty knows that PIN, the computer stays full screen with the chime. Settings is under the full screen,
     T-Play will not quit, and killing the process brings the alert back from `state.json` on the next start.
  - The design is safe while someone knows the PIN or Talio is reachable. The gap is the documentation, plus one
    inaccurate sentence: `IN_TALIO` says "the message returns if Talio still lists it". In fact an id ended here is
    remembered for 24 h and does not come back.
- **Required fix:**
  - Add to `docs/EMERGENCY.md` a section "Ending a message when nothing else works". In order:
    1. Talio's All clear.
    2. End here with the manager or emergency PIN (hold 5 s when no PIN is set).
    3. Last resort, for the computer's administrator: close T-Play from the task manager (Windows) or Activity Monitor
       (macOS), or with `kill` (Linux). Then delete `emergency/state.json` in the zone's settings folder and in every
       `zones/<name>/emergency/` folder, plus the files in `emergency/active/`, then start T-Play.
  - Give the exact folders per platform.
  - Correct the `IN_TALIO` text to "…use End here on this computer (it stays ended here for 24 hours)".
  - Optional, recommended: a command-line flag `--end-emergency` that ends every alert on this computer (as End here,
    logged and reported as `ended_here`, how=`command line`). It is safe, because only someone already signed in to the
    computer can run it.

### R2-2. The UDP cap of 50 checks per second lets any flood block the real trigger

- **Where:** `emergency_inputs.py`, `TriggerGate.verify` with `udp=True`: one 1-second window for the whole port,
  checked before parsing.
- **Scenario:**
  - Any device on the venue network, without any key, sends 200 junk datagrams a second to port 47801. That is trivial
    with forged or real source addresses.
  - From the 51st datagram of each second, everything gets 429, so the BMS's real signed `start` is dropped silently and
    no fault is shown.
  - Before the fix only the forged address was locked. Now one flood blocks every UDP input.
  - An HMAC-SHA256 check costs microseconds, so the cap protects nothing that needs protecting.
- **Required fix:**
  - Remove the per-port cap, or count only datagrams that fail before the HMAC (bad JSON, unknown input), never ones that
    reach the signature check. The per-input limit on accepted actions stays.
  - When datagrams are dropped, set the UDP inputs' state to `fault: flooded` and show it.
  - In `docs/EMERGENCY.md:118-119`: the address lock applies to HTTP only; prefer the HTTP trigger or a relay contact
    where the network is shared.
  - Test: 1,000 junk datagrams in one second followed by one signed `start`: the alert starts.

## Low

- **R2-L1.** The `ended` markers stay valid for 24 h (`read_markers` default). A zone of the same computer that was
  closed at the time, and later starts the same alert id from a Talio answer, is ended within 2 s. That is consistent with
  "End here on this computer", but say so in the End here help text. Optional: keep markers for 1 h; the zones that were
  running read them within 2 s anyway.
- **R2-L2.** `busy()` is checked per screen. With two monitors, while the PIN is typed on screen A, screen B keeps calling
  `raise_()` every 2 s. On Windows, check on a real two-monitor machine that this does not take the keyboard from A's PIN
  field. If it does, make `busy` cover the whole computer (`Presenter.any_busy()`). Also close the PIN bar by itself after
  60 s: an abandoned PIN bar stops the re-raise for good.
- **R2-L3.** `Presenter.refresh`: when the lock file has vanished and `try_lock(True)` then fails (another zone took it),
  the method returns without calling `release()`. This zone's screens and sound would stay up beside the new presenter's.
  Fix: call `self.release()` before `return False` there.
- **R2-L4.** After a long power cut (under 24 h), a contact-raised alert comes back full-screen with its chime, which is
  the safe side. If the contact opened during the cut and the input is set to `on_release: clear`, no release is seen,
  because the new `ContactLogic` starts in the open state. The restored alert then needs a person's All clear. Document
  it, or start the logic as "fired" when `state.inputs` names an active alert for that input.
- **R2-L5.** Phone remote: when the phone's own zone has only Talio alerts but another zone on the same computer has a
  LAN alert, `all_clear_problem` passes. `clear_alerts(None)` then ends nothing on the phone's zone, and the phone gets no
  message. Use `perform_all_clear` here, as the full screen does, so the other zones' LAN alerts end too.

## Contract question: an empty `setup_version` with no `setup`, or `setup: {}`

T-Play (`talio.py` `note_emergency`) clears its set-up when the `emergency` object has `setup_version: ""` (an
actual empty string) and no `setup`, provided it holds a version. It also accepts `setup: {}`.

**The Talio worker must make sure of one thing:** the function always puts `setup_version` into every `emergency` object
(`/sync` and `/wait`) as a string, including `""` when the business has no set-up. If it leaves the key out or sends
`null`, T-Play never clears a removed set-up, and recordings Talio removed would keep playing.

Recommended, for safety on both sides: when the request's `setup_version` is not empty and the business's is `""`,
also send `setup: {}`. Nothing else needs to change.

---

# Round 3 / Final: commit 90568d7

Re-reviewed 13 Dec 2026. I read each fix in the code myself.

**Tests (run by the reviewer):** `QT_QPA_PLATFORM=offscreen python -m pytest -q` gave **694 passed, 2 skipped in 217 s**,
exit 0.

## The round 2 findings

| Finding | Status | Checked in |
|---|---|---|
| R2-1 | **Fixed** | See below. |
| R2-2 | **Fixed** | See below. |
| R2-L1 | **Fixed** | Markers now 1 h (`read_markers(..., max_age=3600)`); End here's tooltip says what it does. |
| R2-L2 | **Fixed** | `busy_check` covers the whole computer; the PIN bar closes itself after 60 s. |
| R2-L3 | **Fixed** | `still_ours()` / `lose_lock()`: the screens stop when the lock is not ours, and the file is not removed. See F-L1. |
| R2-L4 | **Fixed** | `new_logic` starts as "fired" when the input's alert is still active, so its release clears it. |
| R2-L5 | **Fixed** | Read in the diff. |

R2-1 in detail:
- `--end-emergency` refuses while T-Play runs. With `--stop-first`, each running zone gets `end-and-quit` through its
  single-instance socket, ends as End here (logged, how=`command line`) and quits. It waits up to 20 s and refuses if a
  zone is still running.
- Then `end_local_state` sets every active id to `ended_here` for 24 h in each zone's `state.json`, and removes the
  shared active, all-clear and relay files and the presenter lock. Nothing else is touched.
- docs/EMERGENCY.md has "Ending a message when nothing else works" (Talio's All clear, then End here, then the flag).
- The `IN_TALIO` text is corrected.

R2-2 in detail:
- The per-port cap is gone. Every datagram is checked.
- More than 200 rejected datagrams in a second set `fault: flooded` on the UDP inputs, at most once every 10 s. Nothing
  is dropped.
- The next good datagram clears the fault.
- The docs say the address lock is for HTTP only.

## New findings

- **F-L1 (Low).** A lost lock object is kept in `Presenter.orphans`. When the process exits, `QLockFile`'s destructor
  unlocks, which deletes the lock file the other zone now holds. That zone's `still_ours()` then sees no file, calls
  `lose_lock()`, and takes the lock again at the next `try_lock`: a gap of about 2 s on screen and in the sound.
  - Rare: it needs a lost lock and then an exit while another zone presents.
  - Fix (optional): on exit, before the orphans are destroyed, open each orphan lock file and remove it only when it
    names our own pid. Or simply never keep the orphan object: there is nothing to keep it for.
- **F-L2 (Low).** `--end-emergency` without `--stop-first` checks `running_zones(base)` only for the current user's
  settings folder. On a computer where T-Play runs as another user (a kiosk account), it reports "nothing was active".
  Say in docs/EMERGENCY.md that it must be run as the same user that runs T-Play.

Checked and found right: the end-emergency path cannot be reached from the network, only from a person signed in to
the computer. The flood fault cannot hide a good trigger. The two new tests in `tests/test_emergency_review.py` cover the
CLI flag and the flood.

## Final verdict: T-Play

**Ready to merge.** No open Critical, High or Medium finding. F-L1 and F-L2 are optional.

## Final deploy order and staging checks (both repos)

**Deploy order:**
1. Talio: the read-only pre-check in `2026-12-14_tplay_emergency.sql`. Stop on any `CHECK` row.
2. Talio: apply the SQL.
3. Talio: deploy the `talio-tplay` function.
4. Talio: publish the web bundle.
5. T-Play 0.6.0 (auto-update).

**Checks the owner must do on a staging Supabase project before production:**
1. **Header check.** Call `/sync` from one machine with the forged headers `cf-connecting-ip: 1.2.3.4` and
   `x-forwarded-for: 5.6.7.8`. `tplay_waiting.first_ip` must show the machine's real address. If it shows a forged one,
   the per-address limits can be forged.
2. **/wait cost.**
   - Run 50 to 200 simulated zones (or real ones) for an hour. Read the edge-function invocations, CPU time per call and
     p95 of `/sync`.
   - Start an alert and time it until the zones' `/wait` answers (target 3 s or less).
   - Set `TPLAY_WAIT_MAX` low (for example 5) and confirm that zones still get an alert within the design's worst
     case of about 35 s. See Talio F-M1 about the 429s.
3. **Drill with the Test flag on two computers.**
   - Two T-Play 0.6.0 computers (one Windows, one macOS or Linux, at least one with two monitors) in one business.
   - Send a TEST from the Talio page. Both show the full screen with the TEST band and play on every output. The Talio
     page shows Playing for both.
   - End here on one of them (needs the PIN). The other stays.
   - Talio All clear: the second one shows ALL CLEAR, then music returns.
   - Repeat from the T-Play button with "All zones on this network".
4. **Relay or hook test.**
   - Signed `/trigger` or UDP from a script: the alert starts on the computer and is relayed.
   - Then an incoming Talio hook: signed `start`, then `clear`; a bad signature gives 401; a replayed request gives
     `duplicate`.
   - An outgoing hook to a test receiver: the signature verifies.
5. **0.5.5 computers.** One computer still on 0.5.5 keeps syncing (music, commands) and is listed as "Needs update".
6. **Last resort.** On one staging computer, run `--end-emergency --stop-first` during a TEST: the message ends and the
   computer is reported `ended_here`.
