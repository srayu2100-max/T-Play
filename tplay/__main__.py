"""Start T-Play:  python -m tplay  [--autoplay] [--background] [--smoke-test [FILE_OR_LINK]]"""

import argparse
import os
import sys


def smoke_test(app, source=""):
    """Check playback with the real player, then exit. Exit code 0 means it works.

    With no source, plays a short generated sound to its end. With a file or link
    (such as a radio stream), plays it for 5 seconds.
    """
    import math
    import os
    import struct
    import tempfile
    import wave

    from PySide6 import QtCore

    from .player import Player

    player = Player()
    if not player.available:
        print("Audio engine could not start:", player.error)
        return 2
    if source:
        player.set_volume(0)
        player.play(source)
        clock = QtCore.QElapsedTimer()
        clock.start()
        while not player.failed() and player.time_ms() < 5000 and clock.elapsed() < 30000:
            app.processEvents()
        ok = player.time_ms() >= 5000 and not player.failed()
        print("%s: %s, played %.1f s" % (source, "OK" if ok else "FAILED", player.time_ms() / 1000))
        player.stop()
        return 0 if ok else 1
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "tone.wav")
    with wave.open(path, "wb") as tone:
        tone.setnchannels(1)
        tone.setsampwidth(2)
        tone.setframerate(8000)
        tone.writeframes(b"".join(struct.pack("<h", int(4000 * math.sin(i / 5))) for i in range(4000)))
    player.set_volume(0)
    player.play(path)
    clock = QtCore.QElapsedTimer()
    clock.start()
    while not (player.ended() or player.failed()) and clock.elapsed() < 15000:
        app.processEvents()
    ok = player.ended() and not player.failed() and player.length_ms() > 0
    player.stop()
    return 0 if ok else 1


def single_instance(config_dir):
    """Return a server for this copy, or None after asking the copy already running to show itself."""
    from PySide6 import QtNetwork

    from .zones import foreign_socket, socket_name
    name = socket_name(config_dir)
    if foreign_socket(name):
        # A socket made by another user of this computer is not "T-Play already running": take its place.
        try:
            os.remove(name)
        except OSError:
            pass
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(name)
    if socket.waitForConnected(500):
        socket.abort()
        from .zones import send
        send(config_dir, "show")
        return None
    QtNetwork.QLocalServer.removeServer(name)  # left behind if T-Play crashed
    server = QtNetwork.QLocalServer()
    server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)     # this user only
    if not server.listen(name):
        from . import applog
        applog.write("The single-copy socket could not be made (%s): %s" % (name, server.errorString()))
    return server


def update_command(install):
    """--check-update / --update-now. Exit codes: 0 found (and install started), 1 none, 2 error."""
    import tempfile

    from . import updater
    try:
        update = updater.check()
        if update is None:
            print("T-Play %s is the newest version." % updater.current_version())
            return 1
        print("T-Play %s is available: %s" % (update.version, update.url))
        if not install:
            return 0
        kind = updater.install_kind()
        if not kind:
            print("This copy cannot update itself. Download it from %s" % update.page)
            return 2
        from .settings import config_dir
        path = updater.download(update, tempfile.mkdtemp(prefix="t-play-download-"))
        os.makedirs(config_dir(), exist_ok=True)
        log = updater.install(path, kind, relaunch=os.environ.get("TPLAY_NO_RELAUNCH") != "1",
                              log_folder=config_dir())
        print("Installing; progress is written to %s" % log)
        return 0
    except Exception as error:
        print("Update failed: %s" % error)
        return 2


