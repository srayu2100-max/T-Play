# Review of `claude/fix-all-errors` (8 commits, main..HEAD)

Advisor review, 12 Dec 2026. I changed no product code and no git state. Everything I checked by running ran from
`/tmp`.

## What I ran

- **The worker's test-count claim is true.** `QT_QPA_PLATFORM=offscreen python -m pytest -q` gives
  **445 passed, 1 skipped**, as it said.
- **The new tests fail without the fixes.** I ran the branch's `tests/` against **main's** `tplay/` (exported
  with `git archive`): 161 failed, 284 passed. A new test fails for every numbered item except 14 (the installer,
  which can only be checked by hand on Windows) and 19 (test hygiene). So the new tests do fail when the fixes are
  missing.
- **Extra checks of my own** (scripts in /tmp, not committed):
  - a restart during "quiet" closing hours, using the `win` fixture (finding H2);
  - a stream folder that holds both old-key and new-key recordings, passed to `streambackup.usable_pieces`
    (finding H3).
- **Files read in full:**
  - every diff in the 8 commits;
  - `talio-enterprise-suite/supabase/functions/talio-tplay/index.ts`;
  - the parts of `src/tplay/TPlay.tsx` that read `status.settings`, `status.queue` and `status.log`.

## Verdict: **ready after fixes**

The T-Play side is mostly right, and its tests are real. Two things must happen before release:

- **C1:** the Talio function and web app must change **before** this T-Play version ships. Without that change,
  sending from Talio can wipe a venue's schedule and playlists.
- **H1–H3** must be fixed in T-Play.

The Medium items should be fixed in the same round. The Low items can wait.

---

## Critical

### C1. Talio drops the settings, queue and log that T-Play now sends only sometimes, and can then overwrite a zone's set-up with blanks
- **Where (Talio):**
  - `supabase/functions/talio-tplay/index.ts:108`: `status: obj(b.status)` replaces the stored status completely on
    every sync. The function also never sends `want`.
  - `src/tplay/TPlay.tsx:248`: the Zone page reads `status.settings`, `status.queue` and `status.log` straight from
    the stored state.
  - `:578` (`reported` in MusicSetup), `:608` (copying a set-up to other zones), and `:889` with `:922`
    (`configOf`, used by Library › "Send to zones").
- **Why this is new:** with item 10, T-Play sends `settings`, `queue` and `log` only on the first sync, when one
  changes, every 10 minutes, or when asked. The function stores the status as received, so for about 19 of every
  20 syncs the stored status has none of the three.
- **Failure:**
  1. The Zone page shows "The queue shows when the zone reports it", and the log button disappears, most of the
     time.
  2. `configOf(p)` becomes `{...blankConfig(), ...(nothing), ...p.config}`. Take a zone that was set up on the
     computer and never from Talio (`p.config` is `{}`). Library › Send "Jazz" to that zone sends a full config with
     `schedule: []`, `announcements: []`, `playlists: {Jazz}`, `volume: 60`, `max_volume: 100` and the default hours.
     T-Play accepts all of it. The venue's own schedule, playlists and limits are **wiped**.
  3. MusicSetup and "copy to zones" open with the defaults instead of what the zone really uses. Saving then pushes
     those defaults. For other zones, the OWN_KEYS fall back to blank, so the sound output and fallback folder are
     reset.
- **Required change, in the Talio repo, deployed before the T-Play release:**
  1. In `index.ts`, keep the last value of each of the three:
     ```ts
     const prev = obj(state.status), cur = obj(b.status);
     for (const k of ["settings", "queue", "log"]) if (!(k in cur) && k in prev) cur[k] = prev[k];
     // … status: cur
     ```
     Do this for `event: "shutdown"` as well.
  2. Answer with `want: [...]` for each of the three that the stored state lacks. This covers newly approved zones
     (see H1).
  3. In `TPlay.tsx`, `configOf`, `doSend`, MusicSetup `save` and "copy to zones" must refuse to send when the zone
     has never reported `settings` and `p.config` is empty. Show "Waiting for the zone to report its set-up"
     instead. This guard belongs there anyway: before this branch, the same blank send was possible in the first
     30 s after a zone was approved.
- **Tests (Talio):**
  - Function test: sync 1 has `status.settings`; sync 2 does not. The stored `tplay_state.status.settings` is still
    the value from sync 1. A state with no settings gets `want` containing `"settings"`.
  - UI test: Library "Send to zones" to a zone with no reported settings and an empty `p.config` sends nothing and
    shows the waiting message.

