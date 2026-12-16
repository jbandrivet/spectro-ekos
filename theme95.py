"""Habillage Windows 95 à gros boutons (écran tactile, gants, nuit) : gris #C0C0C0, reliefs, bleu marine.

Mêmes tailles que l'écran tactile de SpectroBox : cibles d'au moins 44 px, texte lisible à bout de bras.
"""
from __future__ import annotations

import os
import tempfile

from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import QApplication, QComboBox, QStyledItemDelegate, QStyleFactory, QWidget

GRIS = "#C0C0C0"
GRIS_FONCE = "#808080"
GRIS_CLAIR = "#DFDFDF"
MARINE = "#000080"
BLANC = "#FFFFFF"
NOIR = "#000000"
BULLE = "#FFFFE1"

POLICE = 15        # px
HAUTEUR = 44       # px, hauteur mini des boutons, listes et champs
BOUTON_CHAMP = 46  # px, largeur des boutons − et + des champs à chiffres


def _dossier() -> str:
    d = os.path.join(os.path.expanduser("~"), ".cache", "spectro_ekos")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = tempfile.gettempdir()
    return d


def _svg(nom: str, contenu: str) -> str:
    """Petit dessin SVG (flèche, signe, coche) écrit une fois dans ~/.cache/spectro_ekos."""
    f = os.path.join(_dossier(), nom)
    if not os.path.exists(f):
        try:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(contenu)
        except OSError:
            pass
    return f.replace("\\", "/")


def _dessins(c: str) -> dict:
    n = c.lstrip("#")
    tri = '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="10" viewBox="0 0 7 6"><polygon points="{}" fill="{}"/></svg>'
    sig = ('<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 18 18">'
           '<path d="{}" stroke="{}" stroke-width="3" fill="none"/></svg>')
    return {
        "bas": _svg(f"fleche_bas_{n}.svg", tri.format("0,1 7,1 3.5,5", c)),
        "plus": _svg(f"signe_plus_{n}.svg", sig.format("M2 9H16M9 2V16", c)),
        "moins": _svg(f"signe_moins_{n}.svg", sig.format("M2 9H16", c)),
        "coche": _svg(f"coche_{n}.svg",
                      '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 9 9">'
                      f'<polyline points="1.5,4.5 3.6,7 7.8,1.8" fill="none" stroke="{c}" stroke-width="1.8"/></svg>'),
    }


