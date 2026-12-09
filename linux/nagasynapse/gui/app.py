"""GUI entry point: nagasynapse."""

from __future__ import annotations

import argparse
import signal
import sys
from importlib import resources

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import theme
from .controller import Controller
from .main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="naga-studio",
                                     description="Razer Naga V2 Pro / Naga Pro configurator")
    parser.add_argument("--device", help="hidraw node (auto-detected by default)")
    parser.add_argument("--hidden", action="store_true",
                        help="start in the system tray (e.g. on login)")
    parser.add_argument("--verbose", action="store_true", help="log device operations")
    args, qt_args = parser.parse_known_args(argv)
    if args.verbose:
        import logging
        logging.basicConfig(level=logging.INFO)

    if sys.platform == "darwin":
        from PySide6.QtCore import QCoreApplication, Qt
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_MacDontSwapCtrlAndMeta)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("Naga Studio")
    app.setOrganizationName("nagasynapse")
    app.setDesktopFileName("naga-studio")
    russian = QLocale("ru_RU")
    QLocale.setDefault(russian)
    translator = QTranslator(app)
    translations = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(russian, "qtbase", "_", translations):
        app.installTranslator(translator)
    icon_path = resources.files("nagasynapse") / "assets" / "nagasynapse.svg"
    app.setWindowIcon(QIcon(str(icon_path)))
    theme.apply(app)

    ctl = Controller(args.device)
    app.aboutToQuit.connect(ctl.shutdown)
    window = MainWindow(ctl)
    if not (args.hidden and window.tray):
        window.show()
    if sys.platform == "linux":
        ctl.watch_focus()
    window.start_detection()
    signal.signal(signal.SIGINT, lambda *_: window.quit())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
