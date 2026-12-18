"""T-Play's own playback, built into the app. Nothing else needs installing.

Decoding uses the media engine that ships inside the Qt toolkit T-Play is
built with, so MP3, AAC/M4A, FLAC, WAV, OGG, Opus, WMA, MP4, MKV and web
streams play out of the box.
"""

from PySide6 import QtCore

from .playlist import engine_url

try:
    from PySide6 import QtMultimedia
    _IMPORT_ERROR = ""
except Exception as error:  # the multimedia part of Qt is missing
    QtMultimedia = None
    _IMPORT_ERROR = str(error)


class Player:
    """Create it after the QApplication exists.

    Two decks: while one song fades out the next fades in on the other (crossfade). A third, small player
    plays announcements while the music is turned down ("ducking")."""

    FADE_STEP_MS = 50

    def __init__(self):
        self.available = QtMultimedia is not None
        self.error = _IMPORT_ERROR
        self._volume = 70           # the volume slider, 0-100
        self._gain = 1.0            # loudness levelling for the current song (1.0 = as it is)
        self._duck = 1.0            # lowered during an announcement
        self._device = None
        self._buffers = {}          # a recorded piece played from memory, per deck
        self._held = False          # an emergency message is on: nothing may start (set_emergency_hold)
        if not self.available:
            return
        self._decks = [self._new_deck(), self._new_deck()]
        self._player, self._output = self._decks[0]
        self._old = None            # (player, output, level, step) of the deck fading out
        self._level = 1.0           # fade-in level of the current deck
        self._step = 0.0
        self._fade_timer = QtCore.QTimer()
        self._fade_timer.setInterval(self.FADE_STEP_MS)
        self._fade_timer.timeout.connect(self._fade)
        self._announcer = self._new_deck()
        self._duck_target = 1.0
        self._announce_timer = QtCore.QTimer()
        self._announce_timer.setInterval(self.FADE_STEP_MS)
        self._announce_timer.timeout.connect(self._announce_tick)
        self._announcing = False

    def _new_deck(self):
        player = QtMultimedia.QMediaPlayer()
        output = QtMultimedia.QAudioOutput()
        player.setAudioOutput(output)
        return player, output

    def _apply(self):
        if not self.available:
            return
        base = self._volume / 100 * self._duck
        self._output.setVolume(max(0.0, min(1.0, base * self._gain * self._level)))
        if self._old:
            player, output, level, _step, gain = self._old
            output.setVolume(max(0.0, min(1.0, base * gain * level)))
        self._announcer[1].setVolume(max(0.0, min(1.0, self._volume / 100)))

    @staticmethod
    def outputs():
        """Sound outputs on this computer: [(id, name, is_default)]."""
        if QtMultimedia is None:
            return []
        return [(bytes(d.id()).hex(), d.description(), d.isDefault())
                for d in QtMultimedia.QMediaDevices.audioOutputs()]

    def set_output(self, device_id):
        """Play through this output ("" = the system default). False if it is not connected."""
        if not self.available:
            return False
        device = None
        if not device_id:
            device = QtMultimedia.QMediaDevices.defaultAudioOutput()
        else:
            for candidate in QtMultimedia.QMediaDevices.audioOutputs():
                if bytes(candidate.id()).hex() == device_id:
                    device = candidate
        if device is None:
            return False
        self._device = device
        for _player, output in self._decks + [self._announcer]:
            output.setDevice(device)
        return True

    @staticmethod
    def _url(source):
        return QtCore.QUrl(engine_url(source)) if "://" in source else QtCore.QUrl.fromLocalFile(source)

    def play(self, source, fade_ms=0, gain=1.0, data=None):
        """Play source. With fade_ms, the song playing now fades out while this one fades in.
        data: the sound itself (bytes) instead of a file or link; source is then only a name such as "x.mp3"."""
        if not self.available or self._held:
            return False
        if fade_ms > 0 and self.is_playing():
            self._finish_old()
            other = self._decks[1] if self._player is self._decks[0][0] else self._decks[0]
            steps = max(1, fade_ms // self.FADE_STEP_MS)
            self._old = (self._player, self._output, self._level, 1.0 / steps, self._gain)
            self._player, self._output = other
            self._level, self._step = 0.0, 1.0 / steps
            self._fade_timer.start()
        else:
            self._finish_old()
            self._fade_timer.stop()
            self._level, self._step = 1.0, 0.0
        self._gain = max(0.05, min(1.0, float(gain)))
        self._apply()
        # Clear first: Qt ignores setSource() with the link it already has, so without this a
        # reconnect to the same stream after it failed or ended would never really reconnect.
        self._player.setSource(QtCore.QUrl())
        if data is not None:
            buffer = QtCore.QBuffer()
            buffer.setData(QtCore.QByteArray(data))
            buffer.open(QtCore.QIODevice.ReadOnly)
            self._buffers[id(self._player)] = buffer        # kept alive while this deck plays it
            self._player.setSourceDevice(buffer, QtCore.QUrl(source))
        else:
            self._buffers.pop(id(self._player), None)
            self._player.setSource(self._url(source))
        self._player.play()
        return True

    def _fade(self):
        done = True
        if self._level < 1.0:
            self._level = min(1.0, self._level + self._step)
            done = False
        if self._old:
            player, output, level, step, gain = self._old
            level = max(0.0, level - step)
            self._old = (player, output, level, step, gain)
            if level <= 0.0:
                self._finish_old()
            else:
                done = False
        self._apply()
        if done:
            self._fade_timer.stop()

    def _finish_old(self):
        if self._old:
            player = self._old[0]
            player.stop()
            player.setSource(QtCore.QUrl())
            self._old = None

    def fading(self):
        return bool(self.available and (self._old is not None or self._level < 1.0))

    def set_gain(self, gain):
        """Loudness levelling for the song playing now (1.0 = unchanged, less = quieter)."""
        self._gain = max(0.05, min(1.0, float(gain)))
        self._apply()

    # ---- announcements ------------------------------------------------------

    def announce(self, source, duck_percent=20):
        """Play an announcement over the music: the music goes down to duck_percent, then back up."""
        if not self.available or self._held:
            return False
        self._announcing = True
        self._duck_target = max(0.0, min(1.0, duck_percent / 100))
        player = self._announcer[0]
        player.setSource(QtCore.QUrl())
        player.setSource(self._url(source))
        self._announce_timer.start()
        QtCore.QTimer.singleShot(700, player.play)        # after the music has gone down
        return True

    def announcing(self):
        return self._announcing

    def _announce_tick(self):
        player = self._announcer[0]
        status = player.mediaStatus()
        finished = status in (QtMultimedia.QMediaPlayer.MediaStatus.EndOfMedia,
                              QtMultimedia.QMediaPlayer.MediaStatus.InvalidMedia) or \
            player.error() != QtMultimedia.QMediaPlayer.Error.NoError
        target = 1.0 if finished else self._duck_target
        step = 0.08
        if abs(self._duck - target) <= step:
            self._duck = target
        else:
            self._duck += step if target > self._duck else -step
        self._apply()
        if finished and self._duck >= 1.0:
            self._announcing = False
            self._announce_timer.stop()

    def resume(self):
        if self.available and not self._held:
            self._player.play()
            return True
        return False

    # ---- emergency hold -----------------------------------------------------

    def set_emergency_hold(self, on):
        """An emergency message is on (or over). On: both decks and the announcer stop and are emptied, the fade and
        announcement timers stop, the music is no longer ducked, and play(), resume() and announce() do nothing and
        return False until the hold is taken off. Off: nothing starts by itself; the window decides what plays next.
        The one place that keeps music from starting during an emergency, whatever asks for it."""
        self._held = bool(on)
        if not self._held or not self.available:
            return
        self._fade_timer.stop()
        self._announce_timer.stop()
        self._old = None
        for player, _output in self._decks + [self._announcer]:
            player.stop()
            player.setSource(QtCore.QUrl())
        self._buffers.clear()
        self._announcing = False
        self._duck = 1.0
        self._level, self._step = 1.0, 0.0
        self._apply()

    def emergency_held(self):
        return self._held

    def pause(self):
        if self.available:
            self._finish_old()
            self._player.pause()

    def stop(self):
        if self.available:
            self._finish_old()
            self._player.stop()

    def is_playing(self):
        return bool(self.available and
                    self._player.playbackState() == QtMultimedia.QMediaPlayer.PlaybackState.PlayingState)

    def ended(self):
        return bool(self.available and
                    self._player.mediaStatus() == QtMultimedia.QMediaPlayer.MediaStatus.EndOfMedia)

    def failed(self):
        if not self.available:
            return False
        return (self._player.mediaStatus() == QtMultimedia.QMediaPlayer.MediaStatus.InvalidMedia
                or self._player.error() != QtMultimedia.QMediaPlayer.Error.NoError)

    def error_text(self):
        """Why the current file or stream could not play, in Qt's words ("" when fine)."""
        if not self.available:
            return self.error
        return self._player.errorString() or ""

    def time_ms(self):
        return max(0, self._player.position()) if self.available else 0

    def length_ms(self):
        return max(0, self._player.duration()) if self.available else 0

    def position(self):
        """Played fraction, 0.0 to 1.0."""
        length = self.length_ms()
        return min(1.0, self.time_ms() / length) if length else 0.0

    def set_position(self, fraction):
        if self.available and self.length_ms():
            self._player.setPosition(int(min(1.0, max(0.0, fraction)) * self.length_ms()))

    def buffer_percent(self):
        """How much of a web stream's buffer is filled, 0 to 100."""
        return int(self._player.bufferProgress() * 100) if self.available else 0

    def meta(self):
        """Tags read from the current song: title, artist, album, and image (cover art)."""
        if not self.available:
            return {}
        data = self._player.metaData()
        key = QtMultimedia.QMediaMetaData.Key
        found = {}
        for name, keys in (("title", (key.Title,)), ("album", (key.AlbumTitle,)),
                           ("artist", (key.ContributingArtist, key.AlbumArtist, key.Author))):
            for k in keys:
                text = data.stringValue(k)
                if text:
                    found[name] = text
                    break
        for k in (key.CoverArtImage, key.ThumbnailImage):
            image = data.value(k)
            if image is not None and hasattr(image, "isNull") and not image.isNull():
                found["image"] = image
                break
        return found

    def set_volume(self, percent):
        self._volume = max(0, min(100, int(percent)))
        self._apply()

    def set_rate(self, rate):
        if self.available:
            self._player.setPlaybackRate(float(rate))


class _EmergencyDeck:
    """One sound output of the computer playing the emergency sound (a media player on one device)."""

    def __init__(self, device, name):
        self.name = name
        self.error = ""
        self.path = ""
        self.loop = False
        self.gap_ms = 3000
        self.player = QtMultimedia.QMediaPlayer()
        self.output = QtMultimedia.QAudioOutput()
        if device is not None:
            self.output.setDevice(device)
        self.player.setAudioOutput(self.output)
        self.player.errorOccurred.connect(self._failed)
        self.player.mediaStatusChanged.connect(self._status)
        self.timer = QtCore.QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._again)

    def _failed(self, _error, text=""):
        self.error = text or self.player.errorString() or "could not play"

    def _status(self, status):
        if status == QtMultimedia.QMediaPlayer.MediaStatus.EndOfMedia and self.loop and self.path:
            self.timer.start(max(0, self.gap_ms))

    def _again(self):
        if self.loop and self.path:
            self.player.setPosition(0)
            self.player.play()

    def start(self, path, volume, loop, gap_ms):
        """No setLoops (it differs between Qt versions): the sound is played again after gap_ms."""
        self.path, self.loop, self.gap_ms, self.error = path, loop, gap_ms, ""
        self.output.setVolume(max(0.0, min(1.0, volume / 100)))
        self.player.setSource(QtCore.QUrl.fromLocalFile(path))
        self.player.play()

    def stop(self):
        self.loop = False
        self.timer.stop()
        self.player.stop()
        self.player.setSource(QtCore.QUrl())


