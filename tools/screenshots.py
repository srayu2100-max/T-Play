"""Save a picture of every T-Play screen, with sample songs, into a folder.

    python tools/screenshots.py shots/

Used by the build to check that T-Play looks the same on Windows, macOS and Linux.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TPLAY_HOME", os.path.join(os.path.abspath(sys.argv[1]), "_settings"))
os.environ.setdefault("TPLAY_NO_TALIO", "1")      # pictures for checking, not a venue: never join Talio

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication(sys.argv[:1])

from tplay.settings import Settings  # noqa: E402
from tplay.ui import AboutDialog, MainWindow, NetworkStreamDialog, SettingsDialog  # noqa: E402
from tplay.widgets import app_font  # noqa: E402


class SamplePlayer:
    """Stands in for the audio engine so the pictures show a song playing at 1:01 of 4:04."""
    available, error, tags = True, "", {}

    def play(self, source, fade_ms=0, gain=1.0): return True
    def set_gain(self, gain): pass
    def fading(self): return False
    def announce(self, source, duck_percent=20): return True
    def announcing(self): return False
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
    lobby = "https://muxu.mewstream.com/proxy/rpvpoo?mp=/stream"
    brasserie = "https://muxu.mewstream.com/proxy/rpvbra?mp=/stream"
    def slot(i, kind, source, name, days, start, end, volume=None):
        return {"id": i, "kind": kind, "source": source, "name": name, "days": days, "date": "", "start": start,
                "end": end, "volume": volume, "shuffle": False}
    settings["schedule"] = [
        slot(1, "playlist", "Morning focus", "Morning focus", [0, 1, 2, 3, 4], "07:00", "10:00", 40),
        slot(2, "stream", lobby, "Lobby", [0, 1, 2, 3, 4], "10:00", "17:00", 50),
        slot(3, "playlist", "Night drive", "Night drive", [0, 1, 2, 3, 4], "17:00", "21:00", 60),
        slot(4, "stream", brasserie, "La Brasserie", [0, 1, 2, 3], "21:00", "23:00", 55),
        slot(5, "playlist", "Night drive", "Friday night", [4], "21:00", "00:00", 65),
        slot(6, "stream", "https://muxu.mewstream.com/proxy/rpvspa?mp=/stream", "Spa", [5, 6], "08:00", "12:00", 40),
        slot(7, "playlist", "Night drive", "Night drive", [5], "18:00", "00:00", 65),
        slot(8, "folder", "/music/Lounge", "Lounge", [6], "12:00", "22:00", 50)]
    settings["use_hours"] = True
    settings["hours"] = {"0": ["07:00", "23:00"], "1": ["07:00", "23:00"], "2": ["07:00", "23:00"],
                         "3": ["07:00", "23:00"], "4": ["07:00", "00:00"], "5": ["08:00", "00:00"],
                         "6": ["08:00", "22:00"]}
    settings["business_type"], settings["business_name"], settings["setup_done"] = "hotel", "Riverside Grand", True
    window = MainWindow(settings, SamplePlayer())
    for timer in (window.timer, window.update_timer, window.first_update_check, window.info_timer,
                  window.schedule_timer, window.first_schedule_run):
        timer.stop()
    import datetime as dt
    window.clock = lambda: dt.datetime(2026, 12, 7, 14, 28)   # a Monday afternoon, as in the design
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
    window.show_page(window.PAGE_SCHEDULE)
    shot(window, "10-schedule")
    from tplay.schedule_ui import OperatingHoursDialog, ScheduleItemDialog
    items = settings["schedule"]
    for name, dialog in (("11-add-to-schedule", ScheduleItemDialog(window, settings, items, items[2])),
                         ("12-operating-hours", OperatingHoursDialog(settings, window))):
        dialog.show()
        shot(dialog, name)
        dialog.close()
    # Zone controller with outlets like the design (sample answers; no network needed).
    page = window.zones_page
    page.ask = page.poll = lambda *a: None
    settings["network_key"], settings["control_on"] = "K7QM-4XPA-93RD-2WEF", True

    def zone(name, outlet, state, kind, title, artist, schedule, volume, muted=False):
        return {"zone": name, "outlet": outlet, "state": state, "kind": kind, "title": title, "artist": artist,
                "schedule": schedule, "volume": volume, "muted": muted, "playlists": ["Evening lounge"],
                "streams": [["http://muxu.mewstream.com:8090/stream", "Lobby radio"]]}
    samples = {
        "192.168.1.20:47810": zone("Lobby", "Main hotel", "playing", "stream", "Lobby radio", "Lumen Row — Glass Harbour",
                                   "By schedule · until 23:00", 45),
        "192.168.1.20:47811": zone("La Brasserie & Pool", "Main hotel", "playing", "playlist", "Evening lounge",
                                   "Halden — Low Tide", "By schedule · until 22:00", 60),
        "192.168.1.21:47810": zone("Spa", "Main hotel", "paused", "stream", "Spa radio", "", "Closed", 30, True),
        "10.8.0.5:47810": zone("Café", "City outlet", "playing", "playlist", "Morning focus", "Maren Vale — Paper Sun",
                               "By schedule · until 17:00", 50),
        "10.8.1.9:47810": None,
    }
    for address, status in samples.items():
        page.zones[address] = {"status": status, "remote": not address.startswith("192."), "seen": 1,
                               "error": "" if status else "timed out",
                               "outlet": "Riverside bar" if not status else status["outlet"]}
    page.names["10.8.1.9:47810"] = "Riverside bar"
    page.zones["10.8.1.9:47810"].update(problem="is not connected", alerted=True,
                                        since=dt.datetime(2026, 12, 7, 14, 21).timestamp())
    page.update_alert_box()
    window.show_page(window.PAGE_ZONES)
    shot(window, "13-zone-controller")
    page.choose_outlet("Main hotel")
    shot(window, "14-zone-controller-outlet")
    page.choose_outlet("\x00all")
    from tplay.setup_ui import BusinessSetupDialog
    fresh = Settings(os.path.join(folder, "_setup"))
    setup = BusinessSetupDialog(fresh, window)
    setup.cards["hotel"].setChecked(True)
    setup.business_name.setText("Riverside Grand")
    setup.place_name.setText("Main hotel")
    setup.update_form()
    setup.show()
    shot(setup, "17-business-setup")
    setup.close()
    from tplay.schedule_ui import AnnouncementsDialog
    settings["announcements"] = [
        {"id": 1, "name": "Happy hour starts", "source": "/music/happy-hour.mp3", "days": [0, 1, 2, 3, 4, 5, 6],
         "date": "", "times": ["17:00"]},
        {"id": 2, "name": "Pool closes soon", "source": "/music/pool.mp3", "days": [5, 6], "date": "",
         "times": ["18:45", "21:45"]}]
    ann = AnnouncementsDialog(window.schedule_page, settings, "Main window", window)
    ann.show()
    shot(ann, "18-announcements")
    ann.close()
    from tplay.music_sources import MusicSourcesDialog
    legal = MusicSourcesDialog(window)
    legal.show()
    shot(legal, "19-legal-music")
    legal.close()
    from tplay.schedule_ui import CopyScheduleDialog
    copy = CopyScheduleDialog("Main window", [("Spa", "Spa"), ("@192.168.1.20:47811", "La Brasserie & Pool · Main hotel"),
                                              ("@10.8.0.5:47810", "Café · City outlet")], window)
    copy.boxes[1].setChecked(True)
    copy.show()
    shot(copy, "16-copy-schedule")
    copy.close()
    window.show_page(window.PAGE_SONGS)
    window.resize(960, 600)
    window.show_page(window.PAGE_ZONES)
    shot(window, "15-zone-controller-small-window")
    window.show_page(window.PAGE_SONGS)
    shot(window, "8-main-small-window")
    window.show_now_playing()
    shot(window, "9-now-playing-small-window")
    window.show_library()
    window.quitting = True
    window.widget.close()
    window.close()


if __name__ == "__main__":
    main(sys.argv[1])
