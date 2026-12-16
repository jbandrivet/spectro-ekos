"""Éléments d'interface partagés : affichage d'image avec repères, signaux entre fils."""
from __future__ import annotations

import math
from typing import Optional, Tuple

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

pg.setConfigOptions(imageAxisOrder="row-major", antialias=False, background="w", foreground="k")


class Bus(QObject):
    """Signaux émis depuis les fils de travail, reçus dans l'interface."""
    log = pyqtSignal(str)
    slit_frame = pyqtSignal(object, object)        # image, position étoile (ou None)
    guide_sample = pyqtSignal(object)
    guide_state = pyqtSignal(str)
    guide_done = pyqtSignal(str)                   # message de fin ("" si normal)
    calib_done = pyqtSignal(object)
    spec_frame = pyqtSignal(object, int, int)      # image, numéro, total
    spec_done = pyqtSignal(object, str)            # image empilée (ou None), message
    goto_done = pyqtSignal(bool)
    disconnected = pyqtSignal()
    ekos_state = pyqtSignal(str, str)              # texte, genre (ok, attente, erreur, neutre)
    ekos_profiles = pyqtSignal(object)             # liste des profils Ekos
    ekos_ready = pyqtSignal(str, int)              # serveur INDI d'Ekos prêt : machine, port
    ekos_flow_end = pyqtSignal()


class Sunken(QFrame):
    """Cadre en creux, comme les zones d'affichage de Windows 95."""

    def __init__(self, child: QWidget, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.Panel)
        self.setFrameShadow(QFrame.Shadow.Sunken)
        self.setLineWidth(2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addWidget(child)


def title_label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("titre95")
    return lab


def state_label(text: str = "", kind: str = "neutre") -> QLabel:
    lab = QLabel(text)
    set_state(lab, text, kind)
    lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lab


def set_state(lab: QLabel, text: str, kind: str) -> None:
    lab.setText(text)
    lab.setObjectName(f"etat_{kind}")
    lab.style().unpolish(lab)
    lab.style().polish(lab)


class ImageView(pg.GraphicsLayoutWidget):
    """Image de caméra avec fente, point visé et étoile. Clic -> signal clicked(x, y)."""
    clicked = pyqtSignal(float, float)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setBackground("k")
        self.vb = self.addViewBox(lockAspect=True, invertY=True)
        self.vb.setMenuEnabled(False)
        self.img = pg.ImageItem()
        self.vb.addItem(self.img)
        self.slit_line = pg.PlotCurveItem(pen=pg.mkPen("#00FFFF", width=1))
        self.slit_edge1 = pg.PlotCurveItem(pen=pg.mkPen("#00FFFF", width=1, style=Qt.PenStyle.DotLine))
        self.slit_edge2 = pg.PlotCurveItem(pen=pg.mkPen("#00FFFF", width=1, style=Qt.PenStyle.DotLine))
        for it in (self.slit_line, self.slit_edge1, self.slit_edge2):
            self.vb.addItem(it)
            it.setVisible(False)
        self.target = pg.ScatterPlotItem(symbol="+", size=22, pen=pg.mkPen("#00FF00", width=2), brush=None)
        self.star = pg.ScatterPlotItem(symbol="o", size=26, pen=pg.mkPen("#FF4040", width=2), brush=None)
        self.points = pg.ScatterPlotItem(symbol="x", size=12, pen=pg.mkPen("#FFFF00", width=2), brush=None)
        for it in (self.target, self.star, self.points):
            self.vb.addItem(it)
        self.text = pg.TextItem("", color="#FFFF00", anchor=(0, 0))
        self.vb.addItem(self.text)
        self.data: Optional[np.ndarray] = None
        self._first = True
        self.scene().sigMouseClicked.connect(self._click)

    def set_image(self, data: np.ndarray) -> None:
        self.data = data
        sub = data[:: max(1, data.shape[0] // 300), :: max(1, data.shape[1] // 300)]
        lo, hi = np.percentile(sub, [0.5, 99.7])
        if hi <= lo:
            hi = lo + 1
        self.img.setImage(data, levels=(float(lo), float(hi)), autoLevels=False)
        if self._first:
            self.vb.autoRange(padding=0.01)
            self._first = False

    def reset_zoom(self) -> None:
        self.vb.autoRange(padding=0.01)

    def show_slit(self, slit) -> None:
        if slit is None or self.data is None:
            for it in (self.slit_line, self.slit_edge1, self.slit_edge2):
                it.setVisible(False)
            return
        (x1, y1), (x2, y2) = slit.ends(self.data.shape)
        self.slit_line.setData([x1, x2], [y1, y2])
        hw = slit.width / 2
        n = slit.n
        self.slit_edge1.setData([x1 + hw * n[0], x2 + hw * n[0]], [y1 + hw * n[1], y2 + hw * n[1]])
        self.slit_edge2.setData([x1 - hw * n[0], x2 - hw * n[0]], [y1 - hw * n[1], y2 - hw * n[1]])
        for it in (self.slit_line, self.slit_edge1, self.slit_edge2):
            it.setVisible(True)

    def show_target(self, xy: Optional[Tuple[float, float]]) -> None:
        self.target.setData([] if xy is None else [xy[0]], [] if xy is None else [xy[1]])

    def show_star(self, xy: Optional[Tuple[float, float]]) -> None:
        if xy is None or any(math.isnan(v) for v in xy):
            self.star.setData([], [])
        else:
            self.star.setData([xy[0]], [xy[1]])

    def show_points(self, pts) -> None:
        self.points.setData([p[0] for p in pts], [p[1] for p in pts])

    def set_text(self, t: str) -> None:
        self.text.setText(t)

    def _click(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton or self.data is None:
            return
        p = self.vb.mapSceneToView(ev.scenePos())
        x, y = float(p.x()), float(p.y())
        h, w = self.data.shape
        if 0 <= x < w and 0 <= y < h:
            self.clicked.emit(x, y)
