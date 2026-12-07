"""Loudness levelling: measure how loud each song is (once), so loud songs can be played quieter.

Songs are measured in the background, one at a time, from their first 90 seconds. The result is kept in
loudness.json next to the settings, so each song is measured only once. Streams are not measured.
"""

import array
import json
import math
import os

from PySide6 import QtCore

try:
    from PySide6 import QtMultimedia
except Exception:  # no multimedia part: levelling is simply off
    QtMultimedia = None

TARGET_DB = -20.0      # songs louder than this (average RMS) are turned down to it
MAX_CUT_DB = 12.0
SECONDS = 90
EVERY = 16             # look at every 16th sample: plenty for an average, and quick


def gain_for(rms_db, target_db=TARGET_DB):
    """How much to turn a song down (1.0 = not at all). Quiet songs are left as they are."""
    if rms_db is None:
        return 1.0
    cut = min(MAX_CUT_DB, max(0.0, rms_db - target_db))
    return round(10 ** (-cut / 20), 4)


def rms_db(samples, scale):
    total = sum((x / scale) ** 2 for x in samples)
    return 10 * math.log10(total / len(samples)) if samples and total > 0 else -90.0


class Analyzer(QtCore.QObject):
    measured = QtCore.Signal(str, float)        # path, average loudness in dB

    def __init__(self, folder, parent=None):
        super().__init__(parent)
        self.path = os.path.join(folder, "loudness.json")
        self.known = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.known = {k: v for k, v in data.items() if isinstance(v, list) and len(v) == 2}
        except (OSError, ValueError):
            pass
        self.waiting = []
        self.decoder = None             # one decoder, reused for every song (made when first needed)
        self.busy = False
        self.current = None
        self.total, self.count, self.seconds = 0.0, 0, 0.0

    @staticmethod
    def key(path):
        try:
            return "%s|%d" % (os.path.abspath(path), int(os.path.getmtime(path)))
        except OSError:
            return None

    def level(self, path):
        """The measured loudness (dB) of a file, or None if not measured yet."""
        entry = self.known.get(self.key(path) or "")
        return entry[1] if entry else None

    def want(self, paths):
        """Measure these files (local files only), in the background."""
        for path in paths:
            if path and "://" not in path and os.path.isfile(path) and self.level(path) is None \
                    and path not in self.waiting and path != self.current:
                self.waiting.append(path)
        self._next()

    def _next(self):
        if self.busy or not self.waiting or QtMultimedia is None:
            return
        if self.decoder is None:
            self.decoder = QtMultimedia.QAudioDecoder(self)
            self.decoder.bufferReady.connect(self._buffer)
            self.decoder.finished.connect(self._done)
            self.decoder.error.connect(lambda _e: self._done(failed=True))
        self.busy = True
        self.current = self.waiting.pop(0)
        self.total, self.count, self.seconds = 0.0, 0, 0.0
        self.decoder.setSource(QtCore.QUrl.fromLocalFile(self.current))
        self.decoder.start()

    def _buffer(self):
        if not self.busy:
            return
        buffer = self.decoder.read()
        fmt = buffer.format()
        data = bytes(buffer.constData())[:buffer.byteCount()]
        kinds = {QtMultimedia.QAudioFormat.SampleFormat.Int16: ("h", 32768.0),
                 QtMultimedia.QAudioFormat.SampleFormat.Int32: ("i", 2147483648.0),
                 QtMultimedia.QAudioFormat.SampleFormat.Float: ("f", 1.0)}
        if fmt.sampleFormat() in kinds:
            code, scale = kinds[fmt.sampleFormat()]
            samples = array.array(code)
            samples.frombytes(data[:len(data) // samples.itemsize * samples.itemsize])
            picked = samples[::EVERY]
            self.total += sum((x / scale) ** 2 for x in picked)
            self.count += len(picked)
        if fmt.sampleRate() and fmt.channelCount():
            self.seconds += buffer.frameCount() / fmt.sampleRate()
        if self.seconds >= SECONDS:
            self._done()

    def _done(self, failed=False):
        path = self.current
        if not self.busy:
            return
        self.busy, self.current = False, None
        self.decoder.stop()
        if not failed and self.count:
            level = 10 * math.log10(self.total / self.count) if self.total > 0 else -90.0
            key = self.key(path)
            if key:
                self.known[key] = [os.path.basename(path), round(level, 2)]
                self._save()
            self.measured.emit(path, level)
        QtCore.QTimer.singleShot(50, self._next)

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.known, f)
            os.replace(tmp, self.path)
        except OSError:
            pass
