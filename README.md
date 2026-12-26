# Pulse

*(Pulse was called T-Play until December 2026. The code package is still `tplay`, the repository is still named T-Play, and computers installed earlier update themselves normally. On a Mac that updated itself the app keeps its file name `T-Play.app`; it is Pulse inside. Drag the new `Pulse.app` in only on a clean install: a second copy would leave the old one opening at login.)*

A music player for Windows, macOS and Linux that keeps playing all day and works offline. Playback is built in: there is nothing else to install, and no VLC is needed.

Created by Max (Aitthiphol Kamolsatian).

## What it does

- Plays MP3, AAC/M4A, FLAC, WAV, OGG, Opus, WMA, MP4, MKV and other common formats, and web streams.
- Adds songs from files, folders, links, and M3U / M3U8 / PLS / XSPF playlists, local or on the web.
- Removes songs or links from the queue: select them and press Delete (or Backspace), click **Remove**, or right-click → **Remove from queue**. Saves the queue as named playlists.
- Saves linked songs to disk before they are needed, so playback continues without internet. The cache has a size limit and removes the least recently played songs first.
- Skips songs that fail, and switches to a fallback folder if nothing in the queue can play.
- Receives UDP and RTP streams, unicast or multicast, like VLC: sidebar → **Network stream**, or paste a link such as `udp://@:1234` or `udp://@239.1.1.1:1234`.
- Plays internet radio and background-music streams (Shoutcast / Icecast), shows the station name and the song now playing, and reconnects on its own if a stream drops (after 3 s, then 6, 12, … up to every 60 s). A dropped stream reconnects to the same stream, so each zone keeps its own music.
- Remembers the queue, and can start playing as soon as it opens.
- Can open itself when you log in (Settings → "Open Pulse when I log in").
- Keeps playing when its window is closed. It stays in the system tray / menu bar; Quit is in that menu.
- Reads song title, artist, album and cover art from the files.
- Has a Now playing screen and a small always-on-top desktop widget.
- Chooses which speakers or sound card to play through (Settings → Sound output).
- Runs several zones on one computer: Settings → **Add zone…** opens a separate Pulse window for, say, Lobby or Spa, each with its own queue, volume, sound output and "open when I log in". With one USB sound adapter per zone, one computer can feed several zones. (`--zone NAME` on the command line does the same.) When Pulse updates itself, every zone that was running starts again.
- Zone controller for several outlets: every Pulse computer that plays music can be controlled from another one. In Settings → **Zone control**, turn on "Allow other Pulse computers to control this one", give the outlet a name (e.g. Main hotel) and use the same **network key** on every computer. The **Zone controller** page then shows each zone as a card, grouped by outlet: what plays, its schedule, play/pause, previous/next, change music, mute and volume, plus Pause all / Play all. Zones on the same network appear by themselves; outlets in other buildings are added by address over a VPN. Pulse uses TCP ports 47810–47909 and UDP port 47800, so allow Pulse when the firewall asks.
- Plan and copy schedules across outlets: on the Weekly schedule page, "Planning for" also lists the zones the zone controller knows, at any outlet, so one computer can plan every outlet. **Copy to other zones** gives other zones the same schedule and operating hours (playlists are matched by name).
- Warns you when a zone goes silent: the computer you control zones from shows a red warning and a desktop pop-up when a zone has been offline, reconnecting, or silent during its schedule for 3 minutes (Settings → Zone control). It can also **email** you, and again when the zone plays again: Settings → Email alerts, with an account to send from (for Gmail, an app password) and **Send test email** to check it.
- Business setup: the first time Pulse opens it asks for the type of business (Hotel, Business, Retail Shop, Restaurant / Bar, Spa, Fitness & Gym or Other Service, as in the Talio Enterprise Suite), the business name and this location's name. The zone controller then speaks of outlets, stores, venues or clubs, and **Add zone…** suggests fitting zones. Change it in Settings → Business.
- Automatic configuration backups: a copy of the settings, playlists and schedule every day and before every update, kept for 30 days. Settings → Backup → **Restore a backup…** goes back to one. Updates never touch settings: nobody needs to reinstall or set up again.
- Settings → Backup: **Export settings…** saves playlists, schedule, operating hours and settings to a file; **Import settings…** loads them, e.g. to set up a new computer quickly.
- Sound: **even loudness** (loud songs play quieter; each song is measured once), a **volume limit** per zone that staff, phones and remotes cannot pass, **crossfade** between songs (not for live streams), and optional **room-noise volume** (a microphone measures how loud the room is — nothing is recorded — and turns the music up a little when it is busy).
- **Announcements and jingles** at set times (Weekly schedule → Announcements): the music goes down, the message plays, the music comes back. Not while closed.
- **Play log**: what played in each zone and when, one CSV file per month (Settings → Playback → Open play log), for checks and music licence reports.
- **Phone remote**: phones on the same Wi-Fi open a web page (no app). Staff PIN: play, pause, next, volume up to the limit. Manager PIN: also change the music and play announcements. Five wrong PINs lock a phone out for a minute.
- **LINE and Telegram alerts** as well as e-mail, and a **daily status message** listing every zone.
- **Talio Enterprise Suite**: each zone can be watched and set up from the Talio web app (play links, playlists, schedule, announcements, volume, commands). Pulse only makes outgoing HTTPS connections; Talio sends the "player offline" e-mail. The API for the Talio module is in [docs/TALIO-API.md](docs/TALIO-API.md).
- **Emergency announcement (0.6.0)**: the Emergency button (Ctrl+Shift+E) or a phone with the emergency PIN stops the music on every Pulse computer on the network and shows a full-screen message with a two-tone chime (deliberately not alarm-like) on all sound outputs, until a person gives the All clear. It also starts from a volt-free relay contact (COM port or Raspberry Pi pin), a signed network message from a building system, or Talio. **This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan.** See [docs/EMERGENCY.md](docs/EMERGENCY.md). If a message cannot be ended (forgotten PIN, Talio unreachable): hold **End here** on the message, or with Pulse closed run `python -m tplay --end-emergency` (it only sees Pulse running as the same user; if Pulse runs as another user, stop that process as an administrator first); the steps are in "Ending a message when nothing else works" there.
- **Legal music** (sidebar → Sources): where a business can get music it may play in public.
- **Player box**: `packaging/player-box/setup-player-box.sh` turns a small Ubuntu mini PC into a player that logs in and starts playing by itself after power-on, and keeps Pulse up to date.
- Updates itself: shortly after starting and every 6 hours it checks this repository's Releases. When a newer version is published, it downloads the file for its system, checks its SHA-256 fingerprint, installs it and restarts, and the queue keeps playing. Turn this off in Settings → Updates; About → **Check for updates** checks at once. (The Windows portable zip, and running from code, show a download notice instead.)

