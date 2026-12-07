"""Follow the room's noise: when the venue gets busy and loud, the music goes up a little; when it is quiet
again, back down to the volume that was set. A microphone measures how loud the room is; nothing is
recorded or stored. Put the microphone where people are, away from the speakers.
"""

import array
import math

from PySide6 import QtCore

try:
    from PySide6 import QtMultimedia
except Exception:
    QtMultimedia = None

DEAD_ZONE_DB = 3.0       # ignore small changes
POINTS_PER_DB = 1.0      # volume points added per dB of extra noise
HISTORY = 900            # samples kept for the "quiet room" level (about 30 minutes at one every 2 s)


def quiet_level(history):
    """The room's usual quiet level: the 10th percentile of recent measurements."""
    if not history:
        return None
    ordered = sorted(history)
    return ordered[len(ordered) // 10]


def offset_for(level_db, quiet_db, max_points):
    """Volume points to add for the noise now (0 … max_points). Never turns the music below what was set."""
    if level_db is None or quiet_db is None:
        return 0
    extra = level_db - quiet_db - DEAD_ZONE_DB
    return int(max(0, min(max_points, round(extra * POINTS_PER_DB))))


def inputs():
    """Microphones on this computer: [(id, name)]."""
    if QtMultimedia is None:
        return []
    return [(bytes(d.id()).hex(), d.description()) for d in QtMultimedia.QMediaDevices.audioInputs()]


class NoiseFollower(QtCore.QObject):
    offset_changed = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None
        self.device = None
        self.history = []
        self.levels = []            # measurements since the last decision
        self.offset = 0
        self.max_points = 15
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.read)
        self.decide_timer = QtCore.QTimer(self)
        self.decide_timer.timeout.connect(self.decide)

    def start(self, device_id="", max_points=15):
        """Start listening. Returns "" when it works, else the reason it cannot."""
        self.stop()
        self.max_points = max_points
        if QtMultimedia is None:
            return "Sound input is not available here."
        devices = QtMultimedia.QMediaDevices.audioInputs()
        if not devices:
            return "No microphone found."
        chosen = next((d for d in devices if bytes(d.id()).hex() == device_id), None) or \
            QtMultimedia.QMediaDevices.defaultAudioInput()
        fmt = QtMultimedia.QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QtMultimedia.QAudioFormat.SampleFormat.Int16)
        if not chosen.isFormatSupported(fmt):
            fmt = chosen.preferredFormat()
        self.source = QtMultimedia.QAudioSource(chosen, fmt, self)
        self.device = self.source.start()
        if self.device is None:
            self.source = None
            return "The microphone could not be opened (check the computer's privacy settings)."
        self.timer.start(500)
        self.decide_timer.start(2000)
        return ""

    def stop(self):
        self.timer.stop()
        self.decide_timer.stop()
        if self.source is not None:
            self.source.stop()
            self.source = None
        self.device = None
        if self.offset:
            self.offset = 0
            self.offset_changed.emit(0)

    def read(self):
        if self.device is None:
            return
        data = bytes(self.device.readAll())
        fmt = self.source.format()
        if not data:
            return
        if fmt.sampleFormat() == QtMultimedia.QAudioFormat.SampleFormat.Float:
            samples, scale = array.array("f"), 1.0
        else:
            samples, scale = array.array("h"), 32768.0
        samples.frombytes(data[:len(data) // samples.itemsize * samples.itemsize])
        if samples:
            picked = samples[::4]
            power = sum((x / scale) ** 2 for x in picked) / len(picked)
            self.feed(10 * math.log10(power) if power > 0 else -90.0)

    def feed(self, level_db):
        self.levels.append(level_db)

    def decide(self):
        """Every 2 seconds: move the volume one point toward what the room's noise asks for."""
        if not self.levels:
            return
        level = sum(self.levels) / len(self.levels)
        self.levels = []
        self.history = (self.history + [level])[-HISTORY:]
        target = offset_for(level, quiet_level(self.history), self.max_points)
        if target != self.offset:
            self.offset += 1 if target > self.offset else -1
            self.offset_changed.emit(self.offset)
