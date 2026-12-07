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
    """Create it after the QApplication exists."""

    def __init__(self):
        self.available = QtMultimedia is not None
        self.error = _IMPORT_ERROR
        if not self.available:
            return
        self._player = QtMultimedia.QMediaPlayer()
        self._output = QtMultimedia.QAudioOutput()
        self._player.setAudioOutput(self._output)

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
        if not device_id:
            self._output.setDevice(QtMultimedia.QMediaDevices.defaultAudioOutput())
            return True
        for device in QtMultimedia.QMediaDevices.audioOutputs():
            if bytes(device.id()).hex() == device_id:
                self._output.setDevice(device)
                return True
        return False

    def play(self, source):
        if not self.available:
            return False
        url = QtCore.QUrl(engine_url(source)) if "://" in source else QtCore.QUrl.fromLocalFile(source)
        # Clear first: Qt ignores setSource() with the link it already has, so without this a
        # reconnect to the same stream after it failed or ended would never really reconnect.
        self._player.setSource(QtCore.QUrl())
        self._player.setSource(url)
        self._player.play()
        return True

    def resume(self):
        if self.available:
            self._player.play()

    def pause(self):
        if self.available:
            self._player.pause()

    def stop(self):
        if self.available:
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
        if self.available:
            self._output.setVolume(max(0, min(100, int(percent))) / 100)

    def set_rate(self, rate):
        if self.available:
            self._player.setPlaybackRate(float(rate))
