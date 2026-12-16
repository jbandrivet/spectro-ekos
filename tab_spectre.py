"""Onglet Spectre : série de poses, empilement, extraction, étalonnage, enregistrement."""
from __future__ import annotations

import math
import os
import threading
import time
from typing import List, Optional

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                             QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog,
                             QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                             QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import ekos_link as EK
import sauvegarde as SV
import vision as V
from widgets import ImageView, Sunken, set_state, state_label

AUTRE = "Autre longueur d'onde…"


class TabSpectre(QWidget):
    def __init__(self, etat) -> None:
        super().__init__()
        self.e = etat
        self.guidage = None                       # onglet guidage (posé par la fenêtre)
        self.img2d: Optional[np.ndarray] = None
        self.spec: Optional[V.Spectrum1D] = None
        self.frames: List[np.ndarray] = []
        self.last_files: List[str] = []
        self.stop_ev = threading.Event()
        self.worker: Optional[threading.Thread] = None
        self.pick_mode = False
        cal = self.e.get_json("etalonnage_lambda", {})
        self.cal = V.Calibration([tuple(p) for p in cal.get("pairs", [])], int(cal.get("degree", 1)),
                                 cal.get("coeffs"))
        self.line_items: list = []

        root = QHBoxLayout(self)
        split = QSplitter(Qt.Orientation.Vertical)
        self.view = ImageView()
        split.addWidget(Sunken(self.view))
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.setLabel("left", "flux")
        self.curve = self.plot.plot(pen=pg.mkPen("#000080", width=1))
        self.plot.scene().sigMouseClicked.connect(self._plot_click)
        self.cursor = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#C00000", style=Qt.PenStyle.DashLine))
        self.cursor.setVisible(False)
        self.plot.addItem(self.cursor)
        split.addWidget(Sunken(self.plot))
        split.setSizes([330, 480])
        root.addWidget(split, 1)

        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(2, 2, 2, 2)

        g = QGroupBox("Série de poses")
        fl = QGridLayout(g)
        self.ed_obj = QLineEdit()
        self.sp_exp = QDoubleSpinBox()
        self.sp_exp.setRange(0.1, 3600)
        self.sp_exp.setDecimals(1)
        self.sp_exp.setSuffix(" s")
        self.sp_exp.setValue(float(self.e.settings.value("spectre/pose", 60)))
        self.sp_n = QSpinBox()
        self.sp_n.setRange(1, 999)
        self.sp_n.setValue(int(self.e.settings.value("spectre/nombre", 5)))
        self.cb_bin = QComboBox()
        self.cb_bin.addItems(["1", "2", "3", "4"])
        self.cb_bin.setCurrentText(str(self.e.settings.value("spectre/bin", "1")))
        self.ck_wait = QCheckBox("Attendre que l'étoile soit tenue sur la fente")
        self.ck_wait.setChecked(self.e.settings.value("spectre/attendre", "true") == "true")
        self.cb_type = QComboBox()
        self.cb_type.addItems(["Objet", "Lampe d'étalonnage", "Flat", "Noir (dark)", "Offset"])
        self.ed_dir = QLineEdit(self.e.settings.value("spectre/dossier",
                                                      os.path.join(os.path.expanduser("~"), "Images", "Spectro_Ekos")))
        self.btn_dir = QPushButton("…")
        self.btn_dir.setToolTip("Choisir le dossier des images")
        self.btn_run = QPushButton("LANCER LA SÉRIE")
        self.btn_run.setObjectName("BoutonGo")
        self.btn_test = QPushButton("UNE POSE D'ESSAI")
        self.btn_stop = QPushButton("ARRÊTER")
        self.btn_stop.setObjectName("BoutonStop")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)       # « 100 % » illisible sur le bleu ; l'état est écrit dessous
        self.lbl_run = state_label("à l'arrêt", "neutre")
        fl.addWidget(QLabel("Objet :"), 0, 0)
        fl.addWidget(self.ed_obj, 0, 1, 1, 2)
        fl.addWidget(QLabel("Type :"), 1, 0)
        fl.addWidget(self.cb_type, 1, 1, 1, 2)
        fl.addWidget(QLabel("Pose :"), 2, 0)
        fl.addWidget(self.sp_exp, 2, 1, 1, 2)
        fl.addWidget(QLabel("Nombre :"), 3, 0)
        fl.addWidget(self.sp_n, 3, 1, 1, 2)
        fl.addWidget(QLabel("Binning :"), 4, 0)
        fl.addWidget(self.cb_bin, 4, 1, 1, 2)
        fl.addWidget(self.ck_wait, 5, 0, 1, 3)
        fl.addWidget(QLabel("Dossier :"), 6, 0)
        fl.addWidget(self.ed_dir, 6, 1)
        fl.addWidget(self.btn_dir, 6, 2)
        hb = QHBoxLayout()
        hb.addWidget(self.btn_run)
        hb.addWidget(self.btn_stop)
        fl.addLayout(hb, 7, 0, 1, 3)
        fl.addWidget(self.btn_test, 8, 0, 1, 3)
        fl.addWidget(self.bar, 9, 0, 1, 3)
        fl.addWidget(self.lbl_run, 10, 0, 1, 3)
        fl.setColumnStretch(1, 1)
        sv.addWidget(g)

        g = QGroupBox("Extraction")
        fl = QGridLayout(g)
        self.ck_horiz = QCheckBox("Spectre horizontal (couleurs de gauche à droite)")
        self.ck_horiz.setChecked(self.e.settings.value("spectre/horizontal", "true") == "true")
        self.cb_stack = QComboBox()
        self.cb_stack.addItems(["médiane", "moyenne"])
        self.btn_open = QPushButton("Ouvrir des FITS…")
        self.btn_extract = QPushButton("EXTRAIRE")
        self.lbl_trace = QLabel("")
        self.lbl_trace.setWordWrap(True)
        fl.addWidget(self.ck_horiz, 0, 0, 1, 2)
        fl.addWidget(QLabel("Empilement :"), 1, 0)
        fl.addWidget(self.cb_stack, 1, 1)
        fl.addWidget(self.btn_open, 2, 0)
        fl.addWidget(self.btn_extract, 2, 1)
        fl.addWidget(self.lbl_trace, 3, 0, 1, 2)
        sv.addWidget(g)

        g = QGroupBox("Étalonnage en longueur d'onde")
        fl = QGridLayout(g)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Pixel", "Raie (Å)", "Écart (Å)"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(130)
        self.btn_pick = QPushButton("Ajouter une raie (clic sur le spectre)")
        self.btn_pick.setCheckable(True)
        self.btn_del = QPushButton("Retirer la raie choisie")
        self.sp_deg = QSpinBox()
        self.sp_deg.setRange(1, 3)
        self.sp_deg.setValue(self.cal.degree)
        self.btn_fit = QPushButton("CALCULER")
        self.btn_clear = QPushButton("Tout effacer")
        self.lbl_cal = QLabel("")
        self.lbl_cal.setWordWrap(True)
        fl.addWidget(self.table, 0, 0, 1, 2)
        fl.addWidget(self.btn_pick, 1, 0, 1, 2)
        fl.addWidget(self.btn_del, 2, 0)
        fl.addWidget(self.btn_clear, 2, 1)
        fl.addWidget(QLabel("Degré du polynôme :"), 3, 0)
        fl.addWidget(self.sp_deg, 3, 1)
        fl.addWidget(self.btn_fit, 4, 0, 1, 2)
        fl.addWidget(self.lbl_cal, 5, 0, 1, 2)
        sv.addWidget(g)

        g = QGroupBox("Enregistrer")
        fl = QVBoxLayout(g)
        self.btn_save = QPushButton("ENREGISTRER LE SPECTRE")
        self.btn_save.setToolTip("Écrit un .dat et un .fits 1D")
        self.lbl_saved = QLabel("")
        self.lbl_saved.setWordWrap(True)
        fl.addWidget(self.btn_save)
        fl.addWidget(self.lbl_saved)
        sv.addWidget(g)
        sv.addStretch(1)

        sc = QScrollArea()
        sc.setWidget(side)
        sc.setWidgetResizable(True)
        sc.setFixedWidth(500)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(sc)

        self.btn_dir.clicked.connect(self._choose_dir)
        self.btn_run.clicked.connect(lambda: self.run_series(save=True))
        self.btn_test.clicked.connect(lambda: self.run_series(save=False, count=1))
        self.btn_stop.clicked.connect(self.stop)
        self.btn_open.clicked.connect(self.open_fits)
        self.btn_extract.clicked.connect(self.extract)
        self.btn_pick.toggled.connect(self._pick_toggled)
        self.btn_del.clicked.connect(self._del_line)
        self.btn_clear.clicked.connect(self._clear_lines)
        self.btn_fit.clicked.connect(self.fit)
        self.btn_save.clicked.connect(self.save)
        self.ck_horiz.toggled.connect(lambda v: (self.e.settings.setValue("spectre/horizontal", "true" if v else "false"),
                                                self.extract()))
        self.e.bus.spec_frame.connect(self.on_frame)
        self.e.bus.spec_done.connect(self.on_done)
        self._refresh_table()
        self._show_cal_label()

    # ---------------------------------------------------------------- série
    def _choose_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier des images", self.ed_dir.text())
        if d:
            self.ed_dir.setText(d)

    def showEvent(self, ev) -> None:
        if not self.ed_obj.text() and self.e.target_name:
            self.ed_obj.setText(self.e.target_name)
        super().showEvent(ev)

    def run_series(self, save: bool, count: Optional[int] = None) -> None:
        cam = self.e.spec_cam
        if cam is None:
            QMessageBox.warning(self, "Spectre", "Choisir la caméra spectre dans l'onglet Connexion.")
            return
        if self.worker is not None and self.worker.is_alive():
            return
        n = count or self.sp_n.value()
        exp = self.sp_exp.value()
        kind = self.cb_type.currentText()
        obj = self.ed_obj.text().strip() or self.e.target_name or "objet"
        wait = self.ck_wait.isChecked() and kind == "Objet" and save
        if wait and (self.guidage is None or not (self.guidage.worker and self.guidage.worker.is_alive())):
            r = QMessageBox.question(self, "Spectre", "Le guidage sur la fente ne tourne pas. "
                                     "Lancer quand même la série sans attendre l'étoile ?")
            if r != QMessageBox.StandardButton.Yes:
                return
            wait = False
        s = self.e.settings
        s.setValue("spectre/pose", exp)
        s.setValue("spectre/nombre", self.sp_n.value())
        s.setValue("spectre/bin", self.cb_bin.currentText())
        s.setValue("spectre/attendre", "true" if self.ck_wait.isChecked() else "false")
        s.setValue("spectre/dossier", self.ed_dir.text())
        self.stop_ev.clear()
        self.frames = []
        self.last_files = []
        self.bar.setRange(0, n)
        self.bar.setValue(0)
        set_state(self.lbl_run, "série en cours" if save else "pose d'essai", "attente")
        b = int(self.cb_bin.currentText())
        folder = SV.night_folder(self.ed_dir.text()) if save else ""
        prefix = {"Objet": SV.safe_name(obj), "Lampe d'étalonnage": SV.safe_name(obj) + "_lampe",
                  "Flat": "flat", "Noir (dark)": "noir", "Offset": "offset"}[kind]
        stamp = time.strftime("%Y%m%d_%H%M%S")
        mount = self.e.mount
        imgtyp = {"Objet": "Light Frame", "Lampe d'étalonnage": "Calib", "Flat": "Flat Field",
                  "Noir (dark)": "Dark Frame", "Offset": "Bias Frame"}[kind]

        def run():
            msg = ""
            try:
                cam.set_binning(b)
                for i in range(n):
                    if self.stop_ev.is_set():
                        break
                    if wait:
                        t0 = time.time()
                        warned = False
                        while not self.guidage.is_locked() and not self.stop_ev.is_set():
                            if not warned and time.time() - t0 > 5:
                                self.e.log("Pose en attente : l'étoile n'est pas encore tenue sur la fente")
                                warned = True
                            if not (self.guidage.worker and self.guidage.worker.is_alive()):
                                raise RuntimeError("le guidage s'est arrêté")
                            time.sleep(0.3)
                    fr = cam.expose(exp, timeout_extra=60, stop=self.stop_ev)
                    if fr is None:
                        break
                    self.frames.append(fr.data)
                    if save:
                        hdr = {"OBJECT": obj, "IMAGETYP": imgtyp, "EXPTIME": exp, "XBINNING": b, "YBINNING": b,
                               "DATE-OBS": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(fr.received - exp)),
                               "INSTRUME": cam.device, "PROGRAM": "Spectro Ekos"}
                        if mount is not None and (rd := mount.radec()):
                            hdr["OBJCTRA"] = EK.fmt_ra(rd[0]).replace("h ", " ").replace("m ", " ").rstrip("s")
                            hdr["OBJCTDEC"] = EK.fmt_dec(rd[1]).replace("° ", " ").replace("' ", " ").rstrip('"')
                            hdr["TELESCOP"] = mount.device
                        if self.guidage is not None:
                            ra, _ = self.guidage.guide_rms()
                            if not math.isnan(ra):
                                hdr["GUIDRMS"] = round(ra, 3)
                        path = os.path.join(folder, f"{prefix}_{stamp}_{i + 1:03d}.fits")
                        SV.save_fits(path, fr.data, hdr)
                        self.last_files.append(path)
                    self.e.bus.spec_frame.emit(fr.data, i + 1, n)
                if self.stop_ev.is_set():
                    msg = "série arrêtée"
            except Exception as exc:
                msg = f"erreur : {exc}"
            stacked = None
            if self.frames:
                stacked = V.stack_frames(self.frames, self.cb_stack.currentText()) if len(self.frames) > 1 \
                    else self.frames[0]
                if save and len(self.frames) > 1:
                    p = os.path.join(folder, f"{prefix}_{stamp}_empile.fits")
                    SV.save_fits(p, stacked, {"OBJECT": obj, "IMAGETYP": imgtyp, "EXPTIME": exp * len(self.frames),
                                              "NCOMBINE": len(self.frames), "PROGRAM": "Spectro Ekos"})
                    self.last_files.append(p)
            self.e.bus.spec_done.emit(stacked, msg)
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def stop(self) -> None:
        self.stop_ev.set()

    def on_frame(self, img: np.ndarray, i: int, n: int) -> None:
        self.bar.setValue(i)
        self.img2d = img
        self.view.set_image(img)
        self.extract()
        self.e.log(f"Pose spectre {i}/{n} reçue")

    def on_done(self, stacked, msg: str) -> None:
        if stacked is not None:
            self.img2d = stacked
            self.view.set_image(stacked)
            self.extract()
        if msg:
            set_state(self.lbl_run, msg, "erreur" if msg.startswith("erreur") else "neutre")
            self.e.log(f"Spectre : {msg}")
        else:
            set_state(self.lbl_run, "série terminée", "ok")
        if self.last_files:
            self.lbl_saved.setText(f"Images dans {os.path.dirname(self.last_files[0])}")
            self.e.log(f"{len(self.last_files)} fichier(s) enregistré(s) dans {os.path.dirname(self.last_files[0])}")

    # ---------------------------------------------------------------- extraction
    def open_fits(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Images de spectre", self.ed_dir.text(),
                                                "FITS (*.fits *.fit *.fts)")
        if not files:
            return
        try:
            frames = [SV.load_fits_image(f)[0] for f in files]
        except Exception as exc:
            QMessageBox.warning(self, "FITS", f"Lecture impossible : {exc}")
            return
        if len({f.shape for f in frames}) > 1:
            QMessageBox.warning(self, "FITS", "Les images n'ont pas toutes la même taille.")
            return
        self.img2d = V.stack_frames(frames, self.cb_stack.currentText()) if len(frames) > 1 else frames[0]
        self.view._first = True
        self.view.set_image(self.img2d)
        self.ed_obj.setText(SV.load_fits_image(files[0])[1].get("OBJECT", self.ed_obj.text()))
        self.extract()
        self.e.log(f"{len(files)} image(s) ouverte(s)")

    def extract(self) -> None:
        if self.img2d is None:
            return
        sp = V.extract_spectrum(self.img2d, self.ck_horiz.isChecked())
        if sp is None:
            self.lbl_trace.setText("Pas de trace de spectre trouvée (étoile pas dans la fente ?)")
            return
        self.spec = sp
        self.lbl_trace.setText(f"Trace à la ligne {sp.trace_y:.1f}, pente {sp.trace_slope * 1000:+.1f} px pour "
                               f"1000 px, largeur prise {2 * sp.half_width:.0f} px.")
        self._draw()

    def _draw(self) -> None:
        if self.spec is None:
            return
        x = self.spec.pixels
        if self.cal.coeffs:
            x = self.cal.wavelength(x)
            self.plot.setLabel("bottom", "longueur d'onde (Å)")
        else:
            self.plot.setLabel("bottom", "pixel")
        self.curve.setData(x, self.spec.flux)
        for it in self.line_items:
            self.plot.removeItem(it)
        self.line_items = []
        for px, lam in self.cal.pairs:
            pos = float(self.cal.wavelength(np.array([px]))[0]) if self.cal.coeffs else px
            ln = pg.InfiniteLine(pos=pos, angle=90, movable=False, pen=pg.mkPen("#008000", width=1),
                                 label=f"{lam:.1f}", labelOpts={"position": 0.92, "color": "#008000"})
            self.plot.addItem(ln)
            self.line_items.append(ln)

    # ---------------------------------------------------------------- étalonnage
    def _pick_toggled(self, on: bool) -> None:
        self.pick_mode = on
        if on:
            self.e.log("Cliquer sur une raie du spectre (creux ou pic)")

    def _plot_click(self, ev) -> None:
        if not self.pick_mode or self.spec is None or ev.button() != Qt.MouseButton.LeftButton:
            return
        p = self.plot.getPlotItem().vb.mapSceneToView(ev.scenePos())
        xv = float(p.x())
        if self.cal.coeffs:
            px_axis = self.spec.pixels
            xv = float(px_axis[int(np.argmin(np.abs(self.cal.wavelength(px_axis) - xv)))])
        px = V.refine_line(self.spec.pixels, self.spec.flux, xv)
        guess = ""
        if self.cal.coeffs:
            lam_here = float(self.cal.wavelength(np.array([px]))[0])
            guess = min(V.LINES, key=lambda k: abs(V.LINES[k] - lam_here))
        items = list(V.LINES) + [AUTRE]
        idx = items.index(guess) if guess in items else 0
        self.cursor.setPos(float(self.cal.wavelength(np.array([px]))[0]) if self.cal.coeffs else px)
        self.cursor.setVisible(True)
        name, ok = QInputDialog.getItem(self, "Raie", f"Raie au pixel {px:.2f} :", items, idx, False)
        self.cursor.setVisible(False)
        if not ok:
            return
        if name == AUTRE:
            lam, ok = QInputDialog.getDouble(self, "Raie", "Longueur d'onde (Å) :", 6562.79, 2000, 30000, 2)
            if not ok:
                return
        else:
            lam = V.LINES[name]
        self.cal.pairs = [p for p in self.cal.pairs if abs(p[0] - px) > 2] + [(px, lam)]
        self.cal.pairs.sort()
        self._save_cal()
        self._refresh_table()
        self._draw()
        if len(self.cal.pairs) >= 2:
            self.fit()

    def _del_line(self) -> None:
        r = self.table.currentRow()
        if 0 <= r < len(self.cal.pairs):
            del self.cal.pairs[r]
            self._save_cal()
            self._refresh_table()
            if len(self.cal.pairs) >= 2:
                self.fit()
            else:
                self.cal.coeffs = None
                self._save_cal()
                self._show_cal_label()
                self._draw()

    def _clear_lines(self) -> None:
        if QMessageBox.question(self, "Étalonnage", "Effacer toutes les raies et l'étalonnage ?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.cal = V.Calibration([], self.sp_deg.value(), None)
        self._save_cal()
        self._refresh_table()
        self._show_cal_label()
        self._draw()

    def fit(self) -> None:
        self.cal.degree = self.sp_deg.value()
        try:
            _, rms = self.cal.fit()
        except ValueError as exc:
            QMessageBox.information(self, "Étalonnage", str(exc))
            return
        self._save_cal()
        self._refresh_table()
        self._show_cal_label(rms)
        self._draw()
        self.e.log("Étalonnage en longueur d'onde calculé")

    def _show_cal_label(self, rms: Optional[float] = None) -> None:
        if not self.cal.coeffs:
            self.lbl_cal.setText("Pas d'étalonnage : axe en pixels.")
            return
        mid = 600.0 if self.spec is None else float(self.spec.pixels.mean())
        disp = self.cal.dispersion(mid)
        txt = f"Dispersion {disp:.3f} Å/pixel au centre ({len(self.cal.pairs)} raies"
        if rms is not None:
            txt += f", écart moyen {rms:.2f} Å"
        self.lbl_cal.setText(txt + ").")

    def _refresh_table(self) -> None:
        self.table.setRowCount(len(self.cal.pairs))
        for r, (px, lam) in enumerate(self.cal.pairs):
            self.table.setItem(r, 0, QTableWidgetItem(f"{px:.2f}"))
            self.table.setItem(r, 1, QTableWidgetItem(f"{lam:.2f}"))
            res = ""
            if self.cal.coeffs:
                res = f"{lam - float(self.cal.wavelength(np.array([px]))[0]):+.2f}"
            self.table.setItem(r, 2, QTableWidgetItem(res))

    def _save_cal(self) -> None:
        self.e.set_json("etalonnage_lambda", {"pairs": self.cal.pairs, "degree": self.cal.degree,
                                              "coeffs": self.cal.coeffs})

    # ---------------------------------------------------------------- enregistrement
    def save(self) -> None:
        if self.spec is None:
            QMessageBox.information(self, "Enregistrer", "Pas de spectre à enregistrer.")
            return
        obj = self.ed_obj.text().strip() or self.e.target_name or "objet"
        folder = SV.night_folder(self.ed_dir.text())
        base = os.path.join(folder, f"{SV.safe_name(obj)}_{time.strftime('%Y%m%d_%H%M%S')}_spectre")
        meta = {"OBJECT": obj, "DATE-OBS": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
                "PROGRAM": "Spectro Ekos", "NCOMBINE": max(1, len(self.frames))}
        if self.frames:
            meta["EXPTIME"] = self.sp_exp.value() * len(self.frames)
        files = SV.save_spectrum(base, self.spec.pixels, self.spec.flux, self.cal.coeffs, meta)
        self.lbl_saved.setText("Enregistré : " + ", ".join(os.path.basename(f) for f in files))
        self.e.log(f"Spectre enregistré : {files[0]}")
