"""Spectro Ekos : fenêtre principale, onglets Connexion et Cible."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from typing import Dict, Optional

from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                             QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
                             QSpinBox, QSplitter, QTabWidget, QVBoxLayout, QWidget, QCompleter)

import ekos_link as EK
from indi_client import Camera, GuidePort, IndiClient, Mount
from widgets import Bus, set_state, state_label, title_label

ICI = os.path.dirname(os.path.abspath(__file__))
SIMU_PORT = 7625


class Etat:
    """Ce que les onglets partagent."""

    def __init__(self) -> None:
        self.client = IndiClient()
        self.bus = Bus()
        self.settings = QSettings("SpectroEkos", "SpectroEkos")
        self.mount: Optional[Mount] = None
        self.slit_cam: Optional[Camera] = None
        self.spec_cam: Optional[Camera] = None
        self.port: Optional[GuidePort] = None
        self.target_name = ""
        self.target_now: Optional[tuple] = None

    def log(self, msg: str) -> None:
        self.bus.log.emit(msg)

    def get_json(self, key: str, default):
        v = self.settings.value(key)
        if v is None:
            return default
        try:
            return json.loads(v)
        except (TypeError, ValueError):
            return default

    def set_json(self, key: str, value) -> None:
        self.settings.setValue(key, json.dumps(value))


# ====================================================================== Connexion
class TabConnexion(QWidget):
    def __init__(self, etat: Etat) -> None:
        super().__init__()
        self.e = etat
        self.simu_proc: Optional[subprocess.Popen] = None
        lay = QVBoxLayout(self)

        # --- Ekos
        g1 = QGroupBox("KStars / Ekos")
        f1 = QGridLayout(g1)
        self.lbl_ekos = state_label("KStars : ?", "neutre")
        self.cb_profil = QComboBox()
        self.btn_profils = QPushButton("Actualiser")
        self.btn_start_ekos = QPushButton("Démarrer Ekos avec ce profil")
        f1.addWidget(QLabel("État :"), 0, 0)
        f1.addWidget(self.lbl_ekos, 0, 1, 1, 2)
        f1.addWidget(QLabel("Profil Ekos :"), 1, 0)
        f1.addWidget(self.cb_profil, 1, 1)
        f1.addWidget(self.btn_profils, 1, 2)
        f1.addWidget(self.btn_start_ekos, 2, 1, 1, 2)
        aide = QLabel("Le profil Ekos doit contenir la monture, la caméra de fente et la caméra spectre. "
                      "Ekos et Spectro Ekos se partagent ensuite les mêmes appareils.")
        aide.setWordWrap(True)
        f1.addWidget(aide, 3, 0, 1, 3)
        lay.addWidget(g1)

        # --- INDI
        g2 = QGroupBox("Serveur INDI")
        f2 = QGridLayout(g2)
        self.ed_host = QLineEdit(self.e.settings.value("indi/host", "localhost"))
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65535)
        self.sp_port.setValue(int(self.e.settings.value("indi/port", 7624)))
        self.btn_connect = QPushButton("Se connecter")
        self.lbl_indi = state_label("non connecté", "neutre")
        self.btn_simu = QPushButton("Essayer avec le simulateur")
        self.btn_simu.setToolTip("Lance un faux télescope (monture + 2 caméras) sur le port 7625 "
                                 "pour essayer sans matériel. Ekos n'est pas touché.")
        f2.addWidget(QLabel("Machine :"), 0, 0)
        f2.addWidget(self.ed_host, 0, 1)
        f2.addWidget(QLabel("Port :"), 0, 2)
        f2.addWidget(self.sp_port, 0, 3)
        f2.addWidget(self.btn_connect, 1, 1)
        f2.addWidget(self.lbl_indi, 1, 2, 1, 2)
        f2.addWidget(self.btn_simu, 2, 1)
        lay.addWidget(g2)

        # --- Appareils
        g3 = QGroupBox("Appareils")
        f3 = QFormLayout(g3)
        self.cb_mount = QComboBox()
        self.cb_slit = QComboBox()
        self.cb_spec = QComboBox()
        self.cb_port = QComboBox()
        f3.addRow("Monture :", self.cb_mount)
        f3.addRow("Caméra de fente (guidage) :", self.cb_slit)
        f3.addRow("Caméra spectre :", self.cb_spec)
        f3.addRow("Impulsions de guidage par :", self.cb_port)
        self.btn_use = QPushButton("Utiliser ces appareils")
        f3.addRow("", self.btn_use)
        self.lbl_devs = QLabel("")
        self.lbl_devs.setWordWrap(True)
        f3.addRow("", self.lbl_devs)
        lay.addWidget(g3)
        lay.addStretch(1)

        self.btn_profils.clicked.connect(self.refresh_ekos)
        self.btn_start_ekos.clicked.connect(self.start_ekos)
        self.btn_connect.clicked.connect(self.toggle_connect)
        self.btn_simu.clicked.connect(self.start_simu)
        self.btn_use.clicked.connect(self.use_devices)
        self.e.bus.disconnected.connect(self.on_disconnected)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_devices)
        self.timer.start(2000)
        QTimer.singleShot(200, self.refresh_ekos)

    # ---------------------------------------------------------------- Ekos
    def refresh_ekos(self) -> None:
        if not EK.kstars_running():
            set_state(self.lbl_ekos, "KStars n'est pas lancé", "erreur")
            return
        cur = self.cb_profil.currentText() or self.e.settings.value("ekos/profil", "")
        self.cb_profil.clear()
        self.cb_profil.addItems(EK.ekos_profiles())
        if cur:
            self.cb_profil.setCurrentText(cur)
        es, ind = EK.ekos_status()
        if es == 2 and ind == 2:
            set_state(self.lbl_ekos, "Ekos démarré, appareils INDI prêts", "ok")
        elif es in (1, 2):
            set_state(self.lbl_ekos, f"Ekos {EK.STATUS.get(es, '?')}, INDI {EK.STATUS.get(ind, '?')}", "attente")
        elif es == 3 or ind == 3:
            set_state(self.lbl_ekos, "Ekos ou INDI en erreur", "erreur")
        else:
            set_state(self.lbl_ekos, "KStars lancé, Ekos à l'arrêt", "neutre")

    def start_ekos(self) -> None:
        p = self.cb_profil.currentText()
        if not p:
            return
        self.e.settings.setValue("ekos/profil", p)
        if EK.ekos_start(p):
            self.e.log(f"Ekos démarre avec le profil « {p} »")
            for d in (2000, 5000, 9000):
                QTimer.singleShot(d, self.refresh_ekos)
            if self.sp_port.value() == SIMU_PORT:
                self.sp_port.setValue(7624)
        else:
            self.e.log("Ekos n'a pas pu démarrer (profil introuvable ?)")

    # ---------------------------------------------------------------- INDI
    def toggle_connect(self) -> None:
        if self.e.client.connected:
            self.e.client.disconnect()
            self.on_disconnected()
            return
        host, port = self.ed_host.text().strip() or "localhost", self.sp_port.value()
        try:
            self.e.client.connect(host, port)
        except OSError as exc:
            set_state(self.lbl_indi, "connexion refusée", "erreur")
            self.e.log(f"Pas de serveur INDI sur {host}:{port} ({exc}). Ekos est-il démarré ?")
            return
        self.e.settings.setValue("indi/host", host)
        self.e.settings.setValue("indi/port", port)
        self.e.client.on_message = lambda d, m: self.e.log(f"[{d}] {m}" if d else m)
        self.e.client.on_disconnect = lambda: self.e.bus.disconnected.emit()
        set_state(self.lbl_indi, f"connecté à {host}:{port}", "ok")
        self.btn_connect.setText("Se déconnecter")
        self.e.log(f"Connecté au serveur INDI {host}:{port}")
        QTimer.singleShot(1200, self.refresh_devices)
        QTimer.singleShot(2500, self.auto_use)

    def on_disconnected(self) -> None:
        set_state(self.lbl_indi, "non connecté", "neutre")
        self.btn_connect.setText("Se connecter")
        self.e.mount = self.e.slit_cam = self.e.spec_cam = self.e.port = None

    def start_simu(self) -> None:
        if shutil.which("indiserver") is None:
            QMessageBox.warning(self, "Simulateur", "indiserver n'est pas installé (paquet indi-bin).")
            return
        if self.simu_proc is None or self.simu_proc.poll() is not None:
            drv = os.path.join(ICI, "simulateur", "indi_spectro_simu.py")
            home = os.path.join(os.path.expanduser("~"), ".local", "share", "spectro_ekos", "simu_home")
            os.makedirs(home, exist_ok=True)
            # indiserver lance le pilote tel quel : on passe par une petite commande qui
            # utilise le même Python que l'appli (numpy et astropy y sont installés)
            lanceur = os.path.join(home, "spectro_ekos_simu")
            with open(lanceur, "w", encoding="utf-8") as f:
                f.write(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -I {shlex.quote(drv)} \"$@\"\n")
            os.chmod(lanceur, 0o755)
            env = dict(os.environ, HOME=home)
            self.simu_proc = subprocess.Popen(
                ["indiserver", "-p", str(SIMU_PORT), "-u", "/tmp/indiserver_spectro_ekos_simu", lanceur],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
            self.e.log("Simulateur lancé (port 7625)")
            time.sleep(1.5)
        if self.e.client.connected:
            self.e.client.disconnect()
        self.ed_host.setText("localhost")
        self.sp_port.setValue(SIMU_PORT)
        self.toggle_connect()

    def stop_simu(self) -> None:
        if self.simu_proc is not None and self.simu_proc.poll() is None:
            self.simu_proc.terminate()
            try:
                self.simu_proc.wait(3)
            except subprocess.TimeoutExpired:
                self.simu_proc.kill()

    # ---------------------------------------------------------------- appareils
    def _fill(self, cb: QComboBox, items, saved: str) -> None:
        cur = cb.currentText() or saved
        if [cb.itemText(i) for i in range(cb.count())] == list(items):
            return
        cb.blockSignals(True)
        cb.clear()
        cb.addItems(items)
        if cur in items:
            cb.setCurrentText(cur)
        cb.blockSignals(False)

    def refresh_devices(self) -> None:
        c = self.e.client
        if not c.connected:
            return
        s = self.e.settings
        cams = c.cameras()
        self._fill(self.cb_mount, c.mounts(), s.value("dev/mount", ""))
        self._fill(self.cb_slit, cams, s.value("dev/slit", ""))
        self._fill(self.cb_spec, cams, s.value("dev/spec", ""))
        self._fill(self.cb_port, c.guide_ports() or c.mounts(), s.value("dev/port", ""))
        if not self.cb_slit.currentText() and len(cams) > 1:
            pass
        lst = []
        for d in c.devices():
            lst.append(f"{d} ({'connecté' if c.is_connected(d) else 'non connecté'})")
        self.lbl_devs.setText("Vus sur le serveur : " + (", ".join(lst) if lst else "aucun appareil"))

    def auto_use(self) -> None:
        """Choix automatique quand c'est évident (noms « fente/guide » et « spectre »)."""
        c = self.e.client
        cams = c.cameras()
        s = self.e.settings
        if not s.value("dev/slit") and len(cams) >= 2:
            for cam in cams:
                low = cam.lower()
                if "fente" in low or "slit" in low or "guide" in low:
                    self.cb_slit.setCurrentText(cam)
                elif "spec" in low:
                    self.cb_spec.setCurrentText(cam)
        if self.cb_slit.currentText() and self.cb_spec.currentText() \
                and self.cb_slit.currentText() != self.cb_spec.currentText():
            self.use_devices()

    def use_devices(self) -> None:
        c = self.e.client
        if not c.connected:
            return
        m, sl, sp, po = (self.cb_mount.currentText(), self.cb_slit.currentText(),
                         self.cb_spec.currentText(), self.cb_port.currentText())
        if sl and sl == sp:
            QMessageBox.warning(self, "Appareils", "La caméra de fente et la caméra spectre doivent être différentes.")
            return
        s = self.e.settings
        s.setValue("dev/mount", m)
        s.setValue("dev/slit", sl)
        s.setValue("dev/spec", sp)
        s.setValue("dev/port", po)
        self.e.mount = Mount(c, m) if m else None
        self.e.port = GuidePort(c, po) if po else None
        self.e.slit_cam = Camera(c, sl) if sl else None
        self.e.spec_cam = Camera(c, sp) if sp else None

        def prep():
            for d in (m, po):
                if d and not c.is_connected(d):
                    c.connect_device(d)
            for cam in (self.e.slit_cam, self.e.spec_cam):
                if cam is not None:
                    try:
                        cam.prepare()
                    except Exception as exc:
                        self.e.log(f"{cam.device} : {exc}")
            self.e.log(f"Appareils : monture « {m} », fente « {sl} », spectre « {sp} », guidage par « {po} »")
        threading.Thread(target=prep, daemon=True).start()


