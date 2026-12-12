# T-Play 0.5.3: fix plan for every confirmed error

Branch `claude/fix-all-errors`. Written by the advisor on 12 Dec 2026. Nothing in the product code was changed.

## How this was checked

- `QT_QPA_PLATFORM=offscreen python -m pytest -q -W default` on Linux, Python 3.13: **188 passed, 1 skipped
  (`tests/test_core.py:116`, Windows only), 22 warnings**. All the warnings are `ResourceWarning`s: files and
  sockets left open, mostly in the tests (see item 19). No test fails, so every defect below is one that the tests
  do not cover.
- I read the code of every module named in the brief. I ran these checks from `/tmp`, outside the repo:
  - a fake Shoutcast v1 server and a fake captive-portal server played through `smooth.SmoothServer` (items 1 and 2);
  - recordings sealed with a different key, served by `streambackup.DelayServer` (item 3);
  - `schedule.clean_item` / `clean_announcement` given values that Talio could send, and
    `MainWindow.apply_talio_config` given a schedule item with `"days": null` (item 4);
  - "quiet" closing followed by the next opening, using the `win` fixture from `tests/test_schedule_ui.py` (item 5).
- I list a defect only if I saw it happen or the code leaves no doubt about it. Anything I could not confirm is under
  "Could not verify" at the end.

Severity: **High**: music stops or goes wrong at a venue, or the machine is harmed (CPU, data loss), with nothing on
screen. **Medium**: a real failure with a workaround, or wasted resources. **Low**: an edge case, unclear
behaviour, or a gap in hygiene.

Totals: **5 High, 6 Medium, 8 Low**, plus 6 items I could not verify.

---

## High

### 1. Smooth streams (on by default) never play Shoutcast v1 stations. Recording them fails too.
- **Where:** `tplay/smooth.py:85-95` (`Feed.read_once` uses `http.client`), `tplay/streambackup.py:263-275`
  (`Recorder._record_once`, the same pattern), `tplay/ui.py:1235-1245` (`play_index` always sends live
  links through the smooth server and never falls back).
- **Failure:** A Shoutcast v1 server, or a v2 server in legacy mode, starts its answer with `ICY 200 OK` instead of
  `HTTP/1.x 200`. Python's `http.client` raises `BadStatusLine`. `Feed.run` swallows the error and reconnects for
  ever. The listener waits `seconds + 15` and then gets **503**. `tick` → `retry_stream` → `play_index` goes
  through the smooth server again, and backs off up to every 60 s. The zone stays silent. The default
  `stream_buffer_s` is 30, so every install is affected. Before 0.5.0 the player opened the link itself, and
  FFmpeg accepts `ICY 200`, so these stations used to play. The Recorder fails the same way, so backup and delay
  mode record nothing from these stations.
- **Reproduced:** fake server answering `ICY 200 OK`, `Content-Type: audio/mpeg` → client got
  `HTTP Error 503` after 20 s, and the feed state stayed `reconnecting`.
- **Required fix:**
  1. In both readers, accept an ICY status line. Either open the socket yourself and rewrite `ICY` to `HTTP/1.0`
     before `http.client` parses it, or use a small raw-socket reader for the status line and headers.
  2. Add a safety net in `ui.py`. If the smooth server answers 503, or the smooth path fails N times in a row for a
     link, play that link **directly** (no smooth server) for a while, as `delay_off_until` already does for delay
     mode. Log the reason (see item 12).
- **Test:** `tests/test_smooth.py::test_icy_status_line_station_plays`. A local socket server that answers
  `ICY 200 OK\r\nContent-Type: audio/mpeg\r\nicy-br: 128\r\n\r\n` plus bytes. Assert that
  `urlopen(server.url(link, 5))` gets status 200 and audio bytes. Add a twin in `test_streambackup.py`: the recorder
  saves a piece from that server. Add a UI test: with a smooth URL that answers 503 twice, the third
  `play_index` hands the player the original link.

