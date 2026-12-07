"""Start T-Play:  python -m tplay  [--autoplay] [--background] [--smoke-test]"""

import argparse
import sys


def smoke_test(app):
    """Play a short generated sound with the real player. Exit code 0 means playback works."""
    import math
    import os
    import struct
    import tempfile
    import wave

    from PySide6 import QtCore

    from .player import Player

    player = Player()
    if not player.available:
        return 2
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


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tplay", description="T-Play music player")
    parser.add_argument("--autoplay", action="store_true", help="start playing the saved queue at once")
    parser.add_argument("--background", action="store_true",
                        help="start without opening the window (use the tray icon to show it)")
    parser.add_argument("--smoke-test", action="store_true", help="check that playback works, then exit")
    args = parser.parse_args(argv)

    from PySide6 import QtWidgets

    from . import APP_NAME

    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    if args.smoke_test:
        return smoke_test(app)

    from .player import Player
    from .settings import Settings
    from .ui import MainWindow, app_icon

    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    settings = Settings()
    player = Player()
    window = MainWindow(settings, player, autoplay=args.autoplay)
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
