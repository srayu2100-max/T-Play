# Review: T-Play renamed Pulse

Branch `claude/rename-pulse` (d913fd7, 50d11f3, 9ebaafa, 982475b) against main 62f9198. Reviewed 26 Dec 2026.

**Verdict: not ready to merge.** Fix H1 and H2 first, and M1 to M3 before a release. Everything else asked about holds.

## What was checked, and how

- Full test run: 745 passed, 2 skipped, 239 s (Linux, offscreen).
- Main's own (old) Linux update helper was run against an archive laid out like the compatibility one: installs, and the
  old program name `T-Play` still starts it.
- A small PyInstaller 6.22.3 program on Linux: it starts through a `T-Play` link and as a renamed copy. (Through the link,
  `sys.executable` is the real `Pulse`; in a renamed copy it is the copy's name.)
- By reading only: the Inno Setup script (no compiler here), `build.yml`, and the macOS, .deb and Windows paths. None of
  those has been run.

## High

### H1. New Linux installs keep their settings in PulseAudio's own folder
`tplay/settings.py:175` (also README.md:65, docs/EMERGENCY.md)

`~/.config/pulse` is the folder of PulseAudio (and of PipeWire's PulseAudio service): its cookie, default sink and
`client.conf` live there. It already exists with a PulseAudio entry on the machine used for this review.

Failure: a common fix for Linux sound trouble is `rm -r ~/.config/pulse`. On a new Pulse computer, including every new
player box, that deletes the settings, zones, schedule, Talio device key, backups and stream recordings together.
Computers that already have `~/.config/t-play` are not affected. After a release the folder is hard to change.

Fix: use a name nobody else has, e.g. `~/.config/pulse-player`; correct the two documents and the `SHAPES` table in
`tests/test_rename_pulse.py`. Windows and macOS can stay `Pulse`.

### H2. The Windows update deletes `T-Play.exe` while other things still start it
`packaging/windows/Pulse.iss:45` (`[InstallDelete]`), `MoveLoginEntries` (line 185)

`MoveLoginEntries` repairs only the Run entries of the account running the setup. These are left pointing at a missing file:

- a shortcut in the Startup folder, which the README and READ ME.txt tell people to make;
- the Run entries of every other Windows account, on an all-users install (or when a different administrator approves it);
- taskbar pins, Task Scheduler jobs and shortcuts people made themselves.

Failure: the venue updates overnight and plays on, because the setup restarts it. At the next restart the shortcut finds
no program and the venue is silent.

Also, `[InstallDelete]` runs before the files are copied. If copying then fails (file in use, disk full), the old program
is already gone.

Fix: remove the `{app}\T-Play.exe` delete line, and when that file exists install the new program under that name too:

    Source: "..\..\dist\Pulse\Pulse.exe"; DestDir: "{app}"; DestName: "T-Play.exe"; Flags: ignoreversion; Check: HadTPlay

Remember the answer of `HadTPlay` before copying starts. Add the file to `[UninstallDelete]` if needed. A Pulse started as
`T-Play.exe` would write that name in its login entry (`autostart.command()`): use `Pulse.exe` beside it when there is one.

## Medium

### M1. The setup silently deletes other companies' `Pulse*.exe` from the Startup folders
`packaging/windows/Pulse.iss:149`; also `tplay/autostart.py:213`

`T-Play*.exe` was specific; "Pulse" is a common product word. Any `PulseSomething.exe` in the user's or the all-users
Startup folder is deleted for good, with no question. The app's own check matches the same names, but asks first and
moves the file instead of deleting it; its message would wrongly call that file "a copy of Pulse".

Fix: match only `Pulse.exe`, `Pulse (N).exe` and `Pulse - Copy*.exe`, and in the setup also check that the file's product
is ours, or leave the Pulse names to the app. Keep `T-Play*.exe` as it is.

### M2. macOS: an old login entry can point at a program that is gone
`.github/workflows/build.yml:278`, `tplay/updater.py` `MAC_HELPER`

The old LaunchAgent starts `T-Play.app/Contents/MacOS/T-Play`. The updated app holds only `MacOS/Pulse`. Linux and .deb
got a `T-Play` link; macOS did not. The entry is repaired only when that zone's window next opens
(`ui.py` `check_login_entry`).

Failure: a zone that was closed during the update, or a power cut before the app is back, means no music at the next login.

Fix: put a link `Contents/MacOS/T-Play -> Pulse` in the app before signing. Check in CI that `codesign --verify --deep
--strict` and notarization accept it. If they do not, start all windows with a login entry once after an update.

### M3. `MoveLoginEntries` rewrites entries that are not this installation's
`packaging/windows/Pulse.iss:200`

It replaces `\T-Play.exe` in any path. With the portable copy set to open at login from `D:\Music\T-Play\T-Play.exe`,
running the setup turns the entry into `D:\Music\T-Play\Pulse.exe`, which does not exist. It also overwrites an existing
`Pulse` entry with the older one.

Fix: change the path only when it is `{app}\T-Play.exe` (ignoring case), and do not overwrite an existing `Pulse` entry.

### M4. No check covers a real old copy updating
`.github/workflows/build.yml:331`, `:381`; Windows has none

The two "installed before the rename" steps run the new app and its new helper from a folder named T-Play. The old updater
is never used, and no step upgrades an old Windows install, which is the riskiest path (H2, M3).

Fix: in CI, install the last released T-Play setup, add `T-Play` and `T-Play (Lobby)` Run entries and a Startup shortcut,
run the new setup silently, then check the entries, the shortcut's target, the settings and `--smoke-test`. On macOS run
main's `MAC_HELPER` against `T-Play-macOS.dmg`.

## Low

- **L1. Stream and download User-Agent changed** (`tplay/playlist.py` `USER_AGENT`, also `smooth.py`, `emergency.py`,
  `ui.py:1926`). Talio's own `T-Play/<version>` was kept. A station that allows players by name would refuse `Pulse/0.1`.
  No such station is known; keep the old value if one is.
- **L2. Updated Macs still show "T-Play" as the app's file name**, because the bundle keeps its folder. It is the safe choice; say so
  in the README. Someone who drags Pulse.app in by hand has two apps, and the old one opens at login until Pulse is
  opened once.
- **L3. Version.** `__version__` is still 0.6.1. Computers on 0.6.1 take the renamed release only if its tag is higher:
  raise the version and the tag together.
- **L4.** The comment at `Pulse.iss:101` is far over the line length, and the READ ME.txt title underline is now too long.

## Checked and found right

- **Settings:** an old folder is used in place, with its zones, backups, cache and recordings. An empty new folder
  (PulseAudio's too) does not hide it. If both hold settings, the Pulse one is used.
- **Updater:** every file name main looks for is still published, in the layout main's helpers expect. The new updater
  takes both names, Pulse first. The Windows copy is made after signing, and both disk images are notarized.
- **Build:** artifact and release patterns cover both names, and `fail_on_unmatched_files` guards both.
- **Unchanged identifiers:** AppId, `UsePreviousAppDir`, bundle id, LaunchAgent label, Linux autostart file names, .deb
  package and folder, single-copy lock, update lock, recording key (`T-Play backup`), licence key `tplay`, Talio User-Agent.
- **Windows login entries:** the app reads both names and leaves one. The setup and the restarted app may both move the
  entry at once; either order ends with one `Pulse` entry.
- **Player box:** an old box keeps `T-Play.AppImage` and its one login entry; a new one gets `Pulse.AppImage`. The
  fingerprint is still required.
- **Talio wording:** "Pulse Controller" matches the Talio rename in `/home/claude/talio-rename`. Release the two together, or the
  join instructions name a menu that is not there yet.
- **Left-over names:** no visible "T-Play" in the app's source beyond L2. The rest are identifiers or explain the old name.
- **Secrets:** none found in the added lines (pattern search and reading).