# ====================================================================== Cible
class TabCible(QWidget):
    def __init__(self, etat: Etat) -> None:
        super().__init__()
        self.e = etat
        self.catalogue: Dict[str, list] = {}
        try:
            with open(os.path.join(ICI, "catalogue.json"), encoding="utf-8") as f:
                self.catalogue = json.load(f).get("TARGETS", {})
        except (OSError, ValueError):
            pass
        lay = QVBoxLayout(self)

        g1 = QGroupBox("Chercher la cible")
        f1 = QGridLayout(g1)
        self.ed_nom = QLineEdit()
        self.ed_nom.setPlaceholderText("Véga, M 57, Arcturus, HD 172167…")
        self.btn_chercher = QPushButton("Chercher dans KStars")
        self.ck_internet = QCheckBox("Chercher aussi sur Internet")
        self.cb_liste = QComboBox()
        self.cb_cat = QComboBox()
        self.cb_cat.setEditable(True)
        self.cb_cat.addItem("")
        self.cb_cat.addItems(sorted(self.catalogue))
        comp = QCompleter(sorted(self.catalogue))
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        self.cb_cat.setCompleter(comp)
        f1.addWidget(QLabel("Nom :"), 0, 0)
        f1.addWidget(self.ed_nom, 0, 1)
        f1.addWidget(self.btn_chercher, 0, 2)
        f1.addWidget(self.ck_internet, 1, 1)
        f1.addWidget(QLabel("Liste d'observation KStars :"), 2, 0)
        f1.addWidget(self.cb_liste, 2, 1, 1, 2)
        f1.addWidget(QLabel("Catalogue SpectroBox :"), 3, 0)
        f1.addWidget(self.cb_cat, 3, 1, 1, 2)
        lay.addWidget(g1)

        g2 = QGroupBox("Coordonnées (date du jour, pour le GoTo)")
        f2 = QGridLayout(g2)
        self.lbl_obj = QLabel("—")
        self.lbl_obj.setObjectName("grand")
        self.ed_ra = QLineEdit()
        self.ed_dec = QLineEdit()
        self.lbl_j2000 = QLabel("")
        f2.addWidget(self.lbl_obj, 0, 0, 1, 4)
        f2.addWidget(QLabel("AD :"), 1, 0)
        f2.addWidget(self.ed_ra, 1, 1)
        f2.addWidget(QLabel("Déc :"), 1, 2)
        f2.addWidget(self.ed_dec, 1, 3)
        f2.addWidget(self.lbl_j2000, 2, 0, 1, 4)
        self.btn_goto = QPushButton("Envoyer le GoTo")
        self.btn_stop = QPushButton("Arrêter la monture")
        self.btn_kstars = QPushButton("Montrer dans KStars")
        hb = QHBoxLayout()
        hb.addWidget(self.btn_goto)
        hb.addWidget(self.btn_stop)
        hb.addWidget(self.btn_kstars)
        f2.addLayout(hb, 3, 0, 1, 4)
        lay.addWidget(g2)

        g3 = QGroupBox("Monture")
        f3 = QFormLayout(g3)
        self.lbl_mpos = QLabel("—")
        self.lbl_mstate = state_label("pas de monture", "neutre")
        f3.addRow("Position :", self.lbl_mpos)
        f3.addRow("État :", self.lbl_mstate)
        lay.addWidget(g3)
        note = QLabel("Après le GoTo, l'étoile arrive en général à côté de la fente : "
                      "passer à l'onglet « Fente et guidage » pour la mettre dessus.")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)

        self.btn_chercher.clicked.connect(self.chercher)
        self.ed_nom.returnPressed.connect(self.chercher)
        self.cb_liste.activated.connect(lambda _: self._from_name(self.cb_liste.currentText()))
        self.cb_cat.activated.connect(lambda _: self._from_catalogue(self.cb_cat.currentText()))
        self.btn_goto.clicked.connect(self.goto)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_kstars.clicked.connect(lambda: EK.show_in_kstars(self.e.target_name) if self.e.target_name else None)
        self.e.bus.goto_done.connect(self._goto_done)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_mount)
        self.timer.start(1000)
        QTimer.singleShot(500, self.refresh_list)
        last = self.e.get_json("cible", None)
        if last:
            self._set_target(last["nom"], last["ra"], last["dec"], last.get("j2000", ""))

    def refresh_list(self) -> None:
        names = EK.wishlist() if EK.kstars_running() else []
        self.cb_liste.clear()
        self.cb_liste.addItem("" if names else "(liste vide)")
        self.cb_liste.addItems(names)

    def _set_target(self, nom: str, ra_now: float, dec_now: float, j2000: str = "") -> None:
        self.e.target_name = nom
        self.e.target_now = (ra_now, dec_now)
        self.lbl_obj.setText(nom)
        self.ed_ra.setText(EK.fmt_ra(ra_now))
        self.ed_dec.setText(EK.fmt_dec(dec_now))
        self.lbl_j2000.setText(j2000)
        self.e.set_json("cible", {"nom": nom, "ra": ra_now, "dec": dec_now, "j2000": j2000})

    def _from_name(self, name: str) -> bool:
        if not name.strip() or name.startswith("("):
            return False
        o = EK.resolve(name, internet=self.ck_internet.isChecked())
        if o is None:
            return False
        self._set_target(o.long_name, o.ra_now_h, o.dec_now,
                         f"J2000 : {EK.fmt_ra(o.ra_j2000_h)}  {EK.fmt_dec(o.dec_j2000)}"
                         + (f"   magnitude {o.magnitude}" if o.magnitude else ""))
        self.e.log(f"Cible : {o.long_name}")
        return True

    def chercher(self) -> None:
        n = self.ed_nom.text().strip()
        if not n:
            return
        if not EK.kstars_running():
            QMessageBox.warning(self, "Cible", "KStars n'est pas lancé : utiliser le catalogue ou taper les coordonnées.")
            return
        if not self._from_name(n):
            QMessageBox.information(self, "Cible", f"« {n} » introuvable dans KStars."
                                    + ("" if self.ck_internet.isChecked() else
                                       " Essayer en cochant « Chercher aussi sur Internet »."))

    def _from_catalogue(self, name: str) -> None:
        if name not in self.catalogue:
            return
        ra_deg, dec = self.catalogue[name]
        short = name.split("(")[0].strip()
        if EK.kstars_running() and self._from_name(short):
            return
        ra_now, dec_now = EK.j2000_to_now(ra_deg / 15.0, dec)
        self._set_target(name, ra_now, dec_now, f"J2000 : {EK.fmt_ra(ra_deg / 15)}  {EK.fmt_dec(dec)}")

    def goto(self) -> None:
        m = self.e.mount
        if m is None:
            QMessageBox.warning(self, "GoTo", "Pas de monture : la choisir dans l'onglet Connexion.")
            return
        try:
            ra = EK.parse_ra(self.ed_ra.text())
            dec = EK.parse_dec(self.ed_dec.text())
        except ValueError as exc:
            QMessageBox.warning(self, "GoTo", f"Coordonnées illisibles : {exc}")
            return
        if self.e.target_now is None or abs(ra - self.e.target_now[0]) > 1e-4 or abs(dec - self.e.target_now[1]) > 1e-3:
            self._set_target("Coordonnées tapées", ra, dec)
        self.e.log(f"GoTo vers {self.lbl_obj.text()} ({EK.fmt_ra(ra)}  {EK.fmt_dec(dec)})")

        def run():
            try:
                m.goto(ra, dec)
                ok = m.wait_goto()
            except Exception as exc:
                self.e.log(f"GoTo : {exc}")
                ok = False
            self.e.bus.goto_done.emit(ok)
        threading.Thread(target=run, daemon=True).start()

    def _goto_done(self, ok: bool) -> None:
        self.e.log("GoTo terminé" if ok else "GoTo pas terminé (arrêté, refusé ou trop long)")

    def stop(self) -> None:
        if self.e.mount is not None:
            self.e.mount.abort()
            self.e.log("Monture arrêtée")

    def refresh_mount(self) -> None:
        m = self.e.mount
        if m is None or not self.e.client.connected:
            set_state(self.lbl_mstate, "pas de monture", "neutre")
            return
        rd = m.radec()
        if rd:
            self.lbl_mpos.setText(f"{EK.fmt_ra(rd[0])}   {EK.fmt_dec(rd[1])}")
        if m.slewing():
            set_state(self.lbl_mstate, "en mouvement", "attente")
        else:
            tr = m.tracking()
            set_state(self.lbl_mstate, "suivi actif" if tr else ("arrêtée, suivi coupé" if tr is False else "à l'arrêt"),
                      "ok" if tr else "neutre")


