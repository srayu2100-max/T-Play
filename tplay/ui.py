"""T-Play windows: main window, now playing, desktop widget, settings, about."""

import os
import random
import sys
import threading
from dataclasses import asdict

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import APP_NAME, AUTHOR, __version__, autostart, icy
from .cache import Cache, Downloader
from .playlist import Track, is_downloadable, is_url, load_source, scan_folder, title_from

GB = 1024 ** 3
ACCENT = "#ff8a1f"
STYLE = """
QWidget { background: #1c1c1e; color: #f5f5f7; font-size: 14px; }
QPushButton { background: #2a2a2d; border: 1px solid #4a4a4e; border-radius: 8px; padding: 8px 14px; }
QPushButton:hover { background: #3a3a3d; }
QPushButton#primary { background: %(accent)s; color: #1c1c1e; border: 0; font-weight: 600; }
QPushButton#nav { text-align: left; border: 0; background: transparent; }
QPushButton#nav:hover, QPushButton#nav:checked { background: #3a3a3d; }
QLineEdit, QSpinBox, QComboBox { background: #2a2a2d; border: 1px solid #4a4a4e; border-radius: 8px; padding: 8px; }
QTableWidget, QListWidget { background: #1c1c1e; border: 1px solid #3a3a3d; border-radius: 8px; gridline-color: #2a2a2d; }
QTableWidget::item:selected, QListWidget::item:selected { background: #34343a; color: %(accent)s; }
QHeaderView::section { background: #232326; color: #a1a1a6; border: 0; padding: 6px; }
QLabel#muted { color: #a1a1a6; }
QLabel#title { font-size: 28px; font-weight: 700; }
QLabel#banner { background: #5a3a12; color: #ffffff; padding: 8px; border-radius: 8px; }
QFrame#bar, QFrame#side { background: #232326; }
QSlider::groove:horizontal { height: 4px; background: #4a4a4e; border-radius: 2px; }
QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
QSlider::handle:horizontal { background: #ffffff; width: 12px; margin: -4px 0; border-radius: 6px; }
""" % {"accent": ACCENT}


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
    painter.setPen(QtGui.QColor("#1c1c1e"))
    font = painter.font()
    font.setPixelSize(152)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "T")
    painter.end()
    return QtGui.QIcon(pixmap)