## Get the app

Every change pushed to `main` is tested and built on Windows, macOS and Linux. To download a build: open the **Actions** tab, click the newest "Build Pulse" run with a green tick, and download from **Artifacts** at the bottom. To put the three downloads on the **Releases** page: Releases → **Draft a new release** → type a new tag such as `v0.3.0` → **Publish release**. About 10 minutes later the Windows, macOS and Linux files are attached to it automatically.

| System | Download | How to install |
|---|---|---|
| Windows 10 / 11 (64-bit) | `Pulse-Windows-Setup.exe` | Double-click it and follow the steps. Pulse is added to the Start menu (and the desktop if you tick that box), and can be removed in **Settings → Apps**. If SmartScreen warns, choose **More info → Run anyway**. No administrator needed. `Pulse-Windows-Portable.zip` is the same app without installing: keep its whole folder together, and never copy `Pulse.exe` on its own (see Troubleshooting below). |
| macOS 12 or newer, Apple Silicon (M1 or later) | `Pulse-macOS.dmg` | Double-click the DMG and drag **Pulse** onto **Applications**. The first time you open it, macOS blocks it because it is not signed by Apple: open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to Pulse. |
| Linux (64-bit), easiest | `Pulse-Linux-x86_64.AppImage` | Make it runnable (right-click → Properties → "Allow executing", or `chmod +x`), then double-click. Updates itself. |
| Ubuntu / Debian | `Pulse-Linux-amd64.deb` | Double-click, or `sudo apt install ./Pulse-Linux-amd64.deb`. Adds Pulse to the menu. New versions ask for the computer's password to install. |
| Linux (64-bit), folder | `Pulse-Linux.tar.gz` | Extract, then run `./Pulse` in the folder. Run `./install-linux.sh` once to add it to your applications menu. Updates itself. |