# ====================================================================== fenêtre
class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        from tab_guidage import TabGuidage
        from tab_spectre import TabSpectre
        self.e = Etat()
        self.setWindowTitle("Spectro Ekos")
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(4, 4, 4, 4)
        v.addWidget(title_label("Spectro Ekos - fente, guidage et spectres pour KStars / Ekos"))
        self.tabs = QTabWidget()
        self.t_conn = TabConnexion(self.e)
        self.t_cible = TabCible(self.e)
        self.t_guide = TabGuidage(self.e)
        self.t_spec = TabSpectre(self.e)
        self.tabs.addTab(self.t_conn, "Connexion")
        self.tabs.addTab(self.t_cible, "Cible")
        self.tabs.addTab(self.t_guide, "Fente et guidage")
        self.tabs.addTab(self.t_spec, "Spectre")
        self.t_spec.guidage = self.t_guide
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tabs)
        self.journal = QPlainTextEdit()
        self.journal.setReadOnly(True)
        self.journal.setMaximumBlockCount(3000)
        split.addWidget(self.journal)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 1)
        split.setSizes([700, 140])
        v.addWidget(split)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Prêt")
        self.e.bus.log.connect(self._log)
        g = self.e.settings.value("fenetre/geom")
        if g is not None:
            self.restoreGeometry(g)
        else:
            self.resize(1280, 860)

    def _log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')}  {msg}"
        self.journal.appendPlainText(line)
        self.statusBar().showMessage(msg, 8000)
        try:
            d = os.path.join(os.path.expanduser("~"), ".local", "share", "spectro_ekos")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "journal.txt"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d ") + line + "\n")
        except OSError:
            pass

    def closeEvent(self, ev) -> None:
        self.t_guide.stop_all()
        self.t_spec.stop()
        self.e.settings.setValue("fenetre/geom", self.saveGeometry())
        self.t_conn.stop_simu()
        self.e.client.disconnect()
        super().closeEvent(ev)