class Signals(QtCore.QObject):
    progress = QtCore.Signal(str, int)      # url, percent downloaded
    downloaded = QtCore.Signal(str, bool)   # url, success
    loaded = QtCore.Signal(list, str)       # tracks, error message
    stream_info = QtCore.Signal(str, dict)  # stream link, {station, song}


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, settings, player, autoplay=False):
        super().__init__()
        self.settings = settings
        self.player = player
        self.cache = Cache(settings.cache_dir, settings["cache_limit_gb"] * GB)
        self.signals = Signals()
        self.signals.progress.connect(self.on_progress)
        self.signals.downloaded.connect(self.on_downloaded)
        self.signals.loaded.connect(self.on_loaded)
        self.signals.stream_info.connect(self.on_stream_info)
        self.downloader = Downloader(self.cache, self.signals.progress.emit, self.signals.downloaded.emit)

        self.queue = []
        for item in settings["queue"]:
            if isinstance(item, dict) and isinstance(item.get("source"), str):
                self.queue.append(Track(item["source"], str(item.get("title", "")),
                                        str(item.get("artist", "")), str(item.get("album", ""))))
        self.current = min(max(0, settings["current"]), max(0, len(self.queue) - 1))
        self.progress = {}        # url -> percent, while downloading
        self.failed = set()       # urls whose download failed
        self.active = False       # a track has been handed to the player
        self.errors_in_row = 0
        self.on_fallback = False
        self.seeking = False
        self.widget = None
        self.played_source = ""   # what was handed to the player (file path or link)
        self.artwork = 0          # id of the cover image shown on the Now playing screen
        self.quitting = False
        self.tray = None
        self.now_song = ""        # song a radio stream says is playing
        self.info_source = ""     # stream that now_song belongs to
        self.retry_delay = 3      # seconds before reconnecting a dropped stream; doubles to 60
        self.retry_timer = QtCore.QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.timeout.connect(lambda: self.play_index(self.current))
        self.info_timer = QtCore.QTimer(self)
        self.info_timer.timeout.connect(self.request_stream_info)
        self.info_timer.start(30000)

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1100, 720)
        self.setStyleSheet(STYLE)
        self._build()
        self.player.set_volume(settings["volume"])
        self._build_tray()
        self.refresh()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        if (autoplay or settings["autoplay_on_start"]) and self.queue:
            QtCore.QTimer.singleShot(0, lambda: self.play_index(self.current))

    # ---- layout -----------------------------------------------------------

    def _build(self):
        root = QtWidgets.QWidget()
        self.setCentralWidget(root)
        outer = QtWidgets.QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        if not self.player.available:
            hint = ("On Linux, install your system's libva and PulseAudio packages "
                    "(Ubuntu/Debian: sudo apt install libva2 libva-drm2 libpulse0)." if sys.platform.startswith("linux")
                    else "Reinstall T-Play.")
            banner = QtWidgets.QLabel("T-Play's audio engine could not start, so nothing can play. %s\nDetails: %s"
                                      % (hint, self.player.error or "unknown"))
            banner.setObjectName("banner")
            banner.setWordWrap(True)
            outer.addWidget(banner)

        middle = QtWidgets.QHBoxLayout()
        middle.setSpacing(0)
        outer.addLayout(middle, 1)

        side = QtWidgets.QFrame()
        side.setObjectName("side")
        side.setFixedWidth(210)
        side_box = QtWidgets.QVBoxLayout(side)
        self.nav_songs = self._nav("Songs", lambda: self.show_page(0), checkable=True)
        self.nav_now = self._nav("Now playing", lambda: self.show_page(1), checkable=True)
        for button in (self.nav_songs, self.nav_now,
                       self._nav("Open files…", self.open_files),
                       self._nav("Open folder…", self.open_folder),
                       self._nav("Clear queue", self.clear_queue),
                       self._nav("Desktop widget", self.toggle_widget),
                       self._nav("Settings", self.open_settings),
                       self._nav("About T-Play", self.open_about)):
            side_box.addWidget(button)
        side_box.addStretch(1)
        middle.addWidget(side)

        self.stack = QtWidgets.QStackedWidget()
        middle.addWidget(self.stack, 1)
        self.stack.addWidget(self._songs_page())
        self.stack.addWidget(self._now_page())
        self.show_page(0)

        outer.addWidget(self._transport())

    def _build_tray(self):
        """Menu-bar / system-tray icon, so T-Play keeps playing with its window closed."""
        if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QtWidgets.QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        menu = QtWidgets.QMenu()
        menu.addAction("Play / Pause", self.toggle_play)
        menu.addAction("Next", lambda: self.next_track(auto=False))
        menu.addAction("Previous", self.previous_track)
        menu.addSeparator()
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

    def quit(self):
        self.quitting = True
        self.close()
        QtWidgets.QApplication.quit()

    def _nav(self, text, slot, checkable=False):
        button = QtWidgets.QPushButton(text)
        button.setObjectName("nav")
        button.setCheckable(checkable)
        button.clicked.connect(slot)
        return button

    def _songs_page(self):
        page = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(page)
        box.setContentsMargins(20, 20, 20, 20)
        self.count_label = QtWidgets.QLabel()
        self.count_label.setObjectName("muted")
        box.addWidget(self.count_label)

        row = QtWidgets.QHBoxLayout()
        self.url_edit = QtWidgets.QLineEdit()
        self.url_edit.setPlaceholderText("Song or playlist link (https://… .m3u, .pls, .mp3, stream)")
        self.url_edit.returnPressed.connect(self.add_url)
        add = QtWidgets.QPushButton("Add to queue")
        add.setObjectName("primary")
        add.clicked.connect(self.add_url)
        row.addWidget(self.url_edit, 1)
        row.addWidget(add)
        box.addLayout(row)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["#", "Title", "Artist", "Album", "Offline"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeToContents)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.play_index(r))
        box.addWidget(self.table, 1)
        return page

    def _now_page(self):
        page = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(page)
        box.setContentsMargins(32, 32, 32, 32)
        self.art = QtWidgets.QLabel("No artwork")
        self.art.setFixedSize(220, 220)
        self.art.setAlignment(Qt.AlignCenter)
        self.art.setStyleSheet("background: #2f2f33; border: 1px solid #3a3a3d; border-radius: 12px; color: #a1a1a6;")
        box.addWidget(self.art)
        heading = QtWidgets.QLabel("NOW PLAYING")
        heading.setObjectName("muted")
        self.now_title = QtWidgets.QLabel()
        self.now_title.setObjectName("title")
        self.now_title.setWordWrap(True)
        self.now_artist = QtWidgets.QLabel()
        self.now_artist.setObjectName("muted")
        next_heading = QtWidgets.QLabel("UP NEXT")
        next_heading.setObjectName("muted")
        self.next_list = QtWidgets.QListWidget()
        self.next_list.itemDoubleClicked.connect(lambda item: self.play_index(item.data(Qt.UserRole)))
        for widget in (heading, self.now_title, self.now_artist, next_heading):
            box.addWidget(widget)
        box.addWidget(self.next_list, 1)
        return page

    def _transport(self):
        bar = QtWidgets.QFrame()
        bar.setObjectName("bar")
        grid = QtWidgets.QVBoxLayout(bar)

        seek_row = QtWidgets.QHBoxLayout()
        self.time_label = QtWidgets.QLabel("0:00")
        self.length_label = QtWidgets.QLabel("0:00")
        self.seek = QtWidgets.QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.setAccessibleName("Seek")
        self.seek.sliderPressed.connect(lambda: setattr(self, "seeking", True))
        self.seek.sliderReleased.connect(self.seek_released)
        seek_row.addWidget(self.time_label)
        seek_row.addWidget(self.seek, 1)
        seek_row.addWidget(self.length_label)
        grid.addLayout(seek_row)

        row = QtWidgets.QHBoxLayout()
        self.bar_title = QtWidgets.QLabel("Nothing playing")
        self.bar_title.setMinimumWidth(220)
        row.addWidget(self.bar_title, 1)
        prev = QtWidgets.QPushButton("Previous")
        prev.clicked.connect(self.previous_track)
        self.play_button = QtWidgets.QPushButton("Play")
        self.play_button.setObjectName("primary")
        self.play_button.clicked.connect(self.toggle_play)
        nxt = QtWidgets.QPushButton("Next")
        nxt.clicked.connect(lambda: self.next_track(auto=False))
        for button in (prev, self.play_button, nxt):
            row.addWidget(button)
        self.buffer_label = QtWidgets.QLabel()
        self.buffer_label.setObjectName("muted")
        row.addWidget(self.buffer_label, 1, Qt.AlignRight)
        self.speed = QtWidgets.QComboBox()
        self.speed.setAccessibleName("Playback speed")
        for rate in ("0.5", "0.75", "1.0", "1.25", "1.5", "2.0"):
            self.speed.addItem(rate + "×", float(rate))
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(lambda _i: self.player.set_rate(self.speed.currentData()))
        row.addWidget(self.speed)
        row.addWidget(QtWidgets.QLabel("Volume"))
        self.volume = QtWidgets.QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(110)
        self.volume.setAccessibleName("Volume")
        self.volume.setValue(self.settings["volume"])
        self.volume.valueChanged.connect(self.set_volume)
        row.addWidget(self.volume)
        grid.addLayout(row)
        return bar

    def show_page(self, index):
        self.stack.setCurrentIndex(index)
        self.nav_songs.setChecked(index == 0)
        self.nav_now.setChecked(index == 1)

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
        return "Not saved"

    def ready_offline(self, track):
        return not is_url(track.source) or (is_downloadable(track) and self.cache.has(track.source))

    def upcoming(self):
        """Indexes of the next songs, in play order, after the current one."""
        count = len(self.queue)
        return [(self.current + step) % count for step in range(1, min(count, 6))] if count > 1 else []

    def refresh(self):
        self.table.setRowCount(len(self.queue))
        for row, track in enumerate(self.queue):
            for column, text in enumerate((str(row + 1), track.title, track.artist, track.album,
                                           self.status_for(track))):
                self.table.setItem(row, column, QtWidgets.QTableWidgetItem(text))
        if self.queue:
            self.table.selectRow(self.current)
        self.count_label.setText("%d tracks in queue%s" % (
            len(self.queue), " (fallback folder)" if self.on_fallback else ""))

        track = self.queue[self.current] if self.queue else None
        title = track.title if track else "Nothing playing"
        artist = " — ".join(p for p in (track.artist, track.album) if p) if track else ""
        if track and self.is_live(track) and self.now_song:
            artist = "Now: " + self.now_song
        self.now_title.setText(title)
        self.now_artist.setText(artist)
        self.bar_title.setText(title + ("\n" + artist if artist else ""))
        self.next_list.clear()
        for index in self.upcoming():
            item = QtWidgets.QListWidgetItem(self.queue[index].title)
            item.setData(Qt.UserRole, index)
            self.next_list.addItem(item)

        ahead = self.upcoming()[: self.settings["download_ahead"]]
        if ahead and self.settings["offline"]:
            ready = sum(1 for index in ahead if self.ready_offline(self.queue[index]))
            self.buffer_label.setText("Offline buffer: next %d of %d songs ready" % (ready, len(ahead)))
        else:
            self.buffer_label.setText("")
        if self.widget:
            self.widget.show_track(title, artist, self.play_button.text())

    def save_queue(self):
        self.settings["queue"] = [asdict(track) for track in self.queue]
        self.settings["current"] = self.current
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
            self.play_index(0)

    def open_files(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Open files")
        for path in paths:
            self.add_source(path)

    def open_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Open folder")
        if folder:
            self.add_source(folder)

    def clear_queue(self):
        self.retry_timer.stop()
        self.player.stop()
        self.active = False
        self.queue, self.current, self.on_fallback = [], 0, False
        self.play_button.setText("Play")
        self.save_queue()
        self.refresh()

    # ---- playback ---------------------------------------------------------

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

    def play_index(self, index):
        if not self.queue:
            return
        self.retry_timer.stop()
        self.current = index % len(self.queue)
        if self.queue[self.current].source != self.info_source:
            self.now_song = ""
        track = self.queue[self.current]
        source = track.source
        if is_downloadable(track) and self.cache.has(source):
            self.cache.touch(source)
            source = self.cache.path_for(source)
        self.played_source = source
        self.set_artwork(None)
        self.active = self.player.play(source)
        self.player.set_rate(self.speed.currentData())
        self.play_button.setText("Pause" if self.active else "Play")
        self.schedule_downloads()
        self.save_queue()
        self.refresh()
        self.request_stream_info()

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

    def retry_stream(self):
        """A live stream dropped or would not connect: try the same stream again, waiting longer each time."""
        reason = self.player.error_text() or ("The stream ended." if self.player.ended() else "")
        self.player.stop()
        self.active = False
        delay = self.retry_delay
        self.retry_delay = min(60, self.retry_delay * 2)
        self.play_button.setText("Play")
        self.buffer_label.setText("Stream lost. Reconnecting in %d s…" % delay)
        self.buffer_label.setToolTip(reason)
        self.statusBar().showMessage("Stream lost: %s" % reason if reason else "Stream lost.", delay * 1000)
        self.retry_timer.start(delay * 1000)

    def set_artwork(self, image):
        """Show a song's cover image, or the empty placeholder for None."""
        key = image.cacheKey() if image is not None and not image.isNull() else 0
        if key == self.artwork:
            return
        self.artwork = key
        if key:
            self.art.setPixmap(QtGui.QPixmap.fromImage(image).scaled(
                self.art.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.art.setPixmap(QtGui.QPixmap())
            self.art.setText("No artwork")

    def apply_meta(self):
        """Fill in title, artist, album and artwork from the song's own tags."""
        if not self.queue:
            return
        meta = self.player.meta()
        if not meta:
            return
        track = self.queue[self.current]
        changed = False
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
        return 0 if (self.settings["repeat"] or not auto) else None

    def next_track(self, auto=False):
        index = self.next_index(auto)
        if index is None:
            self.player.stop()
            self.active = False
            self.play_button.setText("Play")
        else:
            self.play_index(index)

    def previous_track(self):
        if self.queue:
            self.play_index((self.current - 1) % len(self.queue))

    def toggle_play(self):
        if not self.queue:
            return
        if self.retry_timer.isActive():
            # Pressed while waiting to reconnect: stop trying until Play is pressed again.
            self.retry_timer.stop()
            self.buffer_label.setText("")
            return
        if not self.active:
            self.play_index(self.current)
        elif self.player.is_playing():
            self.player.pause()
            self.play_button.setText("Play")
        else:
            self.player.resume()
            self.play_button.setText("Pause")
        if self.widget:
            self.refresh()

    def set_volume(self, value):
        self.player.set_volume(value)
        self.settings["volume"] = value

    def seek_released(self):
        self.player.set_position(self.seek.value() / 1000)
        self.seeking = False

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
            self.queue, self.on_fallback = tracks, True
            self.play_index(0)
        else:
            self.player.stop()
            self.active = False
            self.play_button.setText("Play")
            self.statusBar().showMessage("None of the songs in the queue could be played.", 10000)

    def tick(self):
        if not self.active:
            return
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
                self.apply_meta()
            if is_url(self.played_source):
                self.buffer_label.setText("Stream buffer: %d%%" % self.player.buffer_percent())
            if not self.seeking:
                self.seek.setValue(int(self.player.position() * 1000))
            self.time_label.setText(clock(self.player.time_ms()))
            self.length_label.setText(clock(self.player.length_ms()))

    # ---- downloads --------------------------------------------------------

    def on_progress(self, url, percent):
        if self.progress.get(url) != percent:
            self.progress[url] = percent
            for row, track in enumerate(self.queue):
                if track.source == url:
                    self.table.setItem(row, 4, QtWidgets.QTableWidgetItem(self.status_for(track)))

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
            self.widget.show()
            self.refresh()

    def open_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            self.cache.limit_bytes = self.settings["cache_limit_gb"] * GB
            self.cache.enforce_limit()
            self.failed.clear()
            self.schedule_downloads()
            self.refresh()

    def open_about(self):
        QtWidgets.QMessageBox.about(self, "About " + APP_NAME,
                                    "<h2>%s</h2><p>Version %s</p><p>Created by %s</p>"
                                    "<p>Playback is built into T-Play.</p>"
                                    % (APP_NAME, __version__, AUTHOR))

    def closeEvent(self, event):
        if self.tray and not self.quitting:
            # Closing the window keeps the music playing; Quit is in the tray menu.
            self.save_queue()
            self.hide()
            event.ignore()
            return
        self.save_queue()
        if self.tray:
            self.tray.hide()
        self.player.stop()
        if self.widget:
            self.widget.close()
        super().closeEvent(event)


class MiniWidget(QtWidgets.QWidget):
    """Small always-on-top player for the desktop. Drag it anywhere."""

    def __init__(self, main):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.main = main
        self.drag_from = None
        self.setStyleSheet(STYLE)
        self.setFixedSize(340, 130)
        box = QtWidgets.QVBoxLayout(self)
        self.title = QtWidgets.QLabel()
        self.title.setStyleSheet("font-weight: 600; font-size: 15px;")
        self.artist = QtWidgets.QLabel()
        self.artist.setObjectName("muted")
        box.addWidget(self.title)
        box.addWidget(self.artist)
        row = QtWidgets.QHBoxLayout()
        prev = QtWidgets.QPushButton("Previous")
        prev.clicked.connect(main.previous_track)
        self.play = QtWidgets.QPushButton("Play")
        self.play.setObjectName("primary")
        self.play.clicked.connect(main.toggle_play)
        nxt = QtWidgets.QPushButton("Next")
        nxt.clicked.connect(lambda: main.next_track(auto=False))
        show = QtWidgets.QPushButton("Open")
        show.clicked.connect(self.open_main)
        for button in (prev, self.play, nxt, show):
            row.addWidget(button)
        box.addLayout(row)

    def show_track(self, title, artist, play_text):
        self.title.setText(title)
        self.artist.setText(artist)
        self.play.setText(play_text)

    def open_main(self):
        self.main.showNormal()
        self.main.raise_()
        self.main.activateWindow()

    def mousePressEvent(self, event):
        self.drag_from = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self.drag_from is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_from)

    def mouseReleaseEvent(self, _event):
        self.drag_from = None


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Settings")
        self.setStyleSheet(STYLE)
        form = QtWidgets.QFormLayout(self)

        self.login = QtWidgets.QCheckBox("Open T-Play when I log in")
        self.login.setChecked(settings["start_at_login"])
        self.autoplay = QtWidgets.QCheckBox("Start playing when T-Play opens")
        self.autoplay.setChecked(settings["autoplay_on_start"])
        before_login = QtWidgets.QCheckBox("Play in background before login (not available yet)")
        before_login.setEnabled(False)
        self.offline = QtWidgets.QCheckBox("Save songs for offline play")
        self.offline.setChecked(settings["offline"])
        self.cache_gb = self._spin(1, 500, settings["cache_limit_gb"], " GB")
        self.ahead = self._spin(1, 20, settings["download_ahead"], " songs")
        self.fallback = QtWidgets.QLineEdit(settings["fallback_folder"])
        self.fallback.setPlaceholderText("No folder chosen")
        browse = QtWidgets.QPushButton("Browse")
        browse.clicked.connect(self.browse)
        fallback_row = QtWidgets.QHBoxLayout()
        fallback_row.addWidget(self.fallback, 1)
        fallback_row.addWidget(browse)
        self.repeat = QtWidgets.QCheckBox("Repeat the queue all day")
        self.repeat.setChecked(settings["repeat"])
        self.shuffle = QtWidgets.QCheckBox("Shuffle")
        self.shuffle.setChecked(settings["shuffle"])

        for box in (self.login, self.autoplay, before_login, self.offline):
            form.addRow(box)
        form.addRow("Cache size limit", self.cache_gb)
        form.addRow("Songs to download ahead", self.ahead)
        form.addRow("Fallback folder when links fail", fallback_row)
        form.addRow(self.repeat)
        form.addRow(self.shuffle)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _spin(self, low, high, value, suffix):
        spin = QtWidgets.QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setSuffix(suffix)
        return spin

    def browse(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Fallback folder")
        if folder:
            self.fallback.setText(folder)

    def accept(self):
        s = self.settings
        want_login = self.login.isChecked()
        if want_login != s["start_at_login"]:
            try:
                (autostart.enable if want_login else autostart.disable)()
                s["start_at_login"] = want_login
            except Exception as error:
                QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not change the login setting: %s" % error)
        s["autoplay_on_start"] = self.autoplay.isChecked()
        s["offline"] = self.offline.isChecked()
        s["cache_limit_gb"] = self.cache_gb.value()
        s["download_ahead"] = self.ahead.value()
        s["fallback_folder"] = self.fallback.text().strip()
        s["repeat"] = self.repeat.isChecked()
        s["shuffle"] = self.shuffle.isChecked()
        try:
            s.save()
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "Could not save settings: %s" % error)
        super().accept()
