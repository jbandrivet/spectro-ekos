#!/usr/bin/env python3
"""Spectro Ekos : module de spectroscopie branché sur KStars / Ekos.

Lancer : python3 -I main.py   (ou le lanceur Spectro Ekos)
"""
import os
import sys

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
# le thème de GNOME imposerait ses polices et ses couleurs : on garde celles de Windows 95
os.environ["QT_QPA_PLATFORMTHEME"] = ""

from PyQt6.QtWidgets import QApplication  # noqa: E402

import theme95  # noqa: E402
from app import MainWindow  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Spectro Ekos")
    app.setDesktopFileName("spectro-ekos")
    theme95.appliquer(app)
    w = MainWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
