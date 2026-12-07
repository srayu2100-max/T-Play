"""Start T-Play:  python -m tplay  [--autoplay]"""

import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tplay", description="T-Play music player")
    parser.add_argument("--autoplay", action="store_true", help="start playing the saved queue at once")
    args = parser.parse_args(argv)

    from PySide6 import QtWidgets

    from . import APP_NAME
    from .player import Player
    from .settings import Settings
    from .ui import MainWindow

    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    settings = Settings()
    player = Player(settings["live_buffer_seconds"])
    window = MainWindow(settings, player, autoplay=args.autoplay)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