def _qt_outputs():
    """[(id, name, device)] of every sound output Qt lists."""
    if QtMultimedia is None:
        return []
    return [(bytes(d.id()).hex(), d.description(), d) for d in QtMultimedia.QMediaDevices.audioOutputs()]


class EmergencyPlayer:
    """Plays the emergency sound on every sound output of the computer at once (USB, HDMI, built-in, Bluetooth and
    whatever network outputs the system lists), at the emergency volume: no volume limit, band, room-noise or ducking
    applies. Only files that sources.emergency_file_ok() accepts (inside the emergency folder) are played.

    outputs: "all", "zone" (ids = this zone's own output; empty = the default one) or a list of output ids.
    lister / deck_factory: replaced in tests."""

    def __init__(self, outputs="all", ids=(), folder="", lister=None, deck_factory=None):
        self.outputs = outputs
        self.ids = tuple(ids or ())
        self.folder = folder
        self.lister = lister or _qt_outputs
        self.deck_factory = deck_factory or (_EmergencyDeck if QtMultimedia is not None else None)
        self.decks = {}              # output id -> deck
        self.failures = {}           # output name -> why it could not start
        self.request = None          # (path, volume, loop, gap_ms) while something plays
        self.watcher = None
        if lister is None and QtMultimedia is not None:
            try:
                self.watcher = QtMultimedia.QMediaDevices()
                self.watcher.audioOutputsChanged.connect(self.outputs_changed)
            except Exception:
                self.watcher = None

    def targets(self):
        """[(id, name, device)] this player should use now: distinct ids, no "Dummy Output"; the default output when
        nothing is listed (headless, tests)."""
        found, seen = [], set()
        try:
            listed = list(self.lister())
        except Exception:
            listed = []
        for device_id, name, device in listed:
            if device_id in seen or "dummy output" in str(name).lower():
                continue
            seen.add(device_id)
            found.append((device_id, name, device))
        if isinstance(self.outputs, list):
            wanted = set(self.outputs)
        elif self.outputs == "zone":
            wanted = set(self.ids)
        else:
            wanted = None
        chosen = [t for t in found if wanted is None or t[0] in wanted]
        return chosen or [("default", "default output", None)]

    def _start_on(self, target):
        device_id, name, device = target
        path, volume, loop, gap_ms = self.request
        try:
            deck = self.decks.get(device_id)
            if deck is None:
                if self.deck_factory is None:
                    raise RuntimeError("the audio engine is not available")
                deck = self.decks[device_id] = self.deck_factory(device, name)
            self.failures.pop(name, None)
            deck.start(path, volume, loop, gap_ms)
        except Exception as error:
            self.failures[name] = str(error) or type(error).__name__

    def _begin(self, path, volume_percent, loop, gap_ms):
        from .sources import emergency_file_ok
        self.stop()
        if not self.folder or not emergency_file_ok(path, self.folder):
            self.failures = {"emergency sound": "not a file in the emergency folder"}
            return False
        self.failures = {}
        self.request = (path, int(volume_percent), loop, gap_ms)
        for target in self.targets():
            self._start_on(target)
        return True

    def play_loop(self, path, volume_percent, gap_ms=3000):
        """Play the sound again and again (gap_ms of quiet between) until stop()."""
        return self._begin(path, volume_percent, True, gap_ms)

    def play_once(self, path, volume_percent):
        return self._begin(path, volume_percent, False, 0)

    def stop(self):
        self.request = None
        for deck in self.decks.values():
            try:
                deck.stop()
            except Exception:
                pass

    def outputs_changed(self):
        """An output was plugged in during an emergency: it joins in."""
        if self.request is None:
            return
        for target in self.targets():
            if target[0] not in self.decks:
                self._start_on(target)

    def report(self):
        """{"ok": outputs playing without an error, "failed": ["<name>: <error>", ...]}."""
        failed = ["%s: %s" % (name, why) for name, why in self.failures.items()]
        ok = 0
        for device_id, deck in self.decks.items():
            error = getattr(deck, "error", "")
            if error and not any(f.startswith(deck.name + ":") for f in failed):
                failed.append("%s: %s" % (deck.name, error))
            elif not error and deck.name not in self.failures:
                ok += 1
        return {"ok": ok if self.request is not None else 0, "failed": failed}
