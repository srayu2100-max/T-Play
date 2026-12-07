"""Start T-Play:  python -m tplay  [--autoplay] [--background]"""

import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tplay", description="T-Play music player")
    parser.add_argument("--autoplay", action="store_true", help="start playing the saved queue at once")
    parser.add_argument("--background", action="store_true",
                        help="start without opening the window (use the tray icon to show it)")
    args = parser.parse_args(argv)

    from PySide6 import QtWidgets

    from . import APP_NAME
    from .player import Player
    from .settings import Settings
    from .ui import MainWindow

    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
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