## High

### H1. A zone approved after waiting sends no settings, queue or log for up to 10 minutes
- **Where:** `tplay/talio.py:235-252` (`trim` records each part as sent whenever it goes into the body) and
  `:301-303` (`on_answer` returns early on `pending` without clearing `self.sent`).
- **Failure:**
  1. While the zone waits for approval, every sync body carries the three parts, and `trim` marks them as sent.
  2. The function ignores the status of waiting devices (`index.ts:53-78`).
  3. After approval, the first approved syncs leave the three parts out, because nothing changed and 10 minutes
     have not passed.
  4. Talio has no copy at all, so even with C1's merge the web shows blanks, and the wipe in C1 is possible. This
     window is exactly when an administrator sets up the newly approved zone.
- **Required fix:**
  - In `on_answer`, `if self.pending: self.sent.clear()`. Clear it also when `pending` goes from True to False.
  - Talio's `want` from C1.2 is the second line of defence.
- **Test:** `test_talio.py::test_parts_are_sent_after_approval`. The fake answers `pending` twice, then a normal
  answer. The first approved body has `settings`, `queue` and `log`.

### H2. A restart during "quiet" closing hours leaves the volume at 20% the next day
- **Where:** `tplay/ui.py:2082-2093` (`close_for_now`). `volume_before_closed` lives only in memory. Meanwhile
  `volume.setValue(20)` → `set_volume` writes `settings["volume"] = 20`, and `save_queue` saves it to disk.
- **Failure:** Venue PCs often restart at night (Windows Update, a power cut). After the restart:
  1. `close_for_now` runs again and records `volume_before_closed = 20`.
  2. At opening the queue comes back, but the volume is "restored" to 20.
- **Reproduced:** Night drive at 70 → closed at 23:30 → a new `MainWindow` at 02:00 → at 07:30 the queue is
  `n1, n2` (correct) but the volume is **20**. The brief asked for "no volume left at 20%", so this case is not met.
- **Required fix:** Store the volume from before closing in the settings (a new key `volume_before_closed`, -1 for
  none, never exported). Or keep `settings["volume"]` at the pre-close value while closed and set only the player
  to 20. Restore it at opening, clear it, and apply it in `play_scheduled` too.
- **Test:** `test_schedule_ui.py::test_restart_while_closed_quiet_restores_volume`. The scenario above, asserting
  the volume is 70 at 07:30.

### H3. Item 3 is only half fixed: recordings made with the old key stay on disk and still disrupt delay mode and the offline backup
- **Where:**
  - `tplay/streambackup.py:165-184`: `usable_pieces` deletes unreadable pieces only when the **newest** piece is
    unreadable.
  - `tplay/ui.py:1615-1633`: `delay_minutes_now` and `delay_url` still use `pieces()`.
  - `DelayServer.serve`: it skips unreadable pieces at 0.2 s each.
- **Why it affects every existing install once:** `_machine_id()` no longer uses the hostname or `uuid.getnode()`,
  so after upgrading **every existing recording is unreadable**. The worker's own note in `_machine_id` says so.
- **Failure:**
  1. A minute after the upgrade the recorder writes a new, readable piece. From then on `usable_pieces` sees a
     readable newest piece and returns **all** pieces, old ones included. Nothing is deleted.
  2. `delay_minutes_now` counts the unreadable minutes, so delay mode starts at once at the full delay. The player
     then starts from the newest piece, nearly live, with no protection.
  3. During an internet drop, a replay round reads every old piece: about 1 MB read plus an HMAC check plus 0.2 s
     each. With the default 700 minutes kept, that is roughly **140 s of silence per round**, so the player starves.
  4. `start_backup` builds a queue full of unreadable pieces.
  5. This lasts until `prune` removes the old pieces, up to about 12 hours.
- **Reproduced:** 15 old-key and 5 new-key pieces → `usable_pieces` returned **20 of 20** and deleted none.
- **Required fix:** Write a fingerprint of the derived key (for example the first 8 bytes of
  `blake2b(key, person=b"tpb-id")`) to `stream-backup/key.id`. When the current fingerprint differs, delete every
  `*.tpb` in every stream folder **once** and write the new fingerprint. Make `delay_minutes_now`, `delay_url` and
  `DelayServer.listing` use only readable pieces. `DelayServer.listing` can cache readability by name and mtime.