### 2. One non-audio answer (for example a hotel Wi-Fi login page) breaks smooth play of that station until T-Play restarts
- **Where:** `tplay/smooth.py:96-99` (sets `state = "unsupported"` and returns), `:73-74` (`run` stops for good
  without setting `self.stop`), `:177-184` (`SmoothServer.feed` reuses any feed whose `stop` is not set).
- **Failure:** A captive portal, a CDN error page or a misconfigured server answers once with `200 text/html`. The
  Feed thread ends, but `feed.stop` is never set, so `SmoothServer.feed()` returns the same dead feed every time.
  Every later request waits for the buffer and gets **503**, even after the internet is back. The station stays
  silent until T-Play restarts.
- **Reproduced:** fake server answering `HTTP/1.0 200 OK` with `text/html` → 503, then
  `state=unsupported, stop=False`. The feed is never replaced.
- **Required fix:** Treat a non-audio answer as a temporary failure. Retry with backoff and count it as a drop.
  Give up only after several non-audio answers in a row. When the thread does end, **always** `self.stop.set()`,
  so the next `feed()` makes a new Feed. The fallback to direct play from item 1 also covers this case.
- **Test:** `test_smooth.py::test_feed_recovers_after_a_non_audio_answer`. The server answers `text/html` first,
  then `audio/mpeg`. A second `urlopen` within ~10 s gets 200 and audio. Also assert that a Feed whose thread has
  ended has `stop.is_set()`.

### 3. Delay mode spins one CPU core at 100% and plays nothing when the recordings cannot be decrypted
- **Where:** `tplay/streambackup.py:467-474` (`DelayServer.serve`: `if not piece: … continue` sleeps only
  when `len(found) == 1`), `:443-449`, `:45-48` (`_machine_id` uses `platform.node()` and `uuid.getnode()`),
  and `tplay/ui.py:1528-1543` (`delay_ready` only lists files and never checks that they can be read).
- **Failure:** The recording key comes from the computer name and `uuid.getnode()`. Renaming the PC changes it.
  So does a different first network adapter (dock, USB Wi-Fi). If no MAC address can be read, `uuid.getnode()` is
  **random on every run**. After that, every recorded piece fails to unseal. `delay_ready` still says yes, because
  the files exist, so `play_index` goes to delay mode. `serve` sends 200 and then loops over the pieces with no
  sleep: one core at 100%, no audio. Each player retry starts another spinning thread, and these threads never end,
  because nothing is ever written that could fail.
- **Reproduced:** three pieces sealed with another key → the client timed out after 3 s, and the server used
  **5.98 CPU-seconds in about 6 s of wall time**.
- **Required fix:**
  1. In `serve`, after a full pass in which no piece could be read, return. Before sending headers, return 404
     when `first is None`. Never `continue` without sleeping or moving forward.
  2. `delay_ready` and `start_backup` must check that the newest piece unseals. Delete or quarantine pieces that
     do not.
  3. Make the key stable. Keep the random 32-byte `key` file as the secret and drop `uuid.getnode()` from
     `_machine_id`. Use only the OS machine id (`/etc/machine-id`, `MachineGuid`, `IOPlatformUUID`), with the
     hostname only as a last resort.
- **Test:** `test_streambackup.py::test_delay_server_gives_up_on_unreadable_pieces`. The repro above, asserting
  404 or connection close within 2 s and `time.process_time()` growth under 0.5 s. Also
  `test_delay_not_ready_when_pieces_unreadable` (`delay_ready` is False), and `test_computer_key_stable` (monkeypatch
  `uuid.getnode` to return different values: same key).

