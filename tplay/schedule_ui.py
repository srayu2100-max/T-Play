"""Schedule screens: the weekly schedule page, the week timeline, Add to schedule, Operating hours."""

import datetime as dt
import os

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import schedule as sc
from . import zones
from . import netcontrol
from .settings import PLAN_KEYS, Settings
from .widgets import ACCENT, BAR, BG, FIELD_LINE, LINE, MUTED, PANEL, SOFT, TEXT, app_font, label, \
    style_sheet, text_button

STREAM_BLUE = "#4da3ff"
FOLDER_GREEN = "#61c554"
KIND_LABEL = {"playlist": "Playlist", "stream": "Live stream", "folder": "Folder"}
KIND_EDGE = {"playlist": ACCENT, "stream": STREAM_BLUE, "folder": FOLDER_GREEN}


def kind_fill(kind):
    color = QtGui.QColor(KIND_EDGE[kind])
    color.setAlpha(64)
    return color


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


def panel(layout):
    frame = QtWidgets.QFrame()
    frame.setObjectName("panel")
    frame.setLayout(layout)
    return frame


def segmented(names):
    """A row of buttons where one is chosen, styled like the design's day tabs."""
    box = QtWidgets.QFrame()
    box.setObjectName("segments")
    group = QtWidgets.QButtonGroup(box)
    group.setExclusive(True)
    buttons = []
    for i, name in enumerate(names):
        button = QtWidgets.QPushButton(name)
        button.setObjectName("segment")
        button.setCheckable(True)
        button.setCursor(Qt.PointingHandCursor)
        group.addButton(button, i)
        buttons.append(button)
    box.setLayout(hbox(*buttons, spacing=4, margins=(4, 4, 4, 4)))
    return box, group, buttons


SCHEDULE_STYLE = """
QFrame#segments { background: %(PANEL)s; border: 1px solid %(LINE)s; border-radius: 10px; }
QPushButton#segment { border: 0; border-radius: 7px; min-height: 38px; padding: 0 14px; color: %(SOFT)s;
                      background: transparent; font-weight: 600; }
QPushButton#segment:checked { background: %(LINE)s; color: #ffffff; }
QPushButton#chip { min-height: 40px; min-width: 52px; padding: 0 10px; border: 1px solid %(FIELD_LINE)s;
                   border-radius: 8px; color: %(SOFT)s; background: transparent; font-weight: 600; }
QPushButton#chip:checked { background: %(ACCENT)s; border-color: %(ACCENT)s; color: %(BG)s; }
QAbstractSpinBox { qproperty-buttonSymbols: NoButtons; }
QTimeEdit, QDateEdit { background: %(BAR)s; color: %(TEXT)s; border: 1px solid %(FIELD_LINE)s; border-radius: 8px;
                       padding: 0 10px; min-height: 42px; }
QRadioButton { background: transparent; spacing: 10px; min-height: 36px; }
QRadioButton::indicator { width: 16px; height: 16px; border-radius: 9px; border: 1px solid #6e6e73; background: %(BG)s; }
QRadioButton::indicator:checked { border: 1px solid %(ACCENT)s; background: qradialgradient(cx:0.5, cy:0.5,
    radius:0.5, fx:0.5, fy:0.5, stop:0 #ffffff, stop:0.32 #ffffff, stop:0.38 %(ACCENT)s, stop:1 %(ACCENT)s); }
QLabel#warning { background: #2b2417; border: 1px solid #5a4422; border-radius: 10px; color: #f0d9b5;
                 padding: 10px 12px; }
""" % dict(PANEL=PANEL, LINE=LINE, SOFT=SOFT, FIELD_LINE=FIELD_LINE, ACCENT=ACCENT, BG=BG, BAR=BAR, TEXT=TEXT)


