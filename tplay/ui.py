"""T-Play windows: main window, now playing, desktop widget, settings, about.

The look follows the T-Play design: dark window, sidebar with LIBRARY / SOURCES /
PLAYLISTS / STARTUP sections, a queue page with a header block and track table,
an icon control bar with a seek bar that shows the buffer, and a full-window
Now playing view.
"""

import datetime as dt
import os
import time
import random
import secrets
import sys
import threading
from dataclasses import asdict

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import APP_NAME, AUTHOR, CONTACT, DISCLAIMER, LICENCE, SUITE, __version__, autostart, icy, updater, zones
from . import schedule as sc
from .cache import Cache, Downloader
from .emergency_ui import MUSIC_ACTIONS, REFUSED_TEXT
from .settings import PLAN_KEYS
from .playlist import Track, is_downloadable, is_url, load_source, network_link, scan_folder, title_from
from .widgets import (ACCENT, BG, MUTED, PLAYING_ROLE, SOFT, TEXT, ArtTile, RowDelegate, SeekBar, app_font, icon, icon_button, label,
                      play_button, set_play_state, style_sheet, text_button)

DELAY_START_MIN = 5          # delay mode starts once this many minutes are recorded (or the delay, if shorter)
SMOOTH_FAILS = 2             # failures in a row through the smooth server before a station is played directly
FALLBACK_RETRY_S = 300       # the queue that would not play is tried again this often while the fallback folder plays
SMOOTH_OFF_S = 600           # ...and for how long (seconds)
GB = 1024 ** 3


def clock(ms):
    seconds = int(ms // 1000)
    return "%d:%02d" % (seconds // 60, seconds % 60)


def app_icon():
    """The T-Play icon, drawn in code so no image file is needed."""
    pixmap = QtGui.QPixmap(256, 256)
    pixmap.fill(Qt.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setBrush(QtGui.QColor(ACCENT))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(16, 16, 224, 224, 56, 56)
    painter.setPen(QtGui.QColor(BG))
    font = painter.font()
    font.setPixelSize(152)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "T")
    painter.end()
    return QtGui.QIcon(pixmap)


def track_from(item):
    """A Track from saved settings, or None if the entry is damaged."""
    if not isinstance(item, dict) or not isinstance(item.get("source"), str):
        return None
    duration = item.get("duration_ms", 0)
    return Track(item["source"], str(item.get("title", "")), str(item.get("artist", "")),
                 str(item.get("album", "")), duration if isinstance(duration, int) else 0)


def hbox(*items, spacing=8, margins=(0, 0, 0, 0)):
    layout = QtWidgets.QHBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, QtWidgets.QLayout):
            layout.addLayout(item)
        else:
            layout.addWidget(item)
    return layout


def vbox(*items, spacing=8, margins=(0, 0, 0, 0)):
    layout = QtWidgets.QVBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, QtWidgets.QLayout):
            layout.addLayout(item)
        else:
            layout.addWidget(item)
    return layout


def clear_layout(layout):
    """Remove and delete every widget in a layout, hiding each at once."""
    while layout.count():
        old = layout.takeAt(0).widget()
        if old:
            old.hide()
            old.setParent(None)
            old.deleteLater()


def icon_label(name, size=16):
    widget = QtWidgets.QLabel()
    widget.setPixmap(icon(name, SOFT).pixmap(size, size))
    return widget


def frame(name, layout=None):
    widget = QtWidgets.QFrame()
    widget.setObjectName(name)
    if layout is not None:
        widget.setLayout(layout)
    return widget


class Signals(QtCore.QObject):
    progress = QtCore.Signal(str, int)      # url, percent downloaded
    downloaded = QtCore.Signal(str, bool)   # url, success
    loaded = QtCore.Signal(list, str)       # tracks, error message
    stream_info = QtCore.Signal(str, dict)  # stream link, {station, song}
    update_found = QtCore.Signal(object, str, bool)   # Update or None, error, asked by the user
    update_ready = QtCore.Signal(str, str)            # downloaded file, error
    update_progress = QtCore.Signal(int, float, float)  # percent (-1: size unknown), bytes done, bytes in all
    update_status = QtCore.Signal(str)                # "Connection lost… trying again" while downloading


