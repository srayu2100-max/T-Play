"""Playback through libVLC, the engine inside VLC. Needs VLC installed."""

try:
    import vlc
    _IMPORT_ERROR = ""
except Exception as error:  # libVLC not installed, or python-vlc missing
    vlc = None
    _IMPORT_ERROR = str(error)


class Player:
    def __init__(self, live_buffer_seconds=20):
        self.available = False
        self.error = _IMPORT_ERROR
        self._instance = None
        self._player = None
        if vlc is None:
            return
        try:
            self._instance = vlc.Instance("--no-video", "--quiet",
                                          "--network-caching=%d" % (live_buffer_seconds * 1000))
            self._player = self._instance.media_player_new()
            self.available = True
        except Exception as error:
            self.error = str(error)

    def play(self, source):
        if not self.available:
            return False
        media = self._instance.media_new(source)
        self._player.set_media(media)
        return self._player.play() == 0

    def resume(self):
        if self.available:
            self._player.play()

    def pause(self):
        if self.available:
            self._player.set_pause(1)

    def stop(self):
        if self.available:
            self._player.stop()

    def is_playing(self):
        return bool(self.available and self._player.is_playing())

    def ended(self):
        return bool(self.available and self._player.get_state() == vlc.State.Ended)

    def failed(self):
        return bool(self.available and self._player.get_state() == vlc.State.Error)

    def position(self):
        """Played fraction, 0.0 to 1.0."""
        return max(0.0, self._player.get_position()) if self.available else 0.0

    def set_position(self, fraction):
        if self.available:
            self._player.set_position(min(1.0, max(0.0, fraction)))

    def time_ms(self):
        return max(0, self._player.get_time()) if self.available else 0

    def length_ms(self):
        return max(0, self._player.get_length()) if self.available else 0

    def set_volume(self, percent):
        if self.available:
            self._player.audio_set_volume(int(percent))

    def set_rate(self, rate):
        if self.available:
            self._player.set_rate(float(rate))
