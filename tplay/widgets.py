"""Drawing pieces shared by T-Play's windows: colours, icons, seek bar, artwork tile."""

import os
import tempfile

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets
from PySide6.QtCore import Qt

ACCENT = "#ff8a1f"
BG = "#1c1c1e"          # window
PANEL = "#232326"       # sidebar, cards
BAR = "#2a2a2d"         # header and control bar
LINE = "#3a3a3d"        # borders
FIELD_LINE = "#4a4a4e"
TEXT = "#f5f5f7"
SOFT = "#d1d1d6"
MUTED = "#a1a1a6"
ROW_ON = "#34343a"
TILE = "#2f2f33"

# Stroke icons, 24 x 24, from the T-Play design.
STROKE = {
    "music": '<path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
    "album": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/>',
    "artist": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.5-7 8-7s8 3 8 7"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18"/>',
    "list": '<path d="M4 6h16M4 12h16M4 18h10"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
    "shuffle": '<path d="M16 4h4v4M4 20L20 4M16 20h4v-4M4 4l5 5M15 15l5 5"/>',
    "repeat": '<path d="M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3"/>',
    "volume": '<path d="M4 9v6h4l5 4V5L8 9zM16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12"/>',
    "download": '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
    "back": '<path d="M15 5l-7 7 7 7"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
    "widget": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 15h6"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1L7 17M17 7l2.1-2.1"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.01"/>',
    "nowplaying": '<path d="M6 18V10M12 18V6M18 18v-5"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "zones": '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/>'
             '<rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
}
# Filled icons.
FILL = {
    "play": '<path d="M8 5v14l11-7z"/>',
    "pause": '<path d="M7 5h4v14H7zM13 5h4v14h-4z"/>',
    "previous": '<path d="M6 5h2v14H6zM20 5v14L9 12z"/>',
    "next": '<path d="M16 5h2v14h-2zM4 5v14l11-7z"/>',
}


def svg(name, color, width=2.0):
    if name in FILL:
        body = '<g fill="%s" stroke="none">%s</g>' % (color, FILL[name])
    else:
        body = ('<g fill="none" stroke="%s" stroke-width="%s" stroke-linecap="round" stroke-linejoin="round">%s</g>'
                % (color, width, STROKE[name]))
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">%s</svg>' % body


def pixmap(name, color, size, width=2.0, scale=2):
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg(name, color, width).encode("utf-8")))
    image = QtGui.QPixmap(size * scale, size * scale)
    image.fill(Qt.transparent)
    painter = QtGui.QPainter(image)
    renderer.render(painter)
    painter.end()
    image.setDevicePixelRatio(scale)
    return image


def icon(name, color=SOFT, on_color=None, size=24):
    result = QtGui.QIcon()
    result.addPixmap(pixmap(name, color, size), QtGui.QIcon.Normal, QtGui.QIcon.Off)
    result.addPixmap(pixmap(name, on_color or color, size), QtGui.QIcon.Normal, QtGui.QIcon.On)
    return result


def check_image_path():
    """A white tick for checked boxes; Qt style sheets need it as a file."""
    path = os.path.join(tempfile.gettempdir(), "t-play-check-%d.png" % os.getpid())
    if not os.path.exists(path):
        pixmap("check", BG, 16, width=3, scale=2).toImage().save(path)
    return path.replace("\\", "/")


_STYLE = None


def style_sheet():
    """The app's style sheet. Call after the QApplication exists (it draws the tick image)."""
    global _STYLE
    if _STYLE is None:
        _STYLE = _build_style()
    return _STYLE