def feuille() -> str:
    P, H, B = POLICE, HAUTEUR, BOUTON_CHAMP
    d = _dessins(NOIR)
    relief = (f"border-top: 2px solid {BLANC}; border-left: 2px solid {BLANC}; "
              f"border-bottom: 2px solid {NOIR}; border-right: 2px solid {NOIR};")
    creux = (f"border-top: 2px solid {GRIS_FONCE}; border-left: 2px solid {GRIS_FONCE}; "
             f"border-bottom: 2px solid {BLANC}; border-right: 2px solid {BLANC};")
    return f"""
QWidget {{ font-family: "Liberation Sans", "DejaVu Sans", sans-serif; font-size: {P}px; }}
QToolTip {{ background: {BULLE}; color: {NOIR}; border: 1px solid {NOIR}; padding: 4px; font-size: {P - 1}px; }}
QGroupBox {{ font-weight: bold; border: 2px groove {GRIS_FONCE}; margin-top: 22px; padding-top: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
QLabel#titre95 {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {MARINE}, stop:1 #1084D0);
    color: {BLANC}; font-weight: bold; font-size: {P + 3}px; padding: 6px 10px;
}}
QLabel#etat_ok {{ background: #008000; color: {BLANC}; font-weight: bold; padding: 8px 10px; }}
QLabel#etat_attente {{ background: #808000; color: {BLANC}; font-weight: bold; padding: 8px 10px; }}
QLabel#etat_erreur {{ background: #800000; color: {BLANC}; font-weight: bold; padding: 8px 10px; }}
QLabel#etat_neutre {{ background: {GRIS_FONCE}; color: {BLANC}; font-weight: bold; padding: 8px 10px; }}
QLabel#grand {{ font-size: {P + 5}px; font-weight: bold; }}

QPushButton {{
    background: {GRIS}; color: {NOIR}; {relief}
    border-radius: 0px; padding: 6px 12px; min-height: {H - 16}px; font-weight: bold;
}}
QPushButton:pressed, QPushButton:checked {{
    background: {GRIS_CLAIR}; {creux} padding: 7px 11px 5px 13px;
}}
QPushButton:disabled {{ color: {GRIS_FONCE}; }}
QPushButton#BoutonGo {{ color: #006400; font-size: {P + 3}px; min-height: {H}px; }}
QPushButton#BoutonStop {{ color: #B00000; font-size: {P + 3}px; min-height: {H}px; }}
QPushButton#BoutonGo:disabled, QPushButton#BoutonStop:disabled {{ color: {GRIS_FONCE}; }}
QDialogButtonBox QPushButton, QMessageBox QPushButton {{ min-width: 130px; min-height: {H}px; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {BLANC}; color: {NOIR}; {creux}
    padding: 2px 8px; min-height: {H - 8}px; border-radius: 0px;
    selection-background-color: {MARINE}; selection-color: {BLANC};
}}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {GRIS_FONCE}; background: {GRIS}; }}
QComboBox::drop-down {{
    subcontrol-origin: padding; subcontrol-position: top right; width: {B}px;
    background: {GRIS}; {relief}
}}
QComboBox::down-arrow {{ image: url({d['bas']}); width: 16px; height: 12px; }}
QComboBox::down-arrow:on {{ top: 1px; left: 1px; }}
QComboBox QAbstractItemView {{
    background: {BLANC}; color: {NOIR}; border: 2px solid {NOIR};
    selection-background-color: {MARINE}; selection-color: {BLANC};
}}
QComboBox QAbstractItemView::item, QListView::item {{ min-height: {H}px; padding: 0 8px; }}
QSpinBox, QDoubleSpinBox {{ padding: 2px {B + 6}px; min-width: 90px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: {B}px; background: {GRIS}; {relief}
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: center right; height: {H - 12}px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: center left; height: {H - 12}px; }}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{ background: {GRIS_CLAIR}; {creux} }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({d['plus']}); width: 18px; height: 18px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({d['moins']}); width: 18px; height: 18px; }}

QCheckBox {{ spacing: 10px; min-height: {H - 8}px; }}
QCheckBox::indicator {{ width: 26px; height: 26px; background: {BLANC}; {creux} }}
QCheckBox::indicator:checked {{ image: url({d['coche']}); }}
QCheckBox::indicator:disabled {{ background: {GRIS}; }}

QTabBar::tab {{
    background: {GRIS}; color: {NOIR}; padding: 10px 22px; min-height: {H - 22}px; font-weight: bold;
    border-top: 2px solid {BLANC}; border-left: 2px solid {BLANC}; border-right: 2px solid {NOIR};
    border-bottom: none; border-top-left-radius: 3px; border-top-right-radius: 3px;
    margin-right: 2px; margin-top: 3px;
}}
QTabBar::tab:selected {{ margin-top: 0px; padding-bottom: 13px; background: {GRIS_CLAIR}; }}
QTabWidget::pane {{ background: {GRIS}; {relief} top: -2px; }}

QScrollBar:vertical {{ background: {GRIS_CLAIR}; width: 30px; margin: 0; }}
QScrollBar:horizontal {{ background: {GRIS_CLAIR}; height: 30px; margin: 0; }}
QScrollBar::handle {{ background: {GRIS}; {relief} min-height: 60px; min-width: 60px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0px; height: 0px; border: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: {GRIS_CLAIR}; }}
QSplitter::handle {{ background: {GRIS}; }}
QSplitter::handle:vertical {{ height: 10px; }}
QSplitter::handle:horizontal {{ width: 10px; }}

QProgressBar {{ background: {BLANC}; {creux} text-align: center; min-height: 28px; }}
QProgressBar::chunk {{ background-color: {MARINE}; }}
QPlainTextEdit {{ background: {BLANC}; font-family: "Liberation Mono", monospace; font-size: {P - 2}px; }}
QTableWidget {{ background: {BLANC}; font-size: {P - 1}px; }}
QHeaderView::section {{ background: {GRIS}; {relief} padding: 4px; font-weight: bold; }}
QStatusBar {{ font-size: {P - 1}px; min-height: 28px; }}
*:focus {{ outline: none; }}
"""


def listes_tactiles(racine: QWidget) -> None:
    """Lignes des listes déroulantes assez hautes pour le doigt (le style Windows les ignore sinon)."""
    for cb in racine.findChildren(QComboBox):
        cb.setItemDelegate(QStyledItemDelegate(cb))
        c = cb.completer()
        if c is not None and c.popup() is not None:
            c.popup().setItemDelegate(QStyledItemDelegate(c.popup()))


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
    pal.setColor(QPalette.ColorRole.Midlight, QColor(GRIS_CLAIR))
    pal.setColor(QPalette.ColorRole.Mid, QColor(GRIS_FONCE))
    pal.setColor(QPalette.ColorRole.Dark, QColor(GRIS_FONCE))
    pal.setColor(QPalette.ColorRole.Shadow, QColor(NOIR))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(BULLE))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(NOIR))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText, QPalette.ColorRole.Text):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(GRIS_FONCE))
    app.setPalette(pal)
    f = QFont("Liberation Sans")
    f.setPixelSize(POLICE)
    app.setFont(f)
    app.setStyleSheet(feuille())