- **Test:** `test_streambackup.py::test_key_change_clears_old_pieces_once`. Write pieces with key A, change the
  machine id, call the new check: every A piece is gone, B pieces are kept, and a second call deletes nothing.
  Also `test_delay_minutes_ignore_unreadable` (15 unreadable plus 5 readable gives at most 4 minutes).

## Medium

### M1. Re-checking the login entry skips the disk-image check, so running T-Play once from the DMG breaks a good entry
- **Where:** `tplay/autostart.py:136-145`. `reconcile` calls `enable(platform, home, cmd, zone)` with `cmd` already
  set, and `enable` only calls `unsuitable_location` when `cmd is None`.
- **Failure:** On a Mac whose login entry points at `/Applications/T-Play.app`, someone opens T-Play once from the
  mounted DMG. Six seconds later `check_login_entry` rewrites the entry to `/Volumes/T-Play/...`. This is the very
  case item 8 was meant to prevent.
- **Required fix:** At the start of `reconcile`, return False if `unsuitable_location(...)` is non-empty, or move
  that check into `reconcile` and keep it in `enable` for every caller.
- **Test:** `test_core.py::test_reconcile_never_writes_a_disk_image_path`. Monkeypatch `sys.executable` to a
  `/Volumes/...` path with platform darwin: the entry stays unchanged.

### M2. The Startup-copy question appears in every zone window, at every login, until it is accepted
- **Where:** `tplay/ui.py:268-271` and `:1139-1175`. `check_login_entry` runs in every `MainWindow`, including each
  `--zone` process.
- **Failure:**
  - With three zones that open at login, the venue sees the same dialog three times, at every login.
  - If the user answers No, or the move fails, the question returns at the next login. The move fails for the
    all-users Startup folder without administrator rights, and that failure is only logged.
- **Required fix:**
  - Run the cleanup only in the main window (`not self.zone`).
  - Remember paths the user declined (a setting).
  - When the move fails with a permission error, say plainly that an administrator must remove the file, and name
    the folder.
- **Test:** `test_ui.py::test_startup_copy_question_only_in_main_window_and_once`.

### M3. While the fallback folder plays because the queue failed, every 5 minutes the whole failing queue is tried, with gaps in the music
- **Where:** `tplay/ui.py:1823-1828` (`tick` → `restore_from_fallback`) and `:1792-1803`.
- **Failure:** The internet is still down. Every 5 minutes the fallback music stops and each queued link is tried
  in turn until all fail, then the fallback starts again. Offline, failures from a DNS error are quick. On a
  captive portal or a half-working link, each attempt can take the player's full network timeout, so there are
  **repeated silences of many seconds**.
- **Required fix:** Check reachability **in the background** before switching back. For example, a 5 s HEAD or GET
  of the first link in the held queue on a thread, or `Recorder` or connectivity reporting it is online. Restore
  only when the check succeeds, so the fallback keeps playing until then.
- **Test:** `test_schedule_ui.py::test_fallback_retry_does_not_interrupt_while_links_still_fail`. Monkeypatch the
  check to False: after `fallback_retry_at`, `tick` keeps the fallback track playing and the player gets no new
  `play` call.

### M4. The "refused" state ignores fixes typed in Settings
- **Where:** `tplay/talio.py:218-228` (`restart` keeps the 10-minute interval and skips the immediate sync while
  `error_kind == "refused"`), `tplay/ui.py` `talio_join_again_clicked`, and the SettingsDialog `accept` handler.
- **Failure:**
  - The user changes the Device key, the Talio address or the join code and presses Done. `settings_changed` →
    `restart()` still treats the zone as refused, so nothing is tried for 10 minutes and the old "Refused" text
    stays.
  - "Join again" uses `settings["talio_join_code"]`, not the code typed in the dialog. The API doc
    (TALIO-API.md, "Refused devices") says it uses the typed code.
- **Required fix:**
  - In `accept`, if the token, URL or join code changed, reset `error_kind`, `last_error` and `rejected_code` before
    `settings_changed`.
  - `talio_join_again_clicked` must first save `clean_code(self.talio_code.text())` into the settings.
- **Test:** `test_talio.py::test_editing_the_key_after_refused_retries_at_once` and
  `test_join_again_uses_the_typed_code`.

## Low