def end_emergency_command(stop_first=False, base=None, out=print):
    """--end-emergency: the last way out of an emergency message nobody can end (forgotten PIN, Talio not reachable).
    Only someone signed in to this computer can run it. It refuses while T-Play is running, unless --stop-first is given:
    then each running T-Play ends its alerts as End here (logged, reported as ended_here) and closes."""
    import time

    from PySide6 import QtCore

    from . import emergency as em
    from . import zones
    if QtCore.QCoreApplication.instance() is None:
        QtCore.QCoreApplication(sys.argv[:1])
    base = base or zones.base_dir()
    running = zones.running_zones(base)
    if running and not stop_first:
        out("T-Play is running on this computer (%s). Nothing was changed.\n"
            "Run this again with --stop-first to end the emergency message and close T-Play, or close T-Play yourself first "
            "(Task Manager on Windows, Activity Monitor on macOS, kill on Linux)."
            % ", ".join(z or "main window" for z in running))
        return 2
    for zone in running:
        zones.send(zones.zone_dir(zone, base), "end-and-quit", 3000)
    end = time.time() + 20
    while running and time.time() < end and zones.running_zones(base):
        time.sleep(0.5)
    if running and zones.running_zones(base):
        out("T-Play did not close within 20 seconds. Close it yourself, then run this again. Nothing else was changed.")
        return 2
    ended = em.end_local_state(base)
    out("Emergency state ended on this computer%s. Start T-Play again." % (": " + ", ".join(ended) if ended else " (nothing was active)"))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tplay", description="T-Play music player")
    parser.add_argument("--autoplay", action="store_true", help="start playing the saved queue at once")
    parser.add_argument("--background", action="store_true",
                        help="start without opening the window (use the tray icon to show it)")
    parser.add_argument("--check-update", action="store_true",
                        help="print whether a newer release exists, then exit (0 = yes, 1 = no)")
    parser.add_argument("--update-now", action="store_true",
                        help="download and install a newer release if there is one, then exit")
    parser.add_argument("--stream-info", metavar="LINK",
                        help="print a radio stream's station name and song, then exit (1 if none)")
    parser.add_argument("--zone", default="", metavar="NAME",
                        help="run the window for one zone, with its own queue, schedule, volume and sound output")
    parser.add_argument("--end-emergency", action="store_true",
                        help="last resort: end an emergency message that nobody can end, then exit (refuses while T-Play runs)")
    parser.add_argument("--stop-first", action="store_true",
                        help="with --end-emergency: end the message in each running T-Play and close it first")
    parser.add_argument("--after-pid", type=int, default=0, metavar="PID", help=argparse.SUPPRESS)   # a restart: wait for the old copy
    parser.add_argument("--smoke-test", nargs="?", const="", default=None, metavar="FILE_OR_LINK",
                        help="check that playback works (optionally of a file or stream link), then exit")
    args = parser.parse_args(argv)

    if args.after_pid:
        from . import zones as _zones
        _zones.wait_for_exit(args.after_pid)     # Talio's "restart": the old copy releases its one-copy lock as it exits

    if args.check_update or args.update_now:
        return update_command(args.update_now)

    if args.end_emergency:
        return end_emergency_command(args.stop_first)

    if args.stream_info:
        from . import icy
        info = icy.fetch(args.stream_info)
        print(info or "No station information.")
        return 0 if info.get("station") else 1

    from PySide6 import QtCore, QtWidgets

    from . import APP_NAME

    app = QtWidgets.QApplication(sys.argv[:1])
    from .widgets import ScreenFit
    app._screen_fit = ScreenFit(app)             # every window and dialog fits the screen it opens on
    app.installEventFilter(app._screen_fit)
    app.setApplicationName(APP_NAME)
    if args.smoke_test is not None:
        os.environ["TPLAY_NO_TALIO"] = "1"        # a check of the app, not a venue: don't join Talio
        return smoke_test(app, args.smoke_test)

    from . import zones
    from .player import Player
    from .settings import Settings
    from .ui import MainWindow, app_icon

    zone = zones.safe_name(args.zone)
    from . import __version__, applog
    applog.start(zones.zone_dir(zone))
    settings = Settings(zones.zone_dir(zone))
    applog.write("T-Play %s started%s%s%s; settings in %s: %s" % (
        __version__, " for zone " + zone if zone else "", " (at login)" if args.autoplay else "",
        " in the background" if args.background else "", settings.directory, settings.load_result))
    server = single_instance(settings.directory)
    if server is None:
        return 0  # This zone's T-Play is already running; its window has been brought to the front.
    if zone:
        settings["zone_name"] = zone
        if not settings["setup_done"]:
            # A new zone window plays for the same business and location as the main window, and joins Talio the same
            # way (with the location's join code when the main window has one), instead of reporting no business.
            main = Settings(zones.zone_dir(""))
            for key in ("business_type", "business_name", "outlet_name", "talio_on", "talio_url", "talio_join_code"):
                settings[key] = main[key]
            settings["setup_done"] = bool(main["setup_done"])
        settings.save()   # so the zone is listed in Settings > Zones on this computer
    else:
        # After an update, start again every zone that was running before it. If only zones were
        # running (not this main window), the main window's job ends there.
        started, main_was_running = zones.resume_after_update()
        if started and not main_was_running:
            return 0

    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    player = Player()
    window = MainWindow(settings, player, autoplay=args.autoplay)

    def on_message(message):
        if message == "show":
            window.show_window()
        elif message == "quit":
            window.quit()
        elif message == "end-and-quit":            # --end-emergency --stop-first
            window.emergency.end_here_everywhere("command line")
            window.emergency.resume_timer.stop()
            window.emergency.clearing = False
            window.quit()
        elif message == "reload":
            window.reload_schedule()
    zones.serve(server, on_message)
    window.instance_server = server
    QtCore.QTimer.singleShot(800, window.first_setup)     # business setup, the first time only

    if sys.platform == "darwin":
        # Clicking T-Play in the Dock while it plays from the menu bar shows the window again.
        def on_state(state):
            from PySide6.QtCore import Qt
            if state == Qt.ApplicationActive and window.isHidden() and not window.quitting:
                window.show_window()
        QtCore.QTimer.singleShot(2000, lambda: app.applicationStateChanged.connect(on_state))
    if window.tray:
        app.setQuitOnLastWindowClosed(False)
    if args.background and window.tray:
        pass  # stay hidden; the tray icon opens the window
    elif args.background:
        window.showMinimized()
    else:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
