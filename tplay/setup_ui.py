"""Business setup: shown the first time T-Play opens, and from Settings → Business."""

from PySide6 import QtWidgets
from PySide6.QtCore import Qt

from . import business
from .widgets import ACCENT, app_font, label, style_sheet, text_button

CARD_STYLE = """
QPushButton#typecard { background: #232326; border: 1px solid #3a3a3d; border-radius: 10px; padding: 10px 14px;
                       text-align: left; font-size: 14px; font-weight: 600; min-height: 34px; }
QPushButton#typecard:hover { border-color: #5a5a5f; }
QPushButton#typecard:checked { border: 2px solid %s; background: #2e2618; }
""" % ACCENT


def hbox(*items, spacing=8):
    layout = QtWidgets.QHBoxLayout()
    layout.setSpacing(spacing)
    layout.setContentsMargins(0, 0, 0, 0)
    for item in items:
        if item is None:
            layout.addStretch(1)
        else:
            layout.addWidget(item)
    return layout


class BusinessSetupDialog(QtWidgets.QDialog):
    def __init__(self, settings, parent=None, first=True):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Set up T-Play" if first else "Business")
        self.setStyleSheet(style_sheet() + CARD_STYLE)
        self.setFont(app_font())
        self.setMinimumWidth(620)

        heading = label("Welcome to T-Play" if first else "Your business", "heading")
        intro = label("Part of the Talio Enterprise Suite. Tell T-Play what kind of business it plays music for. "
                      "You can change this later in Settings.", "soft", word_wrap=True)
        self.group = QtWidgets.QButtonGroup(self)
        self.group.setExclusive(True)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(10)
        self.cards = {}
        for i, (key, info) in enumerate(business.TYPES.items()):
            card = QtWidgets.QPushButton(info[0].replace("&", "&&"))
            card.setObjectName("typecard")
            card.setCheckable(True)
            card.setCursor(Qt.PointingHandCursor)
            card.setProperty("kind", key)
            self.group.addButton(card)
            self.cards[key] = card
            grid.addWidget(card, i // 3, i % 3)
        self.group.buttonClicked.connect(lambda _b: self.update_form())

        self.business_name = QtWidgets.QLineEdit(settings["business_name"])
        self.business_name.setPlaceholderText("e.g. Riverside Grand")
        self.place_label = label("", "soft")
        self.place_name = QtWidgets.QLineEdit(settings["outlet_name"])
        self.ideas = label("", "muted", word_wrap=True)
        self.ideas.setStyleSheet("font-size: 12px;")
        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.addRow(label("Business name", "soft"), self.business_name)
        form.addRow(self.place_label, self.place_name)
        # The location's join code from Talio (8 Dec 2026): with it this computer joins that location at once, already
        # approved, and takes the business and location names from Talio.
        self.join_code = QtWidgets.QLineEdit(settings["talio_join_code"])
        self.join_code.setPlaceholderText("e.g. K7QF-2M9X (optional)")
        self.join_code.setToolTip("From Talio › T-Play › Locations & players. Leave empty to set up by hand.")
        form.addRow(label("Join code from Talio", "soft"), self.join_code)
        self.join_code.textChanged.connect(lambda _t: self.update_form())

        self.done_button = text_button("Start using T-Play" if first else "Save", primary=True)
        self.done_button.clicked.connect(self.save)
        later = text_button("Skip for now" if first else "Cancel")
        later.clicked.connect(self.skip if first else self.reject)

        layout = QtWidgets.QVBoxLayout()
        layout.setContentsMargins(28, 28, 28, 24)
        layout.setSpacing(14)
        for item in (heading, intro, label("TYPE OF BUSINESS", "section")):
            layout.addWidget(item)
        layout.addLayout(grid)
        layout.addSpacing(6)
        layout.addLayout(form)
        layout.addWidget(self.ideas)
        self.start_with_computer = None
        if first:
            # A venue's music computer must play again after a restart or power cut without anyone touching it.
            self.start_with_computer = QtWidgets.QCheckBox("Start T-Play and the music when this computer starts")
            self.start_with_computer.setChecked(True)
            layout.addWidget(self.start_with_computer)
        layout.addSpacing(6)
        layout.addLayout(hbox(None, later, self.done_button, spacing=10))
        self.setLayout(layout)

        current = settings["business_type"] if settings["business_type"] in business.TYPES else ""
        if current:
            self.cards[current].setChecked(True)
        self.update_form()

    def kind(self):
        button = self.group.checkedButton()
        return button.property("kind") if button else ""

    def update_form(self):
        kind = self.kind()
        if not kind and self.join_code.text().strip():
            kind = business.DEFAULT        # a join code is enough: Talio knows the business
        place = business.place(kind or business.DEFAULT, capital=True)
        self.place_label.setText("This %s's name" % place.lower())
        self.place_name.setPlaceholderText({"hotel": "e.g. Main hotel", "retail": "e.g. Central store",
                                            "restaurant": "e.g. Riverside", "fitness": "e.g. City club"}
                                           .get(kind, "e.g. Main %s" % place.lower()))
        self.ideas.setText(("Zones for a %s often include: %s. Each zone can play its own music." % (
            business.name(kind).lower(), ", ".join(business.zone_ideas(kind)))) if kind else
            "Choose the type of business to continue.")
        self.done_button.setEnabled(bool(kind))

    def save(self):
        s = self.settings
        s["business_type"] = self.kind() or (business.DEFAULT if self.join_code.text().strip() else "")
        s["business_name"] = self.business_name.text().strip()
        s["outlet_name"] = self.place_name.text().strip()
        from .talio import clean_code
        code = clean_code(self.join_code.text())
        if code:
            s["talio_join_code"] = code
            s["talio_on"] = True
        s["setup_done"] = True
        if self.start_with_computer is not None and self.start_with_computer.isChecked():
            starter = getattr(self.parent(), "set_startup", None)
            if starter:
                starter(True)                    # the login entry, start_at_login and autoplay_on_start
                check = getattr(self.parent(), "startup_check", None)
                if check is not None:
                    check.blockSignals(True)
                    check.setChecked(True)
                    check.blockSignals(False)
        try:
            s.save()
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "Not saved", "T-Play could not save its settings in %s (%s). "
                                          "It will ask again next time." % (s.directory, error))
        self.accept()

    def skip(self):
        self.settings["setup_done"] = True       # don't ask again; Settings → Business sets it up later
        try:
            self.settings.save()
        except OSError:
            pass
        self.reject()
