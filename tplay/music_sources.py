"""Where a business can get music it may play in public. Shown from the sidebar: Sources → Legal music."""

from PySide6 import QtWidgets
from PySide6.QtCore import Qt

from .widgets import app_font, label, style_sheet, text_button

# (name, what it is, link). Prices and terms change: each business checks them itself.
SOURCES = [
    ("Jamendo Licensing (in-store)", "Background music for shops and venues from independent artists, sold per "
     "venue per year. Its own player app; check whether downloads may be played in T-Play.",
     "https://licensing.jamendo.com/en/in-store/pricing"),
    ("Epidemic Sound for business", "Royalty-free music for venues, sold through local partners (including in "
     "Bangkok). Ask the partner whether its music may be played in T-Play.",
     "https://www.epidemicsound.com/in-store-music/"),
    ("Your own recordings and local artists", "Music you made, or bought with written permission from the artist "
     "or label to play in your venue. Keep the permission letter.", ""),
    ("Licensed internet radio", "A radio station's stream is still a public performance: the venue needs its local "
     "licence. Ask the station too.", ""),
    ("Your local collecting society", "Laos: LASCAP (no venue fees yet; expected from about 2027). Vietnam: VCPMC "
     "and RIAV. Thailand: several societies. Singapore: COMPASS. Malaysia: MACP, PPM and RPM.", ""),
]

NOTE = ("Spotify, YouTube and Apple Music are for personal use only and may not be played in a business. "
        "T-Play's play log (Settings → Playback) records what played, for licence reports. This list is "
        "information, not legal advice.")


class MusicSourcesDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Legal music for your business")
        self.setStyleSheet(style_sheet())
        self.setFont(app_font())
        self.setFixedWidth(660)
        layout = QtWidgets.QVBoxLayout()
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label("Legal music for your business", "heading"))
        intro = label("T-Play plays music you choose. Playing music in public needs permission: these are places "
                      "to get it.", "soft", word_wrap=True)
        layout.addWidget(intro)
        import html
        parts = []
        for name, text, url in SOURCES:
            link = ' &nbsp;<a href="%s" style="color: #ff8a1f; text-decoration: none;">Open ›</a>' % html.escape(url) \
                if url else ""
            parts.append('<p style="margin: 0 0 14px 0;"><span style="font-weight: 650; color: #f5f5f7;">%s</span>%s'
                         '<br><span style="color: #a1a1a6;">%s</span></p>' % (html.escape(name), link,
                                                                              html.escape(text)))
        self.list = QtWidgets.QLabel("".join(parts))
        self.list.setTextFormat(Qt.RichText)
        self.list.setWordWrap(True)
        self.list.setOpenExternalLinks(True)
        self.list.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.list.setFont(app_font())
        self.list.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.list.setFixedWidth(578)                  # fixed, so the full wrapped height can be worked out
        self.list.setMinimumHeight(int(self.list.heightForWidth(578) * 1.2) + 24)   # room for the styled font
        box = QtWidgets.QFrame()
        box.setObjectName("panel")
        inner = QtWidgets.QVBoxLayout()
        inner.setContentsMargins(16, 14, 16, 0)
        inner.addWidget(self.list)
        box.setLayout(inner)
        layout.addWidget(box)
        note = label(NOTE, "muted", word_wrap=True)
        note.setStyleSheet("font-size: 12px;")
        layout.addWidget(note)
        close = text_button("Close", primary=True)
        close.clicked.connect(self.accept)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.setLayout(layout)