def _build_style():
    return """
QWidget { background: %(BG)s; color: %(TEXT)s; font-size: 14px; }
QToolTip { background: %(BAR)s; color: %(TEXT)s; border: 1px solid %(LINE)s; padding: 4px; }
QLabel { background: transparent; }
QLabel#muted { color: %(MUTED)s; }
QLabel#soft { color: %(SOFT)s; }
QLabel#section { color: %(MUTED)s; font-size: 11px; font-weight: 600; letter-spacing: 0.5px; }
QLabel#heading { font-size: 32px; font-weight: 700; }
QLabel#appname { font-weight: 600; }
QLabel#banner { background: #5a3a12; color: #ffffff; padding: 8px 12px; }
QFrame#header, QFrame#footer { background: %(BAR)s; }
QFrame#header { border-bottom: 1px solid %(LINE)s; }
QFrame#footer { border-top: 1px solid %(LINE)s; }
QFrame#sidebar { background: %(PANEL)s; border-right: 1px solid %(LINE)s; }
QFrame#panel { background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 10px; }
QFrame#field { background: %(BG)s; border: 1px solid %(FIELD_LINE)s; border-radius: 8px; }
QFrame#searchfield { background: %(BG)s; border: 1px solid %(LINE)s; border-radius: 8px; }
QFrame#field QLineEdit, QFrame#searchfield QLineEdit { background: transparent; border: 0; padding: 0; }
QWidget#transparent, QFrame#transparent { background: transparent; }
QPushButton { background: transparent; color: %(TEXT)s; border: 1px solid %(FIELD_LINE)s; border-radius: 8px;
              padding: 0 16px; min-height: 42px; font-weight: 500; }
QPushButton:hover { background: %(LINE)s; }
QPushButton#primary { background: %(ACCENT)s; color: %(BG)s; border: 0; font-weight: 600; padding: 0 20px; }
QPushButton#primary:hover { background: #ff9b3d; }
QPushButton#nav { text-align: left; border: 0; border-radius: 8px; padding: 0 10px; min-height: 44px; color: %(SOFT)s;
                  font-weight: 400; }
QPushButton#nav:hover { background: #2e2e32; }
QPushButton#nav:checked { background: %(LINE)s; color: #ffffff; font-weight: 500; }
QPushButton#link { border: 0; padding: 0 12px; min-height: 44px; color: #c7c7cc; font-size: 13px; font-weight: 500; }
QPushButton#link:hover { color: #ffffff; background: transparent; }
QPushButton#card { text-align: left; background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 10px;
                   padding: 6px 12px; min-height: 52px; font-weight: 400; }
QPushButton#card:hover { background: #2e2e32; }
QToolButton#icon { background: transparent; border: 0; border-radius: 8px; }
QToolButton#icon:hover { background: %(LINE)s; }
QToolButton#play { background: %(ACCENT)s; border: 0; }
QToolButton#play:hover { background: #ff9b3d; }
QToolButton#speed { background: transparent; border: 0; border-radius: 8px; color: %(SOFT)s; font-size: 13px;
                    font-weight: 600; padding: 0 10px; min-height: 44px; }
QToolButton#speed:hover { background: %(LINE)s; }
QToolButton#speed::menu-indicator { image: none; width: 0; }
QMenu { background: %(BAR)s; border: 1px solid %(LINE)s; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 6px; }
QMenu::item:selected { background: %(LINE)s; }
QLineEdit, QSpinBox, QComboBox { background: %(BAR)s; color: %(TEXT)s; border: 1px solid %(FIELD_LINE)s;
                                 border-radius: 8px; padding: 0 10px; min-height: 42px; }
QAbstractSpinBox { qproperty-buttonSymbols: NoButtons; }
QTimeEdit, QDateEdit { background: %(BAR)s; color: %(TEXT)s; border: 1px solid %(FIELD_LINE)s; border-radius: 8px;
                       padding: 0 10px; min-height: 42px; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox QAbstractItemView { background: %(BAR)s; border: 1px solid %(LINE)s; selection-background-color: %(LINE)s; }
QCheckBox { background: transparent; spacing: 10px; min-height: 44px; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 4px; border: 1px solid #6e6e73; background: %(BG)s; }
QCheckBox::indicator:checked { background: %(ACCENT)s; border-color: %(ACCENT)s; image: url(%(CHECK)s); }
QCheckBox:disabled { color: #6e6e73; }
QTableWidget#tracks { background: %(BG)s; border: 1px solid %(LINE)s; border-radius: 10px; outline: 0; }
QTableWidget#tracks::item { border-bottom: 1px solid %(BAR)s; padding: 0 6px; }
QHeaderView { background: %(PANEL)s; border: 0; border-top-left-radius: 10px; border-top-right-radius: 10px; }
QHeaderView::section { background: %(PANEL)s; color: %(MUTED)s; font-size: 11px; font-weight: 600; border: 0;
                       border-bottom: 1px solid %(LINE)s; padding: 10px 6px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: %(FIELD_LINE)s; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSlider { background: transparent; }
QSlider::groove:horizontal { height: 4px; background: %(FIELD_LINE)s; border-radius: 2px; }
QSlider::sub-page:horizontal { background: %(ACCENT)s; border-radius: 2px; }
QSlider::handle:horizontal { background: #ffffff; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }
QStatusBar { background: %(BAR)s; color: %(SOFT)s; border-top: 1px solid %(LINE)s; }
QDialog { background: %(BG)s; }
""" % dict(BG=BG, PANEL=PANEL, BAR=BAR, LINE=LINE, FIELD_LINE=FIELD_LINE, TEXT=TEXT, SOFT=SOFT, MUTED=MUTED,
           ROW_ON=ROW_ON, ACCENT=ACCENT, CHECK=check_image_path())