class MainWindow(QtWidgets.QMainWindow):
    PAGE_SONGS, PAGE_ALBUMS, PAGE_ARTISTS, PAGE_SCHEDULE, PAGE_ZONES = range(5)

    def __init__(self, settings, player, autoplay=False, emergency_player_factory=None, emergency_screens=None):
        super().__init__()
        self.settings = settings
        self.player = player
        self.cache = Cache(settings.cache_dir, settings["cache_limit_gb"] * GB)
        self.signals = Signals()
        self.signals.progress.connect(self.on_progress)
        self.signals.downloaded.connect(self.on_downloaded)
        self.signals.loaded.connect(self.on_loaded)
        self.signals.stream_info.connect(self.on_stream_info)
        self.signals.update_found.connect(self.on_update_found)
        self.signals.update_ready.connect(self.on_update_ready)
        self.signals.update_progress.connect(self.on_update_progress)
        self.signals.update_status.connect(lambda text: self.update_text.setText(text))
        self.pending_update = None
        self.updating = False
        self.downloader = Downloader(self.cache, self.signals.progress.emit, self.signals.downloaded.emit)

        self.queue = [t for t in (track_from(item) for item in settings["queue"]) if t]
        self.current = min(max(0, settings["current"]), max(0, len(self.queue) - 1))
        self.progress = {}        # url -> percent, while downloading
        self.failed = set()       # urls whose download failed
        self.active = False       # a track has been handed to the player
        self.errors_in_row = 0
        self.fallback_of = None         # (queue, current) the music that was replaced by the fallback folder
        self.fallback_why = ""          # "closed" (quiet closing music) or "errors" (nothing in the queue played)
        self.fallback_probe = None      # None, "running", or the answer (True/False) of the background check
        self.fallback_retry_at = 0.0    # when the real queue is tried again after "errors"
        self.on_fallback = False
        self.on_backup = False          # playing the offline backup of a live stream
        self.on_delay = False           # playing a live stream a few minutes behind, from the recording
        self.delay_off_until = 0.0      # delay mode failed: play the stream directly until then
        self.delay_server = None
        self.delay_playing = 0             # minutes behind live delay mode plays now
        self.smooth_server = None      # live streams through a buffer in memory (smooth.py)
        self.smooth_link = ""          # the station played through it now
        self.smooth_fails = {}         # station link -> failures in a row through the smooth server
        self.smooth_off_until = {}     # station link -> play it directly (no smooth server) until then
        from .awake import KeepAwake
        self.awake = KeepAwake()       # the computer does not go to sleep while the music plays (8 Dec 2026)
        self.awake_off = QtCore.QTimer(self)
        self.awake_off.setSingleShot(True)
        self.awake_off.setInterval(120000)       # stopped for 2 minutes (not just reconnecting): sleep is allowed again
        self.awake_off.timeout.connect(lambda: self.awake.set(False))
        self.backup_of = None           # (queue, current) to go back to when the stream answers again
        self.seeking = False
        self.widget = None
        self.played_source = ""   # what was handed to the player (file path or link)
        self.artwork = 0          # id of the cover image shown, 0 for none
        self.art_image = None
        self.quitting = False
        self.tray = None
        self.now_song = ""        # song a radio stream says is playing
        self.info_source = ""     # stream that now_song belongs to
        self.retry_delay = 3      # seconds before reconnecting a dropped stream; doubles to 60
        self.delay_timer = QtCore.QTimer(self)          # a live stream moves to delay mode once enough is recorded
        self.delay_timer.timeout.connect(self.check_delay)
        self.delay_timer.start(30000)
        self.retry_timer = QtCore.QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.timeout.connect(lambda: self.play_index(self.current))
        self.info_timer = QtCore.QTimer(self)
        self.info_timer.timeout.connect(self.request_stream_info)
        self.info_timer.start(30000)
        # The schedule: what should play is checked every 15 seconds.
        self.clock = dt.datetime.now          # replaced in tests
        self.manual_until = None              # music changed by hand: the schedule waits until this time
        self.scheduled_key = None             # the schedule item now applied ("closed" when closed)
        self.schedule_timer = QtCore.QTimer(self)
        self.schedule_timer.timeout.connect(self.run_schedule)
        self.schedule_timer.start(15000)
        # Zone control from other T-Play computers (off until turned on in Settings).
        self.control = None
        self.talio_refused = []         # sources Talio's last settings asked for that this computer does not allow
        self.volume_before_mute = None
        self.announce_timer = QtCore.QTimer(self)
        self.announce_timer.timeout.connect(self.announce)

        self.zone = settings["zone_name"]
        # Talio licence (owner, 23 Dec 2026: "make all the apps communicate with the licence control"): the main window
        # checks this computer's T-Play licence file and, when online, tells the Talio Licensing Portal once a day that
        # T-Play is installed here (zones on this computer share its install number). Nothing is locked. About T-Play
        # shows the licence and loads a licence file (talio_licence.py, a copy of Talio-Enterprise-Suite apps-licence).
        self.licence = None
        if not self.zone and not os.environ.get("TPLAY_NO_TALIO"):
            from . import talio_licence
            self.licence = talio_licence.start("tplay", version=__version__, site=lambda: self.settings["outlet_name"])
        # The emergency announcement (not a certified fire alarm): it can stop the music from anywhere below.
        from .emergency_ui import EmergencyController
        self.emergency = EmergencyController(self, screens=emergency_screens, player_factory=emergency_player_factory)
        self.setWindowTitle("%s — %s" % (APP_NAME, self.zone) if self.zone else APP_NAME)
        self.setWindowIcon(app_icon())
        self.setFont(app_font())
        self.resize(1280, 860)          # made smaller on smaller screens: widgets.ScreenFit
        self.setMinimumSize(760, 480)   # fits a 1366 x 768 laptop at 150% display scaling
        self.setStyleSheet(style_sheet())
        self.noise_offset = 0          # volume points added or taken away for the room's noise
        self.fade_started_for = None   # the play a crossfade already began from
        self.plays = 0
        from .loudness import Analyzer
        self.loudness = Analyzer(settings.directory, self)
        self.loudness.measured.connect(self.on_loudness)
        self._build()
        self.emergency_action = QtGui.QAction("Emergency…", self)         # Ctrl+Shift+E (Cmd+Shift+E on macOS)
        self.emergency_action.setShortcut(QtGui.QKeySequence("Ctrl+Shift+E"))
        self.emergency_action.setShortcutContext(Qt.WindowShortcut)
        self.emergency_action.triggered.connect(self.open_emergency)             # opens the panel; never sends by itself
        self.addAction(self.emergency_action)
        self.apply_limits()
        self.player.set_volume(settings["volume"])
        self.apply_output()
        self._build_tray()
        self.refresh()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        # Look for a new release shortly after starting, then every few hours.
        self.update_timer = QtCore.QTimer(self)
        self.update_timer.timeout.connect(lambda: self.check_for_updates(manual=False))
        self.update_timer.start(updater.CHECK_EVERY_HOURS * 3600 * 1000)
        self.first_update_check = QtCore.QTimer(self)   # belongs to the window, so it stops with it
        self.first_update_check.setSingleShot(True)
        self.first_update_check.timeout.connect(lambda: self.check_for_updates(manual=False))
        self.first_update_check.start(20000)
        if (autoplay or settings["autoplay_on_start"]) and self.queue:
            QtCore.QTimer.singleShot(0, lambda: self.play_index(self.current))
        self.restart_control()
        from .talio import Connection
        self.talio = Connection(self)
        self.emergency.raised.connect(self.talio.emergency_raise)
        self.emergency.clear_raised.connect(self.talio.emergency_raise_clear)
        self.talio.restart()
        self.announce_checked = self.clock()           # announcements due after this moment play
        from .noise import NoiseFollower
        self.noise = NoiseFollower(self)
        from . import streambackup
        self.recorder = streambackup.Recorder(os.path.join(settings.directory, "stream-backup"), self)
        self.recorder.changed.connect(self.on_recorder)

        self.noise.offset_changed.connect(self.on_noise)
        QtCore.QTimer.singleShot(1000, self.restart_noise)
        self.jingle_timer = QtCore.QTimer(self)       # scheduled announcements (not the network one)
        self.jingle_timer.timeout.connect(self.run_announcements)
        self.jingle_timer.start(5000)
        self.backup_timer = QtCore.QTimer(self)        # a copy of the settings every day
        self.backup_timer.timeout.connect(self.daily_backup)
        self.backup_timer.start(6 * 3600 * 1000)
        QtCore.QTimer.singleShot(3000, self.daily_backup)
        self.first_schedule_run = QtCore.QTimer(self)   # after the queue starts, so the schedule wins
        self.first_schedule_run.setSingleShot(True)
        self.first_schedule_run.timeout.connect(self.run_schedule)
        self.first_schedule_run.start(500)
        self.first_login_check = QtCore.QTimer(self)    # a few seconds after start: the login entry is looked at
        self.first_login_check.setSingleShot(True)
        self.first_login_check.timeout.connect(self.check_login_entry)
        self.first_login_check.start(6000)

    # ---- layout -----------------------------------------------------------

    def _build(self):
        root = QtWidgets.QWidget()
        self.setCentralWidget(root)
        outer = vbox(spacing=0)
        root.setLayout(outer)

        if not self.player.available:
            hint = ("On Linux, install your system's libva and PulseAudio packages "
                    "(Ubuntu/Debian: sudo apt install libva2 libva-drm2 libpulse0)." if sys.platform.startswith("linux")
                    else "Reinstall T-Play.")
            banner = label("T-Play's audio engine could not start, so nothing can play. %s\nDetails: %s"
                           % (hint, self.player.error or "unknown"), "banner", word_wrap=True)
            outer.addWidget(banner)

        self.update_text = label("", "soft")
        self.update_action = text_button("Update now", primary=True)
        self.update_action.clicked.connect(self.update_now)
        later = text_button("Later")
        later.clicked.connect(lambda: self.update_bar.hide())
        # The download's progress (owner, 8 Dec 2026: "after clicking download there needs to be a progress bar").
        self.update_progress = QtWidgets.QProgressBar()
        self.update_progress.setRange(0, 100)
        self.update_progress.setTextVisible(False)
        self.update_progress.setFixedSize(220, 8)
        self.update_progress.setAccessibleName("Update download")
        self.update_progress.setStyleSheet("QProgressBar { background: #2a2a2d; border: 0; border-radius: 4px; }"
                                           "QProgressBar::chunk { background: %s; border-radius: 4px; }" % ACCENT)
        self.update_progress.hide()
        self.update_bar = frame("panel", hbox(icon_label("download"), self.update_text, self.update_progress, None,
                                              later, self.update_action, spacing=10, margins=(16, 6, 16, 6)))
        self.update_bar.setStyleSheet("QFrame#panel { border-radius: 0; border-width: 0 0 1px 0; }")
        self.update_bar.hide()
        outer.addWidget(self.update_bar)

        self.views = QtWidgets.QStackedWidget()
        outer.addWidget(self.views, 1)

        library = QtWidgets.QWidget()
        library.setLayout(vbox(self._header(), hbox(self._sidebar(), self._pages(), spacing=0), spacing=0))
        library.layout().setStretch(1, 1)
        self.views.addWidget(library)
        self.views.addWidget(self._now_view())

        self.footer = self._footer()
        outer.addWidget(self.footer)
        self.show_page(self.PAGE_SONGS)

    def _header(self):
        name = label("T-Play · %s" % self.zone if self.zone else "T-Play", "appname")
        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText("Search library")
        self.search_edit.setAccessibleName("Search library")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.apply_filter)
        search_icon = QtWidgets.QLabel()
        search_icon.setPixmap(icon("search", MUTED).pixmap(14, 14))
        search = frame("searchfield", hbox(search_icon, self.search_edit, spacing=8, margins=(10, 0, 6, 0)))
        search.setFixedSize(280, 34)
        links = []
        for text, slot in (("About T-Play", self.open_about), ("Settings", self.open_settings),
                           ("Desktop widget", self.toggle_widget), ("Now playing", self.show_now_playing)):
            button = text_button(text, name="link")
            button.clicked.connect(slot)
            links.append(button)
        self.emergency_button = text_button("Emergency")
        self.emergency_button.setObjectName("emergencyButton")
        self.emergency_button.setToolTip("Send an emergency message (Ctrl+Shift+E). Not a certified fire alarm.")
        self.emergency_button.setAccessibleName("Emergency")
        self.emergency_button.setStyleSheet("QPushButton#emergencyButton { background: #b71c1c; color: #ffffff; font-weight: 700; "
                                            "border: 0; border-radius: 6px; padding: 6px 14px; min-height: 22px; }"
                                            "QPushButton#emergencyButton:hover { background: #d32f2f; }")
        self.emergency_button.clicked.connect(self.open_emergency)
        bar = frame("header", hbox(name, None, *links, search, self.emergency_button, spacing=4, margins=(16, 4, 16, 4)))
        return bar

    def _section(self, text):
        heading = label(text, "section")
        heading.setContentsMargins(10, 0, 0, 6)
        return heading

    def _nav(self, text, icon_name, slot, checkable=False):
        button = text_button(text, name="nav")
        button.setIcon(icon(icon_name, MUTED, ACCENT, 16))
        button.setIconSize(QtCore.QSize(16, 16))
        button.setCheckable(checkable)
        button.clicked.connect(slot)
        return button

    def _sidebar(self):
        self.nav_songs = self._nav("Songs", "music", lambda: self.show_page(self.PAGE_SONGS), True)
        self.nav_albums = self._nav("Albums", "album", lambda: self.show_page(self.PAGE_ALBUMS), True)
        self.nav_artists = self._nav("Artists", "artist", lambda: self.show_page(self.PAGE_ARTISTS), True)
        library = vbox(self._section("LIBRARY"), self.nav_songs, self.nav_albums, self.nav_artists, spacing=2)
        sources = vbox(self._section("SOURCES"),
                       self._nav("Open folder", "folder", self.open_folder),
                       self._nav("Open files", "file", self.open_files),
                       self._nav("Network stream", "globe", self.open_network_stream),
                       self._nav("Legal music", "music", self.open_music_sources), spacing=2)
        self.playlist_box = vbox(spacing=2)
        new_playlist = self._nav("New playlist", "plus", self.new_playlist)
        playlists = vbox(self._section("PLAYLISTS"), self.playlist_box, new_playlist, spacing=2)
        self.nav_schedule = self._nav("Weekly schedule", "calendar", lambda: self.show_page(self.PAGE_SCHEDULE), True)
        self.nav_zones = self._nav("Zone controller", "zones", lambda: self.show_page(self.PAGE_ZONES), True)
        schedule_nav = vbox(self._section("SCHEDULE"), self.nav_schedule,
                            self._nav("Operating hours", "clock", lambda: self.schedule_page.edit_hours()),
                            spacing=2)

        self.startup_check = QtWidgets.QCheckBox("Autoplay after restart")
        self.startup_check.setChecked(self.settings["start_at_login"] and self.settings["autoplay_on_start"])
        self.startup_check.toggled.connect(self.set_startup)
        self.startup_note = label("", "muted", word_wrap=True)
        self.startup_note.setStyleSheet("font-size: 12px;")
        startup = vbox(self._section("STARTUP"), self.startup_check, self.startup_note, spacing=2)
        startup.setContentsMargins(10, 12, 0, 0)

        content = QtWidgets.QWidget()
        content.setObjectName("transparent")
        zones_nav = vbox(self._section("ZONES"), self.nav_zones, spacing=2)
        content.setLayout(vbox(library, schedule_nav, zones_nav, sources, playlists, None, startup, spacing=20,
                               margins=(10, 16, 10, 16)))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(content)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        side = frame("sidebar", vbox(scroll, spacing=0))
        side.setFixedWidth(240)
        self.update_startup_note()
        self.rebuild_playlists()
        return side

    def _pages(self):
        self.pages = QtWidgets.QStackedWidget()
        self.pages.addWidget(self._songs_page())
        self.album_table = self._group_table("ALBUM")
        self.artist_table = self._group_table("ARTIST")
        self.pages.addWidget(self._group_page("Albums", self.album_table))
        self.pages.addWidget(self._group_page("Artists", self.artist_table))
        from .schedule_ui import SchedulePage
        self.schedule_page = SchedulePage(self)
        self.pages.addWidget(self.schedule_page)
        from .zones_ui import ZonesPage
        self.zones_page = ZonesPage(self)
        self.pages.addWidget(self.zones_page)
        return self.pages

    def _songs_page(self):
        self.art_small = ArtTile(120, 10)
        self.count_label = label("", "muted", word_wrap=True)
        self.count_label.setMinimumWidth(200)
        heading = label("Songs", "heading")
        titles = vbox(label("PLAY QUEUE", "section"), heading, self.count_label, spacing=6)
        self.offline_check = QtWidgets.QCheckBox("Available offline")
        self.offline_check.setChecked(self.settings["offline"])
        self.offline_check.toggled.connect(self.set_offline)
        play_all = text_button("Play all", primary=True)
        play_all.clicked.connect(lambda: self.play_index(0))
        shuffle = text_button("Shuffle")
        shuffle.clicked.connect(self.shuffle_play)
        self.remove_button = text_button("Remove")
        self.remove_button.setToolTip("Remove the selected songs or links from the queue (Delete key)")
        self.remove_button.clicked.connect(self.remove_selected)
        clear = text_button("Clear")
        clear.setToolTip("Remove every song from the queue")
        clear.clicked.connect(self.clear_queue)
        # The buttons sit beside the title in a wide window and drop under it in a narrow one.
        self.top_actions = QtWidgets.QWidget()
        self.top_actions.setObjectName("transparent")
        self.top_actions.setLayout(hbox(self.offline_check, play_all, shuffle, self.remove_button, clear, spacing=12))
        self.top_titles = QtWidgets.QWidget()
        self.top_titles.setObjectName("transparent")
        self.top_titles.setLayout(titles)
        self.top_grid = QtWidgets.QGridLayout()
        self.top_grid.setHorizontalSpacing(16)
        self.top_grid.setVerticalSpacing(12)
        self.top_grid.setContentsMargins(0, 0, 0, 0)
        self.top_narrow = None
        self.arrange_top(False)
        top = self.top_grid

        self.url_edit = QtWidgets.QLineEdit()
        self.url_edit.setPlaceholderText("https://… (.m3u, .pls, .mp3 or stream link)")
        self.url_edit.setAccessibleName("Song or playlist link")
        self.url_edit.returnPressed.connect(self.add_url)
        link_icon = QtWidgets.QLabel()
        link_icon.setPixmap(icon("link", MUTED).pixmap(16, 16))
        field = frame("field", hbox(link_icon, self.url_edit, spacing=8, margins=(12, 0, 12, 0)))
        field.setFixedHeight(44)
        link_label = label("Add a song or playlist from a URL", "soft")
        link_label.setStyleSheet("font-size: 12px; font-weight: 600;")
        add = text_button("Add to URL playlist", primary=True)
        add.setFixedHeight(44)
        add.clicked.connect(self.add_url)
        link_panel = frame("panel", hbox(vbox(link_label, field, spacing=6), add, spacing=10, margins=(16, 14, 16, 14)))
        link_panel.layout().setAlignment(add, Qt.AlignBottom)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setObjectName("tracks")
        self.table.setHorizontalHeaderLabels(["#", "TITLE", "ARTIST", "ALBUM", "OFFLINE", "TIME"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setItemDelegate(RowDelegate(self.table))
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setFocusPolicy(Qt.ClickFocus)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        self.table.itemSelectionChanged.connect(self.update_remove_button)
        self.table.installEventFilter(self)   # Delete / Backspace removes the selected rows
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)
        for column, mode in enumerate((QtWidgets.QHeaderView.Fixed, QtWidgets.QHeaderView.Stretch,
                                       QtWidgets.QHeaderView.Stretch, QtWidgets.QHeaderView.Stretch,
                                       QtWidgets.QHeaderView.Fixed, QtWidgets.QHeaderView.Fixed)):
            header.setSectionResizeMode(column, mode)
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(4, 130)
        self.table.setColumnWidth(5, 70)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.play_index(r))

        page = QtWidgets.QWidget()
        page.setLayout(vbox(top, link_panel, self.table, spacing=20, margins=(24, 24, 24, 24)))
        page.layout().setStretch(2, 1)
        return page

    def _group_table(self, name):
        table = QtWidgets.QTableWidget(0, 2)
        table.setObjectName("tracks")
        table.setHorizontalHeaderLabels([name, "SONGS"])
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(44)
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        table.setShowGrid(False)
        table.setFocusPolicy(Qt.NoFocus)
        table.setItemDelegate(RowDelegate(table))
        header = table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.Fixed)
        table.setColumnWidth(1, 100)
        table.cellDoubleClicked.connect(lambda r, _c: self.open_group(table.item(r, 0).text()))
        return table

    def _group_page(self, title, table):
        hint = label("Double-click one to see its songs.", "muted")
        page = QtWidgets.QWidget()
        page.setLayout(vbox(vbox(label("LIBRARY", "section"), label(title, "heading"), hint, spacing=6), table,
                            spacing=20, margins=(24, 24, 24, 24)))
        page.layout().setStretch(1, 1)
        return page

    def _now_view(self):
        back = text_button("Back to library", name="link")
        back.setIcon(icon("back", SOFT, size=14))
        back.clicked.connect(self.show_library)
        bar = frame("header", hbox(label("T-Play", "appname"), None, back, spacing=4, margins=(16, 4, 16, 4)))

        self.art = ArtTile(320, 16)
        self.now_title = label("", "heading", word_wrap=True)
        self.now_title.setAlignment(Qt.AlignCenter)
        self.now_artist = label("", "soft", word_wrap=True)
        self.now_artist.setAlignment(Qt.AlignCenter)
        self.now_artist.setStyleSheet("font-size: 16px;")
        heading = label("NOW PLAYING", "section")
        heading.setAlignment(Qt.AlignCenter)

        self.np_seek = SeekBar()
        self.np_seek.sliderPressed.connect(lambda: setattr(self, "seeking", True))
        self.np_seek.sliderReleased.connect(lambda: self.seek_to(self.np_seek.value()))
        self.np_time = label("0:00", "muted")
        self.np_length = label("0:00", "muted")
        self.np_buffer = label("", "soft")
        self.np_buffer.setAlignment(Qt.AlignCenter)
        self.np_buffer.setStyleSheet("font-size: 12px;")
        seek_box = QtWidgets.QWidget()
        seek_box.setFixedWidth(520)
        seek_box.setLayout(vbox(hbox(self.np_time, self.np_seek, self.np_length, spacing=10), self.np_buffer, spacing=6))

        self.np_shuffle = icon_button("shuffle", "Shuffle", color=SOFT, on_color=ACCENT, checkable=True)
        self.np_shuffle.toggled.connect(self.set_shuffle)
        prev = icon_button("previous", "Previous track", size=48, icon_size=24)
        prev.clicked.connect(self.previous_track)
        self.np_play = play_button(64)
        self.np_play.clicked.connect(self.toggle_play)
        nxt = icon_button("next", "Next track", size=48, icon_size=24)
        nxt.clicked.connect(lambda: self.next_track(auto=False))
        self.np_repeat = icon_button("repeat", "Repeat", color=SOFT, on_color=ACCENT, checkable=True)
        self.np_repeat.toggled.connect(self.set_repeat)
        controls = hbox(None, self.np_shuffle, prev, self.np_play, nxt, self.np_repeat, None, spacing=8)

        volume_icon = QtWidgets.QLabel()
        volume_icon.setPixmap(icon("volume", SOFT).pixmap(18, 18))
        self.np_volume = QtWidgets.QSlider(Qt.Horizontal)
        self.np_volume.setRange(0, 100)
        self.np_volume.setAccessibleName("Volume")
        self.np_volume.setFixedWidth(200)
        self.np_volume.setValue(self.settings["volume"])
        self.np_volume.valueChanged.connect(self.set_volume)

        left = vbox(self.art, heading, self.now_title, self.now_artist, seek_box, controls,
                    hbox(None, volume_icon, self.np_volume, None, spacing=8), spacing=18)
        left.setAlignment(self.art, Qt.AlignHCenter)
        left.setAlignment(seek_box, Qt.AlignHCenter)

        self.next_box = vbox(spacing=8)
        right_widget = QtWidgets.QWidget()
        right_widget.setFixedWidth(320)
        right_widget.setLayout(vbox(label("UP NEXT", "section"), self.next_box, None, spacing=8))

        body = hbox(None, left, right_widget, None, spacing=48, margins=(32, 32, 32, 32))
        body.setAlignment(right_widget, Qt.AlignTop)
        view = QtWidgets.QWidget()
        view.setLayout(vbox(bar, body, None, spacing=0))
        return view

    def _footer(self):
        self.bar_title = label("Nothing playing")
        self.bar_title.setStyleSheet("font-weight: 600;")
        self.bar_artist = label("", "muted")
        self.bar_artist.setStyleSheet("font-size: 12px;")
        for text in (self.bar_title, self.bar_artist):
            text.setMinimumWidth(10)
            text.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        left = QtWidgets.QWidget()
        left.setObjectName("transparent")
        left.setLayout(vbox(None, self.bar_title, self.bar_artist, None, spacing=2))

        self.shuffle_button = icon_button("shuffle", "Shuffle", color=SOFT, on_color=ACCENT, checkable=True)
        self.shuffle_button.toggled.connect(self.set_shuffle)
        prev = icon_button("previous", "Previous track")
        prev.clicked.connect(self.previous_track)
        self.play_button = play_button(48)
        self.play_button.clicked.connect(self.toggle_play)
        nxt = icon_button("next", "Next track")
        nxt.clicked.connect(lambda: self.next_track(auto=False))
        self.repeat_button = icon_button("repeat", "Repeat", color=SOFT, on_color=ACCENT, checkable=True)
        self.repeat_button.toggled.connect(self.set_repeat)
        controls = hbox(None, self.shuffle_button, prev, self.play_button, nxt, self.repeat_button, None, spacing=4)

        self.time_label = label("0:00", "muted")
        self.length_label = label("0:00", "muted")
        for text in (self.time_label, self.length_label):
            text.setStyleSheet("font-size: 12px;")
        self.seek = SeekBar()
        self.seek.sliderPressed.connect(lambda: setattr(self, "seeking", True))
        self.seek.sliderReleased.connect(self.seek_released)
        self.buffer_icon = QtWidgets.QLabel()
        self.buffer_icon.setPixmap(icon("download", SOFT).pixmap(14, 14))
        self.buffer_label = label("", "soft")
        self.buffer_label.setStyleSheet("font-size: 12px;")
        center = QtWidgets.QWidget()
        center.setObjectName("transparent")
        center.setLayout(vbox(controls, hbox(self.time_label, self.seek, self.length_label, spacing=10),
                              hbox(None, self.buffer_icon, self.buffer_label, None, spacing=6), spacing=4))

        self.speed = QtWidgets.QToolButton()
        self.speed.setObjectName("speed")
        self.speed.setAccessibleName("Playback speed")
        self.speed.setToolTip("Playback speed")
        self.speed.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.speed_rate = 1.0
        menu = QtWidgets.QMenu(self.speed)
        for rate in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
            menu.addAction("%g×" % rate, lambda r=rate: self.set_speed(r))
        self.speed.setMenu(menu)
        self.speed.setText("1.0×")
        volume_icon = QtWidgets.QLabel()
        volume_icon.setPixmap(icon("volume", SOFT).pixmap(18, 18))
        self.volume = QtWidgets.QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(96)
        self.volume.setAccessibleName("Volume")
        self.volume.setValue(self.settings["volume"])
        self.volume.valueChanged.connect(self.set_volume)
        right = QtWidgets.QWidget()
        right.setObjectName("transparent")
        right.setLayout(hbox(None, self.speed, volume_icon, self.volume, spacing=6))

        bar = frame("footer", hbox(left, center, right, spacing=24, margins=(20, 10, 20, 10)))
        bar.layout().setStretch(0, 2)
        bar.layout().setStretch(1, 4)
        bar.layout().setStretch(2, 2)
        for button in (self.shuffle_button, self.np_shuffle):
            button.setChecked(self.settings["shuffle"])
        for button in (self.repeat_button, self.np_repeat):
            button.setChecked(self.settings["repeat"])
        return bar

    def _build_tray(self):
        """Menu-bar / system-tray icon, so T-Play keeps playing with its window closed."""
        if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QtWidgets.QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(self.windowTitle())
        menu = QtWidgets.QMenu()
        menu.addAction("Play / Pause", self.toggle_play)
        menu.addAction("Next", lambda: self.next_track(auto=False))
        menu.addAction("Previous", self.previous_track)
        menu.addSeparator()
        menu.addAction("Emergency…", self.open_emergency)
        menu.addAction("Show T-Play", self.show_window)
        menu.addAction("Quit", self.quit)
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()

    def _tray_clicked(self, reason):
        if reason == QtWidgets.QSystemTrayIcon.Trigger:
            self.show_window()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def open_emergency(self):
        """The Emergency panel (button, tray menu, Ctrl+Shift+E). Opening it never sends anything."""
        return self.emergency.open_panel()

    def quit(self):
        if self.emergency.active() and not getattr(self, "force_quit", False):
            self.statusBar().showMessage("An emergency message is active: T-Play will not close until the All clear "
                                         "(or End here).", 15000)
            return
        self.quitting = True
        self.close()
        QtWidgets.QApplication.quit()

    # ---- navigation -------------------------------------------------------

    def arrange_top(self, narrow):
        """Songs header: buttons beside the title (wide window) or on their own line under it (narrow)."""
        if narrow == self.top_narrow:
            return
        self.top_narrow = narrow
        for widget in (self.art_small, self.top_titles, self.top_actions):
            self.top_grid.removeWidget(widget)
        self.top_grid.addWidget(self.art_small, 0, 0, 2 if narrow else 1, 1, Qt.AlignBottom)
        self.top_grid.addWidget(self.top_titles, 0, 1, Qt.AlignBottom)
        if narrow:
            self.top_grid.addWidget(self.top_actions, 1, 1, 1, 2, Qt.AlignLeft | Qt.AlignBottom)
        else:
            self.top_grid.addWidget(self.top_actions, 0, 2, Qt.AlignRight | Qt.AlignBottom)
        self.top_grid.setColumnStretch(1, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange_top(self.pages.width() < 1000)
        # Now playing: the artwork shrinks in a short window so the title and controls still fit.
        self.art.set_size(max(160, min(320, self.height() - 470)))

    def show_page(self, index):
        self.show_library()
        self.pages.setCurrentIndex(index)
        for page, button in ((self.PAGE_SONGS, self.nav_songs), (self.PAGE_ALBUMS, self.nav_albums),
                             (self.PAGE_ARTISTS, self.nav_artists), (self.PAGE_SCHEDULE, self.nav_schedule),
                             (self.PAGE_ZONES, self.nav_zones)):
            button.setChecked(page == index)
        if index in (self.PAGE_ALBUMS, self.PAGE_ARTISTS):
            self.refresh_groups()
        library = self.views.currentIndex() == 0
        self.zones_page.set_active(index == self.PAGE_ZONES and library, index == self.PAGE_SCHEDULE and library)
        if index == self.PAGE_SCHEDULE:
            self.schedule_page.remote_plan = None       # read a schedule elsewhere afresh
            self.schedule_page.refresh()

    def show_library(self):
        self.views.setCurrentIndex(0)
        self.footer.show()

    def show_now_playing(self):
        self.views.setCurrentIndex(1)
        self.footer.hide()

    def focus_link_box(self):
        self.show_page(self.PAGE_SONGS)
        self.url_edit.setFocus()
        self.url_edit.selectAll()

    def open_music_sources(self):
        from .music_sources import MusicSourcesDialog
        MusicSourcesDialog(self).exec()

    def open_network_stream(self):
        dialog = NetworkStreamDialog(self)
        if dialog.exec() == QtWidgets.QDialog.Accepted and dialog.link():
            self.show_page(self.PAGE_SONGS)
            self.add_source(dialog.link())

    def open_group(self, name):
        self.show_page(self.PAGE_SONGS)
        self.search_edit.setText(name)

    def apply_filter(self, _text=None):
        words = self.search_edit.text().strip().lower()
        for row, track in enumerate(self.queue):
            match = not words or words in " ".join((track.title, track.artist, track.album)).lower()
            self.table.setRowHidden(row, not match)

    # ---- queue ------------------------------------------------------------

    def status_for(self, track):
        if not is_url(track.source):
            return "Local file"
        if not is_downloadable(track):
            return "Live stream"
        if self.cache.has(track.source):
            return "Saved"
        if track.source in self.progress:
            return "Downloading %d%%" % self.progress[track.source]
        if track.source in self.failed:
            return "Download failed"
        return "Online only"

    def ready_offline(self, track):
        return not is_url(track.source) or (is_downloadable(track) and self.cache.has(track.source))

    def upcoming(self):
        """Indexes of the next songs, in play order, after the current one."""
        count = len(self.queue)
        return [(self.current + step) % count for step in range(1, min(count, 6))] if count > 1 else []

    def current_text(self):
        track = self.queue[self.current] if self.queue else None
        title = track.title if track else "Nothing playing"
        artist = " — ".join(p for p in (track.artist, track.album) if p) if track else ""
        if track and self.is_live(track) and self.now_song:
            artist = "Now: " + self.now_song
        return track, title, artist

    def _cell(self, text, color=None, align=None, bold=False):
        item = QtWidgets.QTableWidgetItem(text)
        if color:
            item.setForeground(QtGui.QColor(color))
        if align:
            item.setTextAlignment(align)
        if bold:
            font = item.font()
            font.setWeight(QtGui.QFont.Medium)
            item.setFont(font)
        return item

    def refresh(self):
        self.table.setRowCount(len(self.queue))
        for row, track in enumerate(self.queue):
            playing = row == self.current
            status = self.status_for(track)
            time_text = "—" if self.is_live(track) else (clock(track.duration_ms) if track.duration_ms else "")
            cells = (self._cell(str(row + 1), MUTED),
                     self._cell(track.title, ACCENT if playing else TEXT, bold=True),
                     self._cell(track.artist, SOFT),
                     self._cell(track.album, MUTED),
                     self._cell(status, TEXT if status in ("Saved", "Local file") else MUTED),
                     self._cell(time_text, MUTED, Qt.AlignRight | Qt.AlignVCenter))
            for column, item in enumerate(cells):
                item.setData(PLAYING_ROLE, playing)
                self.table.setItem(row, column, item)
        self.apply_filter()
        self.update_remove_button()

        offline = self.settings["offline"]
        self.count_label.setText("%d %s in queue%s%s" % (
            len(self.queue), "track" if len(self.queue) == 1 else "tracks",
            ", saved to this computer for offline play" if offline else ", streaming only",
            " (fallback folder)" if self.on_fallback else ""))

        track, title, artist = self.current_text()
        self.now_title.setText(title)
        self.now_artist.setText(artist)
        self.bar_title.setText(title)
        self.bar_artist.setText(artist)
        self.bar_title.setToolTip(title)
        self.bar_artist.setToolTip(artist)

        clear_layout(self.next_box)
        for index in self.upcoming():
            upcoming = self.queue[index]
            card = text_button("", name="card")
            card.setAccessibleName("Play %s" % upcoming.title)
            card.setLayout(hbox(vbox(label(upcoming.title), label(upcoming.artist or self.status_for(upcoming), "muted"),
                                     spacing=2), None,
                                label("—" if self.is_live(upcoming) else clock(upcoming.duration_ms)
                                      if upcoming.duration_ms else "", "muted"), margins=(12, 6, 12, 6)))
            card.setMinimumHeight(56)
            card.clicked.connect(lambda _c=False, i=index: self.play_index(i))
            self.next_box.addWidget(card)

        self.update_buffer_line()
        if self.widget:
            self.widget.show_track(title, artist, self.play_button.accessibleName() == "Pause")
        if self.pages.currentIndex() in (self.PAGE_ALBUMS, self.PAGE_ARTISTS):
            self.refresh_groups()

    def refresh_groups(self):
        for table, field in ((self.album_table, "album"), (self.artist_table, "artist")):
            counts = {}
            for track in self.queue:
                name = getattr(track, field)
                if name:
                    counts[name] = counts.get(name, 0) + 1
            table.setRowCount(len(counts))
            for row, name in enumerate(sorted(counts, key=str.lower)):
                table.setItem(row, 0, self._cell(name, TEXT, bold=True))
                table.setItem(row, 1, self._cell(str(counts[name]), MUTED))

    def recording_line(self):
        """What the recording does now, in a line (owner, 8 Dec 2026: "show recording status"), or ""."""
        from . import streambackup
        if not self.settings["stream_backup_on"] or not hasattr(self, "recorder") or not self.recorder.url:
            return ""
        info = self.recorder.info()
        ready = streambackup.saved_seconds(self.backup_folder(), self.recorder.url) // 60
        quality = ("%d kbit/s" % info["kbps"] if info["kbps"] else "starting") + (" (low-data link)" if info["link"] != self.recorder.url else "")
        drops = ", %d drops in the last hour" % info["drops_hour"] if info["drops_hour"] else ""
        if info["state"] == "unsupported":
            return "This stream cannot be recorded"
        if info["state"] != "recording":
            where = ("playing %d min behind from the recording" % self.delay_playing) if self.on_delay \
                else "reconnecting"
            return "Internet down: %s · %d min recorded%s" % (where, ready, drops)
        if self.on_delay:
            return "Delay mode · %d min behind live%s · recording %s · %d min recorded%s" % (
                self.delay_playing, "" if self.delay_playing >= self.settings["stream_delay_minutes"] else
                " (grows to %d with each drop and at the next start)" % self.settings["stream_delay_minutes"],
                quality or "", ready, drops)
        if self.settings["stream_delay_on"]:
            return "Live · recording %s · %d of %d min ready for delay mode%s" % (
                quality or "", min(ready, self.settings["stream_delay_minutes"]), self.settings["stream_delay_minutes"], drops)
        return "Live · recording %s · %d min recorded%s" % (quality or "", ready, drops)

    def update_buffer_line(self):
        """The line under the seek bar: download / stream buffer, as in the design."""
        if self.retry_timer.isActive():
            return
        text, buffered = "", 0
        track = self.queue[self.current] if self.queue else None
        if track is None:
            pass
        elif self.is_live(track):
            buffered = self.player.buffer_percent() if self.active else 0
            text = "Stream buffer %d%%" % buffered if self.active else "Live stream"
            line = self.recording_line()
            if line:
                text, buffered = line, 100 if self.on_delay else buffered
        elif is_downloadable(track):
            if self.cache.has(track.source):
                buffered, text = 100, "Download buffer 100% · saved for offline"
            elif track.source in self.progress:
                buffered = self.progress[track.source]
                text = "Download buffer %d%%" % buffered
            else:
                buffered = self.player.buffer_percent() if self.active else 0
                text = "Streaming · not saved"
        else:
            buffered, text = 100, "Local file"
        ahead = self.upcoming()[: self.settings["download_ahead"]]
        downloadable = [i for i in ahead if is_downloadable(self.queue[i])]
        if downloadable and self.settings["offline"]:
            ready = sum(1 for i in downloadable if self.cache.has(self.queue[i].source))
            text += " · next %d of %d songs ready" % (ready, len(downloadable))
        for bar in (self.seek, self.np_seek):
            bar.setBuffer(buffered * 10)
        self.buffer_label.setText(text)
        self.buffer_label.setToolTip("")
        self.np_buffer.setText(text)
        self.buffer_icon.setVisible(bool(text))

    @property
    def volume_before_closed(self):
        """The volume from before quiet closing music (None: none). Kept in the settings, so a restart during closing
        hours does not mistake the quiet 20% for the venue's volume."""
        value = self.settings["volume_before_closed"]
        return value if value >= 0 else None

    @volume_before_closed.setter
    def volume_before_closed(self, value):
        self.settings["volume_before_closed"] = -1 if value is None else int(value)

    @property
    def on_fallback(self):
        return self._on_fallback

    @on_fallback.setter
    def on_fallback(self, value):
        self._on_fallback = bool(value)
        if not value:
            self.fallback_of, self.fallback_why = None, ""     # other music was chosen: nothing to go back to

    def save_queue(self):
        queue, current = self.backup_of if self.on_backup and self.backup_of else (self.queue, self.current)
        if self.on_fallback and self.fallback_of and not (self.on_backup and self.backup_of):
            queue, current = self.fallback_of           # the venue's own queue is saved, not the stand-in music
        self.settings["queue"] = [asdict(track) for track in queue]
        self.settings["current"] = current
        try:
            self.settings.save()
        except OSError:
            pass

    def add_source(self, source):
        def work():
            try:
                self.signals.loaded.emit(load_source(source), "")
            except Exception as error:
                self.signals.loaded.emit([], str(error) or "Could not load " + source)
        threading.Thread(target=work, daemon=True).start()

    def add_url(self):
        text = self.url_edit.text().strip()
        if text:
            self.url_edit.clear()
            self.add_source(text)

    def on_loaded(self, tracks, error):
        if error:
            QtWidgets.QMessageBox.warning(self, APP_NAME, error)
            return
        if not tracks:
            QtWidgets.QMessageBox.information(self, APP_NAME, "No playable songs were found there.")
            return
        was_empty = not self.queue
        if self.on_fallback:
            self.queue, self.current, self.on_fallback, was_empty = [], 0, False, True
        self.queue.extend(tracks)
        self.save_queue()
        self.schedule_downloads()
        self.refresh()
        if was_empty:
            self.note_manual()
            self.play_index(0)

    def open_files(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Open files")
        for path in paths:
            self.add_source(path)

    def open_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Open folder")
        if folder:
            self.add_source(folder)

    def eventFilter(self, watched, event):
        if (watched is self.table and event.type() == QtCore.QEvent.KeyPress
                and event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected_rows()):
            self.remove_selected()
            return True
        return super().eventFilter(watched, event)

    def selected_rows(self):
        return sorted({index.row() for index in self.table.selectionModel().selectedRows()
                       if not self.table.isRowHidden(index.row())})

    def update_remove_button(self):
        count = len(self.selected_rows())
        self.remove_button.setEnabled(count > 0)
        self.remove_button.setText("Remove %d" % count if count > 1 else "Remove")

    def table_menu(self, point):
        row = self.table.rowAt(point.y())
        if row < 0:
            return
        if row not in self.selected_rows():
            self.table.selectRow(row)
        self.build_table_menu().exec(self.table.viewport().mapToGlobal(point))

    def build_table_menu(self):
        """The right-click menu for the selected rows: Play, Remove from queue."""
        rows = self.selected_rows()
        menu = QtWidgets.QMenu(self)
        if len(rows) == 1:
            menu.addAction("Play", lambda: self.play_index(rows[0]))
        menu.addAction("Remove from queue" if len(rows) == 1 else "Remove %d from queue" % len(rows),
                       self.remove_selected)
        return menu

    def remove_selected(self):
        self.remove_tracks(self.selected_rows())

    def remove_tracks(self, rows):
        """Take songs or links out of the queue. Removing the playing one moves on to the next."""
        rows = sorted({r for r in rows if 0 <= r < len(self.queue)}, reverse=True)
        if not rows:
            return
        removing_current = self.current in rows
        was_playing = self.active or self.retry_timer.isActive()
        for row in rows:
            del self.queue[row]
            if row < self.current:
                self.current -= 1
        self.table.clearSelection()
        if not self.queue:
            self.clear_queue()
            return
        if removing_current:
            self.retry_timer.stop()
            self.player.stop()
            self.active = False
            self.set_playing_ui(False)
            self.set_artwork(None)
            self.now_song = ""
            self.current = min(self.current, len(self.queue) - 1)
            if was_playing:
                self.play_index(self.current)
                return
        self.save_queue()
        self.refresh()

    def clear_queue(self):
        self.note_manual()
        self.retry_timer.stop()
        self.player.stop()
        self.active = False
        self.queue, self.current, self.on_fallback = [], 0, False
        self.set_playing_ui(False)
        self.set_artwork(None)
        self.save_queue()
        self.refresh()

    # ---- playlists --------------------------------------------------------

    def saved_playlists(self):
        lists = self.settings["playlists"]
        return {name: items for name, items in lists.items() if isinstance(name, str) and isinstance(items, list)}

    def rebuild_playlists(self):
        clear_layout(self.playlist_box)
        for name in sorted(self.saved_playlists(), key=str.lower):
            button = self._nav(name, "list", lambda _c=False, n=name: self.load_playlist(n))
            button.setContextMenuPolicy(Qt.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda _p, n=name, b=button: self.playlist_menu(n, b))
            button.setToolTip("Click to play. Right-click to delete.")
            self.playlist_box.addWidget(button)

    def new_playlist(self):
        if not self.queue:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Add songs or links to the queue first, then save "
                                                              "them as a playlist.")
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "New playlist", "Save the current queue as:")
        name = name.strip()
        if ok and name:
            self.save_playlist(name)

    def save_playlist(self, name):
        lists = dict(self.saved_playlists())
        lists[name] = [asdict(track) for track in self.queue]
        self.settings["playlists"] = lists
        self.save_queue()
        self.rebuild_playlists()

    def load_playlist(self, name, show=True):
        tracks = [t for t in (track_from(item) for item in self.saved_playlists().get(name, [])) if t]
        if not tracks:
            return
        self.note_manual()
        self.retry_timer.stop()
        self.queue, self.current, self.on_fallback = tracks, 0, False
        if show:                        # not when changed from another computer: leave this screen as it is
            self.show_page(self.PAGE_SONGS)
        self.save_queue()
        self.refresh()
        self.play_index(0)

    def delete_playlist(self, name):
        lists = dict(self.saved_playlists())
        lists.pop(name, None)
        self.settings["playlists"] = lists
        self.save_queue()
        self.rebuild_playlists()

    def playlist_menu(self, name, button):
        menu = QtWidgets.QMenu(self)
        menu.addAction("Play", lambda: self.load_playlist(name))
        menu.addAction("Delete playlist", lambda: self.delete_playlist(name))
        menu.exec(button.mapToGlobal(QtCore.QPoint(0, button.height())))

    # ---- settings shortcuts -----------------------------------------------

    def set_offline(self, on):
        self.settings["offline"] = on
        self.save_queue()
        self.schedule_downloads()
        self.refresh()

    def check_login_entry(self):
        """Once after start: copies of T-Play.exe in the Windows Startup folder cannot start (see
        autostart.broken_startup_copies); and the "open at login" entry must hold this T-Play's command."""
        from . import applog
        try:
            if sys.platform == "win32":
                self.offer_startup_copy_cleanup()
            if self.settings["start_at_login"] and getattr(sys, "frozen", False) and not self.quitting:
                if autostart.reconcile(zone=self.zone):
                    applog.write("The open-at-login entry was missing or old: written again for %s"
                                 % (self.zone or "the main window"))
        except Exception as error:
            applog.write("login entry check failed: %s" % error)

    def offer_startup_copy_cleanup(self):
        """T-Play.exe copied on its own into the Startup folder fails at every login (it needs the _internal folder
        beside it). Offer to move it away and turn on T-Play's own "Open T-Play when I log in"."""
        from . import applog
        found = [path for folder in autostart.startup_folders() for path in autostart.broken_startup_copies(folder)]
        declined = os.path.join(zones.base_dir(), "startup-copy-declined")      # one answer for every zone
        if not found or os.path.exists(declined):
            return False
        # Once per login for all the zone windows of this computer: the first one asks, the others find the mark.
        mark = os.path.join(zones.base_dir(), "startup-copy-asked")
        try:
            if time.time() - os.path.getmtime(mark) < 6 * 3600:
                return False
            os.utime(mark)
        except OSError:
            try:
                os.makedirs(os.path.dirname(mark), exist_ok=True)
                open(mark, "w").close()
            except OSError:
                pass
        answer = QtWidgets.QMessageBox.question(
            self, APP_NAME,
            "A copy of T-Play in your Windows Startup folder cannot start, because T-Play needs the other files it "
            "was installed with (Windows says \"Failed to load Python DLL\"):\n\n%s\n\nMove it away and use T-Play's "
            "own \"Open T-Play when I log in\" instead? (The copy is kept in %s.)"
            % ("\n".join(found), self.removed_startup_folder()))
        if answer != QtWidgets.QMessageBox.Yes:
            self.decline_startup_copy()                              # not asked again
            return False
        failed = []
        for path in found:
            try:
                applog.write("Startup folder copy moved to %s" % autostart.set_aside(path, self.removed_startup_folder()))
            except OSError as error:
                applog.write("Startup folder copy %s could not be moved: %s" % (path, error))
                failed.append((path, error))
        if failed:
            self.decline_startup_copy()                              # said once, plainly; not asked again
            QtWidgets.QMessageBox.warning(
                self, APP_NAME, "T-Play could not move these files (Windows says: %s):\n\n%s\n\nThey are in a folder "
                "that needs an administrator. Ask an administrator to delete them, or delete them yourself from "
                "File Explorer (press Win+R and type shell:startup, or shell:common startup)."
                % (failed[0][1], "\n".join(p for p, _e in failed)))
        if not self.settings["start_at_login"]:
            self.set_startup(True)
        return True

    def decline_startup_copy(self):
        try:
            os.makedirs(zones.base_dir(), exist_ok=True)
            open(os.path.join(zones.base_dir(), "startup-copy-declined"), "w").close()
        except OSError:
            pass

    def removed_startup_folder(self):
        return os.path.join(os.environ.get("APPDATA") or os.path.dirname(self.settings.directory), "T-Play",
                            "removed-startup")

    def set_startup(self, on):
        try:
            (autostart.enable if on else autostart.disable)(zone=self.zone)
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not change the login setting: %s" % error)
            self.startup_check.blockSignals(True)
            self.startup_check.setChecked(not on)
            self.startup_check.blockSignals(False)
            return
        self.settings["start_at_login"] = on
        self.settings["autoplay_on_start"] = on
        self.save_queue()
        self.update_startup_note()

    def update_startup_note(self):
        self.startup_note.setText("On: T-Play opens at login and resumes the last queue."
                                  if self.startup_check.isChecked() else "Off: T-Play stays closed after a restart.")

    def apply_output(self):
        """Play through the sound output chosen in Settings (or the system default)."""
        wanted = self.settings["audio_output"]
        if wanted and not self.player.set_output(wanted):
            self.player.set_output("")
            self.statusBar().showMessage("The sound output “%s” is not connected, so T-Play is using the "
                                         "computer's default output." % (self.settings["audio_output_name"]
                                                                         or "chosen"), 15000)
        elif not wanted:
            self.player.set_output("")

    def set_shuffle(self, on):
        self.settings["shuffle"] = on
        for button in (self.shuffle_button, self.np_shuffle):
            if button.isChecked() != on:
                button.setChecked(on)
        self.save_queue()

    def set_repeat(self, on):
        self.settings["repeat"] = on
        for button in (self.repeat_button, self.np_repeat):
            if button.isChecked() != on:
                button.setChecked(on)
        self.save_queue()

    def set_speed(self, rate):
        self.speed_rate = rate
        self.speed.setText("%g×" % rate if rate != 1 else "1.0×")
        self.player.set_rate(rate)

    def shuffle_play(self):
        if not self.queue:
            return
        self.set_shuffle(True)
        self.play_index(random.randrange(len(self.queue)))

    # ---- playback ---------------------------------------------------------

    def set_playing_ui(self, playing):
        if playing and self.settings["keep_awake"] and not os.environ.get("TPLAY_NO_AWAKE"):
            self.awake_off.stop()
            self.awake.set(True)
        elif self.awake.on and not self.awake_off.isActive() and not self.emergency.blocking():
            self.awake_off.start()
        for button in (self.play_button, self.np_play):
            set_play_state(button, playing)
        if self.widget:
            set_play_state(self.widget.play, playing)

    def schedule_downloads(self):
        if not self.settings["offline"] or not self.queue:
            return
        indexes = [self.current] + self.upcoming()[: self.settings["download_ahead"]]
        for index in indexes:
            track = self.queue[index]
            if is_downloadable(track) and track.source not in self.failed:
                if self.downloader.request(track.source):
                    self.progress[track.source] = 0

    def is_live(self, track):
        """A radio-style stream: a link with no file to download."""
        return is_url(track.source) and not is_downloadable(track)

    def play_index(self, index, fade=False, reason="by hand"):
        if not self.queue:
            return
        if self.emergency.blocking():             # music stays off during an emergency message
            self.active = False
            return
        self.retry_timer.stop()
        was_live = self.active and bool(self.queue) and 0 <= self.current < len(self.queue) and \
            self.is_live(self.queue[self.current])
        self.current = index % len(self.queue)
        if self.queue[self.current].source != self.info_source:
            self.now_song = ""
        track = self.queue[self.current]
        source = track.source
        if self.on_backup and not source.startswith("tplay-backup:"):
            self.on_backup, self.backup_of = False, None        # other music was chosen: the backup is over
        if is_downloadable(track) and self.cache.has(source):
            self.cache.touch(source)
            source = self.cache.path_for(source)
        self.played_source = source
        self.set_artwork(None)
        crossfade = self.settings["crossfade_s"]
        fade_ms = crossfade * 1000 if (fade and crossfade and not was_live and not self.is_live(track)
                                       and self.active and self.player.is_playing()) else 0
        self.plays += 1                 # each start counts, so a crossfade begins once per song
        from . import streambackup
        self.on_delay = False
        if streambackup.is_backup(source):
            piece = self.open_backup_piece(source)
            if piece is None:
                self.active = False
                self.handle_error()
                return
            header, audio = piece
            self.active = self.player.play("backup" + streambackup.extension_for(header.get("mime", "")),
                                           fade_ms=0, data=audio)
            reason = "offline backup"
        else:
            if self.is_live(track) and self.delay_ready(track.source):
                source = self.delay_url(track.source)
                self.on_delay = True
                self.played_source = source
            elif self.is_live(track):
                source = self.stream_link(track.source)
                self.smooth_link = ""
                from . import smooth
                if self.settings["stream_buffer_s"] and smooth.can_buffer(source) and not os.environ.get("TPLAY_NO_SMOOTH") \
                        and time.time() >= self.smooth_off_until.get(source, 0):
                    # Through T-Play's buffer in memory: drops shorter than it are never heard (8 Dec 2026).
                    if self.smooth_server is None:
                        self.smooth_server = smooth.SmoothServer()
                    self.smooth_link = source
                    source = self.smooth_server.url(source, self.settings["stream_buffer_s"])
                self.played_source = source
            self.active = self.player.play(source, fade_ms=fade_ms, gain=self.gain_for(source))
        self.update_recording()
        if self.active:
            self.log_play(track, reason)
        self.measure_ahead()
        self.player.set_rate(self.speed_rate)
        for bar in (self.seek, self.np_seek):
            bar.setSeekable(not self.is_live(track))
            bar.setValue(0)
        self.set_playing_ui(self.active)
        self.schedule_downloads()
        self.save_queue()
        self.refresh()
        self.request_stream_info()

    # ---- sound: loudness, limit, crossfade, play log -------------------------

    def gain_for(self, source):
        from .loudness import gain_for
        if not self.settings["level_loudness"] or "://" in source or source.startswith("tplay-backup:"):
            return 1.0
        return gain_for(self.loudness.level(source))

    def on_loudness(self, path, _level):
        if self.active and self.played_source == path and hasattr(self.player, "set_gain"):
            self.player.set_gain(self.gain_for(path))

    def measure_ahead(self):
        """Measure the loudness of the song playing and the next few, in the background."""
        if not self.settings["level_loudness"] or not self.queue:
            return
        paths = [self.played_source] if not self.on_backup else []
        for step in range(1, 4 if not self.on_backup else 1):
            track = self.queue[(self.current + step) % len(self.queue)]
            source = track.source
            if is_downloadable(track) and self.cache.has(source):
                source = self.cache.path_for(source)
            paths.append(source)
        self.loudness.want(paths)

    def maybe_crossfade(self, live):
        """Start the next song a few seconds before this one ends, so they overlap."""
        crossfade = self.settings["crossfade_s"]
        length, played = self.player.length_ms(), self.player.time_ms()
        if live or not crossfade or not length or length < 3 * crossfade * 1000:
            return
        if length - played <= crossfade * 1000 and self.fade_started_for != self.plays:
            index = self.next_index(True)
            if index is None or self.is_live(self.queue[index]):
                return
            self.fade_started_for = self.plays
            self.next_track(auto=True, fade=True)

    # ---- announcements ---------------------------------------------------------

    def run_announcements(self):
        """Play the announcements whose time has come (not while the venue is closed)."""
        if self.emergency.blocking():
            return
        now = self.clock()
        since, self.announce_checked = self.announce_checked, now
        if now < since or (now - since).total_seconds() > 120:
            return                      # the clock jumped or the computer slept: don't play a backlog
        items = sc.due_announcements(since, now, self.settings["announcements"])
        if not items:
            return
        _schedule_items, hours = self.schedule_state()
        if hours is not None and not sc.is_open(now, hours):
            return
        self.play_announcement(items[-1])

    def source_policy(self):
        """What Talio and network controllers may make this computer play (see sources.py)."""
        from .sources import SourcePolicy
        return SourcePolicy.for_settings(self.settings)

    def find_announcement(self, value, remote=False):
        """An announcement by id or name, or a sound file / link given directly (from a remote origin only when
        sources.SourcePolicy allows it)."""
        for item in sc.clean_announcements(self.settings["announcements"]):
            if value in (item["id"], item["name"], str(item["id"])):
                return item
        if isinstance(value, str) and value.strip():
            source = self.source_policy().check(value, "announcement") if remote else value.strip()
            return {"name": os.path.basename(source) or source, "source": source}
        raise ValueError("No announcement called %s." % value)

    def play_announcement(self, item):
        if not hasattr(self.player, "announce") or self.emergency.blocking():
            return False
        ok = self.player.announce(item["source"], self.settings["announce_duck"])
        if ok:
            self.statusBar().showMessage("Announcement: %s" % item["name"], 15000)
            if self.settings["play_log"]:
                from . import playlog
                playlog.add(self.settings.directory, self.zone or "Main", item["name"], kind="announcement",
                            source=item["source"], reason="announcement")
        return ok

    def restart_noise(self):
        if not self.settings["noise_on"]:
            self.noise.stop()
            return
        problem = self.noise.start(self.settings["noise_device"], self.settings["noise_range"])
        if problem:
            self.statusBar().showMessage("Room noise: %s" % problem, 20000)

    def on_noise(self, offset):
        self.noise_offset = offset
        self.set_volume(self.volume.value())

    def volume_range(self):
        """(lowest, highest) volume allowed now: the zone's limit, narrowed by a time-of-day band set by a manager
        (Talio, 8 Dec 2026: "volume limits for staff", e.g. 20-60 % by day, 30-80 % in the evening)."""
        low, high = 0, self.settings["max_volume"]
        now = self.clock().strftime("%H:%M")
        for band in self.settings["volume_bands"] or []:
            start, end = band.get("from", ""), band.get("to", "")
            if start == end:
                inside = True                   # the same time twice: all day, as in the schedule
            else:
                inside = start <= now < end if start < end else (now >= start or now < end)
            if inside:
                low, high = max(low, int(band.get("min", 0))), min(high, int(band.get("max", 100)))
                break
        return min(low, high), high

    def apply_limits(self):
        """The zone's volume limits apply to the sliders, the widget and remotes."""
        low, limit = self.volume_range()
        self.limits_now = (low, limit)
        for slider in (getattr(self, "volume", None), getattr(self, "np_volume", None)):
            if slider is not None:
                slider.setRange(low, limit)
        if self.settings["volume"] > limit:
            self.settings["volume"] = limit
        if self.settings["volume"] < low:
            self.settings["volume"] = low
        if hasattr(self, "volume"):
            self.set_volume(min(self.volume.value(), limit))

    def log_play(self, track, reason):
        if not self.settings["play_log"]:
            return
        from . import playlog
        kind = "stream" if self.is_live(track) else ("link" if "://" in track.source else "file")
        title = track.title or title_from(track.source)
        playlog.add(self.settings.directory, self.zone or "Main", title, track.artist, track.album, kind,
                    track.source, reason)
        if hasattr(self, "talio"):
            self.talio.note_play({"time": dt.datetime.now().isoformat(timespec="seconds"), "title": title,
                                  "artist": track.artist, "kind": kind, "source": track.source, "reason": reason})

    def request_stream_info(self):
        """Look up a live stream's station name and current song in the background."""
        if not self.queue or not self.active:
            return
        track = self.queue[self.current]
        if not self.is_live(track):
            return
        self.info_source = track.source
        url = track.source
        threading.Thread(target=lambda: self.signals.stream_info.emit(url, icy.fetch(url)), daemon=True).start()

    def on_stream_info(self, url, info):
        if not self.queue or self.queue[self.current].source != url:
            return
        changed = False
        for track in self.queue:
            if track.source == url and info.get("station") and track.title == title_from(track.source):
                track.title, changed = info["station"], True
        song = info.get("song", "")
        if song != self.now_song:
            self.now_song, changed = song, True
        if changed:
            self.save_queue()
            self.refresh()

    # ---- offline backup of live streams ----------------------------------------------------------------------

    def update_recording(self):
        """Record the live stream that plays (when switched on), and nothing else."""
        if not hasattr(self, "recorder"):
            return
        track = self.queue[self.current] if self.queue and 0 <= self.current < len(self.queue) else None
        if self.on_backup and self.backup_of:
            queue, current = self.backup_of
            track = queue[current] if queue and 0 <= current < len(queue) else None
        live = track is not None and self.is_live(track) and (self.active or self.retry_timer.isActive() or self.on_backup)
        if self.settings["stream_backup_on"] and live:
            keep = max(self.settings["stream_backup_minutes"], self.settings["stream_delay_minutes"] + 10
                       if self.settings["stream_delay_on"] else 0)       # never fewer minutes than delay mode needs
            self.recorder.record(track.source, keep / 60, self.stream_link(track.source))
        else:
            self.recorder.stop()

    def backup_folder(self):
        return os.path.join(self.settings.directory, "stream-backup")

    # ---- stream quality: the stream's own link, or its low-data link --------------------------------------------

    def live_streams(self):
        """[(link, name)] of the live streams in the queue and the playlists, for the quality settings."""
        found = {}
        tracks = list(self.backup_of[0] if self.on_backup and self.backup_of else self.queue)
        for items in (self.settings["playlists"] or {}).values():
            tracks += [t for t in (track_from(item) for item in items or []) if t]
        for track in tracks:
            if self.is_live(track) and track.source not in found:
                found[track.source] = track.title or track.source
        return list(found.items())[:12]

    def stream_link(self, url):
        """The link to use for a live stream, by the quality chosen. Auto uses the low-data link for an hour after
        the connection dropped 3 times in 10 minutes, then tries the best quality again."""
        low = (self.settings["stream_low_links"] or {}).get(url, "")
        quality = self.settings["stream_quality"]
        if not low or quality == "best":
            return url
        if quality == "low":
            return low
        return low if time.time() < getattr(self, "low_until", 0) else url

    def check_quality(self):
        """Auto quality: step down to the low-data link when the connection keeps dropping."""
        if self.settings["stream_quality"] != "auto" or not self.queue or not hasattr(self, "recorder"):
            return
        queue, current = self.backup_of if self.on_backup and self.backup_of else (self.queue, self.current)
        if not queue or not 0 <= current < len(queue):
            return
        track = queue[current]
        if not self.is_live(track) or not (self.settings["stream_low_links"] or {}).get(track.source):
            return
        if time.time() >= getattr(self, "low_until", 0) and self.recorder.drops_since(600) >= 3:
            from . import applog
            self.low_until = time.time() + 3600
            applog.write("Auto quality: the connection dropped %d times in 10 minutes; low-data link for an hour"
                         % self.recorder.drops_since(600))
            self.statusBar().showMessage("The internet keeps dropping: the stream now uses its low-data link.", 15000)
            self.update_recording()
            if self.active and not self.on_delay and not self.on_backup:
                self.play_index(self.current, reason="lower quality")

    def open_backup_piece(self, source):
        from . import streambackup
        from .sources import inside
        path = streambackup.path_of(source)
        if not path.endswith(streambackup.SUFFIX) or not inside(path, self.backup_folder()):
            return None                 # only this computer's own recordings, never any other file
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return None
        return streambackup.unseal(streambackup.computer_key(self.backup_folder()), data)

    def start_backup(self):
        """The live stream is lost: play its recording, if there is one. True if it started."""
        from . import streambackup
        if self.on_backup or not self.settings["stream_backup_on"] or not self.queue:
            return False
        if self.recorder.state == "recording" and self.recorder.url == self.queue[self.current].source:
            return False                # the stream still answers: only the player stumbled, so reconnect
        live = self.queue[self.current]
        found = streambackup.usable_pieces(self.backup_folder(), live.source)
        if not found:
            return False
        name = live.title or "Live stream"
        tracks = [Track(streambackup.queue_source(path), "Offline backup · %s · recorded %s"
                        % (name, time.strftime("%H:%M", time.localtime(start)))) for start, path in found]
        self.backup_of = (self.queue, self.current)
        self.on_backup = True
        self.queue, self.current = tracks, 0
        self.statusBar().showMessage("No internet: playing the offline backup of %s. It goes back to the live "
                                     "stream when the internet returns." % name, 20000)
        self.play_index(0, reason="offline backup")
        return True

    def stop_backup(self, play_live=True):
        if not self.on_backup:
            return
        queue, current = self.backup_of or ([], 0)
        self.on_backup, self.backup_of = False, None
        self.queue, self.current = queue, current
        self.retry_delay = 2
        if play_live and self.queue:
            self.statusBar().showMessage("The internet is back: live stream again.", 10000)
            self.play_index(self.current)
        else:
            self.save_queue()
            self.refresh()

    def on_recorder(self, state):
        if state == "recording" and self.on_backup:
            self.stop_backup()

    # ---- delay mode -------------------------------------------------------------------------------------------

    def delay_ready(self, url):
        """Delay mode is on and there is enough fresh recording to play the stream that far behind."""
        from . import streambackup
        s = self.settings
        if not (s["stream_backup_on"] and s["stream_delay_on"]) or time.time() < self.delay_off_until \
                or not streambackup.can_record(url):
            return False
        found = streambackup.usable_pieces(self.backup_folder(), url)
        if not found:
            return False
        now, delay = time.time(), s["stream_delay_minutes"] * 60
        if found[-1][0] < now - delay - 3 * streambackup.SEGMENT_S:
            return self.retry_timer.isActive() or not self.player.is_playing()     # old recording: only when lost
        # Not an hour of waiting for a 60-minute delay (owner, 8 Dec 2026: "delay mode at 60 minutes, I want it
        # efficient"): delay mode starts as soon as a few minutes are recorded, as far behind as is recorded.
        return self.delay_minutes_now(url) >= min(DELAY_START_MIN, s["stream_delay_minutes"])

    def delay_minutes_now(self, url):
        """How far behind live delay mode can play now: the minutes recorded without a gap, up to the chosen delay.
        Played in order from there, every internet drop adds its length to the delay, so the protection grows."""
        from . import streambackup
        found = streambackup.usable_pieces(self.backup_folder(), url)
        target, now = self.settings["stream_delay_minutes"], time.time()
        recent = sorted((start for start, _p in found if start >= now - (target + 2) * streambackup.SEGMENT_S), reverse=True)
        run, last = 0, now
        for start in recent:                          # the newest unbroken run of minutes
            if last - start > 2.5 * streambackup.SEGMENT_S:
                break
            run, last = run + 1, start
        return max(0, min(target, run * streambackup.SEGMENT_S // 60 - 1))

    def delay_url(self, url):
        from . import streambackup
        if self.delay_server is None:
            self.delay_server = streambackup.DelayServer(self.backup_folder())
        found = streambackup.usable_pieces(self.backup_folder(), url)
        ext = ".mp3"
        if found:
            piece = self.open_backup_piece(streambackup.queue_source(found[-1][1]))
            if piece:
                ext = streambackup.extension_for(piece[0].get("mime", ""))
        self.delay_playing = max(1, self.delay_minutes_now(url)) if self.delay_minutes_now(url) else self.settings["stream_delay_minutes"]
        return self.delay_server.url(url, self.delay_playing, ext)

    def check_delay(self):
        """Every half minute: a live stream played directly moves to delay mode as soon as enough is recorded."""
        self.check_quality()
        if self.on_delay or self.on_backup or not self.active or not self.queue or not self.settings["stream_delay_on"]:
            return
        track = self.queue[self.current]
        if self.is_live(track) and self.delay_ready(track.source):
            self.statusBar().showMessage("Delay mode: the stream now plays %d minutes behind, so internet drops "
                                         "are not heard." % max(1, self.delay_minutes_now(track.source)), 15000)
            self.play_index(self.current, reason="delay mode")

    def retry_stream(self):
        """A live stream dropped or would not connect: try the same stream again, waiting longer each time."""
        if self.emergency.blocking():
            return
        if self.on_delay:                    # our own delayed stream stopped: should not happen; play it directly
            from . import applog
            applog.write("delay mode stopped (%s); playing the stream directly for 5 minutes" % self.player.error_text())
            self.on_delay, self.delay_off_until = False, time.time() + 300
            self.play_index(self.current, reason="reconnect")
            return
        if self.queue and self.is_live(self.queue[self.current]) and self.delay_ready(self.queue[self.current].source):
            self.play_index(self.current, reason="delay mode")      # internet trouble: carry on from the recording
            return
        if self.start_backup():
            return
        if self.smooth_link:
            # The station did not play through the smooth server (it answered 503, or stopped at once): after
            # two failures in a row play it directly for a while, as the player did before smooth streams.
            link = self.smooth_link
            self.smooth_fails[link] = self.smooth_fails.get(link, 0) + 1
            if self.smooth_fails[link] >= SMOOTH_FAILS:
                from . import applog
                applog.write("Smooth stream failed %d times (%s); playing the station directly for %d minutes"
                             % (self.smooth_fails[link], self.player.error_text() or "no sound", SMOOTH_OFF_S // 60))
                self.smooth_fails[link] = 0
                self.smooth_off_until[link] = time.time() + SMOOTH_OFF_S
                self.play_index(self.current, reason="reconnect")
                return
        reason = self.player.error_text() or ("The stream ended." if self.player.ended() else "")
        self.player.stop()
        self.active = False
        delay = self.retry_delay
        self.retry_delay = min(60, self.retry_delay * 2)
        self.set_playing_ui(False)
        text = "Stream lost. Reconnecting in %d s…" % delay
        self.buffer_label.setText(text)
        self.buffer_label.setToolTip(reason)
        self.np_buffer.setText(text + (" (%s)" % reason if reason else ""))
        self.statusBar().showMessage("Stream lost: %s" % reason if reason else "Stream lost.", delay * 1000)
        self.retry_timer.start(delay * 1000)

    def set_artwork(self, image):
        """Show a song's cover image, or the placeholder tile for None."""
        key = image.cacheKey() if image is not None and not image.isNull() else 0
        if key == self.artwork:
            return
        self.artwork = key
        self.art_image = image if key else None
        for tile in (self.art, self.art_small):
            tile.show_image(self.art_image)
        if self.widget:
            self.widget.art.show_image(self.art_image)

    def apply_meta(self):
        """Fill in title, artist, album, length and artwork from the song's own tags."""
        if not self.queue:
            return
        meta = self.player.meta()
        track = self.queue[self.current]
        changed = False
        length = self.player.length_ms()
        if length and not self.is_live(track) and track.duration_ms != length:
            track.duration_ms, changed = length, True
        # Ignore a "title" that is only the file name.
        untagged = (os.path.basename(self.played_source), self.played_source, track.source)
        title = meta.get("title", "")
        if title and title not in untagged and track.title == title_from(track.source):
            track.title, changed = title, True
        if meta.get("artist") and not track.artist:
            track.artist, changed = meta["artist"], True
        if meta.get("album") and not track.album:
            track.album, changed = meta["album"], True
        self.set_artwork(meta.get("image"))
        if changed:
            self.save_queue()
            self.refresh()

    def next_index(self, auto):
        count = len(self.queue)
        if not count:
            return None
        if self.settings["shuffle"] and count > 1:
            return random.choice([i for i in range(count) if i != self.current])
        if self.current + 1 < count:
            return self.current + 1
        return 0 if (self.settings["repeat"] or not auto or self.on_backup) else None

    def next_track(self, auto=False, fade=None):
        index = self.next_index(auto)
        if index is None:
            self.player.stop()
            self.active = False
            self.set_playing_ui(False)
        else:
            self.play_index(index, fade=(not auto) if fade is None else fade,
                            reason="next song" if auto else "by hand")

    def previous_track(self):
        if self.queue:
            self.play_index((self.current - 1) % len(self.queue))

    def toggle_play(self):
        if self.emergency.blocking():
            self.statusBar().showMessage(REFUSED_TEXT, 10000)
            return
        if not self.queue:
            return
        if self.retry_timer.isActive():
            # Pressed while waiting to reconnect: stop trying until Play is pressed again.
            self.retry_timer.stop()
            self.update_buffer_line()
            return
        if not self.active:
            self.play_index(self.current)
        elif self.player.is_playing():
            self.player.pause()
            self.set_playing_ui(False)
            self.note_manual()
        else:
            self.player.resume()
            self.set_playing_ui(True)

    def set_volume(self, value):
        low, high = self.volume_range()
        value = max(low, min(int(value), high))
        self.player.set_volume(max(0, min(high, value + self.noise_offset)))
        self.settings["volume"] = value
        for slider in (self.volume, self.np_volume):
            if slider.value() != value:
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)

    def seek_to(self, value):
        self.player.set_position(value / 1000)
        self.seeking = False

    def seek_released(self):
        self.seek_to(self.seek.value())

    def handle_error(self):
        """The current song could not play: skip it, or switch to the fallback folder."""
        self.errors_in_row += 1
        if self.errors_in_row < len(self.queue):
            self.play_index(self.current + 1)
            return
        self.errors_in_row = 0
        folder = self.settings["fallback_folder"]
        tracks = scan_folder(folder) if folder and os.path.isdir(folder) and not self.on_fallback else []
        if tracks:
            real = (self.queue, self.current)
            self.queue, self.on_fallback = tracks, True
            self.fallback_of, self.fallback_why = real, "errors"
            self.fallback_retry_at = time.time() + FALLBACK_RETRY_S
            self.fallback_probe = None
            self.play_index(0)
        else:
            self.player.stop()
            self.active = False
            self.set_playing_ui(False)
            self.statusBar().showMessage("None of the songs in the queue could be played.", 10000)

    def probe_queue(self, tracks):
        """(background thread) Sets fallback_probe to True when the venue's queue should play again: a song of it
        is a file that exists, or a link that answers."""
        try:
            self.fallback_probe = bool(self.queue_reachable(tracks))
        except Exception:
            self.fallback_probe = False

    def queue_reachable(self, tracks):
        import urllib.request
        for track in tracks[:3]:
            if not is_url(track.source):
                if os.path.exists(track.source):
                    return True
                continue
            try:
                request = urllib.request.Request(track.source, headers={"User-Agent": "T-Play"})
                from .net import ssl_context
                with urllib.request.urlopen(request, timeout=5, context=ssl_context()) as response:
                    response.read(1)
                return True
            except Exception:
                pass
        return False

    def restore_from_fallback(self):
        """Go back to the queue that was replaced by the fallback folder (a failed queue, or quiet closing music)."""
        if self.emergency.blocking():
            return
        held = self.fallback_of
        if not held or not held[0]:
            self.on_fallback = False
            return
        queue, current = held
        self.on_fallback = False                 # (this forgets the held queue)
        self.queue, self.current, self.errors_in_row = list(queue), min(max(0, current), len(queue) - 1), 0
        self.play_index(self.current, reason="schedule: open" if self.scheduled_key == "closed" else "retry")

    def tick(self):
        if self.settings["volume_bands"] and self.volume_range() != getattr(self, "limits_now", None):
            self.apply_limits()                     # a new time band began: the volume moves into it
            self.set_volume(self.settings["volume"])
        if not self.active:
            return
        if self.on_fallback and self.fallback_why == "errors" and self.fallback_of:
            # The venue's queue is tried again only when its links answer (checked in the background), so the
            # fallback music is never interrupted for a queue that still fails.
            if self.fallback_probe is None and time.time() >= self.fallback_retry_at:
                self.fallback_probe = "running"
                held = list(self.fallback_of[0])
                threading.Thread(target=self.probe_queue, args=(held,), daemon=True).start()
            elif self.fallback_probe is True:
                self.fallback_probe = None
                self.restore_from_fallback()
                return
            elif self.fallback_probe is False:
                self.fallback_probe = None
                self.fallback_retry_at = time.time() + FALLBACK_RETRY_S
        live = bool(self.queue) and self.is_live(self.queue[self.current])
        if live and (self.player.failed() or self.player.ended()):
            # A hotel zone or radio station should stay on its own stream, so reconnect it.
            self.retry_stream()
        elif self.player.failed():
            self.handle_error()
        elif self.player.ended():
            self.next_track(auto=True)
        else:
            if self.player.is_playing():
                self.errors_in_row = 0
                if self.player.time_ms() > 10000:
                    self.retry_delay = 3
                    self.smooth_fails.clear()
                self.apply_meta()
                self.maybe_crossfade(live)
            self.update_buffer_line()
            if not self.seeking:
                for bar in (self.seek, self.np_seek):
                    bar.setValue(int(self.player.position() * 1000))
            played = clock(self.player.time_ms())
            length = "LIVE" if live else clock(self.player.length_ms())
            for text, value in ((self.time_label, played), (self.np_time, played),
                                (self.length_label, length), (self.np_length, length)):
                text.setText(value)
            if self.widget:
                self.widget.show_progress(self.seek.value(), self.seek.buffer())

    # ---- downloads --------------------------------------------------------

    def on_progress(self, url, percent):
        if self.progress.get(url) != percent:
            self.progress[url] = percent
            for row, track in enumerate(self.queue):
                if track.source == url:
                    self.table.setItem(row, 4, self._cell(self.status_for(track), MUTED))
            self.update_buffer_line()

    def on_downloaded(self, url, ok):
        self.progress.pop(url, None)
        if not ok:
            self.failed.add(url)
        self.refresh()

    # ---- other windows ----------------------------------------------------

    def toggle_widget(self):
        if self.widget:
            self.widget.close()
            self.widget = None
        else:
            self.widget = MiniWidget(self)
            self.widget.art.show_image(self.art_image)
            self.widget.show()
            self.refresh()

    def open_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            if getattr(dialog, "imported", False):
                self.apply_import()
            self.settings_changed()

    def settings_changed(self, talio=True):
        """Settings were changed (in Settings, or from the Talio web app): make every part follow them."""
        if True:
            self.apply_output()
            self.apply_limits()
            if self.active and self.played_source:
                self.player.set_gain(self.gain_for(self.played_source))
            self.restart_control()
            self.restart_noise()
            if not self.settings["keep_awake"]:
                self.awake.set(False)           # from Talio too: sleep is allowed at once, not after 2 minutes
            self.update_recording()
            if not self.settings["stream_backup_on"]:
                self.stop_backup()
            if self.on_delay and not (self.settings["stream_backup_on"] and self.settings["stream_delay_on"]):
                self.play_index(self.current, reason="delay mode off")      # back to the stream itself
            if talio:
                self.talio.restart()
            self.zones_page.update_watch()
            self.zones_page.refresh()
            self.cache.limit_bytes = self.settings["cache_limit_gb"] * GB
            self.cache.enforce_limit()
            self.failed.clear()
            for check, on in ((self.offline_check, self.settings["offline"]),
                              (self.startup_check, self.settings["start_at_login"] and self.settings["autoplay_on_start"])):
                check.blockSignals(True)
                check.setChecked(on)
                check.blockSignals(False)
            self.update_startup_note()
            for buttons, on in (((self.shuffle_button, self.np_shuffle), self.settings["shuffle"]),
                                ((self.repeat_button, self.np_repeat), self.settings["repeat"])):
                for button in buttons:
                    button.blockSignals(True)
                    button.setChecked(on)
                    button.blockSignals(False)
            self.schedule_downloads()
            self.refresh()

    def daily_backup(self):
        from . import backup
        try:
            self.save_queue()
            backup.daily(self.settings.directory)
        except OSError:
            pass

    def backup_all(self, reason):
        """Copy the settings of this window and of every zone on this computer."""
        from . import backup
        self.save_queue()
        for directory in {self.settings.directory, zones.base_dir()} | {zones.zone_dir(z) for z in zones.list_zones()}:
            try:
                backup.make(directory, reason)
            except OSError:
                pass

    def first_setup(self):
        """The business setup, the first time T-Play opens. Music keeps playing while it is open."""
        if self.settings["setup_done"] or self.zone:
            return
        from .setup_ui import BusinessSetupDialog
        self.setup_dialog = BusinessSetupDialog(self.settings, self)
        self.setup_dialog.finished.connect(lambda _r: (self.zones_page.refresh(), self.announce()))
        self.show_window()
        self.setup_dialog.open()

    def apply_import(self):
        """Use settings just imported from a file: playlists, queue, schedule, volume."""
        was_playing = self.active and self.player.is_playing()
        self.queue = [t for t in (track_from(item) for item in self.settings["queue"]) if t]
        self.current = min(max(0, self.settings["current"]), max(0, len(self.queue) - 1))
        self.volume.setValue(self.settings["volume"])
        self.rebuild_playlists()
        if was_playing and self.queue:
            self.play_index(self.current)
        self.reload_schedule()
        self.statusBar().showMessage("Settings imported.", 10000)

    def open_about(self):
        AboutDialog(self).exec()

    # ---- schedule ---------------------------------------------------------

    def schedule_state(self):
        items = sc.clean_items(self.settings["schedule"])
        hours = sc.clean_hours(self.settings["hours"]) if self.settings["use_hours"] else None
        return items, hours

    def note_manual(self):
        """Music was changed by hand: leave it alone until the schedule's next change."""
        if not self.settings["schedule_on"]:
            return
        items, hours = self.schedule_state()
        if not items and hours is None:
            return
        now = self.clock()
        self.manual_until = sc.next_change(now, items, hours) or (now + dt.timedelta(days=1))
        self.statusBar().showMessage("Changed by hand. The schedule takes over again at %s."
                                     % self.manual_until.strftime("%H:%M"), 10000)

    def run_schedule(self, force=False):
        """Play what the schedule says should play now (checked every 15 seconds)."""
        if self.emergency.blocking():
            return
        if not self.settings["schedule_on"]:
            self.scheduled_key = None
            return
        items, hours = self.schedule_state()
        if not items and hours is None:
            return
        now = self.clock()
        if force:
            self.manual_until = None
        if self.manual_until:
            if now < self.manual_until:
                return
            self.manual_until = None
        item = sc.active_item(now, items, hours)
        closed = hours is not None and not sc.is_open(now, hours)
        if item:
            key = (item["id"], item["kind"], item["source"], item["volume"], item["shuffle"])
        else:
            key = "closed" if closed else None
        if key is None:
            if self.scheduled_key == "closed" and (not self.active or self.on_fallback) and \
                    (self.queue or self.fallback_of):
                # Opening time with nothing scheduled: the music that played before closing starts again (it stayed
                # silent all day before, 8 Dec 2026: "the scheduler still does not work well"). With quiet closing
                # music, that is the queue that was playing before closing, not the quiet folder.
                if self.volume_before_closed is not None:
                    self.volume.setValue(self.volume_before_closed)
                    self.volume_before_closed = None
                if self.on_fallback and self.fallback_of:
                    self.restore_from_fallback()
                else:
                    self.on_fallback = False
                    self.play_index(self.current, reason="schedule: open")
            self.scheduled_key = None      # open, nothing scheduled: the last music keeps playing
            return
        if key == self.scheduled_key:
            return
        if item:
            if not self.play_scheduled(item):
                return                     # not found now (e.g. a playlist still on its way): tried again in 15 s
        else:
            self.close_for_now()
        self.scheduled_key = key
        if self.pages.currentIndex() == self.PAGE_SCHEDULE:
            self.schedule_page.refresh()

    def tracks_for(self, item):
        if item["kind"] == "playlist":
            return [t for t in (track_from(x) for x in self.saved_playlists().get(item["source"], [])) if t]
        if item["kind"] == "stream":
            return [Track(item["source"], item["name"])]
        return scan_folder(item["source"]) if os.path.isdir(item["source"]) else []

    def resume_schedule(self):
        """Back to the schedule now, after the music was changed by hand."""
        self.manual_until = None
        self.scheduled_key = None
        self.run_schedule()
        if self.pages.currentIndex() == self.PAGE_SCHEDULE:
            self.schedule_page.refresh()

    def play_scheduled(self, item):
        """Play a schedule item. False when it cannot be found (said once, then tried again quietly)."""
        tracks = self.tracks_for(item)
        if not tracks:
            if getattr(self, "schedule_missing", None) != item["id"]:
                self.schedule_missing = item["id"]
                from . import applog
                applog.write("schedule: %s not found; trying again every 15 seconds" % item["name"])
                self.statusBar().showMessage("The schedule wants to play “%s”, but it cannot be found. T-Play keeps "
                                             "trying." % item["name"], 30000)
            return False
        self.schedule_missing = None
        if item["shuffle"]:
            random.shuffle(tracks)
        self.retry_timer.stop()
        self.queue, self.current, self.on_fallback = tracks, 0, False
        if item["volume"] is not None:
            self.volume.setValue(item["volume"])
        elif self.volume_before_closed is not None:
            self.volume.setValue(self.volume_before_closed)
        self.volume_before_closed = None
        self.play_index(0, fade=True, reason="schedule: %s" % item["name"])
        self.statusBar().showMessage("Schedule: playing %s until %s." % (item["name"], sc.end_text(item["end"])),
                                     15000)
        return True

    def close_for_now(self):
        """Closing time: silence, or quiet music from the fallback folder."""
        if self.emergency.blocking():
            return
        self.retry_timer.stop()
        folder = self.settings["fallback_folder"]
        if self.settings["closed_mode"] == "quiet" and folder and os.path.isdir(folder) and scan_folder(folder):
            if self.volume_before_closed is None:
                self.volume_before_closed = self.volume.value()
            held = (self.queue, self.current) if not self.on_fallback else self.fallback_of
            self.queue, self.current, self.on_fallback = scan_folder(folder), 0, True
            self.fallback_of, self.fallback_why = held, "closed"
            self.volume.setValue(20)
            self.play_index(0)
            self.statusBar().showMessage("Closed: playing quiet music.", 15000)
        else:
            self.player.stop()
            self.active = False
            self.set_playing_ui(False)
            self.statusBar().showMessage("Closed: the schedule has stopped the music until opening time.", 15000)

    def schedule_summary(self):
        """One line about the schedule for this window, e.g. "By schedule · until 17:00"."""
        items, hours = self.schedule_state()
        if not self.settings["schedule_on"] or (not items and hours is None):
            return "No schedule"
        now = self.clock()
        if self.manual_until and now < self.manual_until:
            return "Changed by hand · schedule resumes at %s" % self.manual_until.strftime("%H:%M")
        item = sc.active_item(now, items, hours)
        if item:
            return "By schedule · until %s" % sc.end_text(item["end"])
        if hours is not None and not sc.is_open(now, hours):
            return "Closed"
        change = sc.next_change(now, items, hours)
        return "Nothing scheduled now" + (" · next at %s" % change.strftime("%H:%M") if change else "")

    # ---- zone control from other computers --------------------------------

    def restart_control(self):
        """Start or stop this window's zone-control service to match Settings."""
        if self.control:
            self.control.close()
            self.control = None
        self.announce_timer.stop()
        s = self.settings
        zone_control = bool(s["control_on"] and s["network_key"])
        phone = bool(s["remote_on"] and (s["staff_pin"] or s["manager_pin"] or s["emergency_pin"]))
        http_input = self.emergency.inputs.has_http()          # a building system may start an emergency message by HTTP
        if not (zone_control or phone or http_input):
            self.emergency.inputs.restart()
            return
        from . import netcontrol
        pins = (lambda: {s["emergency_pin"]: "emergency", s["staff_pin"]: "staff", s["manager_pin"]: "manager"}) if phone else None
        trigger = (self.emergency.inputs.trigger_verify, lambda i, a: self.emergency.inputs.handle_action(i, a, "http")) \
            if http_input else None
        if not s["zone_id"]:
            s["zone_id"] = secrets.token_hex(8)
            try:
                s.save()
            except OSError:
                pass
        try:
            self.control = netcontrol.ControlServer(s["network_key"] if zone_control else "", self.control_status,
                                                    self.control_command, pins=pins, host=s["control_bind"].strip(), zone_id=s["zone_id"],
                                                    remote_command=self.remote_command, alert=self.remote_alert,
                                                    staff_extra=lambda: ("emergency_start",) if s["remote_staff_emergency"] else (),
                                                    trigger=trigger)
        except OSError as error:
            self.statusBar().showMessage("Zone control could not start: %s" % error, 15000)
            self.emergency.inputs.restart()
            return
        self.emergency.inputs.restart()
        if zone_control:
            self.announce()
            self.announce_timer.start(5000)

    def remote_alert(self, text):
        """The phone remote was locked because of many wrong PINs (called from the server's thread)."""
        from . import applog
        applog.write(text)
        if self.control:
            self.control.bridge.post(lambda: self.statusBar().showMessage(text, 60000))

    def remote_command(self, action, value=None):
        """A command from the phone remote. A manager can only start what this zone already offers: a stream in
        its streams list, an announcement set up here, a saved playlist - never a link or a file typed on a phone.
        An emergency message from a phone carries only a kind, a test flag, a scope and (manager only) a text."""
        if action in ("emergency_start", "emergency_clear", "emergency_status"):
            return self.remote_emergency(action, value)
        if action == "play_stream":
            if str(value) not in [url for url, _name in self.control_status()["streams"]]:
                raise PermissionError("The phone remote can only start a stream this zone already lists.")
        elif action == "announce":
            known = {x for item in sc.clean_announcements(self.settings["announcements"])
                     for x in (item["id"], item["name"], str(item["id"]))}
            if value not in known:
                raise PermissionError("The phone remote can only play announcements set up on this computer.")
        return self.control_command(action, value)

    def remote_emergency(self, action, value):
        from . import emergency as em
        value = dict(value) if isinstance(value, dict) else {}
        role = str(value.pop("_role", "staff"))
        if action == "emergency_status":
            return self.emergency.status()
        who = "Phone remote (%s)" % role
        if action == "emergency_start":
            kind = value.get("kind")
            if kind not in em.KINDS:
                raise ValueError("Choose a type of message.")
            text = value.get("text") if role == "manager" and isinstance(value.get("text"), str) else ""
            result = self.emergency.raise_alert(kind, text=text, test=value.get("test") is True, origin="phone", by=who,
                                                scope="self" if value.get("scope") == "self" else "lan")
            if not result["started"]:
                raise ValueError({"test": "A test is not sent while a real alert is active.", "known": "That alert is already active.",
                                  "ended": "That alert was already ended."}.get(result["reason"], "Not started: %s" % result["reason"]))
            return self.emergency.status()
        ids = value.get("ids") if isinstance(value.get("ids"), list) else None
        problem = self.emergency.all_clear_problem()
        if problem:
            raise ValueError(problem)          # everything active came from Talio: only Talio (or End here on the computer) ends it
        if ids:
            self.emergency.clear_alerts(ids, by=who, false_alarm=value.get("false_alarm") is True)
        else:                                  # every non-Talio alert of this computer, as the full screen does
            self.emergency.perform_all_clear(who, value.get("false_alarm") is True)
        return self.emergency.status()

    def remote_link(self):
        """The address phones open for the phone remote, or "" when it is off."""
        if not (self.control and self.control.pins):
            return ""
        from . import netcontrol
        bound = self.settings["control_bind"].strip()
        return "http://%s:%d/" % (bound if bound and bound != "0.0.0.0" else netcontrol.local_address(), self.control.port)

    def announce(self):
        if self.control:
            from . import netcontrol
            netcontrol.announce({"zone": self.zone or "Main", "outlet": self.settings["outlet_name"]},
                                self.control.port)

    def control_status(self):
        """What this zone is doing, for zone controllers."""
        track, title, artist = self.current_text()
        if self.emergency.blocking():
            state = "emergency"
        elif self.retry_timer.isActive():
            state = "reconnecting"
        elif self.active and self.player.is_playing():
            state = "playing"
        elif self.active:
            state = "paused"
        else:
            state = "stopped"
        streams = {}
        for item in sc.clean_items(self.settings["schedule"]):
            if item["kind"] == "stream":
                streams[item["source"]] = item["name"]
        for queued in self.queue:
            if self.is_live(queued):
                streams.setdefault(queued.source, queued.title)
        return {"zone": self.zone or "Main", "outlet": self.settings["outlet_name"], "version": __version__,
                "state": state, "title": title, "artist": artist,
                "kind": ("backup" if self.on_backup else "stream" if track and self.is_live(track) else "playlist") if track else "",
                "volume": self.volume.value(), "max_volume": self.volume_range()[1], "min_volume": self.volume_range()[0],
                "muted": self.volume_before_mute is not None,
                "shuffle": bool(self.settings["shuffle"]), "repeat": bool(self.settings["repeat"]),
                "schedule": self.schedule_summary(),
                "playlists": sorted(self.saved_playlists(), key=str.lower),
                "streams": [[url, name] for url, name in streams.items()],
                "emergency_banner": self.emergency.remote_view()}

    def control_command(self, action, value=None):
        """Carry out a command from a zone controller, then report the new status."""
        if action in MUSIC_ACTIONS and self.emergency.blocking():
            raise PermissionError(REFUSED_TEXT)
        if action == "emergency_start":
            if not isinstance(value, dict):
                raise ValueError("No alert sent.")
            value = dict(value)
            relayed = bool(value.pop("relayed", False))
            value.pop("_role", None)
            self.emergency.receive(value, relayed=relayed)
            return self.emergency.status()
        elif action == "emergency_clear":
            if not isinstance(value, dict):
                raise ValueError("No All clear sent.")
            value = dict(value)
            value.pop("relayed", None)
            value.pop("_role", None)
            self.emergency.receive_clear(value)
            return self.emergency.status()
        elif action == "emergency_status":
            return self.emergency.status()
        if action == "play":
            if not self.active:
                self.play_index(self.current)
            elif not self.player.is_playing():
                self.player.resume()
                self.set_playing_ui(True)
        elif action == "pause":
            if self.active and self.player.is_playing():
                self.player.pause()
                self.set_playing_ui(False)
                self.note_manual()
        elif action == "next":
            self.next_track(auto=False)
        elif action == "previous":
            self.previous_track()
        elif action == "volume":
            self.volume_before_mute = None
            self.volume.setValue(max(0, min(100, int(value))))
        elif action == "mute":
            if self.volume_before_mute is None:
                self.volume_before_mute = self.volume.value()
                self.volume.setValue(0)
            else:
                self.volume.setValue(self.volume_before_mute)
                self.volume_before_mute = None
        elif action == "play_playlist":
            if str(value) not in self.saved_playlists():
                raise ValueError("No playlist called %s here." % value)
            self.load_playlist(str(value), show=False)
        elif action == "play_stream":
            link = str(value or "").strip()
            if "://" not in link:
                raise ValueError("Not a stream link.")
            link = self.source_policy().check(link, "stream link")
            self.note_manual()
            name = next((n for u, n in self.control_status()["streams"] if u == link), "")
            self.retry_timer.stop()
            self.queue, self.current, self.on_fallback = [Track(link, name)], 0, False
            self.play_index(0)
        elif action == "announce":
            self.play_announcement(self.find_announcement(value, remote=True))
        elif action == "shuffle":
            self.set_shuffle(bool(value))
        elif action == "repeat":
            self.set_repeat(bool(value))
        elif action == "resume_schedule":
            self.resume_schedule()
        elif action == "play_track":
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < len(self.queue):
                raise ValueError("No song number %s in the queue." % value)
            self.note_manual()
            self.play_index(value)
        elif action == "get_plan":
            return self.plan_data()
        elif action == "set_plan":
            if not isinstance(value, dict):
                raise ValueError("No schedule sent.")
            from .sources import filter_config
            value, refused = filter_config({k: v for k, v in value.items() if k in PLAN_KEYS}, self.source_policy(),
                                           {k: self.settings[k] for k in ("schedule", "announcements")})
            taken = self.settings.update(value, PLAN_KEYS)
            if not taken:
                raise ValueError("Nothing in that schedule could be used.%s" % (
                    " Left out: %s." % "; ".join(refused[:5]) if refused else ""))
            self.save_queue()
            self.reload_schedule()
            plan = self.plan_data()
            if refused:
                plan["refused"] = refused[:20]
            return plan
        else:
            raise ValueError("Unknown command: %s" % action)
        return self.control_status()

    # ---- Talio Enterprise Suite ----------------------------------------------

    def apply_talio_config(self, config, version):
        """Settings sent from the Talio web app: playlists, schedule, limits, … Only known settings are used."""
        from . import backup
        from .talio import CONFIG_KEYS, clean_config_report
        values, refused = clean_config_report(config, self.source_policy(),
                                              {k: self.settings[k] for k in ("schedule", "announcements", "playlists")})
        self.talio_refused = refused[:20]       # reported back to Talio with the next sync
        if refused:
            self.statusBar().showMessage("Talio asked for %d thing(s) this computer does not allow (see Settings › "
                                         "Talio)." % len(refused), 30000)
            from . import applog
            applog.write("Settings from Talio: left out %d source(s) this computer does not allow: %s"
                         % (len(refused), "; ".join(refused[:5])))
        if isinstance(values.get("playlists"), dict):        # keep only well-formed playlists
            values["playlists"] = {str(name): [t for t in tracks if isinstance(t, dict) and t.get("source")]
                                   for name, tracks in values["playlists"].items() if isinstance(tracks, list)}
        self.save_queue()
        try:
            backup.make(self.settings.directory, "before-talio")
        except Exception as error:                      # a full or locked disk must not stop the new settings
            from . import applog
            applog.write("backup before Talio's settings failed: %s" % error)
        taken = self.settings.update(values, CONFIG_KEYS)
        self.settings["talio_config_version"] = version
        if "max_volume" in taken or "volume" in taken or "volume_bands" in taken:
            self.apply_limits()
            self.set_volume(self.settings["volume"])
        if "playlists" in taken:
            self.rebuild_playlists()
        self.save_queue()
        self.reload_schedule(from_disk=False)           # the schedule just received, not what is on the disk
        if taken:
            self.settings_changed(talio=False)
            self.statusBar().showMessage("Settings updated from Talio: %s." % ", ".join(taken), 15000)
        self.zones_page.refresh()
        return taken

    def talio_status(self):
        """What the Talio web app shows of this zone: what it does, its queue, its sound outputs, and every setting
        the web app can change, as they are now on this computer (staff may have changed them here)."""
        import json
        from .player import Player
        from .talio import CONFIG_KEYS, MAX_REPORTED_BYTES
        status = self.control_status()
        status["queue"] = [{"title": t.title, "artist": t.artist, "live": bool(self.is_live(t))} for t in self.queue[:300]]
        status["queue_size"], status["current"] = len(self.queue), self.current
        try:
            status["outputs"] = [[device_id, name] for device_id, name, _default in Player.outputs()]
        except Exception:
            status["outputs"] = []
        s = self.settings
        status["remote"] = {"on": bool(s["remote_on"]), "pins": bool(s["staff_pin"] or s["manager_pin"]),
                            "link": self.remote_link()}
        from . import streambackup
        live_url = self.recorder.url
        status["delay"] = {"on": bool(s["stream_delay_on"]), "playing": self.on_delay,
                           "minutes": self.delay_playing if self.on_delay else s["stream_delay_minutes"], "target": s["stream_delay_minutes"]}
        info = self.recorder.info()
        status["backup"] = {"on": bool(s["stream_backup_on"]), "state": self.recorder.state, "playing": self.on_backup,
                            "saved_minutes": streambackup.saved_seconds(self.backup_folder(), live_url) // 60 if live_url else 0,
                            "kbps": info["kbps"], "drops_hour": info["drops_hour"], "drops_today": info["drops_today"],
                            "low_data": bool(live_url and info["link"] and info["link"] != live_url),
                            "error": info["error"]}
        status["recording_line"] = self.recording_line()
        smooth_info = self.smooth_server.info(self.smooth_link) if self.smooth_server and self.smooth_link else None
        status["smooth"] = {"on": bool(s["stream_buffer_s"]), "seconds": s["stream_buffer_s"],
                            "playing": bool(smooth_info) and not self.on_delay and not self.on_backup,
                            "state": (smooth_info or {}).get("state", ""), "depth": (smooth_info or {}).get("depth", 0),
                            "drops_hour": (smooth_info or {}).get("drops_hour", 0),
                            "error": (smooth_info or {}).get("error", "")}
        status["awake"] = {"on": bool(self.awake.on), "error": self.awake.last_error}
        status["download_error"] = self.downloader.last_error
        status["blocked"] = list(self.talio_refused)          # what Talio asked for that this computer did not allow
        status["emergency"] = self.emergency.status()
        status["email_ready"] = bool(s["email_to"] and (s["smtp_password"] or s["email_provider"] == "other"))
        status["start_at_login"] = bool(s["start_at_login"])
        from . import applog
        status["settings_file"] = s.load_result               # "ok", "new", "restored from ...", "damaged: ..."
        status["log"] = [line for line in applog.tail(40, s.directory) if line.strip()]
        settings = {key: s[key] for key in CONFIG_KEYS}
        if len(json.dumps(settings, default=str)) > MAX_REPORTED_BYTES:
            settings.pop("playlists", None)
        status["settings"] = settings
        return status

    RESTART_MAX_AGE_S = 300          # a restart command older than this is ignored
    RESTART_COOLDOWN_S = 120         # and so is a second one this soon after a restart (no restart loop)
    RESTART_FILE = "talio-restart.json"

    def talio_restart(self, command):
        """Talio's "restart": check that the command is fresh and new, remember it on disk (the new copy has no
        memory of this one), then start the new copy. It waits for this one to exit. Raises ValueError to refuse."""
        import json
        from . import applog
        ident = str(command.get("id") or "")
        at = command.get("at")
        if at not in (None, ""):                                  # Talio says when the command was made
            try:
                made = dt.datetime.fromisoformat(str(at).replace("Z", "+00:00"))
                if made.tzinfo is None:
                    made = made.replace(tzinfo=dt.timezone.utc)
            except ValueError:
                raise ValueError("Restart ignored: its time is not valid.")
            if (dt.datetime.now(dt.timezone.utc) - made).total_seconds() > self.RESTART_MAX_AGE_S:
                raise ValueError("Restart ignored: the command is older than 5 minutes.")
        path = os.path.join(self.settings.directory, self.RESTART_FILE)
        try:
            with open(path, encoding="utf-8") as f:
                record = json.load(f)
        except (OSError, ValueError):
            record = {}
        seen = [x for x in record.get("seen", []) if isinstance(x, str)]
        last = record.get("last", 0) if isinstance(record.get("last", 0), (int, float)) else 0
        if ident and ident in seen:
            raise ValueError("Restart ignored: this command was already handled.")
        if 0 <= time.time() - last < self.RESTART_COOLDOWN_S:
            raise ValueError("Restart ignored: T-Play restarted a moment ago.")
        try:
            with open(path, "w", encoding="utf-8") as f:                 # before anything else, so a loop is never possible
                json.dump({"seen": (seen + [ident] if ident else seen)[-20:], "last": time.time()}, f)
        except OSError as error:
            raise ValueError("Restart ignored: T-Play cannot write its settings folder (%s)." % error)
        self.player.stop()
        self.save_queue()
        try:
            self.settings.save()
        except OSError:
            pass
        background = "--background" if (self.isHidden() or self.isMinimized()) else None
        try:
            zones.relaunch(os.getpid(), self.zone, ["--autoplay"] + ([background] if background else []))
        except OSError as error:
            raise ValueError("T-Play could not start again: %s" % error)
        applog.write("Restart asked by Talio (%s): closing; a new T-Play starts." % (ident or "no id"))
        self.restarting = True

    def finish_restart(self):
        """Close this copy after a restart was accepted and its result is queued: the closing message to Talio carries it."""
        if not getattr(self, "restarting", False):
            return
        self.release_instance()
        QtCore.QTimer.singleShot(300, self.quit)

    def release_instance(self):
        """Free this zone's one-copy lock now, so the new copy can take it."""
        server = getattr(self, "instance_server", None)
        if server is not None:
            try:
                server.close()
            except Exception:
                pass

    def run_talio_command(self, action, value):
        if action == "check_update":
            self.check_for_updates(manual=False)
        elif action == "backup_now":
            self.backup_all("talio")
        elif action == "set_plan":
            self.control_command("set_plan", value)
        else:
            self.control_command(action, value)

    def plan_data(self):
        """This zone's schedule, with what it can play, for planning it from another computer."""
        data = {key: self.settings[key] for key in PLAN_KEYS}
        status = self.control_status()
        data.update(zone=status["zone"], outlet=status["outlet"], playlists=status["playlists"],
                    streams=status["streams"], fallback_folder=self.settings["fallback_folder"])
        return data

    def reload_schedule(self, from_disk=True):
        """Another window changed this zone's schedule: read it again and act on it. In-process callers (Talio)
        pass from_disk=False: the settings in memory are newer than the disk when a save has failed."""
        if from_disk:
            from .settings import Settings
            fresh = Settings(self.settings.directory)
            for key in PLAN_KEYS + ("announce_duck",):
                self.settings[key] = fresh[key]
        self.run_schedule(force=True)
        if self.pages.currentIndex() == self.PAGE_SCHEDULE:
            self.schedule_page.refresh()

    # ---- updates ----------------------------------------------------------

    def check_for_updates(self, manual=False):
        """Ask GitHub for a newer release, in the background."""
        if self.updating or (not manual and not self.settings["auto_update"] and self.pending_update):
            return

        def work():
            try:
                self.signals.update_found.emit(updater.check(), "", manual)
            except Exception as error:
                self.signals.update_found.emit(None, str(error) or "Could not reach GitHub.", manual)
        threading.Thread(target=work, daemon=True).start()

    def on_update_found(self, update, error, manual):
        if error:
            if manual:
                QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not check for updates: %s" % error)
            return
        if update is None:
            if manual:
                QtWidgets.QMessageBox.information(self, APP_NAME, "T-Play %s is the newest version."
                                                  % updater.current_version())
            return
        self.pending_update = update
        kind = updater.install_kind()
        blocked = self.settings["update_blocked_version"] == update.version
        if self.settings["auto_update"] and kind and updater.installs_silently(kind) and not manual and not blocked:
            self.update_now()
            return
        if blocked and not manual:               # said once; no download every few hours that fails again
            kind = None
        can_install = bool(kind)
        self.update_text.setText("T-Play %s is available. You have %s." % (update.version, updater.current_version()))
        self.update_action.setText("Update now" if can_install else "Download")
        self.update_bar.show()

    def update_now(self):
        update = self.pending_update
        if update is None:
            return
        if self.emergency.blocking():             # never restart T-Play in the middle of an emergency message
            self.statusBar().showMessage("The update waits until the emergency message is over.", 15000)
            return
        if not updater.install_kind():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(update.page))
            return
        if updater.install_kind() == "setup":
            try:
                updater.windows_install_scope(sys.executable)      # before downloading 100 MB for nothing
            except updater.NeedsAdministrator as error:
                self.update_needs_admin(update, error)
                return
        self.updating = True
        self.update_action.setEnabled(False)
        self.update_text.setText("Downloading T-Play %s…" % update.version)
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.show()
        self.update_bar.show()
        folder = os.path.join(self.settings.directory, "updates")
        last = [-2.0]

        def progress(percent, done, total):
            if percent != last[0] or percent < 0 and done - last[0] > 512 * 1024:      # not on every 256 KB
                last[0] = percent if percent >= 0 else done
                self.signals.update_progress.emit(percent, float(done), float(total))

        def work():
            try:
                self.signals.update_ready.emit(updater.download(update, folder, progress,
                                                                status=self.signals.update_status.emit), "")
            except Exception as error:
                self.signals.update_ready.emit("", str(error) or "The download failed.")
        threading.Thread(target=work, daemon=True).start()

    def update_needs_admin(self, update, error):
        """A lasting reason (not a dropped connection): remember the release so it is not downloaded again every
        few hours, and say so once."""
        from . import applog
        self.settings["update_blocked_version"] = update.version
        try:
            self.settings.save()
        except OSError:
            pass
        applog.write("T-Play %s was not installed: %s" % (update.version, error))
        self.updating = False
        self.update_action.setEnabled(True)
        self.update_action.setText("Download")
        self.update_text.setText("T-Play %s is available, but %s" % (update.version, str(error)[0].lower() + str(error)[1:]))
        self.update_bar.show()

    def on_update_progress(self, percent, done, total):
        version = self.pending_update.version if self.pending_update else ""
        mb = 1024 * 1024
        if percent < 0:                                  # size not known: a moving bar and the MB so far
            self.update_progress.setRange(0, 0)
            self.update_text.setText("Downloading T-Play %s… %.1f MB" % (version, done / mb))
            return
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(percent)
        self.update_text.setText("Downloading T-Play %s… %d%% (%.1f of %.1f MB)" % (version, percent, done / mb, total / mb))

    def on_update_ready(self, path, error):
        self.update_progress.hide()
        if not error and self.emergency.blocking():
            self.updating = False
            self.update_action.setEnabled(True)
            self.update_text.setText("T-Play %s is downloaded. Press Update now after the emergency message is over."
                                     % (self.pending_update.version if self.pending_update else ""))
            return
        if error:
            from . import applog
            applog.write("update download failed: %s" % error)
            self.updating = False
            self.update_action.setEnabled(True)
            self.update_text.setText("The update could not be downloaded: %s" % error)
            return
        self.update_text.setText("Installing T-Play %s. T-Play will restart and keep playing…"
                                 % self.pending_update.version)
        QtWidgets.QApplication.processEvents()
        if not zones.claim_update():
            # Another zone on this computer is installing this update; it will restart this window too.
            self.update_text.setText("Another T-Play zone on this computer is installing T-Play %s."
                                     % self.pending_update.version)
            return
        try:
            self.save_queue()
            self.backup_all("before-update")
            zones.prepare_update(self.zone)   # close the other zones; they start again afterwards
            updater.install(path, relaunch=True, log_folder=zones.base_dir())
        except Exception as error:
            try:
                os.remove(os.path.join(zones.base_dir(), zones.UPDATE_LOCK))
            except OSError:
                pass
            self.updating = False
            self.update_action.setEnabled(True)
            if isinstance(error, updater.NeedsAdministrator):
                self.update_needs_admin(self.pending_update, error)
                return
            self.update_text.setText("The update could not be installed: %s" % error)
            return
        self.quit()

    def closeEvent(self, event):
        if self.emergency.active() and not self.quitting and not getattr(QtGui.QGuiApplication.instance(), "isSavingSession", lambda: False)():
            event.ignore()                        # not while an emergency message is on (the OS can still force it)
            return
        if self.tray and not self.quitting:
            # Closing the window keeps the music playing; Quit is in the tray menu.
            self.save_queue()
            self.hide()
            event.ignore()
            return
        self.save_queue()
        if hasattr(self, "talio"):
            self.talio.goodbye()
        if self.control:
            self.control.close()
            self.control = None
        self.emergency.inputs.close()
        if self.tray:
            self.tray.hide()
        self.player.stop()
        if self.smooth_server is not None:
            self.smooth_server.close()
            self.smooth_server = None
        self.awake.set(False)
        if self.widget:
            self.widget.close()
        super().closeEvent(event)


class MiniWidget(QtWidgets.QWidget):
    """Small always-on-top player card for the desktop. Drag it anywhere."""

    def __init__(self, main):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.main = main
        self.drag_from = None
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFont(app_font())
        self.setStyleSheet(style_sheet() + "QWidget#card { background: #232326; border: 1px solid #3a3a3d; "
                                           "border-radius: 20px; }")
        self.setFixedSize(360, 200)
        self.art = ArtTile(60, 12)
        self.title = label("")
        self.title.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.artist = label("", "muted")
        self.artist.setStyleSheet("font-size: 12px;")
        self.status = label("", "soft")
        self.status.setStyleSheet("font-size: 11px; font-weight: 600;")
        for text in (self.title, self.artist):
            text.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.bar = SeekBar(knob=False)
        self.bar.setSeekable(False)
        self.bar.setFixedHeight(8)
        prev = icon_button("previous", "Previous track")
        prev.clicked.connect(main.previous_track)
        self.play = play_button(44)
        self.play.clicked.connect(main.toggle_play)
        nxt = icon_button("next", "Next track")
        nxt.clicked.connect(lambda: main.next_track(auto=False))
        show = text_button("Open T-Play", name="link")
        show.clicked.connect(self.open_main)
        card = QtWidgets.QWidget()
        card.setObjectName("card")
        card.setLayout(vbox(hbox(self.art, vbox(self.title, self.artist, self.status, spacing=3), spacing=12),
                            self.bar, hbox(prev, self.play, nxt, None, show, spacing=4),
                            spacing=12, margins=(16, 16, 16, 16)))
        self.setLayout(vbox(card))

    def show_track(self, title, artist, playing):
        self.title.setText(title)
        self.artist.setText(artist)
        set_play_state(self.play, playing)
        self.status.setText(("Playing" if playing else "Paused") +
                            (" · saved offline" if self.main.settings["offline"] else ""))

    def show_progress(self, played, buffered):
        self.bar.setValue(played)
        self.bar.setBuffer(buffered)

    def open_main(self):
        self.main.show_window()

    def mousePressEvent(self, event):
        self.drag_from = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self.drag_from is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_from)

    def mouseReleaseEvent(self, _event):
        self.drag_from = None


class NetworkStreamDialog(QtWidgets.QDialog):
    """Open a UDP or RTP stream (unicast or multicast), as in VLC, or paste any stream link."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Network stream")
        self.setStyleSheet(style_sheet() + "QRadioButton { background: transparent; spacing: 10px; min-height: 36px; }"
                           "QRadioButton::indicator { width: 16px; height: 16px; border-radius: 9px;"
                           " border: 1px solid #6e6e73; background: #1c1c1e; }"
                           "QRadioButton::indicator:checked { border: 1px solid %s; background: qradialgradient("
                           "cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 #ffffff, stop:0.32 #ffffff,"
                           " stop:0.38 %s, stop:1 %s); }" % (ACCENT, ACCENT, ACCENT))
        self.setFont(app_font())
        self.setMinimumWidth(640)

        self.udp = QtWidgets.QRadioButton("UDP")
        self.rtp = QtWidgets.QRadioButton("RTP")
        self.udp.setChecked(True)
        self.unicast = QtWidgets.QRadioButton("Unicast")
        self.multicast = QtWidgets.QRadioButton("Multicast")
        self.unicast.setChecked(True)
        protocol, mode = QtWidgets.QButtonGroup(self), QtWidgets.QButtonGroup(self)
        for group, buttons in ((protocol, (self.udp, self.rtp)), (mode, (self.unicast, self.multicast))):
            for button in buttons:
                group.addButton(button)
                button.toggled.connect(self.update_form)
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(1234)
        self.port.setAccessibleName("Port")
        self.address = QtWidgets.QLineEdit()
        self.address.setPlaceholderText("e.g. 239.1.1.1")
        self.address.setAccessibleName("Multicast IP address")
        for field in (self.port, self.address):
            field.setMinimumWidth(160)
        self.port.valueChanged.connect(self.update_form)
        self.address.textChanged.connect(self.update_form)
        self.address_label = label("IP Address")

        form = QtWidgets.QGridLayout()
        form.setHorizontalSpacing(32)
        form.setVerticalSpacing(4)
        for column, text in enumerate(("PROTOCOL", "MODE", "ADDRESS")):
            form.addWidget(label(text, "section"), 0, column if column < 2 else 2, 1, 1 if column < 2 else 2)
        form.addWidget(self.udp, 1, 0)
        form.addWidget(self.rtp, 2, 0)
        form.addWidget(self.unicast, 1, 1)
        form.addWidget(self.multicast, 2, 1)
        form.addWidget(label("Port"), 1, 2, Qt.AlignRight)
        form.addWidget(self.port, 1, 3)
        form.addWidget(self.address_label, 2, 2, Qt.AlignRight)
        form.addWidget(self.address, 2, 3)

        self.preview = label("", "soft")
        self.preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.problem = label("", "muted")
        self.other = QtWidgets.QLineEdit()
        self.other.setPlaceholderText("Or paste any stream link: http://, https://, rtsp://, udp://, rtp://, srt://")
        self.other.setAccessibleName("Stream link")
        self.other.textChanged.connect(self.update_form)

        cancel = text_button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok = text_button("Add and play", primary=True)
        self.ok.clicked.connect(self.accept)
        self.ok.setDefault(True)
        self.setLayout(vbox(label("Receive a UDP or RTP stream", "appname"), form,
                            hbox(label("Link:", "muted"), self.preview, None), self.problem,
                            self.other, hbox(None, cancel, self.ok), spacing=14, margins=(24, 24, 24, 24)))
        self.update_form()

    def link(self):
        other = self.other.text().strip()
        if other:
            return other
        if self.multicast.isChecked() and not self._multicast_ok():
            return ""
        return network_link("RTP" if self.rtp.isChecked() else "UDP", self.multicast.isChecked(),
                            self.port.value(), self.address.text())

    def _multicast_ok(self):
        import ipaddress
        try:
            return ipaddress.ip_address(self.address.text().strip()).is_multicast
        except ValueError:
            return False

    def update_form(self, *_args):
        multicast = self.multicast.isChecked()
        self.address.setEnabled(multicast)
        self.address_label.setEnabled(multicast)
        problem = ""
        if not self.other.text().strip() and multicast and not self._multicast_ok():
            problem = "Enter a multicast address from 224.0.0.0 to 239.255.255.255."
        self.problem.setText(problem)
        self.preview.setText(self.link() or "—")
        self.ok.setEnabled(bool(self.link()))


class AboutDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About T-Play")
        self.setStyleSheet(style_sheet())
        self.setFont(app_font())
        self.resize(520, 660)
        self.setMinimumSize(420, 420)
        logo = QtWidgets.QLabel()
        logo.setPixmap(app_icon().pixmap(72, 72))
        name = label("T-Play")
        name.setStyleSheet("font-size: 28px; font-weight: 700;")
        version = label("Version %s" % __version__, "muted")
        suite = label(SUITE)
        suite.setStyleSheet("color: %s; font-size: 13px; font-weight: 600;" % ACCENT)
        made_by = label("CREATED BY", "section")
        author = label(AUTHOR)
        author.setStyleSheet("font-size: 18px; font-weight: 600;")
        copyright_line = label("© 2026 %s. All rights reserved." % AUTHOR.split("(")[-1].rstrip(")"), "muted")
        copyright_line.setStyleSheet("font-size: 12px;")
        contact = label('Contact: <a href="mailto:%s" style="color: %s; text-decoration: none;">%s</a>'
                        % (CONTACT, ACCENT, CONTACT))
        contact.setTextFormat(Qt.RichText)
        contact.setOpenExternalLinks(True)
        contact.setAccessibleName("Contact %s" % CONTACT)
        # The T-Play licence on this computer (Talio Licensing Portal), and a way to load the licence file.
        from . import talio_licence
        runner = getattr(parent, "licence", None)
        state = runner.status() if runner else talio_licence.current("tplay")
        licence = label(state.get("message") or LICENCE, "soft", word_wrap=True)
        licence.setObjectName("licenceState")
        licence.setAlignment(Qt.AlignHCenter)
        licence.setStyleSheet("font-size: 13px;")
        load = text_button("Load licence file…")
        load.setObjectName("loadLicence")
        load.setAccessibleName("Load the T-Play licence file")

        def load_file():
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Choose the T-Play licence file", "", "Talio licence (*.lic *.json *.txt)")
            if not path:
                return
            try:
                with open(path, encoding="utf-8") as h:
                    text = h.read(8000)
            except OSError:
                text = ""
            done = talio_licence.save_licence("tplay", text)
            if done.get("saved"):
                if runner:
                    runner.recheck()
                licence.setText(done["message"])
                QtWidgets.QMessageBox.information(self, "T-Play licence", "Licence loaded.\n\n" + done["message"])
            else:
                QtWidgets.QMessageBox.warning(self, "T-Play licence", "That file was not loaded.\n\n" + done["message"])
        load.clicked.connect(load_file)
        disclaimer_title = label("DISCLAIMER", "section")
        disclaimer_text = label(DISCLAIMER, "muted", word_wrap=True)
        disclaimer_text.setStyleSheet("font-size: 12px; line-height: 140%;")
        disclaimer = frame("panel", vbox(disclaimer_title, disclaimer_text, spacing=6, margins=(14, 12, 14, 12)))
        close = text_button("Close", primary=True)
        close.clicked.connect(self.accept)
        check = text_button("Check for updates")
        check.clicked.connect(lambda: (self.accept(), parent.check_for_updates(manual=True)))
        check.setVisible(hasattr(parent, "check_for_updates"))
        buttons = hbox(check, close, spacing=10)
        items = vbox(None, logo, name, version, suite, made_by, author, copyright_line, contact, licence, load, disclaimer,
                     buttons, None,
                     spacing=12, margins=(24, 24, 24, 24))
        for widget in (logo, name, version, suite, made_by, author, copyright_line, contact):
            items.setAlignment(widget, Qt.AlignHCenter)
        items.setAlignment(buttons, Qt.AlignHCenter)
        items.setAlignment(load, Qt.AlignHCenter)
        items.insertSpacing(6, -8)
        body = QtWidgets.QWidget()
        body.setObjectName("transparent")
        body.setLayout(items)
        scroll = QtWidgets.QScrollArea()             # scrolls on a short screen instead of squeezing
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLayout(vbox(scroll, margins=(0, 0, 0, 0)))


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Settings")
        self.setStyleSheet(style_sheet() + "QFrame#row { border-bottom: 1px solid #2a2a2d; }")
        self.setFont(app_font())
        self.setMinimumWidth(640)

        self.login = QtWidgets.QCheckBox()
        self.login.setChecked(settings["start_at_login"])
        self.autoplay = QtWidgets.QCheckBox()
        self.autoplay.setChecked(settings["autoplay_on_start"])
        before_login = QtWidgets.QCheckBox()
        before_login.setEnabled(False)
        before_login.setToolTip("Windows and macOS give apps no sound before someone logs in. "
                                "Use automatic login with “Open T-Play when I log in” instead.")
        self.offline = QtWidgets.QCheckBox()
        self.offline.setChecked(settings["offline"])
        self.cache_gb = QtWidgets.QComboBox()
        sizes = sorted({1, 5, 10, 20, 50, 100, settings["cache_limit_gb"]})
        for size in sizes:
            self.cache_gb.addItem("%d GB" % size, size)
        self.cache_gb.setCurrentIndex(sizes.index(settings["cache_limit_gb"]))
        self.cache_gb.setMinimumWidth(140)
        self.ahead = QtWidgets.QSpinBox()
        self.ahead.setRange(1, 20)
        self.ahead.setValue(settings["download_ahead"])
        self.ahead.setMinimumWidth(140)
        self.fallback = QtWidgets.QLineEdit(settings["fallback_folder"])
        self.fallback.setPlaceholderText("No folder chosen")
        self.fallback.setMinimumWidth(200)
        browse = text_button("Browse")
        browse.clicked.connect(self.browse)
        self.repeat = QtWidgets.QCheckBox()
        self.repeat.setChecked(settings["repeat"])
        self.shuffle = QtWidgets.QCheckBox()
        self.shuffle.setChecked(settings["shuffle"])
        self.level = QtWidgets.QCheckBox()
        self.level.setChecked(settings["level_loudness"])
        self.max_volume = QtWidgets.QSpinBox()
        self.max_volume.setRange(10, 100)
        self.max_volume.setSuffix(" %")
        self.max_volume.setValue(settings["max_volume"])
        self.max_volume.setFixedWidth(90)
        self.crossfade = QtWidgets.QSpinBox()
        self.crossfade.setRange(0, 12)
        self.crossfade.setSuffix(" s")
        self.crossfade.setSpecialValueText("Off")
        self.crossfade.setValue(settings["crossfade_s"])
        self.crossfade.setFixedWidth(90)
        self.log_on = QtWidgets.QCheckBox()
        self.log_on.setChecked(settings["play_log"])
        open_log = text_button("Open play log")
        open_log.setToolTip("The folder with one CSV file per month (opens in Excel or Google Sheets)")
        open_log.clicked.connect(self.open_play_log)
        self.auto_update = QtWidgets.QCheckBox()
        self.auto_update.setChecked(settings["auto_update"])
        self.zone = settings["zone_name"]
        self.control_on = QtWidgets.QCheckBox()
        self.control_on.setChecked(settings["control_on"])
        self.control_bind = QtWidgets.QLineEdit(settings["control_bind"])
        self.control_bind.setPlaceholderText("All network cards")
        self.control_bind.setMaximumWidth(260)
        self.allow_private = QtWidgets.QCheckBox()
        self.allow_private.setChecked(settings["allow_private_streams"])
        from . import business
        self.business_text = label("", "soft", word_wrap=True)
        change_business = text_button("Change…")
        change_business.clicked.connect(self.change_business)
        self.show_business()
        self.talio_on = QtWidgets.QCheckBox()
        self.talio_on.setChecked(settings["talio_on"])
        self.talio_url = QtWidgets.QLineEdit(settings["talio_url"])
        self.talio_url.setMaximumWidth(320)
        self.talio_token = QtWidgets.QLineEdit(settings["talio_token"])
        self.talio_token.setEchoMode(QtWidgets.QLineEdit.Password)
        self.talio_token.setPlaceholderText("Made by T-Play when it joins")
        self.talio_token.setMaximumWidth(320)
        self.talio_code = QtWidgets.QLineEdit(settings["talio_join_code"])
        self.talio_code.setPlaceholderText("e.g. K7QF-2M9X")
        self.talio_code.setMaximumWidth(200)
        self.talio_code.setAccessibleName("Join code from Talio")
        connection = getattr(parent, "talio", None)
        self.talio_state = label(connection.describe() if connection else "Off", "soft", word_wrap=True)
        talio_now = text_button("Connect now")
        talio_now.clicked.connect(self.talio_connect_now)
        self.talio_join_again = text_button("Join again")
        self.talio_join_again.setToolTip("Make a new device key and join Talio again, for example after the player "
                                         "was refused or deleted in Talio.")
        self.talio_join_again.clicked.connect(self.talio_join_again_clicked)
        self.talio_manual_until = 0.0   # the text of the last "Connect now" stays a little while
        self.talio_join_again.setVisible(bool(connection) and connection.error_kind == "refused")
        self.talio_refresh = QtCore.QTimer(self)
        self.talio_refresh.timeout.connect(self.refresh_talio_state)
        self.talio_refresh.start(2000)
        self.finished.connect(self.talio_refresh.stop)
        self.network_key = QtWidgets.QLineEdit(settings["network_key"])
        self.network_key.setPlaceholderText("Same key on every T-Play computer")
        self.network_key.setMaximumWidth(260)
        new_key = text_button("New key")
        new_key.setToolTip("Make a new random key. Then type the same key on your other T-Play computers.")
        new_key.clicked.connect(self.make_key)
        self.zone_alerts = QtWidgets.QCheckBox()
        self.zone_alerts.setChecked(settings["zone_alerts"])
        self.email_on = QtWidgets.QCheckBox()
        self.email_on.setChecked(settings["email_on"])
        self.email_to = QtWidgets.QLineEdit(settings["email_to"])
        self.email_to.setPlaceholderText("you@example.com")
        from .mailer import PROVIDERS
        self.email_provider = QtWidgets.QComboBox()
        for key, preset in PROVIDERS.items():
            self.email_provider.addItem(preset[0], key)
        self.email_provider.setCurrentIndex(max(0, self.email_provider.findData(settings["email_provider"])))
        self.email_provider.activated.connect(lambda _i: self.use_provider(self.email_provider.currentData()))
        self.smtp_user = QtWidgets.QLineEdit(settings["smtp_user"])
        self.smtp_user.setPlaceholderText("alerts.account@gmail.com")
        self.smtp_from = QtWidgets.QLineEdit(settings["smtp_from"])
        self.smtp_from.setPlaceholderText("Same as the user name")
        self.smtp_password = QtWidgets.QLineEdit(settings["smtp_password"])
        self.smtp_password.setEchoMode(QtWidgets.QLineEdit.Password)
        self.password_hint = label("", "muted", word_wrap=True)
        self.smtp_host = QtWidgets.QLineEdit(settings["smtp_host"])
        self.smtp_port = QtWidgets.QSpinBox()
        self.smtp_port.setRange(1, 65535)
        self.smtp_port.setValue(settings["smtp_port"])
        self.smtp_port.setFixedWidth(80)
        self.smtp_security = QtWidgets.QComboBox()
        for text, value in (("STARTTLS (port 587)", "starttls"), ("SSL (port 465)", "ssl"),
                            ("None (inside your network only)", "none")):
            self.smtp_security.addItem(text, value)
        self.smtp_security.setCurrentIndex(max(0, self.smtp_security.findData(settings["smtp_security"])))
        self.smtp_security.activated.connect(
            lambda _i: self.smtp_port.setValue({"starttls": 587, "ssl": 465, "none": 25}[self.smtp_security.currentData()]))
        for field in (self.email_to, self.smtp_user, self.smtp_from, self.smtp_password, self.smtp_host):
            field.setMaximumWidth(260)
        from . import noise
        self.noise_on = QtWidgets.QCheckBox()
        self.noise_on.setChecked(settings["noise_on"])
        self.noise_device = QtWidgets.QComboBox()
        self.noise_device.addItem("Computer's default microphone", "")
        for device_id, name in noise.inputs():
            self.noise_device.addItem(name, device_id)
        self.noise_device.setCurrentIndex(max(0, self.noise_device.findData(settings["noise_device"])))
        self.noise_device.setMaximumWidth(260)
        self.noise_range = QtWidgets.QSpinBox()
        self.noise_range.setRange(3, 40)
        self.noise_range.setSuffix(" points")
        self.noise_range.setValue(settings["noise_range"])
        self.noise_range.setFixedWidth(110)
        self.backup_on = QtWidgets.QCheckBox()
        self.backup_on.setChecked(settings["stream_backup_on"])
        self.backup_hours = QtWidgets.QSpinBox()
        self.backup_hours.setRange(60, 1440)
        self.backup_hours.setSingleStep(10)
        self.backup_hours.setSuffix(" minutes")
        self.backup_hours.setValue(settings["stream_backup_minutes"])
        self.backup_hours.setFixedWidth(130)
        self.quality = QtWidgets.QComboBox()
        for key, text in (("best", "Best: the stream's own link"), ("auto", "Auto: low-data link when the internet keeps dropping"),
                          ("low", "Save data: always the low-data link")):
            self.quality.addItem(text, key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(settings["stream_quality"])))
        self.low_links = {}
        streams = parent.live_streams() if parent is not None and hasattr(parent, "live_streams") else []
        for url, name in streams:
            field = QtWidgets.QLineEdit((settings["stream_low_links"] or {}).get(url, ""))
            field.setPlaceholderText("Low-data link of %s (optional), e.g. its 64 kbit/s link" % name)
            field.setAccessibleName("Low-data link of %s" % name)
            self.low_links[url] = field
        self.delay_on = QtWidgets.QCheckBox()
        self.delay_on.setChecked(settings["stream_delay_on"])
        self.delay_minutes = QtWidgets.QSpinBox()
        self.delay_minutes.setRange(2, 120)
        self.delay_minutes.setSuffix(" minutes behind")
        self.delay_minutes.setValue(settings["stream_delay_minutes"])
        self.delay_minutes.setFixedWidth(170)
        self.buffer_s = QtWidgets.QComboBox()
        self.buffer_s.setAccessibleName("Smooth live streams")
        for seconds, text in ((0, "Off: play live"), (15, "15 seconds behind live"), (30, "30 seconds behind live"),
                              (60, "1 minute behind live"), (120, "2 minutes behind live")):
            self.buffer_s.addItem(text, seconds)
        if self.buffer_s.findData(settings["stream_buffer_s"]) < 0:
            self.buffer_s.addItem("%d seconds behind live" % settings["stream_buffer_s"], settings["stream_buffer_s"])
        self.buffer_s.setCurrentIndex(self.buffer_s.findData(settings["stream_buffer_s"]))
        self.keep_awake = QtWidgets.QCheckBox()
        self.keep_awake.setChecked(settings["keep_awake"])
        self.remote_on = QtWidgets.QCheckBox()
        self.remote_on.setChecked(settings["remote_on"])
        digits = QtGui.QRegularExpressionValidator(QtCore.QRegularExpression(r"\d{0,8}"))
        self.staff_pin = QtWidgets.QLineEdit(settings["staff_pin"])
        self.manager_pin = QtWidgets.QLineEdit(settings["manager_pin"])
        for field, hint in ((self.staff_pin, "6–8 digits"), (self.manager_pin, "6–8 digits, different")):
            field.setValidator(digits)
            field.setPlaceholderText(hint)
            field.setFixedWidth(160)
        window = parent if hasattr(parent, "remote_link") else None
        link = window.remote_link() if window else ""
        self.remote_link = label(link or "Turn it on, set a PIN and press Done. The link then shows here.",
                                 "soft", word_wrap=True)
        self.remote_link.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.telegram_on = QtWidgets.QCheckBox()
        self.telegram_on.setChecked(settings["telegram_on"])
        self.telegram_token = QtWidgets.QLineEdit(settings["telegram_token"])
        self.telegram_token.setEchoMode(QtWidgets.QLineEdit.Password)
        self.telegram_token.setPlaceholderText("123456:ABC… from @BotFather")
        self.telegram_chat = QtWidgets.QLineEdit(settings["telegram_chat"])
        self.telegram_chat.setPlaceholderText("Chat or group ID, e.g. -1001234567890")
        self.line_on = QtWidgets.QCheckBox()
        self.line_on.setChecked(settings["line_on"])
        self.line_token = QtWidgets.QLineEdit(settings["line_token"])
        self.line_token.setEchoMode(QtWidgets.QLineEdit.Password)
        self.line_token.setPlaceholderText("Channel access token")
        self.line_to = QtWidgets.QLineEdit(settings["line_to"])
        self.line_to.setPlaceholderText("User, group or room ID (U… / C… / R…)")
        for field in (self.telegram_token, self.telegram_chat, self.line_token, self.line_to):
            field.setMaximumWidth(260)
        self.daily_on = QtWidgets.QCheckBox()
        self.daily_on.setChecked(settings["daily_report_on"])
        self.daily_time = QtWidgets.QTimeEdit(QtCore.QTime.fromString(settings["daily_report_time"], "HH:mm"))
        self.daily_time.setDisplayFormat("HH:mm")
        self.daily_time.setFixedWidth(90)
        test_chat = text_button("Send test message")
        test_chat.clicked.connect(self.send_test_chat)
        test_email = text_button("Send test email")
        test_email.clicked.connect(self.send_test_email)
        hint = PROVIDERS.get(settings["email_provider"], PROVIDERS["other"])[6]
        self.smtp_password.setPlaceholderText(hint.split(":")[0])
        self.password_hint.setText(hint + ". Kept only on this computer, never exported.")
        export = text_button("Export settings…")
        export.setToolTip("Save playlists, schedule and settings to a file, to back up or set up another computer")
        export.clicked.connect(self.export_settings)
        import_button = text_button("Import settings…")
        import_button.setToolTip("Load playlists, schedule and settings from an exported file")
        import_button.clicked.connect(self.import_settings)
        restore = text_button("Restore a backup…")
        restore.clicked.connect(self.restore_backup)

        from .player import Player
        self.output = QtWidgets.QComboBox()
        self.output.setAccessibleName("Sound output")
        self.output.setMinimumWidth(220)
        self.output.setMaximumWidth(300)
        self.output.addItem("Computer's default output", "")
        for device_id, name, is_default in Player.outputs():
            self.output.addItem(name + (" (default)" if is_default else ""), device_id)
        saved = settings["audio_output"]
        if saved and self.output.findData(saved) < 0:
            self.output.addItem("%s (not connected)" % (settings["audio_output_name"] or "Saved output"), saved)
        self.output.setCurrentIndex(max(0, self.output.findData(saved)))

        def row(text, *controls, note=""):
            words = label(text, word_wrap=True)
            if not controls[0].isEnabled():
                words.setStyleSheet("color: #6e6e73;")
            if note == "password_hint":      # a note that changes with the chosen mail service
                hint = self.password_hint
            else:
                hint = label(note, "muted", word_wrap=True) if note else None
            if hint:
                hint.setStyleSheet("font-size: 12px;")
            text_part = QtWidgets.QWidget()
            text_part.setObjectName("transparent")
            text_part.setLayout(vbox(words, hint, spacing=2) if hint else vbox(words))
            text_part.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
            text_part.setMinimumWidth(200)
            line = frame("row", hbox(text_part, *controls, spacing=12, margins=(0, 6, 0, 6)))
            line.setMinimumHeight(52)
            words.setBuddy(controls[0])
            return line

        place = business.place(settings["business_type"], capital=True)
        business_box = vbox(label("BUSINESS", "section"),
                            row("Talio Enterprise Suite", self.business_text, change_business,
                                note="Type of business, its name and this %s's name. Zones are grouped by %s in "
                                     "the zone controller." % (place.lower(), place.lower())),
                            spacing=0)
        talio_box = vbox(label("TALIO ENTERPRISE SUITE", "section"),
                         row("Manage this %s from the Talio web app" % ("zone" if settings["zone_name"] else "window"),
                             self.talio_on,
                             note="Talio can then set playlists, play links, the schedule and volume limits, and "
                                  "play, pause or change music from anywhere. Only outgoing connections: no ports "
                                  "to open, no VPN."),
                         row("Join code", self.talio_code,
                             note="From Talio › T-Play › Locations & players. With it this %s joins that location at "
                                  "once, already approved, and takes its business and location names from Talio."
                                  % ("zone" if settings["zone_name"] else "window")),
                         row("Device key", self.talio_token,
                             note="Made by T-Play itself: this zone joins Talio and waits until an administrator "
                                  "approves it (T-Play Controller › Players). Kept on this computer, never exported."),
                         row("Talio address", self.talio_url),
                         row("Status", self.talio_state, talio_now, self.talio_join_again),
                         spacing=0)
        body = vbox(label("STARTUP", "section"),
                    row("Open T-Play when I log in", self.login),
                    row("Start playing when T-Play opens", self.autoplay),
                    row("Keep the computer awake while music plays", self.keep_awake,
                        note="A computer that goes to sleep stops the music and the internet. The screen can still "
                             "turn off."),
                    row("Play in background before login", before_login,
                        note="Not possible: Windows and macOS give apps no sound before login."),
                    spacing=0)
        offline = vbox(label("OFFLINE AND BUFFER", "section"),
                       row("Save songs for offline play", self.offline),
                       row("Cache size limit", self.cache_gb),
                       row("Songs to download ahead", self.ahead),
                       row("Fallback folder when a link fails", self.fallback, browse),
                       spacing=0)
        playback = vbox(label("PLAYBACK", "section"),
                        row("Even out loudness", self.level,
                            note="Loud songs play quieter, so every song sounds about as loud. Songs are measured "
                                 "once, in the background."),
                        row("Volume limit for this %s" % ("zone" if self.zone else "window"), self.max_volume,
                            note="Nobody can turn it up further: not the slider, the widget, phones or remotes."),
                        row("Crossfade between songs", self.crossfade,
                            note="The next song starts while this one fades out. Not for live streams."),
                        row("Keep a play log", self.log_on, open_log,
                            note="What played, where and when: one file per month, for checks and music "
                                 "licence reports."),
                        row("Repeat the queue all day", self.repeat),
                        row("Shuffle", self.shuffle),
                        spacing=0)
        sound = vbox(label("SOUND OUTPUT", "section"),
                     row("Play this %s through" % ("zone" if self.zone else "window"), self.output,
                         note="For separate zones on one computer, give each zone its own output."),
                     spacing=0)
        zone_rows = [row("This window", label(self.zone or "Main window", "soft"))]
        others = ([""] if self.zone else []) + [z for z in zones.list_zones() if z != self.zone]
        for other in others:
            open_button = text_button("Open")
            open_button.clicked.connect(lambda _c=False, z=other: zones.launch(z))
            zone_rows.append(row(other or "Main window", open_button))
        add_zone = text_button("Add zone…")
        add_zone.clicked.connect(self.add_zone)
        zone_rows.append(row("Each zone is its own T-Play window with its own queue, volume and sound output.",
                             add_zone))
        zone_box = vbox(label("ZONES ON THIS COMPUTER", "section"), *zone_rows, spacing=0)
        control = vbox(label("ZONE CONTROL", "section"),
                       row("Allow other T-Play computers to control this one", self.control_on,
                           note="They can see what plays here and change music and volume, with the network key."),
                       row("Network key", self.network_key, new_key,
                           note="Use the same key on every T-Play computer of your business. Keep it private."),
                       row("Listen only on this address", self.control_bind,
                           note="Zone control and the phone remote listen on every network card. To keep them off a "
                                "guest network, type this computer's address on the business network (for example "
                                "192.168.1.20). Leave empty for all. Press Done, then they restart."),
                       row("Let Talio and other controllers start streams from this network", self.allow_private,
                           note="Off: they can only start internet streams. Streams you set up on this computer "
                                "yourself always keep working."),
                       row("Warn me when a zone goes silent", self.zone_alerts,
                           note="On the computer you control zones from: a warning when a zone has been offline, "
                                "reconnecting or silent during its schedule for 3 minutes."),
                       spacing=0)
        email = vbox(label("EMAIL ALERTS", "section"),
                     row("Also email me these warnings", self.email_on,
                         note="And again when the zone plays again. Needs this computer to stay on."),
                     row("Send alerts to", self.email_to, note="Several addresses: separate them with commas."),
                     row("Send with", self.email_provider,
                         note="Talio Enterprise Suite needs only its API token below. Choosing a service fills in "
                              "the server for you."),
                     row("Password or API token", self.smtp_password, note="password_hint"),
                     row("User name", self.smtp_user),
                     row("Alerts come from", self.smtp_from),
                     row("Mail server", self.smtp_host, self.smtp_port),
                     row("Security", self.smtp_security, test_email),
                     spacing=0)
        room = vbox(label("ROOM NOISE", "section"),
                    row("Turn the music up when the room gets loud", self.noise_on,
                        note="A microphone measures how loud the room is (nothing is recorded). When it is busy the "
                             "music goes up a little, then back down. Put the microphone away from the speakers."),
                    row("Microphone", self.noise_device),
                    row("Turn up by at most", self.noise_range, note="Never above the volume limit."),
                    spacing=0)
        stream_backup = vbox(label("SMOOTH LIVE STREAMS", "section"),
                             row("Buffer", self.buffer_s,
                                 note="For an unstable internet. T-Play keeps the last part of the live stream in memory "
                                      "and plays it this far behind live: when the internet drops, the music goes on "
                                      "from memory while T-Play reconnects. Drops shorter than this are never heard. "
                                      "Nothing is saved on the computer. A new stream starts after this many seconds."),
                             label("OFFLINE BACKUP FOR LIVE STREAMS", "section"),
                             row("My licence for this stream allows recording and replaying it: record it, and play "
                                 "the recording when the internet drops", self.backup_on,
                                 note="Goes back to the live stream as soon as the internet returns. The recording is "
                                      "locked to T-Play on this computer: it does not play anywhere else and is never "
                                      "exported. Plain internet-radio links only (not .m3u8 or udp)."),
                             row("Keep the last", self.backup_hours, note="700 minutes is about 11 hours 40 minutes: about 700 MB at 128 kbit/s."),
                             row("Delay mode: play the stream a few minutes behind live, from the recording",
                                 self.delay_on, note="For an unstable internet: drops shorter than the delay are "
                                 "never heard, and longer ones carry on from the recording. Needs the recording on."),
                             row("Play it", self.delay_minutes, note="60 minutes behind: the internet can be down for "
                                 "an hour without a gap. Until that much is recorded, the stream plays live."),
                             label("STREAM QUALITY", "section"),
                             row("Quality", self.quality, note="Many stations offer the same stream at a lower quality "
                                 "(for example 64 instead of 128 kbit/s): it needs less internet and drops less. Paste "
                                 "that link below; use one of the same kind (MP3 or AAC) as the stream's own link."),
                             *[row(name, self.low_links[url]) for url, name in streams],
                             spacing=0)
        phone = vbox(label("PHONE REMOTE", "section"),
                     row("Control this %s from phones" % ("zone" if self.zone else "window"), self.remote_on,
                         note="Staff open a web page on a phone or tablet on the same Wi-Fi network. No app to "
                              "install."),
                     row("Staff PIN", self.staff_pin, note="Play, pause, next song and volume (up to the limit)."),
                     row("Manager PIN", self.manager_pin, note="Also change the music and play announcements."),
                     row("Link to open on the phone", self.remote_link),
                     spacing=0)
        chats = vbox(label("LINE AND TELEGRAM ALERTS", "section"),
                     row("Send warnings to Telegram", self.telegram_on,
                         note="Make a bot with @BotFather, add it to your group, then type its token and the "
                              "group's chat ID."),
                     row("Telegram bot token", self.telegram_token),
                     row("Telegram chat ID", self.telegram_chat),
                     row("Send warnings to LINE", self.line_on,
                         note="Needs a LINE Official Account with the Messaging API: its channel access token, "
                              "and the ID of the user or group to send to."),
                     row("LINE channel access token", self.line_token),
                     row("LINE user or group ID", self.line_to, test_chat),
                     row("Daily status message", self.daily_on, self.daily_time,
                         note="Every day at this time: every zone and what it plays, sent to e-mail, LINE and "
                              "Telegram (whichever are on). Tokens stay on this computer, never exported."),
                     spacing=0)
        backup = vbox(label("BACKUP", "section"),
                      row("Automatic backups", restore,
                          note="T-Play copies its settings every day and before every update, and keeps the "
                               "copies for 30 days."),
                      row("Settings file", export, import_button,
                          note="Playlists, schedule, operating hours, zone control and other settings. Not the sound "
                               "output, which belongs to this computer."),
                      spacing=0)
        updates = vbox(label("UPDATES", "section"),
                       row("Update automatically when a new version is released", self.auto_update,
                           note="T-Play restarts for a few seconds and keeps playing."),
                       spacing=0)
        cancel = text_button("Cancel")
        cancel.clicked.connect(self.reject)
        done = text_button("Done", primary=True)
        done.clicked.connect(self.accept)
        done.setDefault(True)
        # Pages with a menu on the left, each about one thing (owner, 8 Dec 2026: "the app settings are very messy,
        # not organised"). Every setting is still here; Done saves them all, from every page.
        from .emergency_ui import EmergencySettingsPage
        self.emergency_page = EmergencySettingsPage(settings, getattr(parent, "emergency", None))
        pages = [
            ("General", "Business, starting with the computer, updates", [business_box, body, updates]),
            ("Sound", "Output, playback, room noise", [sound, playback, room]),
            ("Streams & offline", "Saving songs, recording streams, delay mode, quality", [offline, stream_backup]),
            ("Zones & remote", "Zones on this computer, control, phone remote, Talio", [zone_box, control, phone, talio_box]),
            ("Alerts", "E-mail, LINE and Telegram", [email, chats]),
            ("Emergency", "Stop the music and show a message on T-Play computers", [self.emergency_page]),
            ("Backups", "Save and restore the settings", [backup]),
        ]
        self.pages = QtWidgets.QStackedWidget()
        self.menu = QtWidgets.QListWidget()
        self.menu.setObjectName("settingsMenu")
        self.menu.setFixedWidth(200)
        self.menu.setAccessibleName("Settings pages")
        self.menu.setStyleSheet("QListWidget#settingsMenu { background: transparent; border: 0; border-right: 1px solid #2a2a2d;"
                                " padding: 16px 8px; outline: 0; }"
                                "QListWidget#settingsMenu::item { padding: 10px 12px; border-radius: 8px; color: #c9c9cf; }"
                                "QListWidget#settingsMenu::item:selected { background: #2f2f34; color: white; }"
                                "QListWidget#settingsMenu::item:hover:!selected { background: #26262a; }")
        for title, about, sections in pages:
            item = QtWidgets.QListWidgetItem(title)
            item.setToolTip(about)
            self.menu.addItem(item)
            page = QtWidgets.QWidget()
            page.setObjectName("transparent")
            heading = label(title, "title")
            heading.setStyleSheet("font-size: 20px; font-weight: 600;")
            page.setLayout(vbox(heading, label(about, "soft"), *sections, None, spacing=20, margins=(28, 24, 28, 8)))
            scroll = QtWidgets.QScrollArea()
            scroll.setWidget(page)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.pages.addWidget(scroll)
        self.menu.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.menu.setCurrentRow(min(max(0, SettingsDialog.last_page), len(pages) - 1))
        self.menu.currentRowChanged.connect(lambda row: setattr(SettingsDialog, "last_page", row))
        footer = frame("footer", hbox(None, cancel, done, margins=(24, 12, 24, 12)))
        self.setLayout(vbox(hbox(self.menu, self.pages, spacing=0), footer, spacing=0))
        self.resize(900, 760)

    last_page = 0                      # the page Settings opens on: the one used last

    def show_page(self, title):
        """Open the page called title (e.g. "Streams & offline")."""
        for row in range(self.menu.count()):
            if self.menu.item(row).text() == title:
                self.menu.setCurrentRow(row)

    def refresh_talio_state(self):
        """The status line follows the connection while this window is open (it was set once, when it opened)."""
        connection = getattr(self.parent(), "talio", None)
        if connection is None:
            return
        if time.time() >= self.talio_manual_until:
            self.talio_state.setText(connection.describe())
        self.talio_join_again.setVisible(connection.error_kind == "refused")

    def talio_join_again_clicked(self):
        connection = getattr(self.parent(), "talio", None)
        if connection is None:
            return
        from .talio import clean_code
        self.settings["talio_join_code"] = clean_code(self.talio_code.text())      # the code typed here, if any
        connection.join_again()
        self.talio_token.setText(self.settings["talio_token"])
        self.talio_manual_until = 0.0
        self.refresh_talio_state()

    def talio_connect_now(self):
        """Try the Talio connection with what is typed now, and show the answer."""
        from . import talio
        from .netcontrol import call_waiting
        self.talio_manual_until = time.time() + 15
        window = self.parent()
        if not self.talio_token.text().strip():
            import secrets
            self.talio_token.setText("tp_" + secrets.token_urlsafe(32))
        info = talio.device_info(self.settings, self.zone)
        code = talio.clean_code(self.talio_code.text())
        if code:
            info["join_code"] = code
        else:
            info.pop("join_code", None)
        body = {"device": info, "test": True,
                "status": window.control_status() if hasattr(window, "control_status") else {}, "results": [],
                "alerts": [], "config_version": ""}
        url, token = self.talio_url.text().strip(), self.talio_token.text().strip()
        try:
            answer = call_waiting(lambda: talio.sync(url, token, body), timeout=30)
            place = answer.get("place") or {}
            self.talio_state.setText("Joined: waiting for approval in Talio (T-Play Controller › Locations & players). "
                                     "Press Done." if answer.get("pending") else
                                     "Connected to %s. Press Done to keep the connection on." % " · ".join(
                                         x for x in (place.get("business"), place.get("location")) if x)
                                     if (place.get("business") or place.get("location")) else
                                     "Connected. Press Done to keep the connection on.")
        except Exception as error:
            self.talio_state.setText(str(error))

    def open_play_log(self):
        from . import playlog
        folder = playlog.folder(self.settings.directory)
        os.makedirs(folder, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

    def show_business(self):
        from . import business
        s = self.settings
        if not s["business_type"]:
            self.business_text.setText("Not set up yet")
            return
        parts = [business.name(s["business_type"]), s["business_name"], s["outlet_name"]]
        self.business_text.setText(" · ".join(p for p in parts if p))

    def change_business(self):
        from .setup_ui import BusinessSetupDialog
        if BusinessSetupDialog(self.settings, self, first=False).exec() == QtWidgets.QDialog.Accepted:
            self.show_business()

    def restore_backup(self):
        from . import backup
        copies = backup.listing(self.settings.directory)
        if not copies:
            QtWidgets.QMessageBox.information(self, APP_NAME, "There are no backups yet. T-Play makes the first one "
                                              "a few seconds after it starts, then one every day.")
            return
        names = [backup.describe(when, reason) for _p, when, reason in copies]
        choice, ok = QtWidgets.QInputDialog.getItem(self, "Restore a backup", "Go back to the settings, playlists "
                                                    "and schedule from:", names, 0, False)
        if not ok or choice not in names:
            return
        path = copies[names.index(choice)][0]
        try:
            data = backup.read(path)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, APP_NAME, str(error))
            return
        self.settings.save()
        backup.make(self.settings.directory, "before-restore")     # so a restore can be undone too
        keep = ("audio_output", "audio_output_name", "zone_name")  # this computer's own
        self.imported = bool(self.settings.update({k: v for k, v in data.items() if k not in keep}))
        self.settings.save()
        QtWidgets.QDialog.accept(self)

    def chat_values(self):
        return {"telegram_on": self.telegram_on.isChecked(), "telegram_token": self.telegram_token.text().strip(),
                "telegram_chat": self.telegram_chat.text().strip(), "line_on": self.line_on.isChecked(),
                "line_token": self.line_token.text().strip(), "line_to": self.line_to.text().strip(),
                "daily_report_on": self.daily_on.isChecked(),
                "daily_report_time": self.daily_time.time().toString("HH:mm")}

    def send_test_chat(self):
        from . import notify
        from .netcontrol import call_waiting
        values = dict(self.settings.data, **self.chat_values())
        values.update(telegram_on=bool(values["telegram_token"]), line_on=bool(values["line_token"]))
        if not notify.channels(values):
            QtWidgets.QMessageBox.information(self, APP_NAME, "Fill in Telegram or LINE first.")
            return
        failed = call_waiting(lambda: notify.send(values, "T-Play test message",
                                                  "Warnings from T-Play will arrive here.", include_email=False),
                              timeout=40)
        sent = [c for c in notify.channels(values) if c not in [name for name, _e in failed]]
        text = ("Sent to %s." % " and ".join(sent)) if sent else ""
        if failed:
            text += "\n\nNot sent:\n" + "\n".join("%s: %s" % pair for pair in failed)
        (QtWidgets.QMessageBox.warning if failed else QtWidgets.QMessageBox.information)(self, APP_NAME, text.strip())

    def email_values(self):
        return {"email_to": self.email_to.text().strip(), "smtp_user": self.smtp_user.text().strip(),
                "email_provider": self.email_provider.currentData(), "smtp_from": self.smtp_from.text().strip(),
                "smtp_password": self.smtp_password.text(), "smtp_host": self.smtp_host.text().strip(),
                "smtp_port": self.smtp_port.value(), "smtp_security": self.smtp_security.currentData()}

    def use_provider(self, key):
        """Fill in the server settings of a ready-made mail service."""
        from .mailer import PROVIDERS
        _name, host, port, security, user, sent_from, hint = PROVIDERS[key]
        if key != "other":
            self.smtp_host.setText(host)
            self.smtp_port.setValue(port)
            self.smtp_security.setCurrentIndex(max(0, self.smtp_security.findData(security)))
            self.smtp_user.setText(user)
            self.smtp_from.setText(sent_from)
        self.smtp_password.setPlaceholderText(hint.split(":")[0])
        self.password_hint.setText(hint + ". Kept only on this computer, never exported.")

    def send_test_email(self):
        from . import mailer
        from .netcontrol import call_waiting
        values = self.email_values()
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            call_waiting(lambda: mailer.send(values, "T-Play test email",
                                             "Email alerts from T-Play work. You will get an email when a zone "
                                             "goes silent or offline, and when it plays again."), timeout=30)
        except Exception as error:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(self, APP_NAME, "The test email was not sent.\n\n%s" % error)
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        QtWidgets.QMessageBox.information(self, APP_NAME, "Test email sent to %s. Check the inbox (and the spam "
                                          "folder)." % values["email_to"])

    def export_settings(self):
        import json
        name = "T-Play settings%s.json" % (" - " + self.zone if self.zone else "")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export settings",
                                                        os.path.join(os.path.expanduser("~"), name),
                                                        "T-Play settings (*.json)")
        if not path:
            return
        data = dict(self.settings.export_data(), tplay_settings=1, version=__version__)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not save the file: %s" % error)
            return
        QtWidgets.QMessageBox.information(self, APP_NAME, "Settings saved to %s.\n\nThe file holds your network "
                                          "key (not the PINs, passwords or tokens): keep it private." % path)

    def import_settings(self):
        import json
        from . import backup
        from .settings import NEVER_IMPORTED, NOT_EXPORTED, accepts
        from .sources import SourcePolicy
        from .talio import clean_config_report, secure
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Import settings", os.path.expanduser("~"),
                                                        "T-Play settings (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or data.get("tplay_settings") != 1:
                raise ValueError("This is not a T-Play settings file.")
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not read the file: %s" % error)
            return
        if QtWidgets.QMessageBox.question(
                self, APP_NAME, "Replace this computer's playlists, schedule and settings with the ones in the "
                "file?") != QtWidgets.QMessageBox.Yes:
            return
        # What decides who may control this computer or where it reports to is asked about separately.
        guarded = {k: v for k, v in data.items() if k in NEVER_IMPORTED and accepts(k, v) and v != self.settings[k]}
        if "talio_url" in guarded:
            guarded["talio_url"] = secure(guarded["talio_url"])
        use_guarded = False
        if guarded:
            names = {"talio_url": "the Talio address (%s)" % guarded.get("talio_url", ""), "talio_on": "Talio on or off",
                     "control_on": "zone control", "control_bind": "the network card for zone control",
                     "network_key": "the network key", "remote_on": "the phone remote",
                     "staff_pin": "the staff PIN", "manager_pin": "the manager PIN",
                     "allow_private_streams": "streams from this network",
                     "start_at_login": "starting with the computer", "emergency_on": "receiving emergency messages",
                     "emergency_pin": "the emergency PIN", "emergency_inputs": "emergency inputs (relays, network)",
                     "emergency_trigger_keys": "emergency input keys", "emergency_udp_port": "the emergency UDP port",
                     "remote_staff_emergency": "emergency messages from the staff PIN",
                     "emergency_send_pin": "the PIN before sending an emergency message"}
            lines = [names.get(k, "the mail server settings") for k in guarded]
            use_guarded = QtWidgets.QMessageBox.question(
                self, APP_NAME, "The file also changes what can control this computer or where it reports to:\n\n"
                "• %s\n\nChange these too? Say No unless you made this file yourself." % "\n• ".join(
                    dict.fromkeys(lines)), QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes
        self.settings.save()
        backup.make(self.settings.directory, "before-import")
        values, refused = clean_config_report({k: v for k, v in data.items()
                                               if k not in NOT_EXPORTED and k not in NEVER_IMPORTED},
                                              SourcePolicy.for_import())
        if isinstance(values.get("queue"), list):
            values["queue"] = [t for t in values["queue"] if isinstance(t, dict) and t.get("source")]
        taken = self.settings.update(values)
        if use_guarded:
            old_url = self.settings["talio_url"]
            taken += self.settings.update(guarded)
            if self.settings["talio_url"] != old_url:        # the old device key is not sent to another address
                self.settings["talio_token"] = self.settings["talio_join_code"] = ""
                self.settings["talio_config_version"] = ""
        self.settings.save()
        self.imported = bool(taken)
        if refused:
            QtWidgets.QMessageBox.information(
                self, APP_NAME, "%d item(s) in the file were left out because they point at network shares, "
                "this computer's own network or links T-Play does not play: %s" % (len(refused), "; ".join(refused[:3])))
        QtWidgets.QDialog.accept(self)      # close without saving the form over the imported values

    def make_key(self):
        from .netcontrol import new_key
        self.network_key.setText(new_key())

    def add_zone(self):
        from . import business
        ideas = [z for z in business.zone_ideas(self.settings["business_type"]) if z not in zones.list_zones()]
        name, ok = QtWidgets.QInputDialog.getItem(self, "Add zone", "Zone name (choose one or type your own):",
                                                  ideas or [""], 0, True)
        name = zones.safe_name(name)
        same = zones.existing_zone(name) if ok and name else ""
        if same and same != name:
            QtWidgets.QMessageBox.information(
                self, APP_NAME, "There is already a zone called “%s”. Zone names are the same when only the letters "
                                "differ in upper or lower case, so that zone opens instead." % same)
            name = same
        if ok and name:
            zones.launch(name)
            QtWidgets.QMessageBox.information(
                self, APP_NAME, "The “%s” zone opens in its own T-Play window. In its Settings, choose the sound "
                                "output wired to that zone, and turn on “Open T-Play when I log in”." % name)

    def browse(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Fallback folder")
        if folder:
            self.fallback.setText(folder)

    def accept(self):
        s = self.settings
        staff, manager = self.staff_pin.text().strip(), self.manager_pin.text().strip()
        if self.remote_on.isChecked():
            problem = ""
            if not (staff or manager):
                problem = "Set a staff PIN or a manager PIN for the phone remote."
            elif any(pin and len(pin) < 6 for pin in (staff, manager)):
                problem = "PINs need at least 6 digits (a 4-digit PIN can be guessed on a busy network)."
            elif staff and staff == manager:
                problem = "The staff and manager PINs must be different."
            if problem:
                QtWidgets.QMessageBox.warning(self, APP_NAME, problem)
                return
        epin = self.emergency_page.pin.text().strip()
        if epin and epin in (staff, manager):
            self.show_page("Emergency")
            QtWidgets.QMessageBox.warning(self, APP_NAME, "The emergency PIN must be different from the staff and manager PINs.")
            return
        s["staff_pin"], s["manager_pin"] = staff, manager         # (apply() below compares the emergency PIN with them)
        problem = self.emergency_page.apply()
        if problem:
            self.show_page("Emergency")
            QtWidgets.QMessageBox.warning(self, APP_NAME, problem)
            return
        s["remote_on"] = self.remote_on.isChecked()
        s["noise_on"], s["noise_range"] = self.noise_on.isChecked(), self.noise_range.value()
        s["stream_backup_on"], s["stream_backup_minutes"] = self.backup_on.isChecked(), self.backup_hours.value()
        s["stream_delay_on"], s["stream_delay_minutes"] = self.delay_on.isChecked(), self.delay_minutes.value()
        s["stream_buffer_s"] = self.buffer_s.currentData()
        s["keep_awake"] = self.keep_awake.isChecked()
        if not s["keep_awake"] and hasattr(self.parent(), "awake"):
            self.parent().awake.set(False)
        s["stream_quality"] = self.quality.currentData()
        links = dict(s["stream_low_links"] or {})
        for url, field in self.low_links.items():
            text = field.text().strip()
            if text.startswith(("http://", "https://")):
                links[url] = text
            else:
                links.pop(url, None)
        s["stream_low_links"] = links
        s["noise_device"] = self.noise_device.currentData() or ""
        want_login = self.login.isChecked()
        if want_login != s["start_at_login"]:
            try:
                (autostart.enable if want_login else autostart.disable)(zone=self.zone)
                s["start_at_login"] = want_login
            except Exception as error:
                QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not change the login setting: %s" % error)
        s["autoplay_on_start"] = self.autoplay.isChecked()
        s["offline"] = self.offline.isChecked()
        s["cache_limit_gb"] = self.cache_gb.currentData()
        s["download_ahead"] = self.ahead.value()
        s["fallback_folder"] = self.fallback.text().strip()
        s["repeat"] = self.repeat.isChecked()
        s["shuffle"] = self.shuffle.isChecked()
        s["level_loudness"] = self.level.isChecked()
        s["talio_on"] = self.talio_on.isChecked()
        before = (s["talio_token"], s["talio_join_code"], s["talio_url"])
        s["talio_token"] = self.talio_token.text().strip()
        from .talio import clean_code
        s["talio_join_code"] = clean_code(self.talio_code.text())
        s["talio_url"] = self.talio_url.text().strip() or s["talio_url"]
        if before != (s["talio_token"], s["talio_join_code"], s["talio_url"]) and hasattr(self.parent(), "talio"):
            self.parent().talio.reset_errors()      # a fix was typed: try it at once, not after 10 minutes
        s["max_volume"] = self.max_volume.value()
        s["crossfade_s"] = self.crossfade.value()
        s["play_log"] = self.log_on.isChecked()
        s["auto_update"] = self.auto_update.isChecked()
        key = self.network_key.text().strip()
        if self.control_on.isChecked() and not key:
            from .netcontrol import new_key
            key = new_key()
            QtWidgets.QMessageBox.information(self, APP_NAME, "A network key was made for you: %s\n\nType the same "
                                              "key on your other T-Play computers (Settings → Zone control)." % key)
        s["control_on"] = self.control_on.isChecked()
        s["control_bind"] = self.control_bind.text().strip()
        s["allow_private_streams"] = self.allow_private.isChecked()
        s["network_key"] = key
        s["zone_alerts"] = self.zone_alerts.isChecked()
        s.update(self.chat_values())
        s.update(self.email_values())
        s["email_on"] = self.email_on.isChecked()
        s["audio_output"] = self.output.currentData() or ""
        s["audio_output_name"] = self.output.currentText().replace(" (default)", "").replace(
            " (not connected)", "") if s["audio_output"] else ""
        try:
            s.save()
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not save settings: %s" % error)
        super().accept()
