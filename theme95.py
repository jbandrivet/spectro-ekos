"""Habillage Windows 95 : gris #C0C0C0, reliefs, bleu marine, police nette."""
from __future__ import annotations

from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import QApplication, QStyleFactory

GRIS = "#C0C0C0"
GRIS_FONCE = "#808080"
MARINE = "#000080"
BLANC = "#FFFFFF"
NOIR = "#000000"
BULLE = "#FFFFE1"

QSS = f"""
QWidget {{ font-family: "Liberation Sans"; font-size: 9pt; }}
QToolTip {{ background: {BULLE}; color: {NOIR}; border: 1px solid {NOIR}; padding: 2px; }}
QGroupBox {{ font-weight: bold; margin-top: 10px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 3px; }}
QLabel#titre95 {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {MARINE}, stop:1 #1084D0);
    color: {BLANC}; font-weight: bold; padding: 3px 6px;
}}
QLabel#etat_ok {{ background: #008000; color: {BLANC}; font-weight: bold; padding: 3px 6px; }}
QLabel#etat_attente {{ background: #808000; color: {BLANC}; font-weight: bold; padding: 3px 6px; }}
QLabel#etat_erreur {{ background: #800000; color: {BLANC}; font-weight: bold; padding: 3px 6px; }}
QLabel#etat_neutre {{ background: {GRIS_FONCE}; color: {BLANC}; font-weight: bold; padding: 3px 6px; }}
QLabel#grand {{ font-size: 13pt; font-weight: bold; }}
QPlainTextEdit {{ background: {BLANC}; font-family: "Liberation Mono"; }}
"""


def appliquer(app: QApplication) -> None:
    style = QStyleFactory.create("Windows")
    if style is not None:
        app.setStyle(style)
    pal = QPalette()
    g = QColor(GRIS)
    pal.setColor(QPalette.ColorRole.Window, g)
    pal.setColor(QPalette.ColorRole.Button, g)
    pal.setColor(QPalette.ColorRole.Base, QColor(BLANC))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#E0E0E0"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(NOIR))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(NOIR))
    pal.setColor(QPalette.ColorRole.Text, QColor(NOIR))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(MARINE))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(BLANC))
    pal.setColor(QPalette.ColorRole.Light, QColor(BLANC))
    pal.setColor(QPalette.ColorRole.Midlight, QColor("#DFDFDF"))
    pal.setColor(QPalette.ColorRole.Mid, QColor(GRIS_FONCE))
    pal.setColor(QPalette.ColorRole.Dark, QColor(GRIS_FONCE))
    pal.setColor(QPalette.ColorRole.Shadow, QColor(NOIR))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(BULLE))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(NOIR))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText, QPalette.ColorRole.Text):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(GRIS_FONCE))
    app.setPalette(pal)
    f = QFont("Liberation Sans", 9)
    f.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
    app.setFont(f)
    app.setStyleSheet(QSS)
