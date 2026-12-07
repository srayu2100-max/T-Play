# T-Play

A music player for Windows, macOS and Linux that keeps playing all day and works offline. Playback is built in: there is nothing else to install, and no VLC is needed.

Created by Max (Aitthiphol Kamolsatian).

## What it does

- Plays MP3, AAC/M4A, FLAC, WAV, OGG, Opus, WMA, MP4, MKV and other common formats, and web streams.
- Adds songs from files, folders, links, and M3U / M3U8 / PLS / XSPF playlists, local or on the web.
- Saves linked songs to disk before they are needed, so playback continues without internet. The cache has a size limit and removes the least recently played songs first.
- Skips songs that fail, and switches to a fallback folder if nothing in the queue can play.
- Remembers the queue, and can start playing as soon as it opens.
- Can open itself when you log in (Settings → "Open T-Play when I log in").
- Keeps playing when its window is closed. It stays in the system tray / menu bar; Quit is in that menu.
- Reads song title, artist, album and cover art from the files.
- Has a Now playing screen and a small always-on-top desktop widget.

## Get the app

**Ready-made app:** on GitHub, open the Actions tab, choose "Build T-Play", press "Run workflow", and download the T-Play file for your system when it finishes.

**From the code:** install [Python 3.9 or newer](https://www.python.org/downloads/), then in a terminal inside this folder:

```
pip install -r requirements.txt
python -m tplay
```

Options: `--autoplay` starts playing the saved queue at once; `--background` starts without opening the window.

## How playback works

All of T-Play's code is in this repository. Decoding the audio formats uses the media engine that comes inside Qt, the toolkit T-Play's windows are built with. It is installed with T-Play and included in the ready-made app.

## Not done

- Playing before anyone logs in. Windows and macOS do not give apps sound before login, so T-Play starts at login instead. To play after a restart with nobody at the keyboard, turn on automatic login for the computer's user account and turn on "Open T-Play when I log in".
- Copy-protected (DRM) files from music stores and streaming services do not play.

## Tests

```
pip install pytest
python -m pytest
```

The tests cover playlists, the offline cache, settings, start-at-login files, the window logic, and the built-in player opening and finishing a real sound file.