### L1. Installer: `{commonstartup}` in a per-user install, and a whole working T-Play folder inside Startup
- **Where:** `packaging/windows/T-Play.iss` `[InstallDelete]`.
- **What I found:** The Inno Setup docs do not say what a `{common…}` constant does in non-administrative install
  mode ([Constants](https://jrsoftware.org/ishelp/topic_consts.htm),
  [Non Administrative Install Mode](https://jrsoftware.org/ishelp/topic_admininstallmode.htm)). They only say that
  the `{auto…}` forms map to the user folders in that mode. The comment in the script ("skipped silently") is
  therefore unverified. The wildcard also deletes `T-Play.exe` from a Startup folder that holds a whole working copy
  with `_internal`.
- **Fix:** Use `{autostartup}` plus `{userstartup}`. Check the compile output for warnings with `iscc`, and run one
  per-user install by hand on Windows. The rest of the Pascal is valid as written:
  - `CurUninstallStepChanged`, `RegGetValueNames`, `TArrayOfString`, `Pos(...) = 1` and `RegDeleteValue` are all
    correct;
  - quoting is fine;
  - `READ ME.txt` is copied with a quoted path in `build.yml`.

### L2. All-users uninstall removes the administrator's zone entries, not the user's
- **Where:** `packaging/windows/T-Play.iss`, `CurUninstallStepChanged`.
- **Failure:** In an elevated all-users uninstall, `HKCU` is the elevated account's hive. The real user's
  `T-Play (Zone)` Run entries stay. The existing `[Registry]` line had the same limit. Document it.

### L3. After the second smooth-stream failure, delay mode and backup are skipped for that one retry
- **Where:** `tplay/ui.py:1661-1673`. The smooth-fallback branch returns before the `delay_ready` and `start_backup`
  checks.
- **Failure:** During a real outage the recording takes over one retry later than before, a few seconds.
- **Fix:** Check `delay_ready` first, then switch smooth off.

### L4. A Talio config that fails before its version is saved is applied again every sync
- **Where:** `tplay/talio.py` `on_answer` and `ui.py` `apply_talio_config`.
- **Failure:** If `apply_talio_config` raises before `talio_config_version` is set, Talio sends the same config
  every 30 s. Each time a `before-talio` backup is written and a config error is reported, about 2,880 backup files
  a day.
- **Fix:** Set the version, or remember the failed version, so a failing version is tried at most once an hour.

### L5. Adding songs while the fallback folder plays drops the held queue
- **Where:** `ui.py` `on_loaded` (`on_fallback = False` clears `fallback_of`).
- **Failure:** The held queue is lost. This matches the old behaviour, but it is now avoidable.
- **Fix:** Restore the held queue first, then append the new songs.

### L6. Stricter `minutes()` hides some saved times
- **Where:** `schedule.py` `minutes()`.
- **Failure:** Saved items with forms the old parser accepted (" 07:30", "7:5") now disappear silently after the
  upgrade. The local UI writes `HH:MM`, so this is unlikely. Mention it in the release notes.

---

## Answers to the coordinator's specific questions

- **(a) Do the fixes remove the defects, and would the tests catch their absence?** Yes for items 1, 2, 4–18, with
  tests that fail on main. Item 3 is only partly fixed (H3), and two new bugs came in: M1 and H2. H2 is a gap in the
  item 5 fix that I found by testing.
- **(b) Item 5/6 fallback mechanism.** No queue is lost, and no tight loop happens. The retry runs every 5 minutes
  and only while something is playing. But the volume stays at 20% after a restart during closing hours (H2), and
  the retry causes gaps while offline (M3).
- **(c) Item 10, sending only on change.** T-Play does what it should: it sends on change, on `want`, every 10
  minutes, and everything after a failed sync, and a test covers it. Pending answers are a gap (H1). **The Talio
  side is not ready:** it neither keeps the last values nor sends `want`, and the web UI can then push blank
  set-ups (C1).
- **(d) Item 3, old recordings.** They are **not** cleared safely once. They are cleared only while the newest piece
  is unreadable, which stops being true one minute after recording resumes (H3).
- **(e) Item 7, Windows code and installer.**
  - The Python is correct: `startup_folders`, `broken_startup_copies` and `set_aside`. Problems: the question
    repeats in every zone window (M2), and the login check skips the disk-image test (M1).
  - The Pascal is valid. One installer item still needs a hand test on Windows (L1).
- **(f) Items 9 and 11, error handling.**
  - Join-code errors and refusals are now told apart and backed off as intended.
  - Commands still run when the config fails, and `reload_schedule(from_disk=False)` is right.
  - Remaining gaps: M4 and L4.
- **(g) New bugs from the fixes:** H2 (partly; the restart case was never handled), H3, M1, M2, M3 and L3.

---

# Round 2: re-review of T-Play `8a55a37` and Talio `2b99c21`

Advisor, 12 Dec 2026. I changed no product code and no git state. Scratch checks ran from `/tmp`.

## What I ran

- **T-Play tests:** `QT_QPA_PLATFORM=offscreen python -m pytest -q` gives **455 passed, 1 skipped**, as claimed.
- **Talio tests:** `CHROME=/opt/pw-browsers/chromium-1243/chrome-linux64/chrome node tests/tplay.mjs` gives
  **PASS**. This includes the new check "a zone with no known settings gets nothing". `bundle.html` was rebuilt and
  contains the new message.
- **H3 check:** 195 old-key pieces and 5 new-key pieces of 1 MB each, passed to `usable_pieces`.
  - The first call deleted all 195 old pieces in 0.26 s (warm disk cache) and kept the 5 new ones.
  - Later calls take about 23 ms each.
- **Files read:** the full diffs of both commits; the `.iss` `[Code]` section; `index.ts` with the merge and
  `want`; and the `TPlay.tsx` guard.

## Each round-1 finding

| Finding | Holds? | Notes |
|---|---|---|
| C1 (Talio keeps settings/queue/log, answers `want`, UI guard) | **Yes** | `index.ts:105-116`: a missing or null `settings`/`queue`/`log` is taken from the stored state, also on `shutdown`. `want` lists what neither the sync nor the stored state has. Waiting and join-code-error answers return before this code (lines 41 and 53-78), so they cannot store or erase anything. Stored size is unchanged: the same three fields as before, just carried forward. The guard (`hasSettings`) passes every zone that has reported once or has a set-up from Talio, so normal zones are not blocked. Deploy order still matters: the function must be live before this T-Play version reaches venues. |
| H1 (send everything after approval) | Yes | `talio.py:303`, `self.sent.clear()` on `pending`. Test: `test_parts_are_sent_after_approval`. |
| H2 (volume after a restart while closed) | Yes | `volume_before_closed` is now a setting (not exported). `test_restart_while_closed_quiet_restores_volume` runs my round-1 scenario and asserts 70. |
| H3 (old recordings) | Yes, with two notes (R2-L1, R2-L2) | `ensure_key_id` keeps a fingerprint in `key.id` and, when it changes, deletes unreadable pieces once in every stream folder. Delay mode, `delay_url`, the backup and `DelayServer` (via `bad`) now count only readable pieces. |
| M1 (disk-image path) | Yes | `reconcile` returns early for a disk-image path. Test: `test_reconcile_never_writes_a_disk_image_path`. |
| M2 (Startup-copy question repeated) | Yes, with a note (R2-L3) | A 6-hour mark file plus `startup_copy_declined`. A failed move is explained once. |
| M3 (fallback retry gaps) | **Partly** (R2-M1) | The background probe works and the fallback music is not interrupted. But the probe has an SSL problem in packaged builds. |
| M4 (refused state ignores fixes) | Yes | `reset_errors()` in `accept` when the key, address or code changes. Join again saves the typed code first. |
| L1 (installer) | Yes | See the `.iss` review below. |
| L2 (all-users uninstall) | Comment only | Acceptable. |
| L3 (smooth fallback order) | Yes | `delay_ready` and `start_backup` now come before the smooth fallback. |
| L4 (failing config re-applied) | Yes | `failed_config` blocks the same version for an hour. |
| L5, L6 | Skipped | Acceptable for this release. |

### `.iss` `[Code]` review (cannot be run here)

`RemoveBrokenStartupCopies` is correct:

- It is declared before `CurStepChanged`, which calls it.
- `Find.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0` parses as `(… and …) = 0`, because Pascal's `and` binds
  tighter than `=`.
- `FindFirst`/`FindNext` sit in a `repeat … until not FindNext` loop, with `FindClose` in `finally`. The loop only
  runs when `FindFirst` succeeded.
- `DeleteFile` gets a full single path, never a wildcard.
- A folder that has `_internal` is skipped, and `.lnk` shortcuts never match `T-Play*.exe`.
- The `[InstallDelete]` section is gone, so the unclear `{commonstartup}` case no longer arises.
- Calling it for both `{userstartup}` and `{autostartup}` is harmless in a per-user install, where they are the
  same folder.

Still to do: one manual all-users install on Windows before release.

## New findings

### Medium

**R2-M1. The fallback probe ignores T-Play's certificate list, so in the packaged macOS app an HTTPS queue never comes back**
- **Where:** `tplay/ui.py:1853-1867` (`queue_reachable`) calls `urllib.request.urlopen(request, timeout=5)` with no
  `context=ssl_context()`.
- **Failure:** `net.py` exists because the packaged app cannot always find the system's certificates; the build has
  a check for this on macOS and Linux. Without T-Play's own list (certifi), every HTTPS probe fails with a
  certificate error. The probe answers False every 5 minutes for ever, and the fallback folder plays until the
  schedule changes or T-Play restarts, even though the internet is back. The unit tests replace `queue_reachable`
  with a stub, so they cannot catch this.
- **Fix:** `urlopen(request, timeout=5, context=ssl_context())`. Also send the app's `USER_AGENT`. Treat an
  HTTPError response (4xx/5xx) as "reachable but broken" or "not", consistently with how `handle_error` would
  treat that link.
- **Test:** `test_schedule_ui.py::test_queue_reachable_uses_tplays_certificates`. Monkeypatch
  `urllib.request.urlopen` to record its keyword arguments: `context` is `net.ssl_context()`. Also add one real
  call against a local `http.server` returning 200, so `queue_reachable` itself is tested at least once.

### Low

**R2-L1. The one-time clean-up of old recordings runs on the window's thread**
- **Where:** `streambackup.py:165-196` (`ensure_key_id`), reached from `usable_pieces`, from `delay_ready`, from
  `check_delay` and `play_index` on the GUI thread.
- **Failure:** On the first start after the update, a computer with the default 700 minutes recorded reads and
  checks about 700 MB. My check took 0.26 s for 200 MB with a warm cache; a cold hard disk could freeze the window
  for several seconds. This happens once. The music keeps playing, because the player runs separately.
- **Fix:** Run `ensure_key_id` once from the Recorder's thread, or from a thread started when the window opens.
  Until it has finished, have `usable_pieces` return `[]`.

**R2-L2. The machine id is worked out again on every call, which on macOS starts `ioreg` every time**
- **Where:** `computer_key` → `_machine_id` (`streambackup.py`).
- **Failure:** On macOS each call starts an `ioreg` process, with a 5 s timeout, on the GUI thread. A
  `check_delay` every 30 s now does this about four times (two in `usable_pieces`, twice more through
  `delay_minutes_now`).
- **Fix:** Cache `_machine_id()` per process with `functools.lru_cache`.

**R2-L3. "Don't ask again" for the Startup copy is stored per zone**
- **Where:** `ui.py:1190, 1201`.
- **Failure:** `startup_copy_declined` is saved in the settings of whichever window asked. If a zone window asked
  and the user said No, the main window asks again after 6 hours or at the next login.
- **Fix:** Save it in the main settings folder (`zones.base_dir()`), for example in the same mark file.

**R2-L4. The Talio set-up editor can still send blanks for the zone it has open**
- **Where:** `TPlay.tsx:607`, where `p.id !== pid` exempts the zone open in the editor.
- **Failure:** Pick a zone that has never reported and has no set-up from Talio. MusicSetup shows `blankConfig`,
  with an empty schedule, as if it were the zone's set-up. Saving it pushes those defaults over the zone's own
  set-up. This is not new: it was possible before this branch. But it is the same risk the guard was written for.
- **Fix:** In MusicSetup, when `!hasSettings(player)`, show the `NO_SETTINGS` message above the form and disable
  Save for that zone.

**R2-L5. Talio cannot ask a zone for fresh data from the web page**
- **Where:** `index.ts:112`. The commit notes the web request was not built.
- **Failure:** Talio's view of a zone's settings, queue and log can be up to 10 minutes old, except right after a
  change. This is acceptable, but document it in TALIO-API.md.

## Verdict: **ready after fixes**

Only **R2-M1** must be fixed: a one-line `context=ssl_context()` plus a test. The R2-L items can be follow-ups.

Release order:
1. Deploy the Talio function `2b99c21` (and the UI) first.
2. Then publish the T-Play release.
3. Do one hand test of an all-users install on Windows.

Once R2-M1 is fixed and its test passes, the branch is ready to merge.
