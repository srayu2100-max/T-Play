"""The Zone controller page: every T-Play zone on this network (and outlets added by address), as cards."""

import time
from concurrent.futures import ThreadPoolExecutor

from PySide6 import QtCore, QtNetwork, QtWidgets
from PySide6.QtCore import Qt

from . import business, netcontrol
from .mailer import one_line
from .widgets import ACCENT, BG, MUTED, SOFT, icon, icon_button, label, play_button, set_play_state, \
    text_button

STATE_DOT = {"playing": "#61c554", "paused": "#f4bf4f", "stopped": "#f4bf4f", "reconnecting": "#f4bf4f",
             "offline": "#6e6e73"}
STATE_TEXT = {"playing": "Playing", "paused": "Paused", "stopped": "Stopped", "reconnecting": "Reconnecting",
              "offline": "Not connected"}
ALL = "\x00all"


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


class Signals(QtCore.QObject):
    answered = QtCore.Signal(str, object, str)     # address, status (or None), error
    mailed = QtCore.Signal(str)                    # "" when an alert email went out, else why it did not


class ZoneCard(QtWidgets.QFrame):
    """One zone: what it plays, its schedule, and its controls."""

    def __init__(self, page, address):
        super().__init__()
        self.page, self.address = page, address
        self.setObjectName("zonecard")
        self.name = label("", "appname")
        self.name.setStyleSheet("font-size: 18px; font-weight: 700;")
        self.pill = label("")
        self.pill.setStyleSheet("background: #2a2a2d; border-radius: 13px; padding: 4px 10px; font-size: 12px;"
                                " font-weight: 600;")
        self.tile = QtWidgets.QLabel()
        self.tile.setFixedSize(64, 64)
        self.tile.setAlignment(Qt.AlignCenter)
        self.tile.setStyleSheet("background: #2f2f33; border: 1px solid #3a3a3d; border-radius: 10px;")
        self.kind = label("", "muted")
        self.kind.setStyleSheet("font-size: 12px;")
        self.source = label("")
        self.source.setStyleSheet("font-weight: 600;")
        self.song = label("", "soft")
        self.song.setStyleSheet("font-size: 13px;")
        for text in (self.source, self.song, self.name):
            text.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.schedule = label("", "soft")
        self.schedule.setStyleSheet("font-size: 12px;")
        schedule_icon = QtWidgets.QLabel()
        schedule_icon.setPixmap(icon("calendar", MUTED).pixmap(14, 14))
        schedule_row = QtWidgets.QFrame()
        schedule_row.setObjectName("schedrow")
        schedule_row.setLayout(hbox(schedule_icon, self.schedule, None, spacing=8, margins=(10, 6, 10, 6)))

        self.prev = icon_button("previous", "Previous track", icon_size=18)
        self.prev.clicked.connect(lambda: self.page.send(self.address, "previous"))
        self.play = play_button(44)
        self.play.clicked.connect(self.toggle)
        self.next = icon_button("next", "Next track", icon_size=18)
        self.next.clicked.connect(lambda: self.page.send(self.address, "next"))
        self.music = QtWidgets.QComboBox()
        self.music.setMaximumWidth(200)
        self.music.setToolTip("Change what this zone plays")
        self.music.activated.connect(self.change_music)
        self.mute = icon_button("volume", "Mute", icon_size=18, color=SOFT, on_color=ACCENT, checkable=True)
        self.mute.clicked.connect(lambda: self.page.send(self.address, "mute"))
        self.volume = QtWidgets.QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.sliderReleased.connect(lambda: self.page.send(self.address, "volume", self.volume.value()))
        self.volume_text = label("", "appname")
        self.volume_text.setFixedWidth(52)
        self.volume_text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.volume.valueChanged.connect(lambda v: self.volume_text.setText("%d%%" % v))
        self.forget = text_button("Forget", name="link")
        self.forget.setToolTip("Remove this address from the zone controller")
        self.forget.clicked.connect(lambda: self.page.forget(self.address))

        header = hbox(self.name, self.pill, spacing=10)
        header.setStretch(0, 1)
        self.setLayout(vbox(
            header,
            hbox(self.tile, vbox(self.kind, self.source, self.song, spacing=3), spacing=14),
            schedule_row,
            hbox(self.prev, self.play, self.next, None, self.music, spacing=6),
            hbox(self.mute, self.volume, self.volume_text, self.forget, spacing=10),
            spacing=12, margins=(18, 18, 18, 18)))
        self.state = "offline"
        self.status = {}

    def show_status(self, status, error, remote):
        self.status = status or {}
        self.state = (status or {}).get("state", "offline") if status else "offline"
        online = status is not None
        zone = (status or {}).get("zone") or self.page.names.get(self.address) or self.address
        self.name.setText(zone + (" · this window" if self.page.is_self(self.address) else ""))
        self.name.setToolTip(self.address)
        self.pill.setText("● %s" % (STATE_TEXT.get(self.state, self.state) if online else
                                    ("Wrong network key" if "key" in error else "Not connected")))
        self.pill.setStyleSheet(self.pill.styleSheet().split(" color:")[0] +
                                " color: %s;" % STATE_DOT.get(self.state if online else "offline"))
        kind = (status or {}).get("kind", "")
        self.tile.setPixmap(icon("nowplaying" if kind == "stream" else "music",
                                 "#7dbcff" if kind == "stream" else ACCENT).pixmap(28, 28))
        self.kind.setText({"stream": "Live stream", "playlist": "Playlist"}.get(kind, "") if online else "")
        self.source.setText((status or {}).get("title", "") if online else self.address)
        self.song.setText((status or {}).get("artist", "") if online else (error or "Waiting for an answer…"))
        self.schedule.setText((status or {}).get("schedule", "") if online else "Its schedule keeps running there.")
        for widget in (self.prev, self.play, self.next, self.music, self.mute, self.volume):
            widget.setEnabled(online)
        self.music.setVisible(online)
        self.volume_text.setVisible(online)
        set_play_state(self.play, self.state == "playing")
        self.mute.setChecked(bool((status or {}).get("muted")))
        if online and not self.volume.isSliderDown():
            self.volume.blockSignals(True)
            self.volume.setValue(int(status.get("volume", 0)))
            self.volume.blockSignals(False)
            self.volume_text.setText("Muted" if status.get("muted") else "%d%%" % status.get("volume", 0))
        if online:
            self.fill_music(status)
        self.forget.setVisible(remote)
        self.setProperty("offline", not online)
        self.setStyleSheet("QFrame#zonecard { background: #232326; border: 1px solid #3a3a3d; border-radius: 14px; }"
                           "QFrame#schedrow { background: %s; border-radius: 8px; }" % BG +
                           ("QFrame#zonecard QLabel { color: #8e8e93; }" if not online else ""))

    def fill_music(self, status):
        entries = [("Change music…", None)]
        entries += [("Playlist: %s" % name, ("play_playlist", name)) for name in status.get("playlists", [])]
        entries += [("Live: %s" % (name or url), ("play_stream", url)) for url, name in status.get("streams", [])]
        current = [self.music.itemText(i) for i in range(self.music.count())]
        if current == [e[0] for e in entries]:
            return
        self.music.blockSignals(True)
        self.music.clear()
        for text, data in entries:
            self.music.addItem(text, data)
        self.music.setCurrentIndex(0)
        self.music.blockSignals(False)

    def toggle(self):
        self.page.send(self.address, "pause" if self.state == "playing" else "play")

    def change_music(self, index):
        data = self.music.itemData(index)
        self.music.setCurrentIndex(0)
        if data:
            self.page.send(self.address, data[0], data[1])