_FONTS_LOADED = False


def load_fonts():
    """Load the bundled Inter typeface (SIL Open Font License), so T-Play looks the same on every system."""
    global _FONTS_LOADED
    if not _FONTS_LOADED:
        _FONTS_LOADED = True
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "InterVariable.ttf")
        if os.path.exists(path):
            QtGui.QFontDatabase.addApplicationFont(path)


def app_font():
    load_fonts()
    font = QtGui.QFont()
    font.setFamilies(["Inter Variable", "Inter", "SF Pro Text", ".AppleSystemUIFont", "Segoe UI", "Helvetica Neue",
                      "Ubuntu", "Cantarell", "Arial"])
    font.setPixelSize(14)
    return font


def label(text="", name=None, word_wrap=False):
    widget = QtWidgets.QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(word_wrap)
    return widget


def icon_button(name, tip, size=44, icon_size=20, color=TEXT, on_color=None, checkable=False):
    button = QtWidgets.QToolButton()
    button.setObjectName("icon")
    button.setIcon(icon(name, color, on_color, icon_size))
    button.setIconSize(QtCore.QSize(icon_size, icon_size))
    button.setFixedSize(size, size)
    button.setCheckable(checkable)
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.setCursor(Qt.PointingHandCursor)
    return button


def play_button(size):
    """The round orange play / pause button."""
    button = QtWidgets.QToolButton()
    button.setObjectName("play")
    button.setFixedSize(size, size)
    button.setStyleSheet("border-radius: %dpx;" % (size // 2))
    button.setIconSize(QtCore.QSize(size * 2 // 5, size * 2 // 5))
    button.setCursor(Qt.PointingHandCursor)
    set_play_state(button, False)
    return button


def set_play_state(button, playing):
    button.setIcon(icon("pause" if playing else "play", BG, size=button.iconSize().width()))
    button.setAccessibleName("Pause" if playing else "Play")
    button.setToolTip("Pause" if playing else "Play")


def text_button(text, primary=False, name=None):
    button = QtWidgets.QPushButton(text)
    if primary:
        button.setObjectName("primary")
    elif name:
        button.setObjectName(name)
    button.setCursor(Qt.PointingHandCursor)
    return button


PLAYING_ROLE = Qt.UserRole + 1


class RowDelegate(QtWidgets.QStyledItemDelegate):
    """Grey band for the playing row, a lighter one for selected rows; each cell keeps its own text colour."""

    def paint(self, painter, option, index):
        opt = QtWidgets.QStyleOptionViewItem(option)
        selected = bool(opt.state & QtWidgets.QStyle.State_Selected)
        if index.data(PLAYING_ROLE):
            painter.fillRect(opt.rect, QtGui.QColor(ROW_ON))
        elif selected:
            painter.fillRect(opt.rect, QtGui.QColor("#2b2b2f"))
        if selected:
            opt.state &= ~QtWidgets.QStyle.State_Selected
        super().paint(painter, opt, index)


class SeekBar(QtWidgets.QWidget):
    """Progress bar with the buffered part drawn behind the played part; drag to seek."""

    sliderPressed = QtCore.Signal()
    sliderReleased = QtCore.Signal()

    def __init__(self, parent=None, knob=True):
        super().__init__(parent)
        self._value = 0           # played, 0..1000
        self._buffer = 0          # buffered, 0..1000
        self._down = False
        self._seekable = True
        self._knob = knob
        self.setMinimumHeight(20)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Seek")
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def value(self):
        return self._value

    def setValue(self, value):
        value = max(0, min(1000, int(value)))
        if value != self._value:
            self._value = value
            self.update()

    def setBuffer(self, value):
        value = max(0, min(1000, int(value)))
        if value != self._buffer:
            self._buffer = value
            self.update()

    def buffer(self):
        return self._buffer

    def setSeekable(self, seekable):
        self._seekable = seekable
        self.setCursor(Qt.PointingHandCursor if seekable else Qt.ArrowCursor)
        self.update()

    def isSliderDown(self):
        return self._down

    def _value_at(self, x):
        width = max(1, self.width() - 12)
        return int((x - 6) * 1000 / width)

    def mousePressEvent(self, event):
        if not self._seekable or event.button() != Qt.LeftButton:
            return
        self._down = True
        self.sliderPressed.emit()
        self.setValue(self._value_at(event.position().x()))

    def mouseMoveEvent(self, event):
        if self._down:
            self.setValue(self._value_at(event.position().x()))

    def mouseReleaseEvent(self, event):
        if self._down:
            self._down = False
            self.setValue(self._value_at(event.position().x()))
            self.sliderReleased.emit()

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -20, Qt.Key_Right: 20}.get(event.key())
        if step and self._seekable:
            self.sliderPressed.emit()
            self.setValue(self._value + step)
            self.sliderReleased.emit()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        width = self.width() - 12
        y = self.height() / 2
        painter.setPen(Qt.NoPen)
        for amount, color in ((1000, FIELD_LINE), (self._buffer, MUTED), (self._value, ACCENT)):
            if amount > 0:
                painter.setBrush(QtGui.QColor(color))
                painter.drawRoundedRect(QtCore.QRectF(6, y - 2, width * amount / 1000, 4), 2, 2)
        if self._knob and self._seekable:
            painter.setBrush(QtGui.QColor("#ffffff"))
            painter.drawEllipse(QtCore.QPointF(6 + width * self._value / 1000, y), 6, 6)
        painter.end()


class ArtTile(QtWidgets.QLabel):
    """Square cover-art tile: the song's picture, or a music note on a dark tile."""

    def __init__(self, size, radius=None):
        super().__init__()
        self.tile = size
        self.radius = radius if radius is not None else max(8, size // 12)
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignCenter)
        self.setAccessibleName("Cover art")
        self.show_image(None)

    def set_size(self, size):
        """Change the tile's size, keeping its picture."""
        if size != self.tile:
            self.tile = size
            self.radius = max(8, size // 20)
            self.setFixedSize(size, size)
            self.show_image(self.image)

    def show_image(self, image):
        self.image = image
        scale = 2
        canvas = QtGui.QPixmap(self.tile * scale, self.tile * scale)
        canvas.fill(Qt.transparent)
        painter = QtGui.QPainter(canvas)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        path = QtGui.QPainterPath()
        rect = QtCore.QRectF(1, 1, self.tile * scale - 2, self.tile * scale - 2)
        path.addRoundedRect(rect, self.radius * scale, self.radius * scale)
        if image is not None and not image.isNull():
            painter.setClipPath(path)
            scaled = image.scaled(self.tile * scale, self.tile * scale, Qt.KeepAspectRatioByExpanding,
                                  Qt.SmoothTransformation)
            painter.drawImage(QtCore.QPointF((self.tile * scale - scaled.width()) / 2,
                                             (self.tile * scale - scaled.height()) / 2), scaled)
        else:
            painter.fillPath(path, QtGui.QColor(TILE))
            painter.setPen(QtGui.QPen(QtGui.QColor(LINE), scale))
            painter.drawPath(path)
            note = int(self.tile * 0.4)
            painter.drawPixmap(int((self.tile - note) / 2 * scale), int((self.tile - note) / 2 * scale),
                               pixmap("music", ACCENT, note, width=1.5, scale=scale))
        painter.end()
        canvas.setDevicePixelRatio(scale)
        self.setPixmap(canvas)


# ---- every window fits the screen it opens on (owner, 8 Dec 2026: "the UI is overlap from the user screen") ----

def fit_to_screen(window, share=0.94):
    """Shrink window to fit the free part of its screen (without the taskbar) and keep it fully on that screen.
    Laptops at venues are often 1366 x 768, or smaller still with Windows display scaling at 125-150%."""
    screen = window.screen() or QtGui.QGuiApplication.primaryScreen()
    if screen is None:
        return
    area = screen.availableGeometry()
    width, height = int(area.width() * share), int(area.height() * share)
    window.setMinimumSize(min(window.minimumWidth(), width), min(window.minimumHeight(), height))
    if window.maximumWidth() > width and window.maximumWidth() < 16777215:
        window.setMaximumWidth(max(width, window.minimumWidth()))
    if window.maximumHeight() > height and window.maximumHeight() < 16777215:
        window.setMaximumHeight(max(height, window.minimumHeight()))
    window.resize(min(window.width(), width), min(window.height(), height))
    frame = window.frameGeometry()
    x = min(max(frame.x(), area.left()), area.left() + area.width() - frame.width())
    y = min(max(frame.y(), area.top()), area.top() + area.height() - frame.height())
    window.move(max(area.left(), x), max(area.top(), y))


class ScreenFit(QtCore.QObject):
    """Fits each main window and dialog to its screen the first time it shows."""

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Show and isinstance(obj, (QtWidgets.QDialog, QtWidgets.QMainWindow)) \
                and obj.isWindow() and not obj.property("tplay_fitted"):
            obj.setProperty("tplay_fitted", True)
            fit_to_screen(obj)
        return False
