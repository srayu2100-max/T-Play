"""Emergency announcement, the window side: the full-screen message, the panel, the hold button, and the controller
that ties an alert to the music player, the screens, the network and Talio.

T-Play is background-music software. It is NOT a certified fire alarm (see emergency.HONESTY).
"""

import datetime as dt
import os
import socket
import sys
import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import emergency as em
from .emergency import HONESTY, HONESTY_SHORT, KINDS
from .widgets import label, text_button

ALLCLEAR_S = 15            # how long the green ALL CLEAR screen stays
HOUSEKEEPING_MS = 2000
SENDER_CHECK_S = 30        # how often a receiver asks the computer that sent a LAN alert whether it is still on
END_HERE_S, END_HERE_NO_PIN_S = 3, 5
MUSIC_ACTIONS = ("play", "pause", "next", "previous", "volume", "mute", "play_playlist", "play_stream", "play_track",
                 "announce", "resume_schedule", "shuffle", "repeat")
REFUSED_TEXT = "Emergency active: music is off until All clear."


def kind_colour(alert_or_kind):
    kind = alert_or_kind if isinstance(alert_or_kind, str) else alert_or_kind.get("kind")
    return em.ALL_CLEAR["colour"] if kind == "all_clear" else KINDS.get(kind, KINDS["custom"])["colour"]


def local_time(iso):
    """"09:02" for an ISO time, in this computer's time zone."""
    try:
        return dt.datetime.fromtimestamp(em.epoch_of(iso)).strftime("%H:%M")
    except (ValueError, OSError, OverflowError):
        return ""


def computer_name():
    try:
        return socket.gethostname()[:60] or "this computer"
    except OSError:
        return "this computer"


_reduced = None


def reduced_motion():
    """True when the system asks for less motion (the message then does not pulse). Best effort: Windows, macOS and
    GNOME are asked once; TPLAY_REDUCED_MOTION=1 forces it."""
    global _reduced
    if os.environ.get("TPLAY_REDUCED_MOTION"):
        return os.environ["TPLAY_REDUCED_MOTION"] != "0"
    if _reduced is not None:
        return _reduced
    result = False
    try:
        if sys.platform == "win32":
            import ctypes
            flag = ctypes.c_int(1)
            ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0)    # SPI_GETCLIENTAREAANIMATION
            result = not flag.value
        else:
            import subprocess
            command = (["defaults", "read", "com.apple.universalaccess", "reduceMotion"] if sys.platform == "darwin" else
                       ["gsettings", "get", "org.gnome.desktop.interface", "enable-animations"])
            out = subprocess.run(command, capture_output=True, text=True, timeout=2).stdout.strip().lower()
            result = out == "1" if sys.platform == "darwin" else out == "false"
    except Exception:
        result = False
    _reduced = result
    return result


def mac_pin_window(widget):
    """macOS, best effort: put the message above other apps' full-screen Spaces (floating level, on every Space).
    Nothing happens elsewhere, and a failure is ignored: the window is still shown."""
    if sys.platform != "darwin":
        return False
    try:
        # winId() is a real NSView only on the native Cocoa plugin; with offscreen/minimal (tests, headless) it is a
        # made-up number and sending messages to it crashes the process, which no except can catch.
        if QtGui.QGuiApplication.platformName() != "cocoa":
            return False
    except Exception:
        return False
    try:
        import ctypes
        import ctypes.util
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send = objc.objc_msgSend
        send.restype = ctypes.c_void_p
        view = ctypes.c_void_p(int(widget.winId()))
        send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        window = send(view, objc.sel_registerName(b"window"))
        if not window:
            return False
        send.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long]
        send(window, objc.sel_registerName(b"setLevel:"), 1000)                    # above everything
        send.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        send(window, objc.sel_registerName(b"setCollectionBehavior:"), 1 | 16 | 256)   # all Spaces, stationary, over full screen
        return True
    except Exception:
        return False


# ---- the hold button -----------------------------------------------------------------------------------------------------

class HoldButton(QtWidgets.QAbstractButton):
    """A button that does something only when it is held down for hold_ms: with the mouse, a finger, or Space/Enter.
    Letting go early cancels. Used to send an emergency message and to end it on one computer, so a click or a
    bump never does it."""

    held = QtCore.Signal()

    def __init__(self, text, hold_ms=2000, clock=time.monotonic, colour="#c62828", parent=None):
        super().__init__(parent)
        self.setText(text)
        self.hold_ms = int(hold_ms)
        self.clock = clock
        self.colour = colour
        self._start = None
        self._latched = False            # held once already: needs a release before it can be held again
        self._by_key = False             # the hold is by keyboard: losing the focus then cancels it (a mouse hold is not cancelled by focus)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self.tick)
        self.setMinimumHeight(56)
        self.setMinimumWidth(180)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.describe()

    def describe(self):
        seconds = self.hold_ms / 1000
        self.setAccessibleName(self.text())
        self.setAccessibleDescription("Hold for %g seconds. Letting go early cancels." % seconds)
        self.setToolTip("Hold for %g seconds" % seconds + ((". " + self.help) if getattr(self, "help", "") else ""))

    def set_hold_ms(self, hold_ms):
        self.hold_ms = int(hold_ms)
        self.describe()

    def holding(self):
        return self._start is not None

    def progress(self):
        if self._start is None:
            return 0.0
        return min(1.0, (self.clock() - self._start) * 1000 / max(1, self.hold_ms))

    def begin(self):
        if self._start is None and not self._latched:
            self._start = self.clock()
            self._timer.start()
            self.update()

    def release(self):
        self._start = None
        self._latched = False
        self._by_key = False
        self._timer.stop()
        self.update()

    def tick(self):
        if self._start is None:
            return
        if self.progress() >= 1.0:
            self._start, self._latched = None, True
            self._timer.stop()
            self.update()
            self.held.emit()
        else:
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.begin()
        event.accept()

    def mouseReleaseEvent(self, event):
        self.release()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._start is not None and not self.rect().contains(event.position().toPoint()):
            self.release()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat():
                self._by_key = True
                self.begin()
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not event.isAutoRepeat():
            self.release()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        if self._by_key:                       # a mouse or touch hold ends by release or by leaving the button, not by a focus change
            self.release()
        super().focusOutEvent(event)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        painter.setBrush(QtGui.QColor(self.colour))
        painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff") if self.hasFocus() else QtGui.QColor("#00000066"), 2))
        painter.drawRoundedRect(rect, 12, 12)
        ring = QtCore.QRectF(rect.left() + 12, rect.center().y() - 14, 28, 28)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff55"), 4))
        painter.drawEllipse(ring)
        if self._start is not None:
            painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 4))
            painter.drawArc(ring, 90 * 16, -int(self.progress() * 360 * 16))
        painter.setPen(QtGui.QColor("#ffffff"))
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(max(16, int(self.height() * 0.32)))
        painter.setFont(font)
        painter.drawText(rect.adjusted(52, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft | Qt.TextWordWrap, self.text())


# ---- the full-screen message ---------------------------------------------------------------------------------------------

class StripeBand(QtWidgets.QWidget):
    """The diagonal stripes with "TEST - DRILL - NO ACTION NEEDED" on a drill."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(64)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor("#FFD600"))
        painter.setPen(QtGui.QPen(QtGui.QColor("#000000"), 14))
        for x in range(-self.height(), self.width() + self.height(), 44):
            painter.drawLine(x, self.height(), x + self.height(), 0)
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(36)
        painter.setFont(font)
        text = "TEST – DRILL – NO ACTION NEEDED"
        box = painter.fontMetrics().boundingRect(text).adjusted(-24, -4, 24, 4)
        box.moveCenter(self.rect().center())
        painter.fillRect(box, QtGui.QColor("#000000"))
        painter.setPen(QtGui.QColor("#FFD600"))
        painter.drawText(box, Qt.AlignCenter, text)


class IconShape(QtWidgets.QWidget):
    """The kind's own shape (colour is never the only signal): triangle, square, circle, diamond or tick."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.shape = "triangle"

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        side = min(self.width(), self.height()) - 8
        box = QtCore.QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        painter.setBrush(QtGui.QColor("#ffffff"))
        painter.setPen(Qt.NoPen)
        centre = box.center()
        if self.shape == "triangle":
            painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(centre.x(), box.top()), QtCore.QPointF(box.right(), box.bottom()),
                                                 QtCore.QPointF(box.left(), box.bottom())]))
        elif self.shape == "square":
            painter.drawRoundedRect(box, side * 0.08, side * 0.08)
        elif self.shape == "circle":
            painter.drawEllipse(box)
        elif self.shape == "diamond":
            painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(centre.x(), box.top()), QtCore.QPointF(box.right(), centre.y()),
                                                 QtCore.QPointF(centre.x(), box.bottom()), QtCore.QPointF(box.left(), centre.y())]))
        else:
            painter.drawEllipse(box)
        painter.setPen(QtGui.QPen(QtGui.QColor(self.property("ink") or "#000000"), max(4, side * 0.08), Qt.SolidLine, Qt.RoundCap,
                                  Qt.RoundJoin))
        if self.shape == "check":
            painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(box.left() + side * 0.25, centre.y()),
                                                  QtCore.QPointF(box.left() + side * 0.43, box.top() + side * 0.7),
                                                  QtCore.QPointF(box.left() + side * 0.76, box.top() + side * 0.32)]))
        else:
            lift = side * 0.1 if self.shape == "triangle" else 0
            painter.drawLine(QtCore.QPointF(centre.x(), box.top() + side * 0.28 + lift), QtCore.QPointF(centre.x(), box.top() + side * 0.6 + lift))
            painter.drawPoint(QtCore.QPointF(centre.x(), box.top() + side * 0.76 + lift))