**From the code** (any of the three systems): install [Python 3.10 or newer](https://www.python.org/downloads/), then in a terminal inside this folder:

```
pip install -r requirements.txt
python -m tplay
```

Options: `--autoplay` starts playing the saved queue at once; `--background` starts without opening the window; `--smoke-test` checks that playback works and exits, and `--smoke-test <link>` plays that file or stream for 5 seconds as a check.

On Linux, the system needs PulseAudio or PipeWire for sound and the libva library (both standard on Ubuntu, Fedora, Mint and most desktops). If Pulse says its audio engine could not start, on Ubuntu or Debian run `sudo apt install libva2 libva-drm2 libpulse0`.

Settings and the offline cache are kept in `%APPDATA%\Pulse` on Windows, `~/Library/Application Support/Pulse` on macOS, and `~/.config/pulse-player` on Linux (not `~/.config/pulse`, which is PulseAudio's). A computer that was set up when the app was still called T-Play keeps using its old folder (`%APPDATA%\T-Play`, `~/Library/Application Support/T-Play`, `~/.config/t-play`): nothing is moved, so an update never loses settings.

## Troubleshooting: "Failed to load Python DLL ...\Startup\_internal\python312.dll" (Windows)

This error at login means `Pulse.exe` was **copied on its own** into the Windows Startup folder (`shell:startup`).
On Windows Pulse is a folder: `Pulse.exe` needs the `_internal` folder next to it, so a lone copy cannot start.

- **Never copy `Pulse.exe`.** To open Pulse when you log in, use **Settings → Open Pulse when I log in**, or put a
  *shortcut* to Pulse in the Startup folder.
- Delete the copy from the Startup folder (press Win+R, type `shell:startup`). The installer removes such copies for you,
  and Pulse itself offers to move one away (and turn on its own login setting) the next time it starts.
- If "Open at login" is on but Pulse does not start after you moved or reinstalled it, open Pulse once: it writes
  its login entry again.
- The portable zip has a `READ ME.txt` with the same warning.

## Code signing (optional)

Without signing, Windows says "Windows protected your PC" (More info → Run anyway) and macOS asks you to right-click → Open the first time. To sign every build automatically, add these **repository secrets** on GitHub (Settings → Secrets and variables → Actions); the build signs as soon as they exist:

| Secret | What |
|---|---|
| `WINDOWS_CERT_PFX` | The Windows code-signing certificate (.pfx), base64-encoded |
| `WINDOWS_CERT_PASSWORD` | Its password |
| `APPLE_CERT_P12` | The "Developer ID Application" certificate (.p12), base64-encoded |
| `APPLE_CERT_PASSWORD` | Its password |
| `APPLE_SIGN_ID` | Its name, e.g. `Developer ID Application: Your Company (TEAMID)` |
| `APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD` | The Apple account, team ID and an app-specific password, for notarization |

## How playback works

All of Pulse's code is in this repository. Decoding the audio formats uses the media engine that comes inside Qt, the toolkit Pulse's windows are built with. It is installed with Pulse and included in the ready-made app.

## Not done

- Playing before anyone logs in. Windows and macOS do not give apps sound before login, so Pulse starts at login instead. To play after a restart with nobody at the keyboard, turn on automatic login for the computer's user account and turn on "Open Pulse when I log in".
- Copy-protected (DRM) files from music stores and streaming services do not play.

## About

Pulse is part of the **Talio Enterprise Suite**. It is free to use.

Pulse is created by Max (Aitthiphol Kamolsatian). Contact: [srayu2100@gmail.com](mailto:srayu2100@gmail.com)

**Disclaimer:** Pulse is provided “as is”, without warranty of any kind. You are responsible for having the rights and licences to play music in public, including any streams or files you add.

## Font

Pulse includes the Inter typeface (`tplay/fonts`), © The Inter Project Authors, under the SIL Open Font License 1.1 (see `tplay/fonts/Inter-LICENSE.txt`), so it looks the same on Windows, macOS and Linux.

## Tests

```
pip install pytest
python -m pytest
```

The tests cover playlists, the offline cache, settings, start-at-login files, the window logic, and the built-in player opening and finishing a real sound file.