class WeekTimeline(QtWidgets.QWidget):
    """Monday to Sunday, each a 24-hour lane: closed hours hatched, items as coloured blocks, a "now" line."""

    daySelected = QtCore.Signal(int)
    itemActivated = QtCore.Signal(int)     # item id (double-click)

    LABEL_W, HEADER_H, ROW_H = 112, 34, 60

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items, self.hours, self.use_hours = [], sc.DEFAULT_HOURS, False
        self.selected, self.now = 0, dt.datetime.now()
        self.blocks = []        # (QRectF, item id)
        self.setMinimumHeight(self.HEADER_H + 7 * self.ROW_H + 2)
        self.setMinimumWidth(640)
        self.setMouseTracking(True)
        self.setAccessibleName("Week schedule")

    def set_data(self, items, hours, use_hours, selected, now):
        self.items, self.hours, self.use_hours = sc.clean_items(items), sc.clean_hours(hours), use_hours
        self.selected, self.now = selected, now
        self.update()

    def sizeHint(self):
        return QtCore.QSize(900, self.minimumHeight())

    def _x(self, minute):
        width = self.width() - self.LABEL_W - 16
        return self.LABEL_W + width * minute / (24 * 60)

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        font = app_font()
        p.fillRect(self.rect(), QtGui.QColor(BG))
        # Hour ruler.
        font.setPixelSize(11)
        font.setWeight(QtGui.QFont.DemiBold)
        p.setFont(font)
        p.setPen(QtGui.QColor(MUTED))
        p.drawText(QtCore.QRectF(16, 0, self.LABEL_W, self.HEADER_H), Qt.AlignVCenter, "DAY")
        for hour in range(0, 25, 3):
            x = self._x(hour * 60)
            p.drawText(QtCore.QRectF(x - 24, 0, 48, self.HEADER_H), Qt.AlignCenter, "%02d:00" % hour)
        p.setPen(QtGui.QPen(QtGui.QColor(LINE), 1))
        p.drawLine(0, self.HEADER_H, self.width(), self.HEADER_H)

        self.blocks = []
        today = self.now.weekday()
        monday = self.now.date() - dt.timedelta(days=today)
        for day in range(7):
            top = self.HEADER_H + day * self.ROW_H
            if day == self.selected:
                p.fillRect(QtCore.QRectF(0, top, self.width(), self.ROW_H), QtGui.QColor(PANEL))
            # Day name and hours.
            font.setPixelSize(14)
            font.setWeight(QtGui.QFont.DemiBold)
            p.setFont(font)
            p.setPen(QtGui.QColor(TEXT))
            p.drawText(QtCore.QRectF(16, top + 10, self.LABEL_W, 20), Qt.AlignLeft,
                       sc.DAY_SHORT[day] + (" · Today" if day == today else ""))
            font.setPixelSize(11)
            font.setWeight(QtGui.QFont.Normal)
            p.setFont(font)
            p.setPen(QtGui.QColor(MUTED))
            hours = self.hours[str(day)]
            p.drawText(QtCore.QRectF(16, top + 32, self.LABEL_W, 16), Qt.AlignLeft,
                       ("Closed" if hours is None else "%s–%s" % (hours[0], sc.end_text(hours[1])))
                       if self.use_hours else "")
            lane = QtCore.QRectF(self._x(0), top + 6, self._x(24 * 60) - self._x(0), self.ROW_H - 12)
            path = QtGui.QPainterPath()
            path.addRoundedRect(lane, 8, 8)
            if self.use_hours:
                p.fillPath(path, QtGui.QColor("#26262a"))
                p.fillPath(path, QtGui.QBrush(QtGui.QColor("#3e3e43"), Qt.BDiagPattern))
                if hours is not None:
                    s, e = sc.span(*hours)
                    p.save()
                    p.setClipPath(path)
                    for a, b in ((s, min(e, 1440)), (0, e - 1440) if e > 1440 else (0, 0)):
                        if b > a:
                            p.fillRect(QtCore.QRectF(self._x(a), lane.top(), self._x(b) - self._x(a), lane.height()),
                                       QtGui.QColor("#1a1a1c"))
                    p.restore()
            else:
                p.fillPath(path, QtGui.QColor("#202022"))
            # Items: this weekday's, plus the part of yesterday's that runs past midnight.
            date = monday + dt.timedelta(days=day)
            for item in self.items:
                s, e = sc.span(item["start"], item["end"])
                pieces = []
                if (item["date"] == date.isoformat()) or (not item["date"] and day in item["days"]):
                    pieces.append((s, min(e, 1440)))
                yesterday = date - dt.timedelta(days=1)
                if e > 1440 and ((item["date"] == yesterday.isoformat()) or
                                 (not item["date"] and (day - 1) % 7 in item["days"])):
                    pieces.append((0, e - 1440))
                for a, b in pieces:
                    rect = QtCore.QRectF(self._x(a) + 1, top + 10, max(4.0, self._x(b) - self._x(a) - 2),
                                         self.ROW_H - 20)
                    self._block(p, rect, item, font)
            if day == today:
                minute = self.now.hour * 60 + self.now.minute
                p.setPen(QtGui.QPen(QtGui.QColor("#ff5f57"), 2))
                p.drawLine(QtCore.QPointF(self._x(minute), top + 2), QtCore.QPointF(self._x(minute), top + self.ROW_H - 2))
            p.setPen(QtGui.QPen(QtGui.QColor(BAR), 1))
            p.drawLine(0, top + self.ROW_H, self.width(), top + self.ROW_H)
        p.end()

    def _block(self, p, rect, item, font):
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        p.fillPath(path, kind_fill(item["kind"]))
        p.save()
        p.setClipPath(path)
        p.fillRect(QtCore.QRectF(rect.left(), rect.top(), 3, rect.height()), QtGui.QColor(KIND_EDGE[item["kind"]]))
        if rect.width() > 40:
            font.setPixelSize(12)
            font.setWeight(QtGui.QFont.DemiBold)
            p.setFont(font)
            p.setPen(QtGui.QColor(TEXT))
            title = ("LIVE · " if item["kind"] == "stream" else "") + item["name"]
            p.drawText(rect.adjusted(9, 3, -4, -rect.height() / 2), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(title, Qt.ElideRight, int(rect.width() - 14)))
            font.setPixelSize(11)
            font.setWeight(QtGui.QFont.Normal)
            p.setFont(font)
            p.setPen(QtGui.QColor(SOFT))
            sub = "%s–%s" % (item["start"], sc.end_text(item["end"])) + (
                " · vol %d%%" % item["volume"] if item["volume"] is not None else "")
            p.drawText(rect.adjusted(9, rect.height() / 2, -4, -3), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(sub, Qt.ElideRight, int(rect.width() - 14)))
        p.restore()
        self.blocks.append((rect, item["id"]))

    def _day_at(self, y):
        day = int((y - self.HEADER_H) // self.ROW_H)
        return day if 0 <= day < 7 else None

    def mousePressEvent(self, event):
        day = self._day_at(event.position().y())
        if day is not None:
            self.daySelected.emit(day)

    def mouseDoubleClickEvent(self, event):
        for rect, item_id in self.blocks:
            if rect.contains(event.position()):
                self.itemActivated.emit(item_id)
                return

    def mouseMoveEvent(self, event):
        for rect, item_id in self.blocks:
            if rect.contains(event.position()):
                item = next((i for i in self.items if i["id"] == item_id), None)
                if item:
                    self.setToolTip("%s, %s until %s. Double-click to change." % (
                        item["name"], item["start"], sc.end_text(item["end"])))
                    return
        self.setToolTip("")


class SchedulePage(QtWidgets.QWidget):
    """The weekly schedule page in the main window."""

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.selected_day = main.clock().weekday()
        self.plan_zone = main.zone      # a zone name on this computer, or "@address" for a zone elsewhere
        self.remote_plan = None         # the schedule fetched from that zone elsewhere
        self.setStyleSheet(SCHEDULE_STYLE)

        self.subtitle = label("", "muted", word_wrap=True)
        self.zone_pick = QtWidgets.QComboBox()
        self.zone_pick.setAccessibleName("Zone to plan")
        self.zone_pick.setMinimumWidth(200)
        self.zone_pick.activated.connect(lambda _i: self.choose_zone(self.zone_pick.currentData()))
        self.auto = QtWidgets.QCheckBox("Playing automatically")
        self.auto.setToolTip("When on, T-Play switches music by this schedule.")
        self.auto.toggled.connect(self.set_automatic)
        hours_button = text_button("Operating hours")
        hours_button.clicked.connect(self.edit_hours)
        announcements = text_button("Announcements")
        announcements.setToolTip("Messages or jingles at set times, played over the music")
        announcements.clicked.connect(self.edit_announcements)
        one_off = text_button("One-off event")
        one_off.clicked.connect(lambda: self.edit_item(None, one_off=True))
        add = text_button("Add to schedule", primary=True)
        add.clicked.connect(lambda: self.edit_item(None))
        titles = vbox(label("SCHEDULE", "section"), label("Weekly schedule", "heading"), self.subtitle, spacing=6)
        # After the music was changed by hand: hand it back to the schedule now, not at the next change.
        self.resume_button = text_button("Back to the schedule")
        self.resume_button.setToolTip("Play what the schedule says now")
        self.resume_button.clicked.connect(lambda: self.main.resume_schedule())
        self.resume_button.hide()
        top = hbox(titles, None, self.resume_button, announcements, hours_button, one_off, add, spacing=12)
        for w in (announcements, hours_button, one_off, add):
            top.setAlignment(w, Qt.AlignBottom)

        self.zone_only = label("", "appname")
        self.copy_button = text_button("Copy to other zones")
        self.copy_button.setToolTip("Give other zones, here or at other outlets, this same schedule")
        self.copy_button.clicked.connect(self.copy_schedule)
        planning = panel(hbox(label("Planning for", "soft"), self.zone_pick, self.zone_only, None, self.copy_button,
                              self.auto, spacing=12, margins=(16, 8, 16, 8)))

        self.now_card, self.now_text = self._card("Playing now by schedule")
        self.next_card, self.next_text = self._card("Next")
        self.open_card, self.open_text = self._card("Open today")
        cards = hbox(self.now_card, self.next_card, self.open_card, spacing=12)

        tabs_box, self.tab_group, self.tabs = segmented(sc.DAY_SHORT)
        self.tab_group.idClicked.connect(self.select_day)
        tabs_row = hbox(tabs_box, None)

        self.timeline = WeekTimeline()
        self.timeline.daySelected.connect(self.select_day)
        self.timeline.itemActivated.connect(lambda item_id: self.edit_item(item_id))
        timeline_box = panel(vbox(self.timeline, self._legend(), spacing=0, margins=(0, 0, 0, 0)))

        self.day_title = label("", "appname")
        self.day_title.setStyleSheet("font-size: 20px; font-weight: 700;")
        self.day_hours = label("", "muted")
        self.day_table = QtWidgets.QTableWidget(0, 6)
        self.day_table.setObjectName("tracks")
        self.day_table.setHorizontalHeaderLabels(["TIME", "PLAYS", "TYPE", "VOLUME", "", ""])
        self.day_table.verticalHeader().hide()
        self.day_table.verticalHeader().setDefaultSectionSize(48)
        self.day_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.day_table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.day_table.setShowGrid(False)
        self.day_table.setFocusPolicy(Qt.NoFocus)
        header = self.day_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col, mode in enumerate((QtWidgets.QHeaderView.Fixed, QtWidgets.QHeaderView.Stretch,
                                    QtWidgets.QHeaderView.Fixed, QtWidgets.QHeaderView.Fixed,
                                    QtWidgets.QHeaderView.Fixed, QtWidgets.QHeaderView.Fixed)):
            header.setSectionResizeMode(col, mode)
        for col, width in ((0, 150), (2, 130), (3, 90), (4, 76), (5, 86)):
            self.day_table.setColumnWidth(col, width)
        self.day_empty = label("Nothing scheduled on this day. Click “Add to schedule”.", "muted")

        content = QtWidgets.QWidget()
        content.setObjectName("transparent")
        content.setLayout(vbox(top, planning, cards, tabs_row, timeline_box,
                               hbox(self.day_title, self.day_hours, None, spacing=10), self.day_table,
                               self.day_empty, spacing=16, margins=(24, 24, 24, 24)))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(content)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setLayout(vbox(scroll))

    def _card(self, title):
        text = label("", word_wrap=True)
        text.setStyleSheet("font-weight: 600;")
        card = panel(vbox(label(title, "muted"), text, spacing=2, margins=(16, 12, 16, 12)))
        card.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        return card, text

    def _legend(self):
        parts = []
        for kind in ("playlist", "stream", "folder"):
            swatch = QtWidgets.QLabel()
            swatch.setFixedSize(12, 12)
            swatch.setStyleSheet("background: %s; border-left: 3px solid %s; border-radius: 2px;"
                                 % (kind_fill(kind).name(QtGui.QColor.HexArgb), KIND_EDGE[kind]))
            parts += [swatch, label(KIND_LABEL[kind], "soft")]
        closed = QtWidgets.QLabel()
        closed.setFixedSize(12, 12)
        closed.setStyleSheet("background: #3a3a3d; border-radius: 2px;")
        now_line = QtWidgets.QLabel()
        now_line.setFixedSize(2, 14)
        now_line.setStyleSheet("background: #ff5f57;")
        parts += [closed, label("Closed (when operating hours are on)", "soft"), now_line, label("Now", "soft"), None]
        row = hbox(*parts, spacing=6, margins=(16, 8, 16, 10))
        holder = QtWidgets.QWidget()
        holder.setObjectName("transparent")
        holder.setLayout(row)
        holder.setStyleSheet("QLabel { font-size: 12px; }")
        return holder

    # ---- which zone's schedule ------------------------------------------------

    def local_settings(self, zone):
        return self.main.settings if zone == self.main.zone else Settings(zones.zone_dir(zone))

    def after_local_save(self, zone):
        if zone == self.main.zone:
            self.main.run_schedule(force=True)
        else:
            zones.send(zones.zone_dir(zone), "reload")   # that zone's window picks up the change

    def remote_zones(self):
        """[(address, label)] of zones at other places that the zone controller knows and that answer."""
        page = getattr(self.main, "zones_page", None)
        if page is None:
            return []
        found = []
        for address, entry in page.zones.items():
            status = entry.get("status")
            if status and not page.is_self(address):
                found.append((address, "%s · %s" % (status.get("zone") or address, page.outlet_of(address))))
        return sorted(found, key=lambda pair: pair[1].lower())

    def plan_name(self, zone=None):
        zone = self.plan_zone if zone is None else zone
        if zone.startswith("@"):
            return dict(self.remote_zones()).get(zone[1:]) or (self.remote_plan or {}).get("zone") or zone[1:]
        return zone or "Main window"

    def fetch_remote(self, address):
        key = self.main.settings["network_key"]
        data = netcontrol.call_waiting(lambda: netcontrol.command(address, key, "get_plan"))
        return RemotePlan(self, address, data)

    def plan_settings(self):
        """The settings being planned: this window's, another zone's on this computer, or one elsewhere."""
        if self.plan_zone.startswith("@"):
            if self.remote_plan is None:
                self.remote_plan = self.fetch_remote(self.plan_zone[1:])
            return self.remote_plan
        return self.local_settings(self.plan_zone)

    def choose_zone(self, zone):
        self.plan_zone = zone
        self.remote_plan = None
        self.refresh()

    def save_plan(self, settings):
        if getattr(settings, "remote", False):
            try:
                settings.save()
            except Exception as error:
                QtWidgets.QMessageBox.warning(self, "Schedule", "The schedule could not be saved at %s: %s"
                                              % (self.plan_name(), error))
            self.remote_plan = None
        else:
            settings.save()
            self.after_local_save(self.plan_zone)
        self.refresh()

    def copy_schedule(self):
        try:
            source = self.plan_settings()
        except Exception:
            return
        targets = [(zone, zone or "Main window") for zone in self.local_zones() if zone != self.plan_zone]
        targets += [("@" + address, name) for address, name in self.remote_zones() if "@" + address != self.plan_zone]
        dialog = CopyScheduleDialog(self.plan_name(), targets, self)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        data = {key: source[key] for key in PLAN_KEYS}
        failed = []
        for zone in dialog.chosen():
            try:
                if zone.startswith("@"):
                    key = self.main.settings["network_key"]
                    netcontrol.call_waiting(lambda a=zone[1:]: netcontrol.command(a, key, "set_plan", data))
                else:
                    settings = self.local_settings(zone)
                    settings.update(data, PLAN_KEYS)
                    settings.save()
                    self.after_local_save(zone)
            except Exception as error:
                failed.append("%s: %s" % (dict(targets).get(zone, zone), error))
        if failed:
            QtWidgets.QMessageBox.warning(self, "Copy schedule", "Not copied to:\n" + "\n".join(failed))
        elif dialog.chosen():
            self.main.statusBar().showMessage("Schedule copied to %d %s." % (
                len(dialog.chosen()), "zone" if len(dialog.chosen()) == 1 else "zones"), 10000)

    def local_zones(self):
        others = [""] + zones.list_zones()
        if self.main.zone and self.main.zone not in others:
            others.append(self.main.zone)
        return others

    # ---- refresh -------------------------------------------------------------

    def refresh_picker(self):
        main = self.main
        entries = [(zone, (zone or "Main window") + (" (this window)" if zone == main.zone else ""))
                   for zone in self.local_zones()]
        remote = self.remote_zones()
        entries += [("@" + address, name) for address, name in remote]
        if self.plan_zone.startswith("@") and self.plan_zone not in [z for z, _ in entries]:
            entries.append((self.plan_zone, self.plan_name()))
        current = [(self.zone_pick.itemData(i), self.zone_pick.itemText(i)) for i in range(self.zone_pick.count())]
        if current != entries:
            self.zone_pick.blockSignals(True)
            self.zone_pick.clear()
            for zone, name in entries:
                self.zone_pick.addItem(name, zone)
            self.zone_pick.blockSignals(False)
        self.zone_pick.blockSignals(True)
        self.zone_pick.setCurrentIndex(max(0, self.zone_pick.findData(self.plan_zone)))
        self.zone_pick.blockSignals(False)
        self.zone_pick.setVisible(len(entries) > 1)
        self.zone_only.setText(self.plan_name())
        self.zone_only.setVisible(len(entries) <= 1)
        self.copy_button.setVisible(len(entries) > 1)

    def refresh(self):
        main = self.main
        self.resume_button.setVisible(bool(main.settings["schedule_on"] and main.manual_until and main.clock() < main.manual_until))
        try:
            settings = self.plan_settings()
        except Exception as error:
            name = self.plan_name()
            self.plan_zone, self.remote_plan = main.zone, None
            self.refresh_picker()
            QtWidgets.QMessageBox.warning(self, "Schedule", "The schedule of %s could not be opened: %s" % (name, error))
            settings = self.plan_settings()
        self.refresh_picker()
        items = sc.clean_items(settings["schedule"])
        use_hours = settings["use_hours"]
        hours = sc.clean_hours(settings["hours"])
        now = main.clock()
        self.subtitle.setText("Planning for %s. Music changes by itself at these times, every week."
                              % (self.plan_name() if self.plan_zone else "the main window"))
        self.auto.blockSignals(True)
        self.auto.setChecked(settings["schedule_on"])
        self.auto.blockSignals(False)

        playing = sc.active_item(now, items, hours if use_hours else None)
        change = sc.next_change(now, items, hours if use_hours else None)
        if not settings["schedule_on"]:
            self.now_text.setText("Schedule is off")
        elif self.plan_zone == main.zone and main.manual_until and now < main.manual_until:
            self.now_text.setText("Changed by hand · resumes at %s" % main.manual_until.strftime("%H:%M"))
        elif playing:
            self.now_text.setText("%s · %s until %s" % (playing["name"], KIND_LABEL[playing["kind"]].lower(),
                                                        sc.end_text(playing["end"])))
        elif use_hours and not sc.is_open(now, hours):
            self.now_text.setText("Closed · %s" % ("silent" if settings["closed_mode"] == "silent" else "quiet music"))
        else:
            self.now_text.setText("Nothing scheduled now · the last music keeps playing")
        upcoming = sc.active_item(change, items, hours if use_hours else None) if change else None
        if change is None:
            self.next_text.setText("No changes coming up")
        else:
            when = change.strftime("%H:%M") if change.date() == now.date() else change.strftime("%a %H:%M")
            self.next_text.setText("%s at %s" % (upcoming["name"] if upcoming else "Stop / closed", when))
        today_hours = hours[str(now.weekday())]
        if not use_hours:
            self.open_text.setText("Operating hours are off")
        elif today_hours is None:
            self.open_text.setText("Closed today")
        else:
            self.open_text.setText("%s – %s · %s when closed" % (
                today_hours[0], sc.end_text(today_hours[1]),
                "silent" if settings["closed_mode"] == "silent" else "quiet music"))

        today = now.weekday()
        for day, tab in enumerate(self.tabs):
            tab.setText("Today" if day == today else sc.DAY_SHORT[day])      # "Sat · Today" did not fit the tab
            tab.setChecked(day == self.selected_day)
        self.timeline.set_data(items, hours, use_hours, self.selected_day, now)

        date = now.date() + dt.timedelta(days=(self.selected_day - today) % 7)
        day_items = sc.items_on(self.selected_day, items, date)
        self.day_title.setText(sc.DAY_NAMES[self.selected_day] + (" (today)" if self.selected_day == today else ""))
        day_hours = hours[str(self.selected_day)]
        self.day_hours.setText("" if not use_hours else ("Closed all day" if day_hours is None else
                               "Open %s–%s" % (day_hours[0], sc.end_text(day_hours[1]))))
        self.day_table.setRowCount(len(day_items))
        for row, item in enumerate(day_items):
            when = "%s – %s" % (item["start"], sc.end_text(item["end"])) + (" · once" if item["date"] else "")
            name = item["name"]
            if use_hours:
                # Cut short by the opening hours: say what really plays (before, the line just did not play then).
                note = sc.hours_note(dict(item, days=[self.selected_day], date=""), hours)
                if note:
                    name += "  ·  " + note.split(": ", 1)[1].split(". Change")[0].split(": it ")[-1]
            cells = (when, name, KIND_LABEL[item["kind"]],
                     "%d%%" % item["volume"] if item["volume"] is not None else "—")
            for col, text in enumerate(cells):
                cell = QtWidgets.QTableWidgetItem(text)
                cell.setForeground(QtGui.QColor(KIND_EDGE[item["kind"]] if col == 2 else (TEXT if col < 2 else SOFT)))
                self.day_table.setItem(row, col, cell)
            edit = text_button("Edit", name="link")
            edit.clicked.connect(lambda _c=False, i=item["id"]: self.edit_item(i))
            delete = text_button("Delete", name="link")
            delete.setStyleSheet("color: #ff8a80;")
            delete.clicked.connect(lambda _c=False, i=item["id"]: self.delete_item(i))
            self.day_table.setCellWidget(row, 4, edit)
            self.day_table.setCellWidget(row, 5, delete)
        self.day_table.setFixedHeight(40 + 48 * max(1, len(day_items)))
        self.day_table.setVisible(bool(day_items))
        self.day_empty.setVisible(not day_items)

    def select_day(self, day):
        self.selected_day = day
        self.refresh()

    def set_automatic(self, on):
        settings = self.plan_settings()
        settings["schedule_on"] = on
        self.save_plan(settings)

    # ---- editing -------------------------------------------------------------

    def edit_item(self, item_id, one_off=False):
        settings = self.plan_settings()
        items = sc.clean_items(settings["schedule"])
        current = next((i for i in items if i["id"] == item_id), None)
        dialog = ScheduleItemDialog(self.main, settings, items, current, one_off=one_off,
                                    default_day=self.selected_day, zone=self.plan_zone or "Main window")
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        if dialog.deleted:
            self.delete_item(item_id, ask=False)
            return
        new = dialog.result_item()
        if current is None:
            new["id"] = max([i["id"] for i in items] + [0]) + 1
            items.append(new)
        else:
            new["id"] = current["id"]
            items = [new if i["id"] == current["id"] else i for i in items]
        settings["schedule"] = items
        self.save_plan(settings)

    def delete_item(self, item_id, ask=True):
        settings = self.plan_settings()
        items = sc.clean_items(settings["schedule"])
        item = next((i for i in items if i["id"] == item_id), None)
        if item is None:
            return
        if ask and QtWidgets.QMessageBox.question(
                self, "Delete", "Remove “%s” (%s–%s) from the schedule?" % (
                    item["name"], item["start"], sc.end_text(item["end"]))) != QtWidgets.QMessageBox.Yes:
            return
        settings["schedule"] = [i for i in items if i["id"] != item_id]
        self.save_plan(settings)

    def edit_announcements(self):
        try:
            settings = self.plan_settings()
        except Exception:
            return
        dialog = AnnouncementsDialog(self, settings, self.plan_name(), self)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            dialog.apply()
            self.save_plan(settings)

    def edit_hours(self):
        settings = self.plan_settings()
        dialog = OperatingHoursDialog(settings, self)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            dialog.apply()
            self.save_plan(settings)


def parse_time(text):
    """"7", "730", "7:30", "7.30", "19 30" or "07:30" -> QTime, or an invalid QTime."""
    digits = "".join(ch for ch in str(text) if ch.isdigit())
    if not digits or len(digits) > 4:
        return QtCore.QTime()
    if len(digits) <= 2:
        hour, minute = int(digits), 0
    else:
        hour, minute = int(digits[:-2]), int(digits[-2:])
    return QtCore.QTime(hour, minute) if 0 <= hour <= 23 and 0 <= minute <= 59 else QtCore.QTime()


class TimeBox(QtWidgets.QComboBox):
    """A time to pick from a list (every 30 minutes) or to type: "7", "730", "19:45" all work.
    Easier than a spin box, where the hour and the minutes are changed one at a time (owner, 8 Dec 2026)."""

    timeChanged = QtCore.Signal(QtCore.QTime)

    def __init__(self, text="07:00"):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.addItems(["%02d:%02d" % (h, m) for h in range(24) for m in (0, 30)])
        self.setMaxVisibleItems(12)
        self.setMinimumWidth(110)
        self._time = QtCore.QTime(7, 0)
        self.setTime(parse_time(text))
        self.lineEdit().editingFinished.connect(self._typed)
        self.activated.connect(lambda _i: self._typed())

    def _typed(self):
        value = parse_time(self.currentText())
        if value.isValid():
            self.setTime(value)
        else:
            self.setEditText(self._time.toString("HH:mm"))      # not a time: back to the last good one

    def time(self):
        return QtCore.QTime(self._time)

    def setTime(self, value):
        if not value.isValid():
            return
        changed = value != self._time
        self._time = QtCore.QTime(value.hour(), value.minute())
        text = self._time.toString("HH:mm")
        index = self.findText(text)
        if index >= 0:
            self.setCurrentIndex(index)
        self.setEditText(text)
        if changed:
            self.timeChanged.emit(QtCore.QTime(self._time))


def time_edit(text):
    return TimeBox(text)


class ScheduleItemDialog(QtWidgets.QDialog):
    """Add to schedule / change a schedule item."""

    def __init__(self, main, settings, items, item=None, one_off=False, default_day=0, zone=""):
        super().__init__(main)
        self.main, self.settings, self.items, self.item = main, settings, items, item
        self.deleted = False
        self.setWindowTitle("Change schedule item" if item else "Add to schedule")
        self.setStyleSheet(style_sheet() + SCHEDULE_STYLE)
        self.setFont(app_font())
        self.setMinimumWidth(580)

        kinds_box, self.kind_group, kind_buttons = segmented(["Playlist", "Live stream", "Folder"])
        self.kind_group.idClicked.connect(lambda _i: self.update_form())
        self.playlist = QtWidgets.QComboBox()
        self.playlist.setAccessibleName("Playlist")
        names = sorted((n for n in settings["playlists"] if isinstance(n, str)), key=str.lower)
        self.remote = getattr(settings, "remote", False)
        for name in names:
            self.playlist.addItem(name, name)
        if not names:
            self.playlist.addItem("No saved playlists yet: save the queue as a playlist first", "")
        self.stream = QtWidgets.QComboBox()
        self.stream.setEditable(True)
        self.stream.setAccessibleName("Stream link")
        self.stream.lineEdit().setPlaceholderText("https://… or udp://@:1234")
        streams = [] if self.remote else [(t.source, t.title) for t in getattr(main, "queue", []) if main.is_live(t)]
        if self.remote:
            streams = [(url, name) for url, name in settings["streams"]]
        for source, title in streams:
            if self.stream.findData(source) < 0:
                self.stream.addItem("%s  —  %s" % (title or source, source), source)
        self.stream.setCurrentIndex(-1)
        self.folder = QtWidgets.QLineEdit()
        self.folder.setPlaceholderText("Choose a folder of music")
        browse = text_button("Browse")
        browse.clicked.connect(self.browse)
        browse.setVisible(not self.remote)      # the folder is on the other computer: type its path
        if self.remote:
            self.folder.setPlaceholderText("Folder path on that computer")
        self.folder_row = QtWidgets.QWidget()
        self.folder_row.setObjectName("transparent")
        self.folder_row.setLayout(hbox(self.folder, browse))
        self.what_label = label("", "soft")
        for w in (self.playlist, self.stream):
            w.currentIndexChanged.connect(lambda _i: self.update_form())
        self.stream.editTextChanged.connect(lambda _t: self.update_form())
        self.folder.textChanged.connect(lambda _t: self.update_form())

        self.day_buttons = []
        for name in sc.DAY_SHORT:
            chip = QtWidgets.QPushButton(name)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.toggled.connect(lambda _on: self.update_form())
            self.day_buttons.append(chip)
        quick = []
        for text, days in (("Every day", range(7)), ("Weekdays", range(5)), ("Weekend", (5, 6))):
            button = text_button(text, name="link")
            button.clicked.connect(lambda _c=False, d=tuple(days): self.set_days(d))
            quick.append(button)
        self.start = time_edit("17:00")
        self.end = time_edit("21:00")
        self.start.timeChanged.connect(lambda _t: self.update_form())
        self.end.timeChanged.connect(lambda _t: self.update_form())
        self.once = QtWidgets.QCheckBox("Only once, on a date (one-off event)")
        self.once.toggled.connect(lambda _on: self.update_form())
        self.date = QtWidgets.QDateEdit(QtCore.QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("ddd d MMM yyyy")
        self.date.setMinimumWidth(180)

        self.set_volume = QtWidgets.QCheckBox("Set the volume to")
        self.volume = QtWidgets.QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(60)
        self.volume.setAccessibleName("Volume")
        self.volume_text = label("60%")
        self.volume_text.setFixedWidth(44)
        self.volume.valueChanged.connect(lambda v: self.volume_text.setText("%d%%" % v))
        self.set_volume.toggled.connect(lambda on: (self.volume.setEnabled(on), self.volume_text.setEnabled(on)))
        self.shuffle = QtWidgets.QCheckBox("Shuffle")

        self.warning = label("", "warning", word_wrap=True)
        self.problem = label("", "muted", word_wrap=True)
        self.hours_note = label("", "warning", word_wrap=True)
        # A clash: offer the free time of that day instead (8 Dec 2026: "the scheduler still does not work well").
        self.free_button = text_button("Use the free time instead")
        self.free_button.clicked.connect(self.use_free_time)
        self.free_button.hide()

        delete = text_button("Delete", name="link")
        delete.setStyleSheet("color: #ff8a80;")
        delete.clicked.connect(self.delete)
        delete.setVisible(item is not None)
        cancel = text_button("Cancel")
        cancel.clicked.connect(self.reject)
        self.save = text_button("Save", primary=True)
        self.save.clicked.connect(self.accept)
        self.save.setDefault(True)

        sources = QtWidgets.QStackedWidget()
        sources.addWidget(self.playlist)
        sources.addWidget(self.stream)
        sources.addWidget(self.folder_row)
        sources.setFixedHeight(46)
        self.sources = sources
        self.kind_buttons = kind_buttons

        where = label("For: %s" % (zone or getattr(main, "zone", "") or "Main window"), "soft")
        where.setToolTip("To plan another zone, choose it under “Planning for” on the schedule page.")
        form = QtWidgets.QWidget()
        form.setObjectName("transparent")
        form.setLayout(vbox(
            label("WHERE", "section"), where,
            label("WHAT PLAYS", "section"), kinds_box, self.what_label, sources,
            label("WHEN", "section"), hbox(*self.day_buttons, None, spacing=6), hbox(*quick, None, spacing=0),
            hbox(vbox(label("Start at", "soft"), self.start, spacing=4),
                 vbox(label("Play until", "soft"), self.end, spacing=4), None, spacing=16),
            hbox(self.once, self.date, None, spacing=12, margins=(0, 6, 0, 0)),
            self.hours_note, self.warning, hbox(self.free_button, None),
            label("SOUND", "section"), hbox(self.set_volume, self.volume, self.volume_text, spacing=10), self.shuffle,
            self.problem, None, spacing=10, margins=(24, 24, 24, 12)))
        # The form scrolls on a small screen, so a warning is never squeezed out of sight; the buttons stay below.
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(form)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLayout(vbox(scroll, hbox(delete, None, cancel, self.save, spacing=10, margins=(24, 8, 24, 20)), spacing=0))
        self.form = form
        screen = (main.screen() if main is not None and hasattr(main, "screen") else None) or QtWidgets.QApplication.primaryScreen()
        room = screen.availableGeometry().height() - 60 if screen else 800
        self.resize(620, max(420, min(form.sizeHint().height() + 90, room)))

        # Fill in the item being changed, or sensible starting values.
        if item:
            kind_buttons[("playlist", "stream", "folder").index(item["kind"])].setChecked(True)
            if item["kind"] == "playlist":
                index = self.playlist.findData(item["source"])
                if index < 0:
                    self.playlist.addItem(item["source"] + " (not found)", item["source"])
                    index = self.playlist.count() - 1
                self.playlist.setCurrentIndex(index)
            elif item["kind"] == "stream":
                index = self.stream.findData(item["source"])
                if index < 0:
                    self.stream.addItem("%s  —  %s" % (item["name"], item["source"]), item["source"])
                    index = self.stream.count() - 1
                self.stream.setCurrentIndex(index)
            else:
                self.folder.setText(item["source"])
            self.set_days(item["days"])
            self.start.setTime(QtCore.QTime.fromString(item["start"], "HH:mm"))
            self.end.setTime(QtCore.QTime.fromString(item["end"], "HH:mm"))
            if item["date"]:
                self.once.setChecked(True)
                self.date.setDate(QtCore.QDate.fromString(item["date"], "yyyy-MM-dd"))
            if item["volume"] is not None:
                self.set_volume.setChecked(True)
                self.volume.setValue(item["volume"])
            self.shuffle.setChecked(item["shuffle"])
        else:
            kind_buttons[0 if names else 1].setChecked(True)
            self.set_days([default_day])
            self.once.setChecked(one_off)
            start, end = sc.free_slot(default_day, items, self.open_hours())      # the first free time that day
            self.start.setTime(QtCore.QTime.fromString(start, "HH:mm"))
            self.end.setTime(QtCore.QTime.fromString("00:00" if end == "24:00" else end, "HH:mm"))
        self.volume.setEnabled(self.set_volume.isChecked())
        self.volume_text.setEnabled(self.set_volume.isChecked())
        self.update_form()

    def open_hours(self):
        return self.settings["hours"] if self.settings["use_hours"] else None

    def free_time(self, item):
        days = [QtCore.QDate.fromString(item["date"], "yyyy-MM-dd").dayOfWeek() - 1] if item["date"] else item["days"]
        others = [i for i in self.items if not self.item or i.get("id") != self.item.get("id")]
        slots = {sc.free_slot(d, others, self.open_hours()) for d in days}
        slot = slots.pop() if len(slots) == 1 else None
        return None if slot == ("17:00", "21:00") and sc.overlaps(dict(item, start="17:00", end="21:00"), others) else slot

    def use_free_time(self):
        slot = self.free_time(self.result_item())
        if slot:
            self.start.setTime(QtCore.QTime.fromString(slot[0], "HH:mm"))
            self.end.setTime(QtCore.QTime.fromString("00:00" if slot[1] == "24:00" else slot[1], "HH:mm"))

    def set_days(self, days):
        for i, chip in enumerate(self.day_buttons):
            chip.setChecked(i in days)

    def browse(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Folder of music")
        if folder:
            self.folder.setText(folder)

    def kind(self):
        return ("playlist", "stream", "folder")[max(0, self.kind_group.checkedId())]

    def source_and_name(self):
        kind = self.kind()
        if kind == "playlist":
            source = self.playlist.currentData() or ""
            return source, source
        if kind == "stream":
            text = self.stream.currentText().strip()
            data = self.stream.currentData()
            if data and self.stream.itemText(self.stream.currentIndex()) == text:
                return data, text.split("  —  ")[0]
            return text, text
        folder = self.folder.text().strip()
        return folder, os.path.basename(folder.rstrip("/\\")) or folder

    def result_item(self):
        source, name = self.source_and_name()
        return {"id": self.item["id"] if self.item else 0, "kind": self.kind(), "source": source, "name": name,
                "days": [i for i, chip in enumerate(self.day_buttons) if chip.isChecked()],
                "date": self.date.date().toString("yyyy-MM-dd") if self.once.isChecked() else "",
                "start": self.start.time().toString("HH:mm"), "end": self.end.time().toString("HH:mm"),
                "volume": self.volume.value() if self.set_volume.isChecked() else None,
                "shuffle": self.shuffle.isChecked()}

    def update_form(self):
        kind = self.kind()
        self.sources.setCurrentIndex(("playlist", "stream", "folder").index(kind))
        self.what_label.setText({"playlist": "Playlist", "stream": "Live stream (a link, or UDP / RTP)",
                                 "folder": "Folder on this computer"}[kind])
        once = self.once.isChecked()
        self.date.setVisible(once)
        for chip in self.day_buttons:
            chip.setEnabled(not once)
        item = self.result_item()
        problem = ""
        if not item["source"]:
            problem = {"playlist": "Choose a playlist.", "stream": "Enter a stream link.",
                       "folder": "Choose a folder."}[kind]
        elif kind == "stream" and "://" not in item["source"]:
            problem = "A stream link starts with http://, https://, rtsp://, udp:// or rtp://."
        elif not once and not item["days"]:
            problem = "Choose at least one day."
        elif item["start"] == item["end"]:
            problem = "Start and end times are the same."
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        others = [i for i in self.items if not self.item or i.get("id") != self.item.get("id")]
        clash = sc.overlaps(item, others) if not problem else []
        if clash:
            names = ", ".join("%s (%s–%s)" % (c["name"], c["start"], sc.end_text(c["end"])) for c in clash[:3])
            self.warning.setText("This takes over from %s while they overlap%s." % (
                names, " (a one-off event always plays)" if item["date"] else ", because it is the newer one"))
        self.warning.setVisible(bool(clash))
        slot = self.free_time(item) if clash else None
        self.free_button.setVisible(bool(slot))
        if slot:
            self.free_button.setText("Use the free time instead: %s–%s" % slot)
        note = sc.hours_note(item, self.open_hours()) if not problem else ""
        self.hours_note.setText(note)
        self.hours_note.setVisible(bool(note))
        self.save.setEnabled(not problem)

    def delete(self):
        self.deleted = True
        self.accept()


class OperatingHoursDialog(QtWidgets.QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Operating hours")
        self.setStyleSheet(style_sheet() + SCHEDULE_STYLE + "QFrame#row { border-bottom: 1px solid #2a2a2d; }")
        self.setFont(app_font())
        self.setMinimumWidth(600)
        hours = sc.clean_hours(settings["hours"])
        self.use = QtWidgets.QCheckBox("Use operating hours: play the schedule only while open")
        self.use.setChecked(settings["use_hours"])
        self.use.toggled.connect(self.update_form)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        for col, text in enumerate(("DAY", "OPEN", "FROM", "UNTIL")):
            grid.addWidget(label(text, "section"), 0, col)
        self.rows = []
        for day in range(7):
            value = hours[str(day)]
            is_open = QtWidgets.QCheckBox()
            is_open.setAccessibleName("%s open" % sc.DAY_NAMES[day])
            is_open.setChecked(value is not None)
            start = time_edit(value[0] if value else "07:00")
            end = time_edit(value[1] if value else "23:00")
            closed = label("Closed all day", "muted")
            is_open.toggled.connect(self.update_form)
            grid.addWidget(label(sc.DAY_NAMES[day]), day + 1, 0)
            grid.addWidget(is_open, day + 1, 1)
            grid.addWidget(start, day + 1, 2)
            grid.addWidget(end, day + 1, 3)
            grid.addWidget(closed, day + 1, 2, 1, 2)
            self.rows.append((is_open, start, end, closed))
        # The same hours for every day in one step, with the usual choices one click away.
        self.all_from, self.all_until = time_edit("07:00"), time_edit("23:00")
        self.all_from.setAccessibleName("Every day from")
        self.all_until.setAccessibleName("Every day until")
        set_all = text_button("Set every day")
        set_all.clicked.connect(lambda: self.set_every_day(self.all_from.time(), self.all_until.time()))
        always = text_button("Open 24 hours")
        always.clicked.connect(lambda: self.set_every_day(QtCore.QTime(0, 0), QtCore.QTime(0, 0)))
        self.quick = vbox(label("EVERY DAY", "section"),
                          hbox(label("From"), self.all_from, label("until"), self.all_until, None, spacing=8),
                          hbox(set_all, always, None, spacing=8),
                          spacing=8)
        self.silent = QtWidgets.QRadioButton("Silent")
        self.quiet = QtWidgets.QRadioButton("Play the fallback folder quietly (20%)")
        (self.quiet if settings["closed_mode"] == "quiet" else self.silent).setChecked(True)
        self.quiet_note = label("", "muted", word_wrap=True)
        if not settings["fallback_folder"]:
            self.quiet_note.setText("Choose a fallback folder in Settings first.")
        cancel = text_button("Cancel")
        cancel.clicked.connect(self.reject)
        save = text_button("Save", primary=True)
        save.clicked.connect(self.accept)
        save.setDefault(True)
        self.hours_box = QtWidgets.QWidget()
        self.hours_box.setObjectName("transparent")
        self.hours_box.setLayout(vbox(self.quick, label("EACH DAY", "section"), grid, label("WHEN CLOSED", "section"), self.silent, self.quiet,
                                      self.quiet_note, spacing=8))
        note = label("A closing time at or before the opening time means open past midnight "
                     "(for example 18:00 – 02:00).", "muted", word_wrap=True)
        note.setStyleSheet("font-size: 12px;")
        body = QtWidgets.QWidget()
        body.setObjectName("transparent")
        body.setLayout(vbox(self.use, self.hours_box, note, None, spacing=14, margins=(24, 24, 24, 8)))
        scroll = QtWidgets.QScrollArea()             # a short laptop screen scrolls instead of squeezing the days
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.setLayout(vbox(scroll, hbox(None, cancel, save, margins=(24, 8, 24, 20)), spacing=0))
        self.resize(600, 820)
        self.update_form()

    def set_every_day(self, start, end):
        for is_open, day_start, day_end, _closed in self.rows:
            is_open.setChecked(True)
            day_start.setTime(start)
            day_end.setTime(end)
        self.update_form()

    def update_form(self, *_args):
        self.hours_box.setEnabled(self.use.isChecked())
        for is_open, start, end, closed in self.rows:
            on = is_open.isChecked()
            start.setVisible(on)
            end.setVisible(on)
            closed.setVisible(not on)

    def apply(self):
        self.settings["use_hours"] = self.use.isChecked()
        self.settings["hours"] = {str(day): ([start.time().toString("HH:mm"), end.time().toString("HH:mm")]
                                             if is_open.isChecked() else None)
                                  for day, (is_open, start, end, _closed) in enumerate(self.rows)}
        self.settings["closed_mode"] = "quiet" if self.quiet.isChecked() else "silent"


class RemotePlan(dict):
    """The schedule of a zone at another computer, as fetched over the network. save() sends it back."""

    remote = True

    def __init__(self, page, address, data):
        super().__init__(data)
        self.page, self.address = page, address

    def save(self):
        key = self.page.main.settings["network_key"]
        data = {name: self[name] for name in PLAN_KEYS}
        answer = netcontrol.call_waiting(lambda: netcontrol.command(self.address, key, "set_plan", data))
        self.update(answer)


class CopyScheduleDialog(QtWidgets.QDialog):
    """Pick the zones that get a copy of a schedule."""

    def __init__(self, source_name, targets, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Copy schedule")
        self.setStyleSheet(style_sheet() + SCHEDULE_STYLE)
        self.setFont(app_font())
        self.setMinimumWidth(460)
        self.boxes = []
        rows = []
        for zone, name in targets:
            box = QtWidgets.QCheckBox(name.replace("&", "&&"))     # show "&" as it is, not as a shortcut
            box.setProperty("zone", zone)
            self.boxes.append(box)
            rows.append(box)
        intro = label("Give these zones the same schedule and operating hours as %s. Their own schedule is "
                      "replaced." % source_name, "soft", word_wrap=True)
        note = label("Playlists are found by name: make sure each zone has playlists with the same names. "
                     "Folders must exist at the same place on each computer.", "muted", word_wrap=True)
        note.setStyleSheet("font-size: 12px;")
        empty = label("There are no other zones yet. Add zones in Settings, or turn on zone control at your "
                      "other outlets so they appear in the zone controller.", "muted", word_wrap=True)
        empty.setVisible(not targets)
        self.ok = text_button("Copy", primary=True)
        self.ok.clicked.connect(self.accept)
        self.ok.setEnabled(False)
        cancel = text_button("Cancel")
        cancel.clicked.connect(self.reject)
        for box in self.boxes:
            box.toggled.connect(lambda _on: self.ok.setEnabled(bool(self.chosen())))
        self.setLayout(vbox(label("Copy schedule", "heading"), intro, *rows, empty, note,
                            hbox(None, cancel, self.ok, spacing=10), spacing=12, margins=(24, 24, 24, 24)))

    def chosen(self):
        return [box.property("zone") for box in self.boxes if box.isChecked()]


class AnnouncementItemDialog(QtWidgets.QDialog):
    """Add or change one announcement: a sound file or link, days and times."""

    def __init__(self, item=None, parent=None, remote=False):
        super().__init__(parent)
        self.setWindowTitle("Change announcement" if item else "Add announcement")
        self.setStyleSheet(style_sheet() + SCHEDULE_STYLE)
        self.setFont(app_font())
        self.setMinimumWidth(560)
        item = item or {"name": "", "source": "", "days": list(range(7)), "times": []}
        self.name = QtWidgets.QLineEdit(item["name"])
        self.name.setPlaceholderText("e.g. Happy hour starts")
        self.source = QtWidgets.QLineEdit(item["source"])
        self.source.setPlaceholderText("Sound file path on that computer, or a link" if remote else
                                       "Sound file, or a link")
        browse = text_button("Browse")
        browse.clicked.connect(self.browse)
        browse.setVisible(not remote)
        self.chips = []
        for i, name in enumerate(sc.DAY_SHORT):
            chip = QtWidgets.QPushButton(name)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setChecked(i in item["days"])
            chip.toggled.connect(lambda _on: self.check())
            self.chips.append(chip)
        self.times = QtWidgets.QLineEdit(", ".join(item["times"]))
        self.times.setPlaceholderText("e.g. 11:30, 17:00, 21:45")
        self.times.textChanged.connect(lambda _t: self.check())
        self.name.textChanged.connect(lambda _t: self.check())
        self.source.textChanged.connect(lambda _t: self.check())
        self.problem = label("", "muted", word_wrap=True)
        self.ok = text_button("Save", primary=True)
        self.ok.clicked.connect(self.accept)
        cancel = text_button("Cancel")
        cancel.clicked.connect(self.reject)
        form = QtWidgets.QFormLayout()
        form.setVerticalSpacing(12)
        form.setHorizontalSpacing(16)
        form.addRow(label("Name", "soft"), self.name)
        form.addRow(label("Sound", "soft"), hbox(self.source, browse))
        form.addRow(label("Days", "soft"), hbox(*self.chips, None, spacing=6))
        form.addRow(label("Times", "soft"), self.times)
        self.setLayout(vbox(label("Announcement", "heading"),
                            label("The music goes down while it plays, then comes back up. Announcements do not "
                                  "play while the venue is closed.", "soft", word_wrap=True),
                            form, self.problem, hbox(None, cancel, self.ok, spacing=10),
                            spacing=14, margins=(24, 24, 24, 24)))
        self.check()

    def browse(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Announcement sound", "",
                                                        "Sound (*.mp3 *.m4a *.wav *.ogg *.flac *.aac *.opus);;All files (*)")
        if path:
            self.source.setText(path)
            if not self.name.text().strip():
                self.name.setText(os.path.splitext(os.path.basename(path))[0])

    def result_item(self):
        return {"name": self.name.text().strip() or os.path.basename(self.source.text().strip()),
                "source": self.source.text().strip(), "date": "",
                "days": [i for i, chip in enumerate(self.chips) if chip.isChecked()],
                "times": [t.strip().zfill(5) for t in self.times.text().replace(";", ",").split(",") if t.strip()]}

    def check(self):
        item = dict(self.result_item(), id=1)
        bad = [t for t in item["times"] if sc.minutes(t) is None or sc.minutes(t) >= 24 * 60]
        if not item["source"]:
            text = "Choose the sound to play."
        elif bad:
            text = "Times must look like 17:00 (not %s)." % ", ".join(bad)
        elif not item["times"]:
            text = "Type at least one time."
        elif not item["days"]:
            text = "Choose at least one day."
        else:
            text = ""
        self.problem.setText(text)
        self.ok.setEnabled(not text and sc.clean_announcement(item) is not None)


class AnnouncementsDialog(QtWidgets.QDialog):
    """All announcements of the zone being planned, and how far the music goes down."""

    def __init__(self, page, settings, zone_name, parent=None):
        super().__init__(parent)
        self.page, self.settings = page, settings
        self.remote = getattr(settings, "remote", False)
        self.items = sc.clean_announcements(settings["announcements"])
        self.setWindowTitle("Announcements")
        self.setStyleSheet(style_sheet() + SCHEDULE_STYLE)
        self.setFont(app_font())
        self.setMinimumSize(720, 460)
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setObjectName("tracks")
        self.table.setHorizontalHeaderLabels(["NAME", "DAYS", "TIMES", "", ""])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for col, width in ((1, 150), (2, 150), (3, 70), (4, 80)):
            header.setSectionResizeMode(col, QtWidgets.QHeaderView.Fixed)
            self.table.setColumnWidth(col, width)
        self.empty = label("No announcements yet. Add one, e.g. “Happy hour starts” at 17:00 every day.", "muted",
                           word_wrap=True)
        self.duck = QtWidgets.QSpinBox()
        self.duck.setRange(0, 80)
        self.duck.setSuffix(" %")
        self.duck.setFixedWidth(90)
        try:
            self.duck_owner = settings
            self.duck.setValue(int(settings["announce_duck"]))
        except KeyError:
            self.duck.setValue(20)
        add = text_button("Add announcement", primary=True)
        add.clicked.connect(lambda: self.edit(None))
        done = text_button("Done")
        done.clicked.connect(self.accept)
        self.setLayout(vbox(label("Announcements · %s" % zone_name, "heading"),
                            label("Short messages or jingles at set times, played over the music.", "soft",
                                  word_wrap=True),
                            self.table, self.empty,
                            hbox(label("Music volume during an announcement", "soft"), self.duck, None, add, done,
                                 spacing=10),
                            spacing=12, margins=(24, 24, 24, 24)))
        self.fill()

    def fill(self):
        self.table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            days = "Every day" if len(item["days"]) == 7 else ", ".join(sc.DAY_SHORT[d] for d in item["days"])
            for col, text in enumerate((item["name"], days, ", ".join(item["times"]))):
                cell = QtWidgets.QTableWidgetItem(text)
                cell.setToolTip(item["source"] if col == 0 else text)
                self.table.setItem(row, col, cell)
            edit = text_button("Edit", name="link")
            edit.clicked.connect(lambda _c=False, i=item["id"]: self.edit(i))
            delete = text_button("Delete", name="link")
            delete.setStyleSheet("color: #ff8a80;")
            delete.clicked.connect(lambda _c=False, i=item["id"]: self.delete(i))
            self.table.setCellWidget(row, 3, edit)
            self.table.setCellWidget(row, 4, delete)
        self.table.setVisible(bool(self.items))
        self.empty.setVisible(not self.items)

    def edit(self, item_id):
        current = next((i for i in self.items if i["id"] == item_id), None)
        dialog = AnnouncementItemDialog(current, self, remote=self.remote)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        new = dialog.result_item()
        if current is None:
            new["id"] = max([i["id"] for i in self.items] + [0]) + 1
            self.items.append(new)
        else:
            new["id"] = current["id"]
            self.items = [new if i["id"] == item_id else i for i in self.items]
        self.items = sc.clean_announcements(self.items)
        self.fill()

    def delete(self, item_id):
        self.items = [i for i in self.items if i["id"] != item_id]
        self.fill()

    def apply(self):
        """Put the announcements into the planned settings (the caller saves them)."""
        self.settings["announcements"] = self.items
        try:
            self.settings["announce_duck"] = self.duck.value()
        except KeyError:
            pass
