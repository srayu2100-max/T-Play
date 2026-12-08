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
        if not self.available:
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
        if not self.available:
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
        if self.available:
            self._player.play()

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