class PinField(QtWidgets.QLineEdit):
    cancelled = QtCore.Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class EmergencyScreen(QtWidgets.QWidget):
    """One full-screen, frameless, always-on-top window on one monitor. It cannot be closed: not by the window's
    close button, Alt+F4, Escape, Cmd+W or Cmd+Q. The only control is "End here" (hold, then the PIN if there is one),
    which ends the message on this computer only."""

    end_requested = QtCore.Signal()
    clear_requested = QtCore.Signal()

    def __init__(self, qscreen, end_hold_ms=END_HERE_S * 1000, clock=time.monotonic):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setObjectName("emergencyScreen")
        self.qscreen = qscreen
        self.allow_close = False
        self.alert = None
        self.mode = "alert"
        self.colour = KINDS["fire"]["colour"]
        self.pulse_on = False
        self.setWindowTitle("T-Play emergency message")
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.top_band, self.bottom_band = StripeBand(), StripeBand()
        self.icon = IconShape()
        self.title = self._text(bold=True)
        self.body = self._text()
        self.body2 = self._text()
        self.info = self._text()
        self.more = self._text(bold=True)
        self.notice = self._text()
        self.footer = self._text()
        self.footer.setText(HONESTY_SHORT)
        self.end_button = HoldButton("End here on this computer", end_hold_ms, clock, colour="#3a3a3a", parent=self)
        self.end_button.setMinimumHeight(48)
        self.end_button.help = "Ends this message on every zone of this computer for 24 hours. Other computers and Talio are not told it is over."
        self.end_button.describe()
        self.end_button.held.connect(self.end_requested)
        self.clear_button = HoldButton("All clear for everyone", end_hold_ms, clock, colour="#1B5E20", parent=self)
        self.clear_button.setMinimumHeight(48)
        self.clear_button.held.connect(self.clear_requested)
        self.clear_button.setVisible(False)
        # the PIN is typed here, on the message itself: a separate dialog would open under this always-on-top window
        self.pin_bar = QtWidgets.QWidget()
        self.pin_prompt = self._text()
        self.pin_field = PinField()
        self.pin_field.setEchoMode(QtWidgets.QLineEdit.Password)
        self.pin_field.setAccessibleName("PIN")
        self.pin_field.setMinimumHeight(40)
        self.pin_field.setMaximumWidth(260)
        self.pin_ok = QtWidgets.QPushButton("OK")
        self.pin_cancel = QtWidgets.QPushButton("Cancel")
        for button in (self.pin_ok, self.pin_cancel):
            button.setMinimumHeight(40)
        pin_row = QtWidgets.QHBoxLayout(self.pin_bar)
        pin_row.setContentsMargins(0, 0, 0, 0)
        pin_row.addStretch(1)
        pin_row.addWidget(self.pin_prompt)
        pin_row.addWidget(self.pin_field)
        pin_row.addWidget(self.pin_ok)
        pin_row.addWidget(self.pin_cancel)
        pin_row.addStretch(1)
        self.pin_bar.setVisible(False)
        self.say_label = self._text(bold=True)
        self.say_label.setVisible(False)
        self.pin_callback = None
        self.busy_check = None                 # the presenter's "is any screen of this computer busy"
        self.pin_timeout = QtCore.QTimer(self)
        self.pin_timeout.setSingleShot(True)
        self.pin_timeout.timeout.connect(self.pin_close)
        self.pin_field.returnPressed.connect(self.pin_done)
        self.pin_ok.clicked.connect(self.pin_done)
        self.pin_cancel.clicked.connect(self.pin_close)
        self.pin_field.cancelled.connect(self.pin_close)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        centre = QtWidgets.QVBoxLayout()
        centre.setContentsMargins(48, 24, 48, 12)
        centre.setSpacing(12)
        centre.addStretch(1)
        centre.addWidget(self.icon, 0, Qt.AlignHCenter)
        for widget in (self.title, self.body, self.body2, self.info, self.more, self.notice):
            centre.addWidget(widget)
        centre.addStretch(1)
        bottom = QtWidgets.QHBoxLayout()
        bottom.setContentsMargins(24, 8, 24, 16)
        bottom.addWidget(self.footer, 1)
        bottom.addWidget(self.clear_button, 0, Qt.AlignRight | Qt.AlignBottom)
        bottom.addWidget(self.end_button, 0, Qt.AlignRight | Qt.AlignBottom)
        layout.addWidget(self.top_band)
        layout.addLayout(centre, 1)
        layout.addWidget(self.say_label)
        layout.addWidget(self.pin_bar)
        layout.addLayout(bottom)
        layout.addWidget(self.bottom_band)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(500)               # a pulse of 1 Hz at most: never faster than 3 flashes a second
        self.timer.timeout.connect(self.on_timer)
        self.beats = 0
        self.apply_style()

    @staticmethod
    def _text(bold=False):
        widget = QtWidgets.QLabel("")
        widget.setTextFormat(Qt.PlainText)          # what a sender wrote is never read as markup
        widget.setWordWrap(True)
        widget.setAlignment(Qt.AlignCenter)
        widget.setStyleSheet("color: #ffffff; background: transparent;" + ("font-weight: 800;" if bold else ""))
        return widget

    def apply_style(self):
        colour = QtGui.QColor(self.colour)
        if self.pulse_on:
            colour = colour.darker(120)
        self.setStyleSheet("QWidget#emergencyScreen { background: %s; }" % colour.name())
        self.setAutoFillBackground(True)
        self.icon.setProperty("ink", self.colour)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_text()

    def fit_text(self):
        """Large type: the title at least 7 % of the screen height (and 48 px), the message 4 % (and 32 px)."""
        height = self.height() if self.height() > 200 else (self.qscreen.size().height() if self.qscreen is not None else 800)
        for widget, share, minimum in ((self.title, 0.07, 48), (self.body, 0.04, 32), (self.body2, 0.04, 32),
                                       (self.info, 0.022, 18), (self.more, 0.03, 22), (self.notice, 0.025, 20)):
            font = widget.font()
            font.setPixelSize(max(minimum, int(height * share)))
            widget.setFont(font)
        font = self.footer.font()
        font.setPixelSize(max(14, int(height * 0.018)))
        self.footer.setFont(font)
        side = max(80, int(height * 0.16))
        self.icon.setFixedSize(side, side)

    def show_alert(self, alert, others=(), notice=""):
        """Show this alert (the top one) and "+N more" for the others."""
        self.mode, self.alert = "alert", alert
        kind = alert["kind"]
        self.colour = kind_colour(kind)
        self.icon.shape = KINDS[kind]["icon"]
        test = bool(alert.get("test"))
        self.top_band.setVisible(test)
        self.bottom_band.setVisible(test)
        self.title.setText(("TEST – " if test else "") + alert["title"])
        self.body.setText(alert.get("text", ""))
        self.body2.setText(alert.get("text2", ""))
        self.body2.setVisible(bool(alert.get("text2")))
        self.refresh_info()
        names = [KINDS[o["kind"]]["word"] + (" (test)" if o.get("test") else "") for o in others]
        self.more.setText("+%d more active alert%s: %s" % (len(others), "" if len(others) == 1 else "s", ", ".join(names[:3]))
                          if others else "")
        self.more.setVisible(bool(others))
        self.notice.setText(notice)
        self.notice.setVisible(bool(notice))
        self.end_button.setVisible(True)
        self.apply_style()
        self.icon.update()
        if not reduced_motion() and not self.timer.isActive():
            self.timer.start()

    def show_clear(self, info):
        """The green ALL CLEAR screen."""
        self.mode, self.alert = "clear", None
        self.colour = em.ALL_CLEAR["colour"]
        self.icon.shape = "check"
        self.top_band.hide()
        self.bottom_band.hide()
        self.title.setText("ALL CLEAR")
        self.body.setText(info.get("text") or em.ALL_CLEAR["default_text"])
        self.body2.hide()
        self.info.setText("%s%s" % (local_time(info.get("at_iso", "")) and "All clear given at %s" % local_time(info["at_iso"]),
                                    (" · by %s" % info["by"]) if info.get("by") else ""))
        self.more.hide()
        self.notice.hide()
        self.end_button.hide()
        self.clear_button.hide()
        self.pin_bar.hide()
        self.say_label.hide()
        self.pulse_on = False
        self.timer.stop()
        self.apply_style()
        self.icon.update()

    def refresh_info(self):
        alert = self.alert
        if not alert:
            return
        started = em.epoch_of(alert.get("since") or alert["at"])
        minutes = max(0, int((time.time() - started) // 60))
        ago = "just now" if minutes < 1 else "%d min ago" % minutes
        parts = ["Sent %s" % local_time(alert["at"]), ago]
        if alert.get("by"):
            parts.append("by %s" % alert["by"])
        self.info.setText(" · ".join(parts))

    def ask_pin(self, prompt, callback):
        """Show the PIN field on this window; callback(text or None) runs when OK or Cancel is pressed."""
        self.pin_callback = callback
        self.pin_timeout.start(60000)          # an abandoned PIN field must not stop the window being kept on top for good
        self.pin_prompt.setText(prompt)
        self.pin_field.clear()
        self.pin_bar.setVisible(True)
        self.pin_field.setFocus()
        self.activateWindow()              # once, now: so the keyboard goes to the field

    def say(self, text):
        """A line above the buttons (a wrong PIN, "give the All clear in Talio"), for a few seconds."""
        self.say_label.setText(text)
        self.say_label.setVisible(bool(text))
        if text:
            QtCore.QTimer.singleShot(8000, lambda: self.say_label.setVisible(False) if self.say_label.text() == text else None)

    def pin_close(self):
        self.pin_timeout.stop()
        callback, self.pin_callback = self.pin_callback, None
        self.pin_field.clear()
        self.pin_bar.setVisible(False)
        if callback is not None:
            callback(None)

    def pin_done(self):
        self.pin_timeout.stop()
        callback, self.pin_callback = self.pin_callback, None
        text = self.pin_field.text()
        self.pin_field.clear()
        self.pin_bar.setVisible(False)
        if callback is not None:
            callback(text)

    def busy(self):
        """A hold or a PIN entry is going on: nothing may move the focus or restart it."""
        return self.pin_bar.isVisibleTo(self) or self.end_button.holding() or self.clear_button.holding()

    def on_timer(self):
        self.beats += 1
        if self.mode == "alert":
            self.pulse_on = not self.pulse_on
            self.apply_style()
            if self.beats % 4 == 0:
                self.refresh_info()
        if self.beats % 4 == 0 and self.isVisible() and not self.busy() and not (self.busy_check and self.busy_check()):     # kept on top: other windows may have come up
            self.raise_()                         # raise only: taking the keyboard back moved the focus between monitors

    def place(self):
        """Put the window on its screen, full screen, on top."""
        self.create()
        handle = self.windowHandle()
        if handle is not None and self.qscreen is not None:
            handle.setScreen(self.qscreen)
        if self.qscreen is not None:
            self.setGeometry(self.qscreen.geometry())
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        mac_pin_window(self)

    def remove(self):
        self.allow_close = True
        self.timer.stop()
        self.close()
        self.deleteLater()

    # the window cannot be closed or dismissed
    def closeEvent(self, event):
        if self.allow_close:
            super().closeEvent(event)
        else:
            event.ignore()

    def keyPressEvent(self, event):
        event.accept()                            # Escape, Alt+F4, Cmd+W, Cmd+Q and the rest do nothing here

    def event(self, event):
        if event.type() == QtCore.QEvent.ShortcutOverride:
            event.accept()                       # a shortcut key goes to this window, not to the menu behind it
            return True
        return super().event(event)


# ---- the window that shows it (one per computer) -------------------------------------------------------------------------

class Presenter(QtCore.QObject):
    """Shows the message on every screen and plays the sound on every output, once per computer, even when several
    zones run here: the zone that holds presenter.lock presents the most important alert of all zones."""

    def __init__(self, controller, screens=None, player_factory=None, clock=time.time):
        super().__init__(controller)
        self.controller = controller
        self.screens_func = screens or QtGui.QGuiApplication.screens
        self.player_factory = player_factory
        self.clock = clock
        self.base = controller.base_dir
        from .settings import private_dir
        private_dir(em.shared_folder(self.base))
        self.lock_path = os.path.join(em.shared_folder(self.base), "presenter.lock")
        self.lock = QtCore.QLockFile(self.lock_path)
        self.lock.setStaleLockTime(0)         # a lock goes stale only when its process is gone, never by the clock (a clock jump made two presenters)
        self.holding = False
        self.orphans = []
        self.screens = []                 # EmergencyScreen, one per monitor
        self.player = None
        self.audio_key = None
        self.clear_played = set()
        self.last_try = 0.0
        self.top = None
        self.report = {"ok": 0, "failed": []}
        self.connected = False

    def try_lock(self, force=False):
        now = self.clock()
        if self.holding:
            return True
        if not force and now - self.last_try < 2:
            return False
        self.last_try = now
        if self.lock.tryLock(0):
            self.holding = True
        return self.holding

    def still_ours(self):
        if not os.path.exists(self.lock_path):
            return False
        try:
            info = self.lock.getLockInfo()
        except Exception:
            return True
        if isinstance(info, tuple) and len(info) == 4:         # (ok, pid, host, app) in some bindings, (pid, host, app) in others
            ok, pid = info[0], info[1]
        elif isinstance(info, tuple) and info and isinstance(info[0], int):
            ok, pid = True, info[0]
        else:
            return True                                    # no readable info: do not give up the lock
        return not ok or pid == os.getpid()

    def lose_lock(self):
        """Another process (or nobody) has the lock file now: stop showing and playing without removing that file. The old
        lock object is kept, never unlocked, because unlocking would delete the new holder's file."""
        self.orphans.append(self.lock)
        self.lock = QtCore.QLockFile(self.lock_path)
        self.lock.setStaleLockTime(0)
        self.holding = False
        self.release()

    def valid_clear(self):
        """The All clear that is being shown now, or None."""
        now = self.clock()
        marks = [m for m in em.read_markers(self.base, "allclear", self.clock, max_age=120).values()
                 if float(m.get("until", 0)) > now]
        return max(marks, key=lambda m: float(m.get("at", 0))) if marks else None

    def refresh(self, force=False):
        """One look: who shows what. Called every second while an alert is active (and by hand, in tests)."""
        union = em.read_active(self.base, self.clock)
        clear = None if union else self.valid_clear()
        if not union and not clear:
            if self.holding:
                self.release()
            return False
        if self.holding and not self.still_ours():      # the lock file was removed or taken by another process: give way, then try again
            self.lose_lock()
        if not self.try_lock(force):
            return False
        if union:
            self.present(union)
        else:
            self.present_clear(clear)
        return True

    def screens_wanted(self):
        try:
            return list(self.screens_func())
        except Exception:
            return []

    def sync_screens(self):
        wanted = self.screens_wanted()
        if not self.connected:
            app = QtGui.QGuiApplication.instance()
            if app is not None:
                app.screenAdded.connect(self.screens_changed)
                app.screenRemoved.connect(self.screens_changed)
                self.connected = True
        while len(self.screens) > len(wanted):
            self.screens.pop().remove()
        for index, qscreen in enumerate(wanted):
            if index < len(self.screens):
                if self.screens[index].qscreen is not qscreen:
                    self.screens[index].qscreen = qscreen
                    self.screens[index].place()
                continue
            screen = EmergencyScreen(qscreen, self.controller.end_hold_s() * 1000)
            screen.busy_check = self.any_busy
            screen.end_requested.connect(lambda screen=screen: self.controller.screen_end_requested(screen))
            screen.clear_requested.connect(lambda screen=screen: self.controller.screen_clear_requested(screen))
            self.screens.append(screen)
            screen.place()

    def any_busy(self):
        """A hold or a PIN entry is going on on any screen of this computer: none of them may raise itself now."""
        return any(screen.busy() for screen in self.screens)

    def screens_changed(self, *_args):
        if self.holding:
            QtCore.QTimer.singleShot(200, self.refresh)

    def present(self, union):
        top, others = union[0], union[1:]
        self.top = top
        self.sync_screens()
        notice = self.controller.notice_for(top)
        for screen in self.screens:
            screen.end_button.set_hold_ms(self.controller.end_hold_s() * 1000)
            screen.clear_button.set_hold_ms(self.controller.end_hold_s() * 1000)
            screen.show_alert(top, others, notice)
            screen.clear_button.setVisible(any(a.get("source") != "talio" for a in union))
            if not screen.isVisible():
                screen.place()
        self.start_audio(top["kind"], ("alert", top["id"]))
        report = self.player.report() if self.player is not None else {"ok": 0, "failed": []}
        self.report = report
        self.controller.presented(report, len(self.screens))

    def present_clear(self, clear):
        self.top = None
        self.sync_screens()
        for screen in self.screens:
            screen.show_clear(clear)
            if not screen.isVisible():
                screen.place()
        key = ("clear", clear.get("id", ""))
        if key not in self.clear_played:
            self.clear_played.add(key)
            self.start_audio("all_clear", key, once=True)

    def make_player(self):
        s = self.controller.settings
        outputs = s["emergency_outputs"]
        ids = (s["audio_output"],) if outputs == "zone" and s["audio_output"] else ()
        factory = self.player_factory
        if factory is None:
            from .player import EmergencyPlayer as factory
        return factory(outputs=outputs, ids=ids, folder=os.path.join(self.controller.settings.directory, "emergency"))

    def start_audio(self, kind, key, once=False):
        if self.audio_key == key:
            return
        self.audio_key = key
        s = self.controller.settings
        if self.player is None:
            self.player = self.make_player()
        path, how = em.sound_for(kind, s.directory, s["emergency_sounds"])
        volume = int(s["emergency_volume"])
        try:
            if once:
                self.player.play_once(path, volume)
            else:
                self.player.play_loop(path, volume, 1000 if how == "tone" else 3000)
        except Exception as error:
            from . import applog
            applog.write("emergency: the sound could not start: %s" % error, s.directory)

    def release(self):
        """Nothing to show any more: the windows go, the sound stops, the lock is given back."""
        for screen in self.screens:
            screen.remove()
        self.screens = []
        if self.player is not None:
            try:
                self.player.stop()
            except Exception:
                pass
        self.audio_key = None
        self.top = None
        if self.connected:
            app = QtGui.QGuiApplication.instance()
            if app is not None:
                try:
                    app.screenAdded.disconnect(self.screens_changed)
                    app.screenRemoved.disconnect(self.screens_changed)
                except (RuntimeError, TypeError):
                    pass
            self.connected = False
        if self.holding:
            if self.still_ours():
                self.lock.unlock()
            else:                                          # another process holds the file now: leave it alone
                self.orphans.append(self.lock)
            self.holding = False
        self.report = {"ok": 0, "failed": []}


# ---- asking for a PIN ------------------------------------------------------------------------------------------------------

def ask_pin_dialog(parent, prompt):
    """The PIN typed in, or None when cancelled. Always on top (the emergency windows are), and a child of `parent`
    (the window that asks). The full-screen message asks for its PIN on itself instead, see EmergencyScreen.ask_pin."""
    dialog = QtWidgets.QInputDialog(parent)
    dialog.setWindowTitle("T-Play emergency")
    dialog.setLabelText(prompt)
    dialog.setTextEchoMode(QtWidgets.QLineEdit.Password)
    dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    dialog.setWindowModality(Qt.ApplicationModal)
    return dialog.textValue() if dialog.exec() else None


# ---- the controller ----------------------------------------------------------------------------------------------------------

class EmergencyController(QtCore.QObject):
    """One per window (zone). Holds the state, stops the music, makes the screen and the sound happen (through the
    presenter), relays to the other computers and reports to Talio."""

    changed = QtCore.Signal()
    started = QtCore.Signal(dict)          # an alert began on this zone
    cleared = QtCore.Signal(list, dict)    # alerts ended by an All clear (the alerts, the clear info)
    ended = QtCore.Signal(list)            # alerts ended on this computer only (End here)
    relayed = QtCore.Signal(dict)          # {address: {"ok", "error"}} after a relay
    raised = QtCore.Signal(dict)           # an alert was started on site: Talio is told (POST /raise)
    clear_raised = QtCore.Signal(dict)     # an All clear given on site: Talio is told

    def __init__(self, window, base_dir=None, screens=None, player_factory=None):
        super().__init__(window)
        from . import zones
        self.window = window
        self.settings = window.settings
        self.base_dir = base_dir or zones.base_dir()
        self.folder = os.path.join(self.settings.directory, "emergency")
        self.state = em.EmergencyState(self.folder, log=self.log)
        self.presenter = Presenter(self, screens=screens, player_factory=player_factory)
        self.allclear_s = ALLCLEAR_S
        self.held = False                  # the music is on hold
        self.clearing = False              # the green ALL CLEAR screen is up; music returns after it
        self.was_playing = False
        self.relay_results = {}            # address -> {"ok", "error", "name"}
        self.peers = {}                    # address -> last emergency_status answer or {"error": ...}
        self.notices = {}                  # alert id -> a line for the screen
        self.raised_by = self.state.inputs   # input id -> alert id (kept in state.json)
        self.last_report = {"ok": 0, "failed": []}
        self.screen_count = 0
        self.downloading = set()
        self.sound_errors = {}
        self.pin_prompt = None             # replaced in tests: pin_prompt(text) -> str or None
        self.lock = threading.Lock()
        from .emergency_inputs import InputManager
        self.inputs = InputManager(self)   # the network trigger (and the relay contacts)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(HOUSEKEEPING_MS)
        self.timer.timeout.connect(self.housekeeping)
        self.last_sender_check = 0.0
        self.resume_timer = QtCore.QTimer(self)
        self.resume_timer.setSingleShot(True)
        self.resume_timer.timeout.connect(self.resume_music)
        self.panel = None
        self.sender_answer.connect(self.on_sender_answer)
        self.sound_done.connect(self.on_sound_done)
        if self.state.entries:                   # a restart during an emergency: back in emergency at once
            QtCore.QTimer.singleShot(0, self.restore)

    # -- small helpers
    def log(self, text):
        from . import applog
        applog.write(text, self.settings.directory)

    def active(self):
        return self.state.active()

    def blocking(self):
        """True while music must not start: an alert is active, or the ALL CLEAR screen is still up."""
        return bool(self.state.entries) or self.clearing

    def enabled(self):
        return bool(self.settings["emergency_on"])

    def zone_name(self):
        return self.window.zone or "Main"

    def player_id(self):
        return self.state.player

    def end_hold_s(self):
        return END_HERE_S if self.pins() else END_HERE_NO_PIN_S

    def pins(self):
        return [p for p in (self.settings["manager_pin"], self.settings["emergency_pin"]) if p]

    def pin_ok(self, given):
        import hmac
        if not given:
            return False
        return any(hmac.compare_digest(str(given).encode(), pin.encode()) for pin in self.pins())

    def ask_pin(self, prompt, parent=None):
        if self.pin_prompt is not None:
            return self.pin_prompt(prompt)
        return ask_pin_dialog(parent or self.window, prompt)

    def needs_send_pin(self):
        mode = self.settings["emergency_send_pin"]
        return mode == "pin" or (mode == "auto" and bool(self.pins()))

    def notice_for(self, alert):
        return self.notices.get(alert["id"], "")

    # -- an alert begins
    def restore(self):
        if self.state.entries and not self.held:
            self.begin_hold()
            self.after_change()

    def receive(self, value, relayed=True):
        """An alert from another computer (the network relay or a controller). Returns (started, reason). Raises
        ValueError for a bad alert and PermissionError when this computer does not take emergency messages. An alert
        that names Talio players is applied only when this zone's own Talio player is one of them; one that names
        none is a venue-network alert and every zone that receives it applies it."""
        alert = em.clean_alert(value)
        if not self.enabled():
            raise PermissionError("Emergency messages are switched off on this computer.")
        if alert["players"]:
            if not self.state.player or self.state.player not in alert["players"]:
                return False, "not for this zone"
            source = "talio"            # a Talio alert that came by the venue network: Talio's answers settle it
        else:
            source = "lan"
        return self.start(alert, source, relay=False)

    def start(self, alert, source, relay=False, relay_to=None):
        """Start an alert on this zone. relay: also send it to the other computers (the first zone of a Talio alert,
        or an alert started here). Returns (started, reason)."""
        try:
            alert = em.clean_alert(alert)
        except ValueError as error:
            return False, str(error)
        if not self.state.start(alert, source):
            if self.state.last_reason == "test":
                self.log("emergency: a test (%s) was refused while a real alert is active" % alert["id"])
            return False, self.state.last_reason
        for old in self.state.replaced:
            self.log("emergency: the drill %s ended because a real alert began" % old["id"])
        self.log("emergency: %s %s%s started from %s (%s)" % (alert["kind"], alert["id"], " (test)" if alert["test"] else "",
                                                           source, alert["by"] or alert["origin"]))
        self.begin_hold()
        self.after_change()
        self.started.emit(dict(self.state.get(alert["id"]) or alert))
        if relay:
            self.relay_alert(alert, relay_to)
        return True, ""

    def begin_hold(self):
        """Music off, screen kept on, check on the shared files."""
        w = self.window
        if self.resume_timer.isActive():
            self.resume_timer.stop()
        self.clearing = False
        if not self.held:
            self.held = True
            self.was_playing = bool((w.active and w.player.is_playing()) or w.retry_timer.isActive() or w.on_fallback)
            w.retry_timer.stop()
            hold = getattr(w.player, "set_emergency_hold", None)
            if hold:
                hold(True)
            w.active = False
            w.set_playing_ui(False)
            if not os.environ.get("TPLAY_NO_AWAKE"):
                w.awake.set(True, display=True)
            w.awake_off.stop()
        self.timer.start()

    def after_change(self):
        """The list of active alerts changed: tell the shared files, the presenter and the window."""
        em.write_active(self.base_dir, self.zone_name(), [dict(a) for a in self.state.active()])
        self.presenter.refresh(force=True)
        if self.state.entries and not self.presenter.holding:
            self.state_playing_elsewhere()
        w = self.window
        try:
            w.refresh()
            w.statusBar().showMessage(self.status_line(), 0 if self.state.entries else 15000)
        except Exception:
            pass
        self.changed.emit()

    def state_playing_elsewhere(self):
        """Another zone on this computer shows the message: this zone's alerts are as good as playing."""
        for alert in self.state.active():
            if alert["state"] == "received":
                self.state.set_state(alert["id"], "playing")
                self.ack(alert, "playing", "shown by another zone on this computer")

    def status_line(self):
        current = self.state.current()
        if not current:
            return "Emergency over."
        return "EMERGENCY: %s%s. Music is off until All clear." % (current["title"], " (test)" if current["test"] else "")

    def presented(self, report, screens):
        """The presenter tells what really happened on this computer: screens shown, outputs playing."""
        self.last_report, self.screen_count = report, screens
        for alert in self.state.active():
            if screens or report.get("ok"):
                if alert["state"] != "playing":
                    self.state.set_state(alert["id"], "playing")
                    self.ack(alert, "playing", self.detail(report))
            elif alert["state"] != "failed":
                self.state.set_state(alert["id"], "failed", "neither the screen nor any sound output could start")
                self.ack(alert, "failed", "neither the screen nor any sound output could start")

    @staticmethod
    def detail(report):
        text = "%d output(s)" % report.get("ok", 0)
        if report.get("failed"):
            text += "; failed: " + "; ".join(report["failed"][:3])
        return text[:300]

    def ack(self, alert, state, detail="", via="talio"):
        talio = getattr(self.window, "talio", None)
        if talio is not None and hasattr(talio, "emergency_ack"):
            talio.emergency_ack(alert, state, detail, via)

    # -- raising an alert on this computer
    def self_source_zone(self):
        control = self.window.control
        s = self.settings
        if not control or not s["zone_id"]:
            return None
        zone_id = "".join(c for c in s["zone_id"] if c.isalnum())
        if len(zone_id) < 4:
            return None
        return {"zone_id": zone_id[:64], "port": control.port, "computer": computer_name()}

    def lan_ready(self):
        s = self.settings
        return bool(s["control_on"] and s["network_key"] and self.window.control)

    def targets(self, scope="lan"):
        """Addresses of the other computers to reach for a scope: "self" (none), "lan" (every zone this computer
        knows) or a list of addresses."""
        if scope == "self" or not self.lan_ready():
            return []
        page = getattr(self.window, "zones_page", None)
        known = list(page.zones) if page is not None else []
        if isinstance(scope, (list, tuple, set)):
            known = [a for a in known if a in scope]
        return [a for a in known if not (page and page.is_self(a))]

    def kind_text(self, kind):
        """The title and texts of a kind: the business's own (from Talio) where it set them, else the built-in ones."""
        data = KINDS[kind]
        own = self.settings["emergency_texts"]
        own = own.get(kind) if isinstance(own, dict) and isinstance(own.get(kind), dict) else {}
        result = {"title": str(own.get("title") or "").strip() or data["default_title"],
                  "text": str(own.get("text") or "").strip() or data["default_text"],
                  "text2": str(own.get("text2") or "").strip()}
        return result

    def raise_alert(self, kind, title="", text="", test=False, origin="app", by="", scope="lan", text2=""):
        """Start an alert from this computer (button, phone remote, an input): here at once, then on the venue
        network, and Talio is told. Returns {"id", "started", "reason", "relaying"}."""
        if not self.enabled():
            raise PermissionError("Emergency messages are switched off on this computer.")
        if kind not in KINDS:
            raise ValueError("Unknown kind of message.")
        by = by or "%s (%s)" % ("Emergency button" if origin == "app" else origin, computer_name())
        defaults = self.kind_text(kind)
        if not text and not title and not text2:           # nothing typed: the business's own wording, in its own languages
            title, text, text2 = defaults["title"], defaults["text"], defaults["text2"]
        elif not title:
            title = defaults["title"]
        alert = em.make_alert(kind, title=title, text=text, text2=text2, test=test, origin=origin, by=by[:80],
                              business=self.settings["business_name"], source_zone=self.self_source_zone())
        ok, reason = self.start(alert, "local", relay=False)
        result = {"id": alert["id"], "started": ok, "reason": reason, "relaying": 0}
        if not ok:
            return result
        targets = self.targets(scope)
        if targets:
            result["relaying"] = len(targets)
            self.relay_alert(alert, targets)
        self.raised.emit(dict(alert))
        return result

    def relay_alert(self, alert, addresses=None, action="emergency_start", value=None):
        """Send the alert (or an All clear) to the other computers in the background. One hop: a receiver never
        relays again. The results are kept for the panel and the Talio report."""
        if addresses is None:
            addresses = self.targets("lan")
            if addresses and action == "emergency_start" and not em.claim_relay(self.base_dir, alert["id"]):
                return                      # another zone on this computer relays this alert
        if not addresses:
            return
        payload = dict(value if value is not None else alert)
        key = self.settings["network_key"]
        names = {a: (getattr(self.window, "zones_page", None) and self.window.zones_page.zone_name(a)) or a for a in addresses}

        def work():
            results = em.relay(addresses, key, action, payload)
            with self.lock:
                for address, result in results.items():
                    self.relay_results[address] = dict(result, name=names.get(address, address), action=action)
            self.relayed.emit(dict(results))
        threading.Thread(target=work, daemon=True).start()

    # -- ending
    IN_TALIO = ("This alert came from Talio. Give the All clear in Talio, or use End here on this computer "
                "(it stays ended on this computer for 24 hours).")

    def clear_alerts(self, ids=None, by="", text="", false_alarm=False, relay=True, source_info=None):
        """An All clear given here: ends the alerts that this computer or this network started, shows ALL CLEAR, then
        the music may return. An alert from Talio is never ended this way (only Talio's own All clear ends it, or End
        here on this computer): ending it everywhere would leave Talio listing an alert the building no longer shows.
        Only what was really ended is relayed to the other computers, and only alerts raised here are told to Talio."""
        pool = {a["id"]: a for a in self.state.active() if a["source"] != "talio"}
        ids = [i for i in (ids if ids else list(pool)) if i in pool]
        if not ids:
            return []
        sources = {i: pool[i]["source"] for i in ids}
        clear = {"v": 1, "ids": ids[:50], "at": em.now_iso(), "by": by[:80], "text": text or em.ALL_CLEAR["default_text"],
                 "false_alarm": bool(false_alarm), "test": all((self.state.get(i) or {}).get("test", False) for i in ids)}
        clear = em.clean_clear(clear)
        ended = self.apply_clear(clear)
        done = [a["id"] for a in ended]
        if not done:
            return ended
        if relay and self.lan_ready():
            self.relay_alert({}, self.targets("lan"), action="emergency_clear", value=dict(clear, ids=done))
        mine = [i for i in done if sources.get(i) == "local"]
        if relay and mine:
            self.clear_raised.emit(dict(clear, ids=mine))
        return ended

    def all_clear_problem(self):
        """"" when a person may give the All clear here, else why not (everything active came from Talio, or nothing is)."""
        union = em.read_active(self.base_dir)
        local = [a for a in union if a.get("source") != "talio"] + [a for a in self.state.active() if a["source"] != "talio"]
        if local:
            return ""
        return self.IN_TALIO if (union or self.state.entries) else "There is no alert to clear."

    def perform_all_clear(self, by, false_alarm=False):
        """The All clear, once a person has held the button and given the PIN (where one is needed). Covers the alerts of
        every zone on this computer that came from here or the network. Returns the ids ended on this zone."""
        union = em.read_active(self.base_dir)
        ids = []
        for alert in union + [dict(a) for a in self.state.active()]:
            if alert.get("source") != "talio" and alert["id"] not in ids:
                ids.append(alert["id"])
        own = [i for i in ids if self.state.has(i)]
        others = [i for i in ids if i not in own]
        ended = self.clear_alerts(own, by=by, false_alarm=false_alarm) if own else []
        if others:
            targets = self.targets("lan")
            if targets:
                clear = em.clean_clear({"v": 1, "ids": others[:50], "at": em.now_iso(), "by": by[:80],
                                        "text": em.ALL_CLEAR["default_text"], "false_alarm": bool(false_alarm), "test": False})
                self.relay_alert({}, targets, action="emergency_clear", value=clear)
            for ident in others:                      # the other zones on this computer: End here for them, as a fall-back
                em.write_marker(self.base_dir, "ended", ident, {"how": "allclear"})
        return ended

    def request_all_clear(self, by, false_alarm=False, parent=None):
        """The panel's All clear, after its hold: the PIN by the rule for sending. Returns (done, text for the person)."""
        problem = self.all_clear_problem()
        if problem:
            return False, problem
        if self.needs_send_pin() and not self.pin_ok(self.ask_pin("Enter the manager or emergency PIN to give the All clear.", parent)):
            return False, "That PIN is not right. Nothing was cleared."
        self.perform_all_clear(by, false_alarm)
        return True, "All clear given."

    def screen_clear_requested(self, screen):
        """"All clear for everyone" was held on a full-screen message: the same rules, the PIN typed on that screen."""
        by = "All clear from the full screen (%s)" % computer_name()
        problem = self.all_clear_problem()
        if problem:
            screen.say(problem)
            return
        if not self.needs_send_pin():
            self.perform_all_clear(by)
            return

        def given(text):
            if text is None:
                return
            if not self.pin_ok(text):
                screen.say("That PIN is not right. Nothing was cleared.")
                return
            self.perform_all_clear(by)
        screen.ask_pin("PIN to give the All clear:", given)

    def screen_end_requested(self, screen):
        """"End here" was held on a full-screen message: the PIN (if there is one) is typed on that screen."""
        if not self.pins():
            self.request_end_here(ask=False)
            return

        def given(text):
            if text is None:
                return
            if not self.pin_ok(text):
                screen.say("That PIN is not right. The message stays.")
                try:
                    self.window.statusBar().showMessage("That PIN is not right. The message stays.", 10000)
                except Exception:
                    pass
                return
            self.end_here_everywhere("pin")
        screen.ask_pin("PIN to end this message on this computer:", given)

    def receive_clear(self, value, relayed=False):
        clear = em.clean_clear(value)
        if not self.enabled():
            raise PermissionError("Emergency messages are switched off on this computer.")
        keep = [i for i in clear["ids"] if (self.state.get(i) or {}).get("source") == "talio"]
        if keep:                       # only Talio ends a Talio alert (or End here on this computer)
            clear = dict(clear, ids=[i for i in clear["ids"] if i not in keep])
            if not clear["ids"]:
                return []
        return self.apply_clear(clear)

    def apply_clear(self, clear):
        """End the alerts of an All clear on this zone."""
        ended = self.state.clear(clear["ids"], clear)
        if not ended:
            return []
        self.log("emergency: all clear for %s by %s%s" % (", ".join(a["id"] for a in ended), clear["by"] or "?",
                                                         " (false alarm)" if clear["false_alarm"] else ""))
        for alert in ended:
            self.ack(alert, "cleared", "all clear", "talio")
            self.notices.pop(alert["id"], None)
        self.cleared.emit(ended, dict(clear))
        if self.state.entries:
            self.after_change()
            return ended
        em.write_active(self.base_dir, self.zone_name(), [])
        self.clearing = True
        em.write_marker(self.base_dir, "allclear", clear["ids"][0], {"until": time.time() + self.allclear_s, "text": clear["text"],
                                                                      "by": clear["by"], "id": clear["ids"][0],
                                                                      "at_iso": clear["at"]})
        self.presenter.refresh(force=True)
        self.resume_timer.start(int(self.allclear_s * 1000))
        self.after_clear_ui()
        return ended

    def after_clear_ui(self):
        try:
            self.window.refresh()
            self.window.statusBar().showMessage("All clear. Music returns in a moment.", 15000)
        except Exception:
            pass
        self.changed.emit()

    def end_here(self, how="pin"):
        """End every alert on this computer only (not the other computers, not Talio)."""
        ended = self.state.end_here(None, how)
        if not ended:
            return []
        self.log("emergency: ended on this computer only (%s): %s" % (how, ", ".join(a["id"] for a in ended)))
        for alert in ended:
            em.write_marker(self.base_dir, "ended", alert["id"], {"how": how})
            self.ack(alert, "ended_here", "ended on this computer (%s)" % how, "talio")
        self.ended.emit(ended)
        self.finish(show_clear=False)
        return ended

    def end_here_everywhere(self, how):
        """End here for every zone on this computer: the screen shows the most important alert of all of them, so
        ending only this zone's own alerts would leave the message up. The other zones end theirs when they see the markers."""
        for alert in em.read_active(self.base_dir):
            if not self.state.has(alert["id"]):
                em.write_marker(self.base_dir, "ended", alert["id"], {"how": how})
        ended = self.end_here(how)
        self.presenter.refresh(force=True)
        return ended

    def request_end_here(self, ask=True):
        """The "End here" button was held long enough: ask for the PIN if there is one, then end here (the panel's
        route; a full-screen message asks on itself, see screen_end_requested)."""
        if self.pins() and ask:
            given = self.ask_pin("Enter the manager or emergency PIN to end this message on this computer.")
            if not self.pin_ok(given):
                if given is not None:
                    try:
                        self.window.statusBar().showMessage("That PIN is not right. The message stays.", 10000)
                    except Exception:
                        pass
                return False
            how = "pin"
        else:
            how = "hold"
        self.end_here_everywhere(how)
        return True

    def finish(self, show_clear):
        """No alert is left on this zone (ended on site): give the music back."""
        em.write_active(self.base_dir, self.zone_name(), [])
        self.presenter.refresh(force=True)
        self.after_clear_ui()
        self.resume_music()

    def resume_music(self):
        """The ALL CLEAR is over (or End here): the hold ends and the music returns by the schedule, or as it was."""
        if self.state.entries:
            self.clearing = False
            return
        w = self.window
        self.clearing = False
        self.resume_timer.stop()
        for mark in em.read_markers(self.base_dir, "allclear", max_age=600):
            em.remove_marker(self.base_dir, "allclear", mark)      # the green screen is over
        self.presenter.refresh(force=True)
        if not self.presenter.holding:
            self.timer.stop()
        if not self.held:
            return
        self.held = False
        hold = getattr(w.player, "set_emergency_hold", None)
        if hold:
            hold(False)
        if w.awake.display:
            w.awake.set(True)
        was = self.was_playing
        self.was_playing = False
        resumed = False
        try:
            items, hours = w.schedule_state()
            if w.settings["schedule_on"] and (items or hours is not None):
                w.scheduled_key = None
                w.run_schedule(force=True)
                resumed = w.active
                if not resumed and hours is not None:
                    from . import schedule as sc
                    if not sc.is_open(w.clock(), hours):
                        resumed = True                 # closed now: stays silent
            if not resumed and was and w.queue:
                w.play_index(w.current, reason="after emergency")
        except Exception as error:
            self.log("emergency: the music could not return: %s" % error)
        try:
            w.set_playing_ui(w.active)
            w.refresh()
            w.statusBar().showMessage("Emergency over. Music is back.", 15000)
        except Exception:
            pass
        self.changed.emit()

    # -- Talio's state
    def reconcile(self, data, source="talio"):
        """Make this zone agree with the emergency object of a Talio answer (4.4). Returns the ids started."""
        if not isinstance(data, dict):
            return []
        started = []
        seq = data.get("seq") if isinstance(data.get("seq"), int) and not isinstance(data.get("seq"), bool) else None
        active_ids = set()
        for item in data.get("active") if isinstance(data.get("active"), list) else []:
            try:
                alert = em.clean_alert(item)
            except ValueError as error:
                self.log("emergency: an alert from Talio was refused: %s" % error)
                continue
            active_ids.add(alert["id"])
            if self.state.remembered(alert["id"]) or self.state.has(alert["id"]) or not self.enabled():
                continue
            ok, _reason = self.start(alert, "talio", relay=True)
            if ok:
                started.append(alert["id"])
        clears = []
        for item in data.get("cleared") if isinstance(data.get("cleared"), list) else []:
            try:
                info = em.clean_clear({"ids": [item.get("id")], "at": item.get("at"), "by": item.get("by", ""),
                                       "text": item.get("text", ""), "false_alarm": bool(item.get("false_alarm")),
                                       "test": bool(item.get("test"))})
            except (ValueError, AttributeError, TypeError):
                continue
            clears.append(info)
        for info in clears:
            if self.state.has(info["ids"][0]):
                self.apply_clear(info)
            else:
                self.state.clear(info["ids"], info)                # remembered: it never starts late
        for alert in self.state.active():
            gone = alert["source"] == "talio" and alert["id"] not in active_ids and \
                (alert.get("seq") is None or (seq is not None and seq >= alert["seq"]))
            if gone and self.state.has(alert["id"]):
                self.apply_clear({"v": 1, "ids": [alert["id"]], "at": em.now_iso(), "by": "Talio", "text": "",
                                  "false_alarm": False, "test": alert["test"]})
        return started

    # -- housekeeping while something is active
    def housekeeping(self):
        if not self.state.entries and not self.clearing:
            if not self.presenter.holding:
                self.timer.stop()
            else:
                self.presenter.refresh()
            return
        em.write_active(self.base_dir, self.zone_name(), [dict(a) for a in self.state.active()])
        if self.clearing or self.presenter.holding:
            self.presenter.refresh()
        for ident, mark in em.read_markers(self.base_dir, "ended", max_age=3600).items():
            if self.state.has(ident):
                self.state.end_here(ident, "computer")
                self.log("emergency: %s was ended on this computer from another zone's screen" % ident)
                self.ended.emit([{"id": ident}])
                if not self.state.entries:
                    self.finish(show_clear=False)
                    return
        if self.state.entries:
            self.presenter.refresh()
            if not self.presenter.holding:
                self.state_playing_elsewhere()
            if self.window.awake.display:
                self.window.awake.refresh()
            if time.time() - self.last_sender_check >= SENDER_CHECK_S:
                self.last_sender_check = time.time()
                self.check_senders()

    def find_sender(self, alert):
        """The address of the computer that started a LAN alert, or "" when it is not known here."""
        zone = alert.get("source_zone")
        page = getattr(self.window, "zones_page", None)
        if not zone or page is None:
            return ""
        from . import netcontrol
        for address in list(page.zones):
            if netcontrol._zone_ids.get(address) == zone["zone_id"] or \
                    (address.endswith(":%d" % zone["port"]) and (page.zones[address].get("status") or {}).get("zone_id") == zone["zone_id"]):
                return address
        return ""

    def check_senders(self, ask=None):
        """A LAN alert whose All clear was lost: ask the computer that sent it. When it says the alert is over, end
        it here too; when it cannot be reached, say so on the screen (the alert stays: the safe side)."""
        from . import netcontrol
        key = self.settings["network_key"]
        for alert in self.state.active():
            if alert["source"] != "lan" or not alert.get("source_zone"):
                continue
            address = self.find_sender(alert)
            if not address or not key:
                continue
            ident, name = alert["id"], alert["source_zone"].get("computer") or address

            def work(ident=ident, address=address, name=name):
                try:
                    answer = (ask or (lambda a: netcontrol.command(a, key, "emergency_status", None, timeout=3)))(address)
                    status = answer.get("emergency") if isinstance(answer.get("emergency"), dict) else answer
                    ids = [a.get("id") for a in status.get("active", [])]
                    over = ident not in ids and ident not in status.get("ended_here", [])
                    self.sender_answer.emit(ident, name, "over" if over else "active")
                except Exception:
                    self.sender_answer.emit(ident, name, "lost")
            threading.Thread(target=work, daemon=True).start()

    sender_answer = QtCore.Signal(str, str, str)

    def on_sender_answer(self, ident, name, result):
        if not self.state.has(ident):
            return
        if result == "over":
            self.apply_clear({"v": 1, "ids": [ident], "at": em.now_iso(), "by": name, "text": "", "false_alarm": False,
                              "test": bool((self.state.get(ident) or {}).get("test"))})
        elif result == "lost":
            self.notices[ident] = ("Cannot reach %s, which sent this. If the danger is over, use End here with the "
                                   "manager PIN." % name)
        else:
            self.notices.pop(ident, None)

    # -- status for Talio, controllers and the phone
    def status(self):
        """status.emergency (3.3)."""
        s = self.settings
        names = s["emergency_sounds"] if isinstance(s["emergency_sounds"], dict) else {}
        sounds = {kind: em.sound_state(kind, s.directory, names, self.downloading, self.sound_errors) for kind in em.SOUND_KINDS}
        try:
            from .player import Player
            outputs = len(Player.outputs())
        except Exception:
            outputs = 0
        return {"supported": 1, "active": self.state.status_alerts(self.last_report, self.screen_count),
                "ended_here": self.state.ended_here()[-20:], "sounds": sounds, "outputs": outputs,
                "inputs": self.inputs.status() if self.inputs is not None else [],
                "setup_version": s["emergency_setup_version"]}

    def remote_view(self):
        """What the phone remote's banner shows: the top alert and the per-zone results of a relay."""
        current = self.state.current()
        view = {"on": bool(self.state.entries), "clearing": self.clearing}
        if current:
            view.update(kind=current["kind"], title=current["title"], text=current["text"], text2=current["text2"],
                        test=current["test"], at=current["at"], by=current["by"], id=current["id"],
                        more=max(0, len(self.state.entries) - 1), colour=kind_colour(current))
        view["results"] = [{"zone": r.get("name", a), "ok": r["ok"], "error": r["error"]} for a, r in self.relay_results.items()][:40]
        return view

    # -- sounds from Talio
    def apply_setup(self, setup):
        """The business's emergency set-up from Talio (6.5): numbers and texts are checked like config; recordings are
        downloaded now (not at alarm time) from links that pass the source policy."""
        from .talio import clean_config_report, EMERGENCY_SETUP_KEYS
        s = self.settings
        values, refused = clean_config_report({k: v for k, v in (setup or {}).items() if k in EMERGENCY_SETUP_KEYS},
                                              self.window.source_policy(), None)
        values.setdefault("emergency_texts", {})          # a business setup is complete: what it no longer lists is gone
        links = values.pop("emergency_audio", {})
        s.update(values, EMERGENCY_SETUP_KEYS)
        if isinstance(setup, dict) and isinstance(setup.get("setup_version"), str) and len(setup["setup_version"]) < 40:
            s["emergency_setup_version"] = setup["setup_version"]
        try:
            s.save()
        except OSError:
            pass
        self.drop_removed_sounds(links)
        s["emergency_audio"] = links
        self.fetch_sounds(links)
        self.window.talio_refused = (list(self.window.talio_refused or []) + refused)[:20]
        return refused

    def drop_removed_sounds(self, links):
        """A recording the business took away in Talio stops being used (the chime plays again). Only recordings that
        came from Talio go; the owner's own recordings, chosen in Settings, stay."""
        import json
        known = self.known_sounds()
        sounds = dict(self.settings["emergency_sounds"] or {})
        changed = False
        for kind in [k for k in list(known) if k not in links]:
            entry = known.pop(kind)
            file = entry.get("file") if isinstance(entry, dict) else ""
            if file and sounds.get(kind) == file:
                sounds.pop(kind, None)
                try:
                    os.remove(os.path.join(self.folder, os.path.basename(file)))
                except OSError:
                    pass
            changed = True
        if changed:
            self.settings["emergency_sounds"] = sounds
            try:
                from .settings import open_private, private_dir
                private_dir(self.folder)
                with open_private(os.path.join(self.folder, "sounds.json"), "w", encoding="utf-8") as f:
                    json.dump(known, f)
                self.settings.save()
            except OSError:
                pass
            self.changed.emit()

    def fetch_sounds(self, links, wait=False):
        """Download the recordings in the background (one thread per kind)."""
        policy = self.window.source_policy()
        folder = self.folder
        done = []
        for kind, url in links.items():
            if kind not in em.SOUND_KINDS or not isinstance(url, str) or not url:
                continue
            marker = os.path.join(folder, "sounds.json")
            known = self.known_sounds().get(kind, {})
            current = (self.settings["emergency_sounds"] or {}).get(kind)
            if known.get("url") == url and current and not em.sound_problem(os.path.join(folder, current), folder):
                continue
            self.downloading.add(kind)

            def work(kind=kind, url=url):
                try:
                    name = em.fetch_sound(url, folder, kind, policy)
                    self.sound_errors.pop(kind, None)
                    self.sound_done.emit(kind, name, url, "")
                except Exception as error:
                    self.sound_errors[kind] = str(error)[:200]
                    self.sound_done.emit(kind, "", url, str(error))
            thread = threading.Thread(target=work, daemon=True)
            thread.start()
            done.append(thread)
        if wait:
            for thread in done:
                thread.join(90)
        return done

    sound_done = QtCore.Signal(str, str, str, str)

    def known_sounds(self):
        import json
        try:
            with open(os.path.join(self.folder, "sounds.json"), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def on_sound_done(self, kind, name, url, error):
        import json
        self.downloading.discard(kind)
        if error:
            self.log("emergency: the %s recording could not be used (%s); the chime stays" % (kind, error))
            left = list(getattr(self.window, "talio_refused", None) or [])
            note = "emergency %s recording: %s" % (kind, error[:120])
            if note not in left:
                self.window.talio_refused = (left + [note])[:20]      # reported to Talio as status.blocked
            self.changed.emit()
            return
        sounds = dict(self.settings["emergency_sounds"] or {})
        sounds[kind] = name
        self.settings["emergency_sounds"] = sounds
        known = self.known_sounds()
        known[kind] = {"url": url, "file": name}
        try:
            from .settings import open_private, private_dir
            private_dir(self.folder)
            with open_private(os.path.join(self.folder, "sounds.json"), "w", encoding="utf-8") as f:
                json.dump(known, f)
            self.settings.save()
        except OSError:
            pass
        self.changed.emit()

    def test_sound(self, seconds=5):
        """Settings: the chime on every output for a few seconds, even while music plays (the music goes down for
        2 seconds). Returns the output report."""
        s = self.settings
        path, _how = em.sound_for("fire", s.directory, {})
        from .player import EmergencyPlayer
        player = self.presenter.make_player() if self.presenter.player_factory else EmergencyPlayer(
            s["emergency_outputs"], (s["audio_output"],) if s["audio_output"] else (), self.folder)
        self.test_player = player
        player.play_loop(path, int(s["emergency_volume"]), 500)
        self.log("emergency: the test sound was played on %d output(s)" % player.report().get("ok", 0))
        w = self.window
        if not self.blocking() and w.active and w.player.is_playing():
            volume = w.volume.value()
            w.player.set_volume(max(0, volume * 20 // 100))
            QtCore.QTimer.singleShot(2000, lambda: w.player.set_volume(w.volume.value()))
        QtCore.QTimer.singleShot(int(seconds * 1000), player.stop)
        return player.report()

    # -- the panel
    def open_panel(self, run=True):
        panel = EmergencyPanel(self, self.window)
        self.panel = panel
        if run:
            panel.exec()
        return panel


# ---- the panel ---------------------------------------------------------------------------------------------------------------

class EmergencyPanel(QtWidgets.QDialog):
    """Send an emergency message from this computer, see what it reached, give the All clear."""

    KIND_ORDER = ("fire", "shelter", "weather", "custom")

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("Emergency")
        self.setMinimumWidth(620)
        self.kind = None
        self.honesty = label(HONESTY, word_wrap=True)
        self.honesty.setObjectName("emergencyHonesty")
        self.honesty.setStyleSheet("background: #3a1f1f; color: #ffffff; padding: 10px; font-weight: 700; border: 1px solid #ff5f57;")
        self.honesty.setTextFormat(Qt.PlainText)
        self.buttons = {}
        grid = QtWidgets.QGridLayout()
        for index, kind in enumerate(self.KIND_ORDER):
            button = QtWidgets.QPushButton("%s" % KINDS[kind]["word"])
            button.setCheckable(True)
            button.setMinimumHeight(64)
            button.setAccessibleName(KINDS[kind]["word"])
            button.setStyleSheet("QPushButton { background: %s; color: #ffffff; font-weight: 700; font-size: 16px; border: 3px solid transparent; "
                                 "border-radius: 10px; } QPushButton:checked { border-color: #ffffff; }" % KINDS[kind]["colour"])
            button.clicked.connect(lambda _c=False, k=kind: self.choose(k))          # choosing never sends
            self.buttons[kind] = button
            grid.addWidget(button, index // 2, index % 2)
        self.custom = QtWidgets.QPlainTextEdit()
        self.custom.setPlaceholderText("Your message (up to 280 characters)")
        self.custom.setAccessibleName("Custom message")
        self.custom.setMaximumHeight(70)
        self.custom.textChanged.connect(self.update_preview)
        self.custom.hide()
        self.test = QtWidgets.QCheckBox("Test / drill (zones show TEST and the log marks it as a test)")
        self.test.toggled.connect(self.update_preview)
        self.scope_self = QtWidgets.QRadioButton("This computer only")
        self.scope_lan = QtWidgets.QRadioButton("All zones on this network")
        self.scope_pick = QtWidgets.QRadioButton("Chosen zones")
        lan = controller.lan_ready()
        (self.scope_lan if lan else self.scope_self).setChecked(True)
        self.scope_lan.setEnabled(lan)
        self.zone_list = QtWidgets.QListWidget()
        self.zone_list.setMaximumHeight(90)
        self.zone_list.hide()
        self.scope_pick.setEnabled(lan)
        self.scope_pick.toggled.connect(self.zone_list.setVisible)
        self.lan_note = label("" if lan else "Other computers are not reached: turn on Zone control in Settings.", "muted", word_wrap=True)
        page = getattr(controller.window, "zones_page", None)
        if lan and page is not None:
            for address in controller.targets("lan"):
                item = QtWidgets.QListWidgetItem(page.zone_name(address) or address)
                item.setData(Qt.UserRole, address)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                self.zone_list.addItem(item)
        self.preview = QtWidgets.QLabel("Choose a type of message")
        self.preview.setTextFormat(Qt.PlainText)
        self.preview.setWordWrap(True)
        self.preview.setMinimumHeight(70)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("background: #333; color: #fff; font-weight: 700; padding: 8px;")
        self.hold = HoldButton("Hold to send", controller.settings["emergency_hold_ms"], parent=self)
        self.hold.held.connect(self.send)
        self.confirm_link = text_button("Send with a confirm step", name="link")
        self.confirm_link.clicked.connect(self.send_confirmed)
        self.message = label("", word_wrap=True)
        self.send_box = QtWidgets.QWidget()
        send_layout = QtWidgets.QVBoxLayout(self.send_box)
        send_layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.test, self.scope_self, self.scope_lan, self.scope_pick, self.zone_list, self.lan_note, self.preview,
                       self.hold, self.confirm_link):
            send_layout.addWidget(widget)
        self.active_box = QtWidgets.QWidget()
        active_layout = QtWidgets.QVBoxLayout(self.active_box)
        active_layout.setContentsMargins(0, 0, 0, 0)
        self.active_text = label("", word_wrap=True)
        self.active_text.setTextFormat(Qt.PlainText)
        self.results = QtWidgets.QListWidget()
        self.results.setMaximumHeight(120)
        self.results.setAccessibleName("What each zone did")
        self.false_alarm = QtWidgets.QCheckBox("This was a false alarm")
        self.clear_button = HoldButton("Hold to give the All clear", controller.end_hold_s() * 1000, colour="#1B5E20", parent=self)
        self.clear_button.held.connect(self.give_all_clear)
        self.clear_note = label("", "muted", word_wrap=True)
        self.end_button = HoldButton("End here on this computer", controller.end_hold_s() * 1000, colour="#3a3a3a", parent=self)
        self.end_button.held.connect(controller.request_end_here)
        for widget in (self.active_text, self.results, self.false_alarm, self.clear_note, self.clear_button, self.end_button):
            active_layout.addWidget(widget)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.honesty)
        layout.addLayout(grid)
        layout.addWidget(self.custom)
        layout.addWidget(self.send_box)
        layout.addWidget(self.active_box)
        layout.addWidget(self.message)
        close = text_button("Close")
        close.clicked.connect(self.reject)
        layout.addWidget(close, 0, Qt.AlignRight)
        controller.changed.connect(self.refresh)
        controller.relayed.connect(lambda _r: self.refresh())
        self.poll = QtCore.QTimer(self)
        self.poll.setInterval(5000)
        self.poll.timeout.connect(self.poll_zones)
        self.poll.start()
        self.refresh()

    def choose(self, kind):
        self.kind = kind
        for key, button in self.buttons.items():
            button.setChecked(key == kind)
        self.custom.setVisible(kind == "custom")
        self.update_preview()

    def message_text(self):
        return self.custom.toPlainText().strip() if self.kind == "custom" else ""

    def update_preview(self):
        if not self.kind:
            self.preview.setText("Choose a type of message")
            return
        data = KINDS[self.kind]
        wording = self.controller.kind_text(self.kind)
        text = self.message_text() or wording["text"]
        self.preview.setText(("TEST – " if self.test.isChecked() else "") + wording["title"] + "\n" + text +
                             ("\n" + wording["text2"] if wording["text2"] and not self.message_text() else ""))
        self.preview.setStyleSheet("background: %s; color: #ffffff; font-weight: 700; padding: 8px;" % data["colour"])
        self.hold.setText("Hold to send %s" % wording["title"])
        self.hold.describe()
        self.hold.setAccessibleName("Hold for %g seconds to send %s" % (self.hold.hold_ms / 1000, data["word"]))

    def scope(self):
        if self.scope_self.isChecked():
            return "self"
        if self.scope_pick.isChecked():
            return [self.zone_list.item(i).data(Qt.UserRole) for i in range(self.zone_list.count())
                    if self.zone_list.item(i).checkState() == Qt.Checked]
        return "lan"

    def zone_count(self):
        scope = self.scope()
        return 1 + (0 if scope == "self" else len(self.controller.targets(scope)))

    def send_confirmed(self):
        """For people who cannot hold a button: a question first."""
        if not self.kind:
            self.message.setText("Choose a type of message first.")
            return
        count = self.zone_count()
        ask = "Send %s%s to %d zone%s?" % ("TEST – " if self.test.isChecked() else "", KINDS[self.kind]["default_title"], count,
                                           "" if count == 1 else "s")
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Emergency")
        box.setText(ask)
        send = box.addButton("Send now", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("Cancel", QtWidgets.QMessageBox.RejectRole)
        self.confirm_box = box
        box.exec()
        if box.clickedButton() is send:
            self.send()

    def send(self):
        """The hold (or the confirm step) is done: ask for the PIN if this computer wants one, then send."""
        c = self.controller
        if not self.kind:
            self.message.setText("Choose a type of message first.")
            return None
        if c.needs_send_pin():
            if not c.pin_ok(c.ask_pin("Enter the manager or emergency PIN to send this message.", self)):
                self.message.setText("That PIN is not right. Nothing was sent.")
                return None
        try:
            result = c.raise_alert(self.kind, text=self.message_text(), test=self.test.isChecked(), origin="app",
                                   scope=self.scope())
        except (ValueError, PermissionError) as error:
            self.message.setText(str(error))
            return None
        if not result["started"]:
            self.message.setText({"test": "A test is not sent while a real alert is active.", "known": "Already active.",
                                  "ended": "This alert was ended."}.get(result["reason"], "Not started: %s" % result["reason"]))
        else:
            self.message.setText("Sent. %s" % ("Relaying to %d other zone(s)." % result["relaying"] if result["relaying"] else
                                               "Only this computer was reached." if self.scope() == "self" else ""))
        self.refresh()
        return result

    def give_all_clear(self):
        """The hold is done: the PIN (by the rule for sending), then the All clear of what this computer or this network started."""
        c = self.controller
        done, text = c.request_all_clear("%s (%s)" % ("All clear from the Emergency panel", computer_name()),
                                         false_alarm=self.false_alarm.isChecked(), parent=self)
        self.message.setText(text)
        self.refresh()

    def poll_zones(self):
        """Ask the other zones what they are doing (every 5 s while an alert is active and this panel is open)."""
        c = self.controller
        if not c.state.entries or not c.lan_ready():
            return
        from . import netcontrol
        key = c.settings["network_key"]
        for address in c.targets("lan"):
            def work(address=address):
                try:
                    answer = netcontrol.command(address, key, "emergency_status", None, timeout=3)
                    c.peers[address] = answer
                except Exception as error:
                    c.peers[address] = {"error": str(error) or "no answer"}
                c.changed.emit()
            threading.Thread(target=work, daemon=True).start()

    def refresh(self):
        c = self.controller
        active = c.state.active()
        self.send_box.setVisible(True)
        self.active_box.setVisible(bool(active))
        self.clear_button.set_hold_ms(c.end_hold_s() * 1000)
        self.end_button.set_hold_ms(c.end_hold_s() * 1000)
        problem = c.all_clear_problem() if active else ""
        self.clear_note.setText(problem)
        self.clear_note.setVisible(bool(problem))
        self.clear_button.setEnabled(not problem)
        if active:
            top = active[0]
            self.active_text.setText("ACTIVE: %s%s – %s (sent %s by %s)" % ("TEST – " if top["test"] else "", top["title"], top["text"],
                                                                              local_time(top["at"]), top["by"] or top["origin"]))
        self.results.clear()
        for address, result in list(c.relay_results.items()):
            self.results.addItem("%s: %s" % (result.get("name", address), "reached" if result["ok"] else "NOT reached (%s)" % result["error"]))
        for address, peer in list(c.peers.items()):
            if "error" in peer and address not in c.relay_results:
                self.results.addItem("%s: no answer" % address)


# ---- Settings > Emergency -----------------------------------------------------------------------------------------------------

class InputDialog(QtWidgets.QDialog):
    """One integration input: what it listens to, and the message it starts. What a sender says never changes the message."""

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Emergency input")
        self.cfg = dict(cfg)
        self.name = QtWidgets.QLineEdit(cfg.get("name", ""))
        self.name.setAccessibleName("Name of the input")
        self.type = QtWidgets.QComboBox()
        for value, text in (("serial", "Relay contact on a serial (COM) port"), ("gpio", "Relay contact on a Raspberry Pi pin"),
                            ("http", "Signed network message (HTTP)"), ("udp", "Signed network message (UDP)")):
            self.type.addItem(text, value)
        self.type.setCurrentIndex(max(0, self.type.findData(cfg.get("type", "serial"))))
        self.device = QtWidgets.QLineEdit(cfg.get("device", ""))
        self.device.setPlaceholderText("COM4, /dev/ttyUSB0 or gpiochip0:17")
        self.line = QtWidgets.QComboBox()
        for value in ("cts", "dsr", "dcd", "ri"):
            self.line.addItem(value.upper(), value)
        self.line.setCurrentIndex(max(0, self.line.findData(cfg.get("line", "cts"))))
        self.active = QtWidgets.QComboBox()
        self.active.addItem("Contact closes", "closed")
        self.active.addItem("Contact opens", "open")
        self.active.setCurrentIndex(max(0, self.active.findData(cfg.get("active", "closed"))))
        self.steady = QtWidgets.QSpinBox()
        self.steady.setRange(500, 10000)
        self.steady.setSingleStep(500)
        self.steady.setSuffix(" ms")
        self.steady.setValue(cfg.get("steady_ms", 2000))
        self.kind = QtWidgets.QComboBox()
        for key, info in KINDS.items():
            self.kind.addItem(info["default_title"].title(), key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(cfg.get("kind", "fire"))))
        self.text = QtWidgets.QLineEdit(cfg.get("text", ""))
        self.text.setMaxLength(280)
        self.text.setPlaceholderText("Empty: the standard text of this kind")
        self.scope = QtWidgets.QComboBox()
        self.scope.addItem("Every T-Play computer on this network", "lan")
        self.scope.addItem("This computer only", "self")
        self.scope.setCurrentIndex(max(0, self.scope.findData(cfg.get("scope", "lan"))))
        self.release = QtWidgets.QComboBox()
        self.release.addItem("Nothing (a person gives the All clear)", "nothing")
        self.release.addItem("Give the All clear", "clear")
        self.release.setCurrentIndex(max(0, self.release.findData(cfg.get("on_release", "nothing"))))
        self.test = QtWidgets.QCheckBox("Every message from this input is a TEST")
        self.test.setChecked(bool(cfg.get("test")))
        self.beat = QtWidgets.QSpinBox()
        self.beat.setRange(0, 1440)
        self.beat.setSuffix(" min")
        self.beat.setSpecialValueText("No heartbeat")
        self.beat.setValue(cfg.get("heartbeat_min", 0))
        self.off = QtWidgets.QCheckBox("Switched off")
        self.off.setChecked(bool(cfg.get("off")))
        self.problem = label("", "muted", word_wrap=True)
        form = QtWidgets.QFormLayout()
        for text, widget in (("Name", self.name), ("Type", self.type), ("Device", self.device), ("Line", self.line),
                             ("Active when", self.active), ("Steady for", self.steady), ("Message", self.kind), ("Text", self.text),
                             ("Reaches", self.scope), ("When the contact releases", self.release),
                             ("Heartbeat (network inputs)", self.beat)):
            form.addRow(text, widget)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.check)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(label(HONESTY, "muted", word_wrap=True))
        layout.addLayout(form)
        layout.addWidget(self.test)
        layout.addWidget(self.off)
        layout.addWidget(self.problem)
        layout.addWidget(buttons)
        self.type.currentIndexChanged.connect(self.shape)
        self.shape()

    def shape(self):
        kind = self.type.currentData()
        contact = kind in ("serial", "gpio")
        for widget in (self.device, self.active, self.steady, self.release):
            widget.setEnabled(contact)
        self.line.setEnabled(kind == "serial")
        self.beat.setEnabled(not contact)

    def value(self):
        out = dict(self.cfg, name=self.name.text().strip(), type=self.type.currentData(), kind=self.kind.currentData(),
                   text=self.text.text().strip(), scope=self.scope.currentData(), test=self.test.isChecked(), off=self.off.isChecked(),
                   heartbeat_min=self.beat.value() if self.type.currentData() in ("udp", "http") else 0)
        if self.type.currentData() in ("serial", "gpio"):
            out.update(device=self.device.text().strip(), line=self.line.currentData(), active=self.active.currentData(),
                       steady_ms=self.steady.value(), on_release=self.release.currentData())
        else:
            out.update(device="")
        return out

    def check(self):
        from .emergency_inputs import clean_input
        try:
            self.result_value = clean_input(self.value())
        except ValueError as error:
            self.problem.setText("This input cannot be saved: %s." % error)
            return
        self.accept()


class InputsSection(QtWidgets.QWidget):
    """Settings > Emergency > Inputs: relay contacts and network messages that start an emergency message on their own."""

    def __init__(self, settings, controller=None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.controller = controller
        from .emergency_inputs import clean_inputs
        self.inputs = clean_inputs(settings["emergency_inputs"])
        self.keys = {k: dict(v) for k, v in (settings["emergency_trigger_keys"] or {}).items() if isinstance(v, dict)}
        self.list = QtWidgets.QListWidget()
        self.list.setMaximumHeight(130)
        self.list.setAccessibleName("Emergency inputs")
        self.udp = QtWidgets.QSpinBox()
        self.udp.setRange(1024, 65535)
        self.udp.setValue(settings["emergency_udp_port"])
        self.note = label("", "muted", word_wrap=True)
        self.buttons = {}
        row = QtWidgets.QHBoxLayout()
        for name, text, action in (("add", "Add", self.add), ("edit", "Edit", self.edit), ("remove", "Remove", self.remove),
                                   ("test", "Test input", self.test_input), ("key", "New key", self.new_key),
                                   ("revoke", "Revoke key", self.revoke_key)):
            button = text_button(text)
            button.clicked.connect(action)
            self.buttons[name] = button
            row.addWidget(button)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label("INPUTS", "section"))
        layout.addWidget(label("A relay contact on a COM port or Raspberry Pi pin, or a signed network message from a building "
                               "system, can start the message below. The contact must be a volt-free relay output that the fire "
                               "panel's installer provides: never connect T-Play to a detector or sounder circuit. " + HONESTY, "muted", word_wrap=True))
        layout.addWidget(self.list)
        layout.addLayout(row)
        udp_row = QtWidgets.QHBoxLayout()
        udp_row.addWidget(label("UDP port for network messages", word_wrap=True), 1)
        udp_row.addWidget(self.udp)
        layout.addLayout(udp_row)
        layout.addWidget(self.note)
        self.list.currentRowChanged.connect(self.update_buttons)
        self.fill()

    def states(self):
        manager = getattr(self.controller, "inputs", None)
        return {s["id"]: s for s in manager.status()} if manager is not None else {}

    def fill(self):
        row = self.list.currentRow()
        self.list.clear()
        states = self.states()
        for cfg in self.inputs:
            info = states.get(cfg["id"], {})
            state = "off" if cfg["off"] else info.get("state", "not started yet")
            where = {"serial": cfg["device"] + " " + cfg["line"].upper(), "gpio": cfg["device"], "udp": "UDP", "http": "HTTP"}[cfg["type"]]
            key = "key made" if cfg["id"] in self.keys else ("no key yet" if cfg["type"] in ("udp", "http") else "")
            text = "%s - %s - %s%s%s" % (cfg["name"], where, state, " - " + key if key else "",
                                         " - last signal " + info["last_signal"][11:19] if info.get("last_signal") else "")
            item = QtWidgets.QListWidgetItem(text)
            item.setData(Qt.UserRole, cfg["id"])
            if state.startswith("fault"):
                item.setForeground(QtGui.QBrush(QtGui.QColor("#ff8a80")))
            self.list.addItem(item)
        if 0 <= row < self.list.count():
            self.list.setCurrentRow(row)
        self.update_buttons()

    def current(self):
        row = self.list.currentRow()
        return self.inputs[row] if 0 <= row < len(self.inputs) else None

    def update_buttons(self, *_args):
        cfg = self.current()
        for name in ("edit", "remove", "test"):
            self.buttons[name].setEnabled(cfg is not None)
        network = cfg is not None and cfg["type"] in ("udp", "http")
        self.buttons["key"].setEnabled(network)
        self.buttons["revoke"].setEnabled(network and cfg["id"] in self.keys)

    def next_id(self):
        used = {c["id"] for c in self.inputs}
        number = 1
        while "in%d" % number in used:
            number += 1
        return "in%d" % number

    def add(self):
        dialog = InputDialog({"id": self.next_id(), "type": "serial", "kind": "fire", "scope": "lan"}, self)
        if dialog.exec():
            self.inputs.append(dialog.result_value)
            self.fill()
            self.list.setCurrentRow(len(self.inputs) - 1)

    def edit(self):
        cfg = self.current()
        if cfg is None:
            return
        dialog = InputDialog(cfg, self)
        if dialog.exec():
            self.inputs[self.list.currentRow()] = dialog.result_value
            self.fill()

    def remove(self):
        cfg = self.current()
        if cfg is not None:
            self.inputs = [c for c in self.inputs if c["id"] != cfg["id"]]
            self.keys.pop(cfg["id"], None)
            self.fill()

    def test_input(self):
        """A TEST alert on this computer only (what is saved is used: press OK in Settings first for a new input)."""
        cfg = self.current()
        manager = getattr(self.controller, "inputs", None)
        if cfg is None or manager is None:
            return
        if manager.cfg(cfg["id"]) is None:
            self.note.setText("Press OK to save this input first, then open Settings again to test it.")
            return
        started = manager.test(cfg["id"])
        self.note.setText("A TEST message was started on this computer." if started else
                          "The test could not start (a real alert may be active, or receiving is off).")

    def new_key(self):
        """Makes a secret key for a network input and shows it ONCE; only this computer keeps it."""
        from .emergency_inputs import new_trigger_key
        cfg = self.current()
        if cfg is None or cfg["type"] not in ("udp", "http"):
            return
        key = new_trigger_key()
        self.keys[cfg["id"]] = {"name": cfg["name"][:60], "key": key, "plain": False}
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Key for %s" % cfg["name"])
        box.setTextFormat(Qt.PlainText)
        box.setText("Copy this key into the building system now. It is shown only once.\n\nInput id: %s\nKey: %s\n\n"
                    "Keep it secret: anyone with the key can start an emergency message here. Press OK in Settings to save it. "
                    "A new key replaces the old one." % (cfg["id"], key))
        box.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.exec()
        self.fill()

    def revoke_key(self):
        cfg = self.current()
        if cfg is not None and self.keys.pop(cfg["id"], None) is not None:
            self.note.setText("The key of %s is revoked when you press OK." % cfg["name"])
            self.fill()

    def apply(self):
        """Copy the working list into the settings. Returns "" or what is wrong."""
        ids = [c["id"] for c in self.inputs]
        if len(set(ids)) != len(ids):
            return "Two emergency inputs have the same id."
        s = self.settings
        s["emergency_inputs"] = [dict(c) for c in self.inputs]
        s["emergency_trigger_keys"] = {k: v for k, v in self.keys.items() if k in ids}
        s["emergency_udp_port"] = self.udp.value()
        return ""


class EmergencySettingsPage(QtWidgets.QWidget):
    """The Emergency page of Settings. apply() copies the form into the settings (and says what is wrong, or "")."""

    def __init__(self, settings, controller=None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.controller = controller
        self.setObjectName("transparent")
        self.honesty = label(HONESTY, word_wrap=True)
        self.honesty.setObjectName("emergencyHonesty")
        self.honesty.setTextFormat(Qt.PlainText)
        self.honesty.setStyleSheet("background: #3a1f1f; color: #ffffff; padding: 10px; font-weight: 700; border: 1px solid #ff5f57;")
        self.on = QtWidgets.QCheckBox("Receive emergency messages on this computer")
        self.on.setChecked(settings["emergency_on"])
        self.on.setToolTip("Only this computer's owner can switch receiving off. Talio and other computers cannot.")
        self.volume = QtWidgets.QSlider(Qt.Horizontal)
        self.volume.setRange(30, 100)
        self.volume.setValue(settings["emergency_volume"])
        self.volume.setAccessibleName("Emergency volume")
        self.volume_text = label("%d %%" % self.volume.value())
        self.volume.valueChanged.connect(lambda v: self.volume_text.setText("%d %%" % v))
        self.outputs_all = QtWidgets.QRadioButton("All sound outputs (recommended)")
        self.outputs_pick = QtWidgets.QRadioButton("Only the outputs ticked below")
        self.output_list = QtWidgets.QListWidget()
        self.output_list.setMaximumHeight(110)
        chosen = settings["emergency_outputs"]
        from .player import Player
        for device_id, name, _default in Player.outputs():
            item = QtWidgets.QListWidgetItem(name)
            item.setData(Qt.UserRole, device_id)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if isinstance(chosen, list) and device_id in chosen else Qt.Unchecked)
            self.output_list.addItem(item)
        (self.outputs_pick if isinstance(chosen, list) else self.outputs_all).setChecked(True)
        self.test_button = text_button("Play test sound on all outputs")
        self.test_button.clicked.connect(self.play_test)
        self.test_result = label("", "muted", word_wrap=True)
        self.sounds = {}
        sound_rows = []
        for kind in em.SOUND_KINDS:
            state = label("", "muted")
            choose = text_button("Choose file…")
            choose.clicked.connect(lambda _c=False, k=kind: self.choose_file(k))
            chime = text_button("Use the chime")
            chime.clicked.connect(lambda _c=False, k=kind: self.use_chime(k))
            name = "All clear" if kind == "all_clear" else KINDS[kind]["word"]
            self.sounds[kind] = state
            sound_rows.append(self._line(label(name), state, choose, chime))
        self.pin = QtWidgets.QLineEdit(settings["emergency_pin"])
        self.pin.setEchoMode(QtWidgets.QLineEdit.Password)
        self.pin.setPlaceholderText("6 to 8 digits")
        self.pin.setMaximumWidth(160)
        self.pin.setAccessibleName("Emergency PIN")
        self.send_pin = QtWidgets.QComboBox()
        for value, text in (("auto", "Yes, when a manager or emergency PIN is set"), ("pin", "Always"), ("none", "Never")):
            self.send_pin.addItem(text, value)
        self.send_pin.setCurrentIndex(max(0, self.send_pin.findData(settings["emergency_send_pin"])))
        self.hold = QtWidgets.QSpinBox()
        self.hold.setRange(1, 5)
        self.hold.setSuffix(" s")
        self.hold.setValue(max(1, min(5, round(settings["emergency_hold_ms"] / 1000))))
        self.staff = QtWidgets.QCheckBox("The phone remote's staff PIN may also send an emergency message")
        self.staff.setChecked(settings["remote_staff_emergency"])
        self.extra = QtWidgets.QVBoxLayout()
        self.inputs_section = InputsSection(settings, controller)
        self.extra.addWidget(self.inputs_section)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(label("EMERGENCY ANNOUNCEMENT", "section"))
        layout.addWidget(self.honesty)
        layout.addWidget(label("It stops the music and shows and plays a message on T-Play computers. It has no supervised wiring and no "
                               "battery backup, and it fails when a computer is off, asleep, muted or unplugged.", "muted", word_wrap=True))
        layout.addWidget(self.on)
        layout.addLayout(self._pair("Emergency volume", self.volume, self.volume_text))
        layout.addWidget(label("It ignores the volume limit, the volume bands, room noise and announcement ducking.", "muted", word_wrap=True))
        layout.addWidget(label("SOUND OUTPUTS", "section"))
        for widget in (self.outputs_all, self.outputs_pick, self.output_list, self.test_button, self.test_result):
            layout.addWidget(widget)
        layout.addWidget(label("RECORDINGS (the owner's own; without one a chime plays)", "section"))
        for row in sound_rows:
            layout.addWidget(row)
        layout.addWidget(label("PINS AND SENDING", "section"))
        layout.addLayout(self._pair("Emergency PIN (separate from the staff and manager PINs)", self.pin))
        layout.addLayout(self._pair("Ask for a PIN before sending from this computer", self.send_pin))
        layout.addLayout(self._pair("Hold “Hold to send” for", self.hold))
        layout.addWidget(self.staff)
        layout.addLayout(self.extra)
        self.refresh_sounds()

    @staticmethod
    def _pair(text, *widgets):
        row = QtWidgets.QHBoxLayout()
        words = label(text, word_wrap=True)
        row.addWidget(words, 1)
        for widget in widgets:
            row.addWidget(widget)
        return row

    @staticmethod
    def _line(*widgets):
        holder = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        for index, widget in enumerate(widgets):
            row.addWidget(widget, 1 if index == 1 else 0)
        return holder

    def refresh_sounds(self):
        names = self.settings["emergency_sounds"] if isinstance(self.settings["emergency_sounds"], dict) else {}
        busy = self.controller.downloading if self.controller else ()
        errors = self.controller.sound_errors if self.controller else {}
        for kind, widget in self.sounds.items():
            state = em.sound_state(kind, self.settings.directory, names, busy, errors)
            widget.setText({"ready": "ready (your recording)", "tone": "chime (no recording)"}.get(state, state))

    def choose_file(self, kind):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Choose a recording", os.path.expanduser("~"),
                                                        "Sound files (%s)" % " ".join("*." + e for e in em.SOUND_EXTENSIONS))
        if path:
            self.use_file(kind, path)

    def use_file(self, kind, path):
        """Copy a recording into the emergency folder and use it. Returns "" or the reason it was refused."""
        try:
            name = em.import_sound(path, self.settings.directory, kind)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, "T-Play", str(error))
            return str(error)
        sounds = dict(self.settings["emergency_sounds"] or {})
        sounds[kind] = name
        self.settings["emergency_sounds"] = sounds
        self.refresh_sounds()
        return ""

    def use_chime(self, kind):
        sounds = dict(self.settings["emergency_sounds"] or {})
        sounds.pop(kind, None)
        self.settings["emergency_sounds"] = sounds
        self.refresh_sounds()

    def play_test(self):
        if self.controller is None:
            return
        self.settings["emergency_volume"] = self.volume.value()
        report = self.controller.test_sound()
        self.test_result.setText("Playing for 5 seconds on %d output(s)%s." % (
            report["ok"], ("; failed: " + "; ".join(report["failed"])) if report["failed"] else ""))

    def apply(self):
        """Copy the form into the settings. Returns "" or what is wrong (nothing is changed then)."""
        pin = self.pin.text().strip()
        if pin and not (pin.isascii() and pin.isdigit() and 6 <= len(pin) <= 8):
            return "The emergency PIN must be 6 to 8 digits."
        others = [self.settings["staff_pin"], self.settings["manager_pin"]]
        if pin and pin in others:
            return "The emergency PIN must be different from the staff and manager PINs."
        s = self.settings
        s["emergency_on"] = self.on.isChecked()
        s["emergency_volume"] = self.volume.value()
        if self.outputs_pick.isChecked():
            picked = [self.output_list.item(i).data(Qt.UserRole) for i in range(self.output_list.count())
                      if self.output_list.item(i).checkState() == Qt.Checked]
            s["emergency_outputs"] = picked if picked else "all"
        else:
            s["emergency_outputs"] = "all"
        s["emergency_pin"] = pin
        s["emergency_send_pin"] = self.send_pin.currentData()
        s["emergency_hold_ms"] = self.hold.value() * 1000
        s["remote_staff_emergency"] = self.staff.isChecked()
        return self.inputs_section.apply()
