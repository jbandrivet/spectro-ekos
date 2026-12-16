"""Onglet Fente et guidage : image de la caméra de fente, fente, étalonnage, guidage."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Optional, Tuple

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QGroupBox,
                             QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QSpinBox,
                             QSplitter, QVBoxLayout, QWidget)

import ekos_link as EK
import vision as V
from guider import GuideCalibration, GuideError, GuideSettings, SlitGuider
from widgets import ImageView, Sunken, set_state, state_label

CLIC_ETOILE, CLIC_FENTE1, CLIC_FENTE2, CLIC_VISE = range(4)


class TabGuidage(QWidget):
    def __init__(self, etat) -> None:
        super().__init__()
        self.e = etat
        self.slit: Optional[V.Slit] = None
        d = self.e.get_json("fente", None)
        if d:
            self.slit = V.Slit(**d)
        self.calib = GuideCalibration.from_dict(self.e.get_json("etalonnage_guidage", {}))
        self.gs = GuideSettings(**{k: v for k, v in self.e.get_json("reglages_guidage", {}).items()
                                   if k in GuideSettings.__dataclass_fields__})
        self.star_pick: Optional[Tuple[float, float]] = None
        self.clic = CLIC_ETOILE
        self.p1: Optional[Tuple[float, float]] = None
        self.guider: Optional[SlitGuider] = None
        self.worker: Optional[threading.Thread] = None
        self.loop_stop = threading.Event()
        self.loop_thread: Optional[threading.Thread] = None
        self.hist_t: deque = deque(maxlen=600)
        self.hist_a: deque = deque(maxlen=600)
        self.hist_l: deque = deque(maxlen=600)
        self._t0 = time.time()

        root = QHBoxLayout(self)
        split = QSplitter(Qt.Orientation.Vertical)
        self.view = ImageView()
        split.addWidget(Sunken(self.view))
        self.plot = pg.PlotWidget()
        self.plot.setLabel("left", "écart (px)")
        self.plot.setLabel("bottom", "temps (s)")
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.addLegend(offset=(5, 5))
        self.curve_a = self.plot.plot(pen=pg.mkPen("#C00000", width=2), name="en travers de la fente")
        self.curve_l = self.plot.plot(pen=pg.mkPen("#000080", width=1), name="le long de la fente")
        self.band = pg.LinearRegionItem(values=(-1, 1), orientation="horizontal", movable=False,
                                        brush=pg.mkBrush(0, 160, 0, 30), pen=pg.mkPen(None))
        self.plot.addItem(self.band)
        self.plot.setYRange(-4, 4)
        split.addWidget(Sunken(self.plot))
        split.setSizes([620, 200])
        root.addWidget(split, 1)

        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(2, 2, 2, 2)

        g = QGroupBox("Caméra de fente")
        fl = QGridLayout(g)
        self.sp_exp = QDoubleSpinBox()
        self.sp_exp.setRange(0.01, 60)
        self.sp_exp.setDecimals(2)
        self.sp_exp.setSuffix(" s")
        self.sp_exp.setValue(self.gs.exposure_s)
        self.cb_bin = QComboBox()
        self.cb_bin.addItems(["1", "2", "3", "4"])
        self.cb_bin.setCurrentText(str(self.e.settings.value("fente/bin", "1")))
        self.btn_one = QPushButton("UNE POSE")
        self.btn_loop = QPushButton("EN BOUCLE")
        self.btn_loop.setCheckable(True)
        self.btn_zoom = QPushButton("Image entière")
        fl.addWidget(QLabel("Pose :"), 0, 0)
        fl.addWidget(self.sp_exp, 0, 1)
        fl.addWidget(QLabel("Binning :"), 0, 2)
        fl.addWidget(self.cb_bin, 0, 3)
        fl.addWidget(self.btn_one, 1, 0, 1, 2)
        fl.addWidget(self.btn_loop, 1, 2, 1, 2)
        fl.addWidget(self.btn_zoom, 2, 0, 1, 4)
        sv.addWidget(g)

        g = QGroupBox("Fente")
        fl = QGridLayout(g)
        self.btn_detect = QPushButton("DÉTECTER")
        self.btn_detect.setToolTip("Trouve la fente sur l'image (mors éclairés)")
        self.btn_hand = QPushButton("À la main (2 clics)")
        self.btn_hand.setCheckable(True)
        self.sp_width = QDoubleSpinBox()
        self.sp_width.setRange(0.5, 50)
        self.sp_width.setDecimals(1)
        self.sp_width.setSuffix(" px")
        self.sp_width.setValue(3.0)
        self.btn_target = QPushButton("Point visé (1 clic)")
        self.btn_target.setCheckable(True)
        self.btn_center = QPushButton("Viser le centre")
        self.lbl_slit = QLabel("pas de fente")
        self.lbl_slit.setWordWrap(True)
        fl.addWidget(self.btn_detect, 0, 0)
        fl.addWidget(self.btn_hand, 0, 1)
        fl.addWidget(QLabel("Largeur :"), 1, 0)
        fl.addWidget(self.sp_width, 1, 1)
        fl.addWidget(self.btn_target, 2, 0)
        fl.addWidget(self.btn_center, 2, 1)
        fl.addWidget(self.lbl_slit, 3, 0, 1, 2)
        sv.addWidget(g)

        g = QGroupBox("Guidage")
        fl = QGridLayout(g)
        self.lbl_star = QLabel("Étoile : la plus brillante (cliquer sur l'image pour en choisir une)")
        self.lbl_star.setWordWrap(True)
        self.btn_calib = QPushButton("ÉTALONNER")
        self.btn_acq = QPushButton("ÉTOILE SUR LA FENTE")
        self.btn_acq.setToolTip("Amène l'étoile choisie sur le point visé de la fente")
        self.btn_guide = QPushButton("GUIDER")
        self.btn_guide.setObjectName("BoutonGo")
        self.btn_guide.setCheckable(True)
        self.btn_stop = QPushButton("TOUT ARRÊTER")
        self.btn_stop.setObjectName("BoutonStop")
        self.lbl_cal = QLabel("")
        self.lbl_cal.setWordWrap(True)
        fl.addWidget(self.lbl_star, 0, 0, 1, 2)
        fl.addWidget(self.btn_calib, 1, 0)
        fl.addWidget(self.btn_acq, 1, 1)
        fl.addWidget(self.btn_guide, 2, 0)
        fl.addWidget(self.btn_stop, 2, 1)
        fl.addWidget(self.lbl_cal, 3, 0, 1, 2)
        sv.addWidget(g)

        g = QGroupBox("Réglages du guidage")
        fl = QFormLayout(g)
        self.sp_ag_a = QSpinBox()
        self.sp_ag_a.setRange(5, 100)
        self.sp_ag_a.setSuffix(" %")
        self.sp_ag_a.setValue(int(self.gs.aggr_across * 100))
        self.sp_ag_l = QSpinBox()
        self.sp_ag_l.setRange(0, 100)
        self.sp_ag_l.setSuffix(" %")
        self.sp_ag_l.setValue(int(self.gs.aggr_along * 100))
        self.sp_min_a = QDoubleSpinBox()
        self.sp_min_a.setRange(0, 5)
        self.sp_min_a.setSingleStep(0.05)
        self.sp_min_a.setSuffix(" px")
        self.sp_min_a.setValue(self.gs.min_move_across)
        self.sp_min_l = QDoubleSpinBox()
        self.sp_min_l.setRange(0, 20)
        self.sp_min_l.setSingleStep(0.1)
        self.sp_min_l.setSuffix(" px")
        self.sp_min_l.setValue(self.gs.min_move_along)
        self.sp_max = QSpinBox()
        self.sp_max.setRange(50, 5000)
        self.sp_max.setSingleStep(100)
        self.sp_max.setSuffix(" ms")
        self.sp_max.setValue(int(self.gs.max_pulse_ms))
        self.sp_cal = QSpinBox()
        self.sp_cal.setRange(100, 5000)
        self.sp_cal.setSingleStep(100)
        self.sp_cal.setSuffix(" ms")
        self.sp_cal.setValue(int(self.gs.calib_pulse_ms))
        fl.addRow("Force en travers :", self.sp_ag_a)
        fl.addRow("Force le long :", self.sp_ag_l)
        fl.addRow("Écart mini en travers :", self.sp_min_a)
        fl.addRow("Écart mini le long :", self.sp_min_l)
        fl.addRow("Impulsion maxi :", self.sp_max)
        fl.addRow("Impulsion d'étalonnage :", self.sp_cal)
        sv.addWidget(g)

        g = QGroupBox("État")
        fl = QFormLayout(g)
        self.lbl_state = state_label("à l'arrêt", "neutre")
        self.lbl_err = QLabel("—")
        self.lbl_err.setObjectName("grand")
        self.lbl_rms = QLabel("—")
        self.lbl_lock = QLabel("—")
        fl.addRow(self.lbl_state)
        fl.addRow("Écart travers / long :", self.lbl_err)
        fl.addRow("Moyenne (30 poses) :", self.lbl_rms)
        fl.addRow("Étoile tenue sur la fente :", self.lbl_lock)
        sv.addWidget(g)
        sv.addStretch(1)

        sc = QScrollArea()
        sc.setWidget(side)
        sc.setWidgetResizable(True)
        sc.setFixedWidth(500)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(sc)

        self.btn_one.clicked.connect(self.one_shot)
        self.btn_loop.toggled.connect(self.toggle_loop)
        self.btn_zoom.clicked.connect(self.view.reset_zoom)
        self.btn_detect.clicked.connect(self.detect)
        self.btn_hand.toggled.connect(self._hand_mode)
        self.btn_target.toggled.connect(lambda on: self._set_clic(CLIC_VISE if on else CLIC_ETOILE))
        self.btn_center.clicked.connect(self._center_target)
        self.sp_width.valueChanged.connect(self._width_changed)
        self.btn_calib.clicked.connect(self.calibrate)
        self.btn_acq.clicked.connect(self.acquire)
        self.btn_guide.toggled.connect(self.toggle_guide)
        self.btn_stop.clicked.connect(self.stop_all)
        self.view.clicked.connect(self.on_click)
        for w in (self.sp_ag_a, self.sp_ag_l, self.sp_min_a, self.sp_min_l, self.sp_max, self.sp_cal, self.sp_exp):
            w.valueChanged.connect(self._settings_changed)
        self.e.bus.slit_frame.connect(self.on_frame)
        self.e.bus.guide_sample.connect(self.on_sample)
        self.e.bus.guide_state.connect(self.on_state)
        self.e.bus.guide_done.connect(self.on_done)
        self.e.bus.calib_done.connect(self.on_calib)
        self._update_slit_label()
        self._update_calib_label()

    # ---------------------------------------------------------------- outils
    def _cam(self):
        cam = self.e.slit_cam
        if cam is None:
            QMessageBox.warning(self, "Caméra de fente", "Choisir la caméra de fente dans l'onglet Connexion.")
        return cam

    def busy(self) -> bool:
        return (self.worker is not None and self.worker.is_alive()) or \
               (self.loop_thread is not None and self.loop_thread.is_alive())

    def _settings_changed(self) -> None:
        self.gs.exposure_s = self.sp_exp.value()
        self.gs.aggr_across = self.sp_ag_a.value() / 100
        self.gs.aggr_along = self.sp_ag_l.value() / 100
        self.gs.min_move_across = self.sp_min_a.value()
        self.gs.min_move_along = self.sp_min_l.value()
        self.gs.max_pulse_ms = float(self.sp_max.value())
        self.gs.calib_pulse_ms = float(self.sp_cal.value())
        self.e.set_json("reglages_guidage", self.gs.__dict__)

    def _set_bin(self, cam) -> None:
        b = int(self.cb_bin.currentText())
        self.e.settings.setValue("fente/bin", b)
        cam.set_binning(b)

    def _set_clic(self, mode: int) -> None:
        self.clic = mode
        if mode != CLIC_VISE:
            self.btn_target.blockSignals(True)
            self.btn_target.setChecked(False)
            self.btn_target.blockSignals(False)
        if mode not in (CLIC_FENTE1, CLIC_FENTE2):
            self.btn_hand.blockSignals(True)
            self.btn_hand.setChecked(False)
            self.btn_hand.blockSignals(False)
            self.view.show_points([])

    # ---------------------------------------------------------------- poses
    def one_shot(self) -> None:
        cam = self._cam()
        if cam is None or self.busy():
            return
        exp = self.sp_exp.value()

        def run():
            try:
                self._set_bin(cam)
                fr = cam.expose(exp)
                self.e.bus.slit_frame.emit(fr.data, None)
            except Exception as exc:
                self.e.log(f"Caméra de fente : {exc}")
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def toggle_loop(self, on: bool) -> None:
        if not on:
            self.loop_stop.set()
            return
        cam = self.e.slit_cam
        if cam is None or (self.worker is not None and self.worker.is_alive()):
            self.btn_loop.setChecked(False)
            if cam is None:
                self._cam()
            return
        self.loop_stop.clear()

        def run():
            try:
                self._set_bin(cam)
                while not self.loop_stop.is_set():
                    fr = cam.expose(self.sp_exp.value(), stop=self.loop_stop)
                    if fr is None:
                        break
                    self.e.bus.slit_frame.emit(fr.data, None)
            except Exception as exc:
                self.e.log(f"Caméra de fente : {exc}")
        self.loop_thread = threading.Thread(target=run, daemon=True)
        self.loop_thread.start()

    def _stop_loop(self) -> None:
        self.loop_stop.set()
        self.btn_loop.blockSignals(True)
        self.btn_loop.setChecked(False)
        self.btn_loop.blockSignals(False)
        if self.loop_thread is not None:
            self.loop_thread.join(timeout=self.sp_exp.value() + 3)

    def on_frame(self, img: np.ndarray, pos) -> None:
        self.view.set_image(img)
        self.view.show_slit(self.slit)
        self.view.show_target(self._target_xy())
        if pos is not None:
            self.view.show_star(pos)
        elif self.star_pick is not None and self.guider is None:
            self.view.show_star(self.star_pick)
        elif self.guider is not None and pos is None:
            self.view.show_star(None)

    # ---------------------------------------------------------------- fente
    def _target_xy(self):
        if self.slit is None:
            return None
        return self.slit.point(self.gs.target_along, 0.0)

    def _save_slit(self) -> None:
        if self.slit is not None:
            self.e.set_json("fente", {k: float(v) if not isinstance(v, bool) else v
                                      for k, v in self.slit.__dict__.items()})
        self._update_slit_label()
        self.view.show_slit(self.slit)
        self.view.show_target(self._target_xy())
        self.band.setRegion((-(self.slit.width / 2), self.slit.width / 2) if self.slit else (-1, 1))

    def _update_slit_label(self) -> None:
        if self.slit is None:
            self.lbl_slit.setText("pas de fente : la détecter ou la placer à la main")
            return
        s = self.slit
        self.sp_width.blockSignals(True)
        self.sp_width.setValue(s.width)
        self.sp_width.blockSignals(False)
        self.lbl_slit.setText(f"centre ({s.x:.1f} ; {s.y:.1f}) px, inclinaison {s.angle_deg:+.1f}°, "
                              f"largeur {s.width:.1f} px, longueur {s.length:.0f} px, "
                              f"{'sombre' if s.dark else 'claire'}. Point visé à {self.gs.target_along:+.0f} px "
                              "du centre.")
        self.band.setRegion((-(s.width / 2), s.width / 2))

    def detect(self) -> None:
        img = self.view.data
        if img is None:
            QMessageBox.information(self, "Fente", "Faire d'abord une pose (les mors de la fente doivent être éclairés : "
                                    "ciel, lampe ou écran de flat).")
            return
        sl = V.detect_slit(img)
        if sl is None:
            self.e.log("Fente non trouvée : éclairer les mors (lampe, flat) ou la placer à la main")
            QMessageBox.information(self, "Fente", "Fente non trouvée. Éclairer les mors de la fente, "
                                    "ou la placer à la main avec deux clics sur ses extrémités.")
            return
        self.slit = sl
        self._save_slit()
        self.e.log(f"Fente trouvée : inclinaison {sl.angle_deg:+.2f}°, largeur {sl.width:.1f} px")

    def _hand_mode(self, on: bool) -> None:
        if on:
            self._set_clic(CLIC_FENTE1)
            self.btn_hand.blockSignals(True)
            self.btn_hand.setChecked(True)
            self.btn_hand.blockSignals(False)
            self.e.log("Cliquer sur une extrémité de la fente, puis sur l'autre")
        else:
            self._set_clic(CLIC_ETOILE)

    def _width_changed(self, v: float) -> None:
        if self.slit is not None:
            self.slit.width = v
            self._save_slit()

    def _center_target(self) -> None:
        self.gs.target_along = 0.0
        self._settings_changed()
        self._update_slit_label()
        self.view.show_target(self._target_xy())

    def on_click(self, x: float, y: float) -> None:
        if self.clic == CLIC_FENTE1:
            self.p1 = (x, y)
            self.view.show_points([self.p1])
            self.clic = CLIC_FENTE2
        elif self.clic == CLIC_FENTE2 and self.p1 is not None:
            w = self.slit.width if self.slit else 3.0
            self.slit = V.slit_from_points(self.p1, (x, y), w)
            self._set_clic(CLIC_ETOILE)
            self._save_slit()
            self.e.log("Fente placée à la main")
        elif self.clic == CLIC_VISE:
            if self.slit is None:
                return
            _, along = self.slit.decompose(x, y)
            self.gs.target_along = round(along, 1)
            self._settings_changed()
            self._set_clic(CLIC_ETOILE)
            self._update_slit_label()
            self.view.show_target(self._target_xy())
            self.e.log(f"Point visé à {along:+.0f} px du centre de la fente")
        else:
            img = self.view.data
            stars = V.find_stars(img) if img is not None else []
            if stars:
                s = min(stars, key=lambda s: (s.x - x) ** 2 + (s.y - y) ** 2)
                if (s.x - x) ** 2 + (s.y - y) ** 2 < 30 ** 2:
                    x, y = s.x, s.y
            self.star_pick = (x, y)
            self.view.show_star(self.star_pick)
            self.lbl_star.setText(f"Étoile choisie en ({x:.0f} ; {y:.0f})")
            if self.guider is not None and self.worker is not None and self.worker.is_alive():
                self.e.log("Étoile changée : elle sera prise à la prochaine opération")

    # ---------------------------------------------------------------- guidage
    def _new_guider(self) -> Optional[SlitGuider]:
        cam = self._cam()
        if cam is None:
            return None
        if self.e.port is None:
            QMessageBox.warning(self, "Guidage", "Choisir par quoi passent les impulsions (onglet Connexion).")
            return None
        if self.slit is None:
            QMessageBox.warning(self, "Guidage", "Détecter ou placer la fente d'abord.")
            return None
        self._stop_loop()
        g = SlitGuider(cam, self.e.port, self.slit, self.calib, self.gs)
        g.on_log = self.e.log
        g.on_frame = lambda img, pos: self.e.bus.slit_frame.emit(img, pos)
        g.on_sample = lambda s: self.e.bus.guide_sample.emit(s)
        g.on_state = lambda s: self.e.bus.guide_state.emit(s)
        if self.guider is not None and self.guider.star_pos is not None and self.star_pick is None:
            g.star_pos = self.guider.star_pos
        self.guider = g
        return g

    def _run(self, fn) -> None:
        def wrap():
            msg = ""
            try:
                fn()
            except GuideError as exc:
                msg = str(exc)
            except Exception as exc:
                msg = f"erreur : {exc}"
            self.e.bus.guide_done.emit(msg)
        self.worker = threading.Thread(target=wrap, daemon=True)
        self.worker.start()
        self._buttons(False)

    def _buttons(self, idle: bool) -> None:
        for b in (self.btn_calib, self.btn_acq, self.btn_one, self.btn_loop, self.btn_detect):
            b.setEnabled(idle)
        if idle:
            self.btn_guide.blockSignals(True)
            self.btn_guide.setChecked(False)
            self.btn_guide.blockSignals(False)

    def calibrate(self) -> None:
        if self.busy():
            return
        g = self._new_guider()
        if g is None:
            return
        start = self.star_pick
        self.star_pick = None

        def run():
            cal = g.calibrate_safe(start)
            if cal is not None:
                self.e.bus.calib_done.emit(cal)
        self._run(run)

    def acquire(self) -> None:
        if self.busy():
            return
        if not self.calib.done:
            QMessageBox.information(self, "Guidage", "Faire l'étalonnage d'abord (une seule fois par soirée "
                                    "tant que la caméra ne tourne pas).")
            return
        g = self._new_guider()
        if g is None:
            return
        start = self.star_pick
        self.star_pick = None
        self._run(lambda: g.acquire_safe(start))

    def toggle_guide(self, on: bool) -> None:
        if not on:
            if self.guider is not None:
                self.guider.stop()
            return
        if self.busy():
            self.btn_guide.blockSignals(True)
            self.btn_guide.setChecked(False)
            self.btn_guide.blockSignals(False)
            return
        if not self.calib.done:
            QMessageBox.information(self, "Guidage", "Faire l'étalonnage d'abord.")
            self.btn_guide.setChecked(False)
            return
        st = EK.ekos_guide_status()
        if st is not None and st >= 4 and st not in (10, 11):
            r = QMessageBox.question(self, "Guidage", "Le module Guidage d'Ekos semble actif "
                                     f"(état {st}). Deux guidages en même temps se battraient. Continuer ?")
            if r != QMessageBox.StandardButton.Yes:
                self.btn_guide.setChecked(False)
                return
        g = self._new_guider()
        if g is None:
            self.btn_guide.setChecked(False)
            return
        if self.star_pick is not None:
            g.star_pos = self.star_pick
            self.star_pick = None
        self.hist_t.clear()
        self.hist_a.clear()
        self.hist_l.clear()
        self._t0 = time.time()
        self._run(g.guide)
        self.btn_guide.setEnabled(True)

    def stop_all(self) -> None:
        self._stop_loop()
        if self.guider is not None:
            self.guider.stop()
        if self.e.slit_cam is not None and self.busy():
            self.e.slit_cam.abort()

    def is_locked(self) -> bool:
        return bool(self.guider is not None and self.guider.locked and self.worker is not None
                    and self.worker.is_alive())

    def guide_rms(self) -> Tuple[float, float]:
        return self.guider.rms() if self.guider is not None else (float("nan"), float("nan"))

    # ---------------------------------------------------------------- retours
    def on_calib(self, cal: GuideCalibration) -> None:
        self.calib = cal
        self.e.set_json("etalonnage_guidage", cal.to_dict())
        self._update_calib_label()

    def _update_calib_label(self) -> None:
        c = self.calib
        if not c.done:
            self.lbl_cal.setText("Pas encore étalonné.")
            return
        ra = np.hypot(*c.ra_px_per_ms) * 1000
        de = np.hypot(*c.dec_px_per_ms) * 1000
        self.lbl_cal.setText(f"Étalonné le {c.date} : AD {ra:.2f} px/s, Déc {de:.2f} px/s, "
                             f"angle {c.angle_between_axes():.0f}°.")

    def on_state(self, s: str) -> None:
        kind = {"guidage": "ok", "étalonnage": "attente", "mise sur la fente": "attente",
                "étoile perdue": "erreur"}.get(s, "neutre")
        set_state(self.lbl_state, s, kind)

    def on_done(self, msg: str) -> None:
        self._buttons(True)
        if msg:
            set_state(self.lbl_state, msg, "erreur")
            self.e.log(f"Guidage : {msg}")
        elif self.lbl_state.text() not in ("étoile perdue",):
            set_state(self.lbl_state, "à l'arrêt", "neutre")
        self.lbl_lock.setText("non")

    def on_sample(self, s) -> None:
        self.hist_t.append(s.t - self._t0)
        self.hist_a.append(s.across)
        self.hist_l.append(s.along)
        self.curve_a.setData(list(self.hist_t), list(self.hist_a))
        self.curve_l.setData(list(self.hist_t), list(self.hist_l))
        self.lbl_err.setText(f"{s.across:+.2f} / {s.along:+.2f} px")
        ra, rl = self.guide_rms()
        self.lbl_rms.setText(f"{ra:.2f} / {rl:.2f} px")
        self.lbl_lock.setText("oui" if self.guider is not None and self.guider.locked else "non")
