# T-Play

A music player for Windows, macOS and Linux that plays everything VLC plays, keeps playing all day, and works offline.

Created by Max (Aitthiphol Kamolsatian).

## What it does

- Plays any file VLC can play (MP3, AAC, FLAC, WAV, OGG, Opus, WMA, MP4, MKV and more) through libVLC, the engine inside VLC.
- Adds songs from files, folders, links, and M3U / M3U8 / PLS / XSPF playlists, local or on the web.
- Saves linked songs to disk before they are needed, so playback continues without internet. The cache has a size limit and removes the least recently played songs first.
- Live streams use a network buffer (20 seconds by default).
- Skips songs that fail, and switches to a fallback folder if nothing in the queue can play.
- Remembers the queue, and can start playing as soon as it opens.
- Can open itself when you log in (Settings → "Open T-Play when I log in").
- Has a Now playing screen and a small always-on-top desktop widget.

## Install and run

1. Install [VLC](https://www.videolan.org/vlc/). T-Play uses its playback engine.
2. Install [Python 3.9 or newer](https://www.python.org/downloads/).
3. In a terminal, inside this folder:

```
pip install -r requirements.txt
python -m tplay
```

`python -m tplay --autoplay` starts playing the saved queue at once.

On Windows, VLC and Python must both be 64-bit (or both 32-bit).

## Not done yet

- Playing before anyone logs in. T-Play starts at login, not at power-on. To play after a restart with nobody at the keyboard, turn on automatic login for the computer's user account and turn on "Open T-Play when I log in".
- A packaged installer (.exe, .app). For now it runs from Python.
- Album artwork and reading song tags from files.

## Tests

```
pip install pytest
python -m pytest
```

The tests cover playlists, the offline cache, settings, start-at-login files, and the window logic with a stand-in player. They do not play real audio.
