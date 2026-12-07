"""Save a picture of every T-Play screen, with sample songs, into a folder.

    python tools/screenshots.py shots/

Used by the build to check that T-Play looks the same on Windows, macOS and Linux.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TPLAY_HOME", os.path.join(os.path.abspath(sys.argv[1]), "_settings"))

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication(sys.argv[:1])

from tplay.settings import Settings  # noqa: E402
from tplay.ui import AboutDialog, MainWindow, NetworkStreamDialog, SettingsDialog  # noqa: E402
from tplay.widgets import app_font  # noqa: E402


class SamplePlayer:
    """Stands in for the audio engine so the pictures show a song playing at 1:01 of 4:04."""
    available, error, tags = True, "", {}

    def play(self, source): return True
    def is_playing(self): return True
    def ended(self): return False
    def failed(self): return False
    def pause(self): pass
    def resume(self): pass
    def stop(self): pass
    def position(self): return 0.25
    def set_position(self, fraction): pass
    def time_ms(self): return 61000
    def length_ms(self): return 244000
    def meta(self): return {}
    def buffer_percent(self): return 62
    def error_text(self): return ""
    def set_volume(self, percent): pass
    def set_rate(self, rate): pass
    def set_output(self, device_id): return True

    @staticmethod
    def outputs(): return []


def main(folder):
    os.makedirs(folder, exist_ok=True)
    app.setFont(app_font())
    app.setStyle("Fusion")
    settings = Settings()
    settings["autoplay_on_start"] = False
    rows = [("Paper Lanterns", "Lumen Row", "Slow Rivers", 212000), ("Harbour Lights", "Lumen Row", "Slow Rivers", 245000),
            ("Tin Roof Rain", "Odd Meridian", "Field Notes", 178000), ("Blue Hour", "Sela Marsh", "Afterglow", 227000),
            ("Quiet Engines", "Odd Meridian", "Field Notes", 312000), ("Second Sunrise", "Sela Marsh", "Afterglow", 200000)]
    settings["queue"] = [{"source": "/music/%d.mp3" % i, "title": t, "artist": a, "album": al, "duration_ms": d}
                         for i, (t, a, al, d) in enumerate(rows)]
    settings["queue"].append({"source": "https://muxu.mewstream.com/proxy/rpvspa?mp=/stream",
                              "title": "La Résidence Phou Vao Luang Prabang - Spa"})
    settings["playlists"] = {"Morning focus": settings["queue"][:3], "Night drive": settings["queue"][3:6]}
    window = MainWindow(settings, SamplePlayer())
    for timer in (window.timer, window.update_timer, window.first_update_check, window.info_timer):
        timer.stop()
    window.play_index(1)
    window.tick()
    window.table.selectRow(4)
    window.resize(1280, 860)
    window.show()

    def shot(widget, name):
        for _ in range(5):
            app.processEvents()
        widget.grab().save(os.path.join(folder, name + ".png"))

    shot(window, "1-main")
    window.show_page(window.PAGE_ALBUMS)
    shot(window, "2-albums")
    window.show_now_playing()
    shot(window, "3-now-playing")
    window.show_library()
    window.show_page(window.PAGE_SONGS)
    window.toggle_widget()
    shot(window.widget, "4-desktop-widget")
    for name, dialog in (("5-settings", SettingsDialog(settings, window)), ("6-about", AboutDialog(window)),
                         ("7-network-stream", NetworkStreamDialog(window))):
        dialog.show()
        shot(dialog, name)
        dialog.close()
    window.resize(960, 600)
    shot(window, "8-main-small-window")
    window.show_now_playing()
    shot(window, "9-now-playing-small-window")
    window.show_library()
    window.quitting = True
    window.widget.close()
    window.close()


if __name__ == "__main__":
    main(sys.argv[1])