class ZonesPage(QtWidgets.QWidget):
    POLL_MS = 3000          # while the page (or the schedule page) is shown
    WATCH_MS = 15000        # in the background, to warn about silent zones
    ALERT_AFTER = 180       # seconds a zone must be silent or offline before a warning
    FORGET_AFTER = 60       # seconds without an announcement before a discovered zone that does not answer goes

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.signals = Signals()
        self.signals.answered.connect(self.on_answer)
        self.signals.mailed.connect(self.on_mailed)
        self.pool = ThreadPoolExecutor(max_workers=8)     # status questions
        self.lines = {}                                    # address -> one-at-a-time line for its commands
        self.zones = {}         # address -> {"status", "error", "seen", "remote"}
        self.names = {}         # address -> zone name from its announcement
        self.cards = {}
        self.outlet = ALL
        self.active = False             # the page is shown
        self.helping_schedule = False   # the schedule page is shown and wants to know other zones
        self.watching = False
        self.socket = None

        self.title = label("", "heading")
        self.section = label("ZONE CONTROLLER", "section")
        self.summary = label("", "muted")
        self.pause_all = text_button("Pause all")
        self.pause_all.clicked.connect(lambda: self.send_all("pause"))
        self.play_all = text_button("Play all")
        self.play_all.clicked.connect(lambda: self.send_all("play"))
        self.add_button = add = text_button("")
        add.clicked.connect(self.add_address)
        top = QtWidgets.QGridLayout()
        top.setHorizontalSpacing(12)
        top.setVerticalSpacing(12)
        top.addLayout(vbox(self.section, self.title, self.summary, spacing=6), 0, 0)
        top.addLayout(hbox(None, self.pause_all, self.play_all, add, spacing=12), 0, 1, Qt.AlignRight | Qt.AlignTop)
        top.setColumnStretch(0, 1)

        self.notice = label("", "soft", word_wrap=True)
        open_settings = text_button("Open Settings", primary=True)
        open_settings.clicked.connect(self.main.open_settings)
        self.notice_box = QtWidgets.QFrame()
        self.notice_box.setObjectName("panel")
        self.notice_box.setLayout(hbox(self.notice, open_settings, spacing=16, margins=(16, 12, 16, 12)))
        self.alert_text = label("", word_wrap=True)
        self.alert_text.setStyleSheet("color: #ffd7d4; font-weight: 600;")
        alert_icon = QtWidgets.QLabel("!")
        alert_icon.setFixedSize(26, 26)
        alert_icon.setAlignment(Qt.AlignCenter)
        alert_icon.setStyleSheet("background: #ff5f57; color: #1c1c1e; border-radius: 13px; font-weight: 800;")
        self.alert_box = QtWidgets.QFrame()
        self.alert_box.setObjectName("alertbox")
        self.alert_box.setStyleSheet("QFrame#alertbox { background: #3a1f1f; border: 1px solid #ff5f57;"
                                     " border-radius: 10px; }")
        self.alert_box.setLayout(hbox(alert_icon, self.alert_text, spacing=12, margins=(14, 10, 14, 10)))
        self.alert_box.hide()

        self.outlet_tabs = QtWidgets.QHBoxLayout()   # outlets; wraps into the scroll area if many
        self.outlet_tabs.setSpacing(6)
        self.grid = QtWidgets.QGridLayout()
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(16)
        self.empty = label("", "muted", word_wrap=True)

        content = QtWidgets.QWidget()
        content.setObjectName("transparent")
        content.setLayout(vbox(top, self.alert_box, self.notice_box, hbox(self.outlet_tabs, None), self.empty, self.grid, None,
                               spacing=18, margins=(24, 24, 24, 24)))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(content)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setLayout(vbox(scroll))

        self.poll_timer = QtCore.QTimer(self)
        self.poll_timer.timeout.connect(self.poll)
        self.report_timer = QtCore.QTimer(self)
        self.report_timer.timeout.connect(self.check_daily_report)
        self.report_timer.start(60000)
        self.refresh()
        QtCore.QTimer.singleShot(0, self.update_watch)     # warn about silent zones from the start

    # ---- on and off ---------------------------------------------------------

    def key(self):
        return self.main.settings["network_key"]

    def set_active(self, on, schedule=False):
        """on: this page is shown. schedule: the schedule page is shown (it lists zones found here)."""
        shown_now = (on or schedule) and not (self.active or self.helping_schedule)
        self.active, self.helping_schedule = on, schedule
        self.update_watch()
        if shown_now and self.watching:
            self.poll()                 # fresh answers at once, not after the next background round
        if on:
            self.refresh()

    def update_watch(self):
        """Listen and ask while shown; in the background too when warnings about silent zones are on."""
        settings = self.main.settings
        background = settings["zone_alerts"] and bool(settings["network_key"])
        want = self.active or self.helping_schedule or background
        if want:
            for address in settings["remote_outlets"]:
                self.zones.setdefault(address, {"status": None, "error": "", "seen": 0, "remote": True})
        if want and not self.watching:
            self.watching = True
            self.start_listening()
            self.poll()
        elif not want and self.watching:
            self.watching = False
            self.poll_timer.stop()
            if self.socket:
                self.socket.close()
                self.socket = None
        if self.watching:
            interval = self.POLL_MS if self.active or self.helping_schedule else self.WATCH_MS
            if self.poll_timer.interval() != interval or not self.poll_timer.isActive():
                self.poll_timer.start(interval)

    def start_listening(self):
        self.socket = QtNetwork.QUdpSocket(self)
        ok = self.socket.bind(QtNetwork.QHostAddress(QtNetwork.QHostAddress.AnyIPv4), netcontrol.DISCOVERY_PORT,
                              QtNetwork.QUdpSocket.ShareAddress | QtNetwork.QUdpSocket.ReuseAddressHint)
        if not ok:
            self.main.statusBar().showMessage("Zones on this network cannot be found automatically (port %d is in use); "
                                              "add them by address." % netcontrol.DISCOVERY_PORT, 15000)
        self.socket.readyRead.connect(self.read_announcements)

    def read_announcements(self):
        while self.socket and self.socket.hasPendingDatagrams():
            datagram = self.socket.receiveDatagram()
            sender = datagram.senderAddress()
            ip = sender.toString().replace("::ffff:", "")
            found = netcontrol.parse_announcement(bytes(datagram.data()), ip)
            if not found:
                continue
            address, info = found
            if address.startswith("127.") and any(a.endswith(":%s" % info["port"]) and not a.startswith("127.")
                                                   for a in self.zones):
                continue      # this computer's own zone, already known by its network address
            entry = self.zones.setdefault(address, {"status": None, "error": "", "seen": 0, "remote": False})
            entry["seen"] = time.time()
            self.names[address] = one_line(info.get("zone", ""), 60)
            if address not in self.cards:
                self.ask(address)
                self.refresh()

    # ---- asking zones -------------------------------------------------------

    def poll(self):
        now = time.time()
        for address, entry in list(self.zones.items()):
            if not entry["remote"] and entry["status"] is None and now - entry["seen"] > self.FORGET_AFTER:
                del self.zones[address]
                self.update_alert_box()
                continue
            self.ask(address)
        self.refresh()

    def ask(self, address):
        key = self.key()

        def work():
            try:
                self.signals.answered.emit(address, netcontrol.request(address, key), "")
            except Exception as error:
                self.signals.answered.emit(address, None, str(error) or "No answer")
        self.pool.submit(work)

    def send(self, address, action, value=None):
        """Send a command. Commands to one zone go out one after another, in the order they were given."""
        key = self.key()
        if address not in self.lines:
            self.lines[address] = ThreadPoolExecutor(max_workers=1)

        def work():
            try:
                self.signals.answered.emit(address, netcontrol.command(address, key, action, value), "")
            except Exception as error:
                self.signals.answered.emit(address, None, "Command failed: %s" % (str(error) or "no answer"))
        self.lines[address].submit(work)

    def send_all(self, action):
        for address in self.visible_addresses():
            if self.zones[address]["status"] is not None:
                self.send(address, action)

    def on_answer(self, address, status, error):
        entry = self.zones.get(address)
        if entry is None:
            return
        entry["status"], entry["error"] = status, error
        if status is not None:
            entry["seen"] = time.time()
            entry["outlet"] = status.get("outlet", "")
            self.names[address] = one_line(status.get("zone", ""), 60)
            diff = status.get("clock_diff_s")
            if isinstance(diff, int) and abs(diff) > 120 and not entry.get("clock_said"):
                entry["clock_said"] = True
                self.main.statusBar().showMessage(
                    "The clock of the zone %s differs from this computer's by %d minutes. Zone control works, but "
                    "set both computers' clocks to automatic time." % (self.zone_name(address), round(abs(diff) / 60)),
                    30000)
        self.check_alert(address)
        if self.active:
            self.refresh()
        if self.helping_schedule:
            self.main.schedule_page.refresh_picker()

    # ---- warnings -----------------------------------------------------------

    @staticmethod
    def problem(entry):
        """What is wrong with a zone, or "" if nothing."""
        status = entry.get("status")
        if status is None:
            return "is not connected"
        if status.get("state") == "reconnecting":
            return "has lost its stream and is reconnecting"
        if str(status.get("schedule", "")).startswith("By schedule") and status.get("state") != "playing":
            return "is silent but should be playing by its schedule"
        return ""

    def zone_name(self, address):
        status = self.zones.get(address, {}).get("status") or {}
        name = one_line(status.get("zone"), 60) or self.names.get(address) or address
        outlet = self.outlet_of(address) if address in self.zones else ""
        return "%s (%s)" % (name, outlet) if outlet and outlet != name else name

    def check_alert(self, address):
        entry = self.zones.get(address)
        if entry is None:
            return
        problem = self.problem(entry)
        now = time.time()
        if not problem:
            if entry.get("alerted"):
                text = "%s is playing again." % self.zone_name(address)
                self.main.statusBar().showMessage(text, 15000)
                self.email("T-Play: %s is playing again" % self.zone_name(address), text)
            entry["problem"], entry["since"], entry["alerted"] = "", 0, False
        else:
            if entry.get("problem") != problem:
                entry["problem"], entry["since"], entry["alerted"] = problem, now, entry.get("alerted", False)
            if not entry.get("alerted") and now - entry["since"] >= self.ALERT_AFTER \
                    and self.main.settings["zone_alerts"]:
                entry["alerted"] = True
                text = "%s %s." % (self.zone_name(address), problem)
                self.main.statusBar().showMessage(text, 60000)
                tray = getattr(self.main, "tray", None)
                if tray is not None and tray.isVisible():
                    tray.showMessage("T-Play: zone needs attention", text, QtWidgets.QSystemTrayIcon.Warning, 15000)
                self.email("T-Play: %s needs attention" % self.zone_name(address),
                           "%s\n\nSince %s. Open the Zone controller in T-Play to see it." % (
                               text, time.strftime("%H:%M on %d %b %Y", time.localtime(entry["since"]))))
        self.update_alert_box()

    def email(self, subject, body, daily=False):
        """Send a warning (or the daily status) by e-mail, LINE and Telegram, whichever are set up."""
        from . import notify
        settings = self.main.settings
        if not daily and not settings["zone_alerts"]:
            return
        if not notify.anything_on(settings):
            return
        values = dict(settings.data)            # a copy: the sending happens on another thread

        def work():
            failed = notify.send(values, subject, body)
            self.signals.mailed.emit("; ".join("%s: %s" % pair for pair in failed))
        self.pool.submit(work)

    def on_mailed(self, error):
        if error:
            self.main.statusBar().showMessage("Alert not sent: %s" % error, 60000)

    # ---- daily status message -----------------------------------------------

    def status_lines(self):
        """One line per zone known here, this window first."""
        own = self.main.control_status()
        lines = ["%s: %s%s" % (own["zone"], STATE_TEXT.get(own["state"], own["state"]).lower(),
                               " · " + own["title"] if own.get("title") else "")]
        for address, entry in sorted(self.zones.items()):
            if self.is_self(address):
                continue
            status = entry.get("status")
            if status is None:
                lines.append("%s: NOT CONNECTED" % self.zone_name(address))
            else:
                lines.append("%s: %s%s" % (self.zone_name(address), STATE_TEXT.get(status.get("state"), "?").lower(),
                                           " · " + status["title"] if status.get("title") else ""))
        return lines

    def check_daily_report(self, now=None):
        settings = self.main.settings
        now = now or time.localtime()
        today = time.strftime("%Y-%m-%d", now)
        if not settings["daily_report_on"] or settings["daily_report_last"] == today:
            return False
        if time.strftime("%H:%M", now) < settings["daily_report_time"]:
            return False
        settings["daily_report_last"] = today
        self.main.save_queue()
        name = settings["business_name"] or "T-Play"
        problems = [line for line in self.status_lines() if "NOT CONNECTED" in line or "reconnecting" in line]
        subject = "%s: daily music status%s" % (name, " · %d need attention" % len(problems) if problems else
                                                " · all fine")
        self.email(subject, "\n".join(self.status_lines()), daily=True)
        return True

    def current_alerts(self):
        """Warnings now showing, for Talio: [{"zone", "outlet", "problem", "since"}]."""
        return [{"zone": one_line((e.get("status") or {}).get("zone"), 60) or self.names.get(a) or a, "outlet": self.outlet_of(a),
                 "problem": e["problem"], "since": int(e.get("since", 0))}
                for a, e in sorted(self.zones.items()) if e.get("alerted") and e.get("problem")]

    def update_alert_box(self):
        lines = ["%s %s (since %s)." % (self.zone_name(a), e["problem"], time.strftime("%H:%M", time.localtime(e["since"])))
                 for a, e in sorted(self.zones.items()) if e.get("alerted") and e.get("problem")]
        self.alert_text.setText("\n".join(lines))
        self.alert_box.setVisible(bool(lines))

    # ---- addresses typed in -------------------------------------------------

    def add_address(self):
        text, ok = QtWidgets.QInputDialog.getText(
            self, "Add %s by address" % business.place(self.main.settings["business_type"]),
            "Address of a T-Play computer (for example 10.8.0.5 or 10.8.0.5:47811).\n"
            "For other buildings, connect the networks with a VPN first.")
        if not ok:
            return
        address = netcontrol.normalise_address(text)
        if not address:
            QtWidgets.QMessageBox.warning(self, "Zone controller", "That is not an address T-Play can use.")
            return
        remote = list(self.main.settings["remote_outlets"])
        if address not in remote:
            remote.append(address)
            self.main.settings["remote_outlets"] = remote
            self.main.save_queue()
        self.zones.setdefault(address, {"status": None, "error": "", "seen": 0, "remote": True})
        self.ask(address)
        self.refresh()

    def forget(self, address):
        self.zones.get(address, {}).update(alerted=False, problem="")
        self.main.settings["remote_outlets"] = [a for a in self.main.settings["remote_outlets"] if a != address]
        self.main.save_queue()
        self.zones.pop(address, None)
        self.update_alert_box()
        card = self.cards.pop(address, None)
        if card:
            card.hide()
            card.deleteLater()
        self.refresh()

    # ---- drawing ------------------------------------------------------------

    def is_self(self, address):
        control = self.main.control
        status = self.zones.get(address, {}).get("status") or {}
        return bool(control) and address.endswith(":%d" % control.port) and \
            status.get("zone") == (self.main.zone or "Main")

    def outlet_of(self, address):
        entry = self.zones[address]
        status = entry["status"] or {}
        if status.get("outlet") or entry.get("outlet"):
            return one_line(status.get("outlet") or entry["outlet"], 60)
        return "Added by address" if entry["remote"] else "This network"

    def visible_addresses(self):
        return [a for a in sorted(self.zones, key=lambda a: (self.outlet_of(a).lower(),
                                                             (self.names.get(a) or a).lower()))
                if self.outlet == ALL or self.outlet_of(a) == self.outlet]

    def refresh(self):
        settings = self.main.settings
        if not settings["network_key"]:
            self.notice.setText("To control zones, give every T-Play computer the same network key: "
                                "Settings → Zone control. Turn on “Allow other T-Play computers to control this one” "
                                "on each computer that plays music.")
        elif not settings["control_on"]:
            self.notice.setText("This computer can control other zones. To control this one from elsewhere too, turn "
                                "on “Allow other T-Play computers to control this one” in Settings → Zone control.")
        else:
            self.notice.setText("")
        self.notice_box.setVisible(bool(self.notice.text()))

        outlets = sorted({self.outlet_of(a) for a in self.zones}, key=str.lower)
        if self.outlet != ALL and self.outlet not in outlets:
            self.outlet = ALL
        while self.outlet_tabs.count():
            old = self.outlet_tabs.takeAt(0).widget()
            if old:
                old.hide()
                old.setParent(None)
                old.deleteLater()
        for name in [ALL] + outlets:
            count = len([a for a in self.zones if name == ALL or self.outlet_of(a) == name])
            tab = QtWidgets.QPushButton(("%s  %d" % (self.all_places() if name == ALL else name, count)).replace("&", "&&"))
            tab.setObjectName("nav")
            tab.setStyleSheet("font-weight: 600; padding: 0 12px;")   # same width checked or not, never cut off
            tab.setCheckable(True)
            tab.setChecked(name == self.outlet)
            tab.setCursor(Qt.PointingHandCursor)
            tab.clicked.connect(lambda _c=False, n=name: self.choose_outlet(n))
            self.outlet_tabs.addWidget(tab)

        addresses = self.visible_addresses()
        for address in list(self.cards):
            if address not in self.zones:
                card = self.cards.pop(address)
                card.hide()
                card.deleteLater()
        while self.grid.count():
            self.grid.takeAt(0)
        for i, address in enumerate(addresses):
            card = self.cards.get(address)
            if card is None:
                card = self.cards[address] = ZoneCard(self, address)
            entry = self.zones[address]
            card.show_status(entry["status"], entry["error"], entry["remote"])
            columns = self.columns()
            self.grid.addWidget(card, i // columns, i % columns)
            card.show()
        for address, card in self.cards.items():
            if address not in addresses:
                card.hide()
        playing = sum(1 for a in addresses if (self.zones[a]["status"] or {}).get("state") == "playing")
        self.title.setText(self.all_places() if self.outlet == ALL else self.outlet)
        name = self.main.settings["business_name"]
        self.section.setText("ZONE CONTROLLER" + (" · " + name.upper() if name else ""))
        self.add_button.setText("Add %s by address" % business.place(self.main.settings["business_type"]))
        self.summary.setText("%d %s · %d playing" % (len(addresses), "zone" if len(addresses) == 1 else "zones",
                                                     playing))
        if not self.zones:
            self.empty.setText("No zones found yet. Zones on this network appear by themselves within a few seconds "
                               "once zone control is on there. Other buildings: “Add %s by address”."
                               % business.place(self.main.settings["business_type"]))
        self.empty.setVisible(not self.zones)
        for button in (self.pause_all, self.play_all):
            button.setEnabled(any(self.zones[a]["status"] is not None for a in addresses))

    def columns(self):
        """Two cards side by side when there is room, otherwise one under the other."""
        return 2 if self.width() >= 900 else 1

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if (event.oldSize().width() >= 900) != (event.size().width() >= 900):
            self.refresh()

    def all_places(self):
        return "All " + business.place(self.main.settings["business_type"], plural=True)

    def choose_outlet(self, name):
        self.outlet = name
        self.refresh()