### 4. A schedule or announcement from Talio with a null or odd field stops the scheduler for good
- **Where:** `tplay/schedule.py:62` (`item.get("days", [])` gives `None` → `TypeError`), `:74`
  (`int(item.get("id"))` fails on `"abc"`), `:217`, `:219` (`times` and `days` set to `None`). Also
  `tplay/talio.py:49-82` (`clean_config` does not check `schedule`, `announcements` or `hours` beyond "is a
  list/dict"), and `tplay/ui.py:2142-2165`.
- **Failure:** Talio sends a one-off event as `{"date": "2026-12-24", "days": null, …}`. This is a natural JSON
  shape. `apply_talio_config` saves it, then `reload_schedule` → `run_schedule` raises `TypeError`. From then on
  `run_schedule` (every 15 s), `schedule_summary` and the schedule page raise on every call. Announcements fail
  the same way in `run_announcements` (every 5 s). The bad value is already saved, so a restart does not help.
  The rest of `on_answer` is also skipped: commands in that answer never run (see item 11).
- **Reproduced:** `clean_item({... "days": None, "date": "2026-12-24"})` → `TypeError`; `id: "abc"` →
  `ValueError`; `clean_announcement` with `times: None` or `days: None` → `TypeError`. A copy of the `win` fixture
  calling `apply_talio_config({"schedule": [{… "days": None}]}, "v2")` raised from `schedule_state`.
- **Required fix:** Make `clean_item` and `clean_announcement` total functions. Treat a non-list `days` or `times`
  as `[]`. Wrap the `id` conversion and use 0 on failure. Require `start`/`end`/`times` to be `str`. Run every
  item through them in `talio.clean_config` (and in Import settings), so only cleaned items are stored. Check
  minutes as well (item 17).
- **Test:** `test_schedule.py::test_clean_item_never_raises`. Parametrize over `days` in {None, 5, "0,1", [7, -1]},
  `id` in {"abc", None, 1.5}, `times` in {None, "09:00", [900]}. Each returns a dict or None and never raises.
  `test_talio.py::test_bad_schedule_from_talio_is_dropped`: `apply_talio_config` with such items leaves
  `run_schedule()` working.

### 5. "Quiet" closing mode: after opening time T-Play keeps playing the closed-time music at 20% all day, and the real queue is lost
- **Where:** `tplay/ui.py:1973-1985` (`close_for_now` replaces `self.queue` with the fallback folder, and
  `play_index` → `save_queue` writes it to disk) and `:1907-1916` (the opening branch runs only when
  `not self.active`, but in quiet mode the window is still playing).
- **Failure:** Venue with opening hours, `closed_mode = "quiet"`, and no schedule item at opening time. At closing
  the queue is swapped for the fallback folder at volume 20 and saved over the venue's queue. At opening,
  `key is None` but `self.active` is True, so nothing changes. The quiet folder keeps playing at 20% all day. The
  queue that played before closing is gone, from disk too.
- **Reproduced:** fixture: Night drive at volume 70 at 18:00 → closed at 23:30 (queue `q1.mp3`, volume 20,
  `settings["queue"]` = `q1.mp3`) → at 07:30 the next day: queue `['q1.mp3']`, volume 20, `on_fallback=True`.
- **Required fix:** Before closing, save `(queue, current)` the same way `backup_of` does. At opening (state goes
  from `"closed"` to open), restore that queue and the volume and play it, **whether or not** something is
  playing. `save_queue` must store the saved real queue, not the fallback one, while `on_fallback` is set.
- **Test:** `test_schedule_ui.py::test_quiet_close_then_open_restores_music`. The repro above, asserting the queue
  is back to `n1/n2`, the volume is back to 70, and `settings["queue"]` never held `q1.mp3`.

---

## Medium

### 6. Failing links replace the venue's queue with the fallback folder, and that is saved to disk
- **Where:** `tplay/ui.py:1705-1716` (`handle_error`), `:921-928` (`save_queue` saves whatever `self.queue` holds).
- **Failure:** The internet is down and every link in the queue fails, so `handle_error` sets
  `self.queue = scan_folder(fallback)`. `play_index` → `save_queue` writes the fallback list into
  `settings["queue"]`. When the internet returns, nothing brings the original queue back, and after a restart it is
  gone too. A venue whose music is all links loses its queue after the first long outage. This is the same pattern
  as item 5.
- **Required fix:** Keep `fallback_of = (queue, current)`, the same mechanism as `backup_of`. Make `save_queue`
  store that saved queue. Retry the original queue periodically, for example every 5 minutes, or when
  `Recorder`/connectivity says it is online, and switch back.
- **Test:** `test_ui.py::test_fallback_does_not_overwrite_saved_queue`. FakePlayer fails every link → the fallback
  plays, `settings["queue"]` still holds the links, and after `restore` the links play again.

### 7. Windows: T-Play.exe copied on its own (SPA-MUS: "Failed to load Python DLL …Startup\_internal\python312.dll")
- **Where:** packaging: `.github/workflows/build.yml:78` (PyInstaller one-folder build),
  `packaging/windows/T-Play.iss` (nothing about the Startup folder), `README.md` "Get the app" (the portable zip is
  described as "the same app without installing", with no warning).
- **What happened:** Someone copied `T-Play.exe` into `shell:startup`. A one-folder PyInstaller exe needs the
  `_internal` folder next to it, so the bootloader fails **before any Python runs**. That copy can never show its
  own clearer message. T-Play's own "Open T-Play when I log in" is correct: it uses `HKCU\…\Run`
  (`autostart.py:258-263`) pointing at the installed exe.
- **Answer to the brief:** the copied exe cannot detect itself. The fix belongs in the installer, in the
  **installed** copy, and in the README:
  1. Installer: `[InstallDelete] Type: files; Name: "{userstartup}\T-Play*.exe"` (and `{commonstartup}` when
     installing for all users). Optionally add a `[Tasks]` entry "Start T-Play when I log in" that writes the same
     `Run` value the app writes (`"{app}\T-Play.exe" --autoplay`). The app must then read that state back (item 8).
  2. App, Windows only, at start: look in `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup` (and the
     common Startup folder) for `*.exe` files whose version info or name is T-Play and which have no `_internal`
     folder beside them. If one is found, show a single dialog ("A copy of T-Play in your Startup folder cannot
     start…"). Offer to move it to `%APPDATA%\T-Play\removed-startup\` and turn on Open-at-login. Log it.
  3. README: add a troubleshooting entry with the exact error text, and the rule "never copy T-Play.exe; use
     Settings → Open T-Play when I log in, or copy a *shortcut*". Add the same warning to the portable zip
     (a `READ ME.txt` inside the zip).
- **Test:** `test_core.py::test_finds_broken_startup_copy`. Pure function `autostart.broken_startup_copies(folder)`
  on a tmp folder holding `T-Play.exe` without `_internal` → listed; with `_internal` → not listed;
  `Shortcut.lnk` → not listed. This works on every OS. There is no automated test for the installer change: check
  it by hand on Windows.

### 8. "Open at login" is never checked against the real login entry, so the entry goes stale
- **Where:** `tplay/autostart.py:234-237` (records `sys.executable` once), `tplay/ui.py:1115-1127` and
  `:3287-3293` (write only when the box is toggled), `:363` and `:2599` (the box shows the *setting*, not
  `autostart.is_enabled()`).
- **Failure:** Three ways the entry ends up wrong:
  - The user turns it on while running from the portable folder, from Downloads, or on macOS from the mounted DMG
    (`/Volumes/T-Play/T-Play.app/...`). Later they install properly, or the DMG is ejected. The login entry still
    points at the old path, so T-Play does not start after a reboot, while Settings still shows "On".
  - The entry is removed outside the app (uninstall of a previous version, a cleanup tool). Settings still shows
    "On".
  - An installer task from item 7 would cause the opposite mismatch.
- **Required fix:** At start (main window and each zone), if `start_at_login` is on, call `autostart.enable(zone=…)`
  again whenever the stored command differs from `autostart.command(zone)` or the entry is missing. Add a
  `autostart.current_command()` reader for that. On macOS, refuse to enable while running from `/Volumes/` or an
  App Translocation path, and say why.
- **Test:** `test_core.py::test_login_entry_is_rewritten_when_the_app_moved` (Linux and mac paths using `home=tmp`).
  Write an entry with an old command, run the reconcile function, and assert the file now holds `command()`. Also:
  if the entry is missing and the setting is on, it is recreated.

### 9. Talio "refused / revoked / wrong join code": no way out, a misleading message, and polling for ever
- **Where:** `tplay/talio.py:111-121` (a 403 body's `join_error` is ignored; 401/403 are retried every 30 s for
  ever), `:294-307` (`describe`), `tplay/ui.py:3054-3082` (Connect now) and `:2668` (the status label is set once
  when the dialog opens and never refreshed).
- **Failure:**
  - A wrong join code gets `403 {"join_error": true}` (docs/TALIO-API.md:188). T-Play shows "Refused in Talio."
    (or a `detail`, if one is sent) and keeps sending the wrong code every 30 s.
  - A device an administrator refused or deleted gets 401/403 for ever. The only way out is to empty the
    "Device key" field by hand, which is not explained anywhere.
  - The status text in Settings does not update while the window is open.
- **Required fix:** In `sync`, raise distinct errors: `JoinCodeError` (403 + `join_error`) and `RefusedError`
  (401/403). Then:
  - After a wrong code, show "The join code was not accepted — check it in Talio › Locations & players". Stop
    sending the code until the user changes it.
  - After refused or revoked, back off (for example every 10 minutes). Show "Refused in Talio" with a **Join again**
    button that makes a new device key and, if a code is typed, uses it.
  - Refresh `talio_state` with a 2 s QTimer while the dialog is open.
- **Test:** `test_talio.py::test_wrong_join_code_is_reported_and_not_resent`. A local HTTP stub returns
  `403 {"join_error": true}`: `describe()` mentions the join code, and the next body has no `join_code`.
  `test_refused_backs_off`: the timer interval grows after a 401. `test_join_again_makes_new_token`.

### 10. Every 30-second Talio sync uploads the whole settings, playlists included (up to 400 KB)
- **Where:** `tplay/talio.py:197-202` (`body` calls `talio_status()` every time), `tplay/ui.py:2167-2207`
  (`status["settings"]` includes `playlists` whenever the total is under `MAX_REPORTED_BYTES = 400_000`, plus a
  300-item `queue` and 40 log lines).
- **Failure:** A zone with large playlists sends close to 400 KB every 30 s: about **1.1 GB a day per zone**. The
  owner reported unstable internet, and this upload competes with the live stream on that same connection.
- **Required fix:** Send `settings`, `queue` and `log` only when they change (a hash of each, sent at least every
  10 minutes), or when Talio asks (`"want": ["settings"]` in its answer). Every sync sends only `status` without
  them. Document the change in docs/TALIO-API.md.
- **Test:** `test_talio.py::test_unchanged_settings_are_not_resent`. Build `body()` twice with no change: the second
  body has no `settings` and no `queue`. Change one setting: `settings` comes back.

### 11. An error while applying Talio settings drops that answer's commands, and a failed save can undo Talio's settings
- **Where:** `tplay/talio.py:238-243` (no try around `apply_talio_config` or the commands loop), `tplay/ui.py:2151`
  (`backup.make` can raise `OSError` on a full or locked disk), `:2160` then `:2227-2233` (`reload_schedule` reads
  the schedule **back from disk**, and `save_queue` at `:921-928` swallows `OSError`).
- **Failure:**
  - Any exception in `apply_talio_config` (item 4, a disk error in `backup.make`) skips every command in the same
    answer ("play", "volume", …). No result is sent, so Talio shows them as never answered.
  - If saving fails, `reload_schedule` overwrites the schedule Talio just sent with the old one from disk, without
    any message.
- **Required fix:**
  - Wrap `backup.make` in try/except and log the error. In `on_answer`, run config and commands in separate
    try blocks, and report config errors as a result entry (`{"config_error": …}`).
  - Add a `reload_schedule(from_disk=False)` mode for in-process callers. Only the IPC "reload" message should
    re-read the disk.
- **Test:** `test_talio.py::test_commands_still_run_when_config_fails`. Monkeypatch `backup.make` to raise
  `OSError`: a `volume` command in the same answer is still applied and reported ok.
  `test_talio_schedule_survives_failed_save`: monkeypatch `Settings.save` to raise: after `apply_talio_config`,
  the schedule held in memory is the one from Talio.

---

## Low

### 12. Errors are swallowed without any trace on the venue computer
- **Where:** `tplay/smooth.py:68-72`, `tplay/streambackup.py:250-254`, `tplay/awake.py:357-359`,
  `tplay/cache.py:118-121` (Downloader), `tplay/settings.py:149-150`, `tplay/talio.py:291-292`.
- **Failure:** When smooth or the recorder cannot connect (items 1 and 2), when keep-awake fails, or when a download
  fails, the reason is thrown away. Nothing reaches `t-play.log`, the status Talio sees, or the screen. Items 1–3
  could not be diagnosed from the field for this reason.
- **Required fix:** Keep a `last_error` on Feed, Recorder, KeepAwake and Downloader. Write it to `applog` once per
  change of reason, not on every retry. Include it in `talio_status()` (`smooth.error`, `backup.error`,
  `awake.error`).
- **Test:** `test_smooth.py::test_feed_keeps_last_error`. Point it at a closed port: `info()["error"]` is non-empty
  within 3 s. Do the same for KeepAwake with a runner that raises.

### 13. Keep-awake: on Linux the sleep block outlives a crash, and Talio cannot turn it off at once
- **Where:** `tplay/awake.py:348-355` (`systemd-inhibit … sleep infinity` is a separate process that does not end
  when T-Play dies), `tplay/ui.py:1791-1826` (`settings_changed` never calls `awake.set(False)` when
  `keep_awake` turns off; only the Settings dialog does that, at `:3275`).
- **Failure:**
  - If T-Play crashes or is killed, the computer stays blocked from sleeping until reboot.
  - `keep_awake: false` from Talio has no effect until playback stops for 2 minutes.
- **Required fix:**
  - Linux: wrap the inhibitor so it ends with T-Play. Run `systemd-inhibit … tail --pid=<T-Play pid> -f /dev/null`
    (or `sh -c 'while kill -0 PID; do sleep 30; done'`).
  - In `settings_changed`, if `keep_awake` is off, call `self.awake.set(False)`.
- **Test:** `test_awake.py::test_linux_inhibitor_tied_to_our_pid` (the command contains `--pid=<os.getpid()>`).
  `test_ui.py::test_keep_awake_off_from_talio_releases_at_once`.

### 14. Uninstalling leaves the zones' login entries behind
- **Where:** `packaging/windows/T-Play.iss` `[Registry]` removes only the value `T-Play`. Zones write
  `T-Play (Lobby)` and similar (`autostart.py:229-231`).
- **Failure:** After uninstalling, each zone keeps a Run entry pointing at a deleted exe, which fails at every
  login.
- **Required fix:** In `[Code]` `CurUninstallStepChanged(usUninstall)`, enumerate
  `HKCU\…\Run` and delete the values named `T-Play (*)`.
- **Test:** Manual check on Windows. Add a note to the release checklist.

### 15. `talio.secure()` allows plain http to hosts that only *start with* localhost or 127.0.0.1
- **Where:** `tplay/talio.py:90`. The test is
  `startswith(("http://127.0.0.1", "http://localhost"))`.
- **Failure:** `http://localhost.example.com/…` or `http://127.0.0.1.nip.io/…` keeps plain http, so the device
  token travels unencrypted. Only a local user can set `talio_url`, so the risk is small.
- **Required fix:** Parse with `urlparse`. Allow http only when `hostname in ("127.0.0.1", "localhost", "::1")`.
- **Test:** `test_talio.py::test_secure_only_exact_localhost`.

### 16. Windows: zones "Lobby" and "lobby" share one folder but are treated as two zones
- **Where:** `tplay/zones.py:24-27` (`safe_name` keeps the letter case), `:50-53` (`instance_name` hashes the
  case-sensitive `abspath`).
- **Failure:** On Windows's case-insensitive disks, both names open the same settings folder under two different
  single-instance names. Two copies then run on one `settings.json`. They play twice and overwrite each other's
  saves.
- **Required fix:** Hash `os.path.normcase(os.path.abspath(folder))`. In "Add zone…", refuse a name that matches an
  existing zone ignoring case.
- **Test:** `test_zones.py::test_instance_name_ignores_case_on_windows` (monkeypatch `os.path.normcase` to
  `str.lower`).

### 17. Schedule times such as "07:75" or "7:5" are accepted
- **Where:** `tplay/schedule.py:27-34` (`minutes`). Also used by announcements, opening hours, and Talio schedules.
- **Failure:** `minutes("07:75")` returns 495, which is 08:15. A typo, or a bad value from Talio, plays at a time
  nobody chose.
- **Required fix:** Require `^\d{1,2}:\d{2}$`, `0 <= m < 60`, and either `h <= 23` or exactly `24:00`.
- **Test:** `test_schedule.py::test_minutes_rejects_bad_times`.

### 18. A volume band with the same from and to time never applies
- **Where:** `tplay/ui.py:1353-1358` (`start <= now < end` is always false when `start == end`).
- **Failure:** Talio accepts `{"from": "00:00", "to": "00:00", …}` (talio.py:70). The schedule treats end ≤ start
  as running through midnight, so the same times there mean a full day. For volume bands they mean never. The
  limit is silently ignored.
- **Required fix:** Treat `from == to` as all day, the same as the schedule. Or reject it in `clean_config` with a
  reason. Pick one and document it in TALIO-API.md.
- **Test:** `test_volume_bands.py::test_equal_from_to_means_all_day`.

### 19. Open files and sockets (the 22 ResourceWarnings)
- **Where:** tests: `test_setup_backup.py:41`, `test_streambackup.py:112`, `test_updater.py:84,125,128,199`,
  `test_zones.py:52,64` (`open(...).read()` with no `with`). Product: unclosed sockets reported at `cache.py:100`
  and `netcontrol.py:121`, and one fixture socket. Also `subprocess 1504 is still running` (a test leaves a
  helper process running).
- **Failure:** None for users. It is noise that can hide real leaks, and on Windows CI an open file can make
  later file operations fail.
- **Required fix:** Use `with` blocks or `Path.read_text()` in the tests. Close the HTTP servers and
  `ControlServer` in the fixtures. Wait for the updater helper in `test_updater`.
- **Test:** Run `python -m pytest -W error::ResourceWarning`. It must pass.

---

## Could not verify (needs the Talio server, Windows or a real station)

1. **Join code typed while the zone is already waiting.** The UI says "Waiting for approval… Or type the location's
   join code here" (`talio.py:300-302`). The API doc says a code only works for "a T-Play whose device key Talio
   does not know yet" (TALIO-API.md:187). If the server follows the doc, the hint in the UI never works. Check
   against the Talio function, then fix either the hint or the client (send a new key together with the code).
2. **The join code is sent on every sync for ever** (`talio.py:133-134`). This is harmless only if the server
   ignores the code for approved keys. If Talio rotates a location's code, could an approved zone be refused?
3. **The 30 s fill before a new station plays** (`smooth.py:209-213`). Every new station waits up to
   `seconds + 15` before the first byte reaches the player. I could not confirm whether Qt's FFmpeg backend gives
   up on a slow first byte on Windows or macOS. Test with a real station on both.
4. **Windows-only code paths** (`awake.py` `SetThreadExecutionState`, the `winreg` parts of `autostart.py`, the
   Inno installer, `install_kind`). These were read but not run: `tests/test_core.py:116` is skipped on Linux.
5. **`uuid.getnode()` stability on the venue PCs** (item 3, cause). The spin is confirmed. How often the key
   actually changes in the field is not.
6. **Connect now leaving an orphan device.** Settings → Connect now makes a new key with `"test": true`. If the
   user then presses Cancel, that key is thrown away. Whether Talio lists such test joins as waiting players
   depends on the server.
