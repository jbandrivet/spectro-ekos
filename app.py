"""Spectro Ekos : fenêtre principale, onglets Connexion et Cible."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Dict, Optional

from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                             QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
                             QScrollArea, QSpinBox, QSplitter, QTabWidget, QVBoxLayout, QWidget, QCompleter)

import ekos_link as EK
import theme95
from indi_client import Camera, GuidePort, IndiClient, Mount
from maj_bouton import BoutonMaj
from widgets import Bus, set_state, state_label, title_label

ICI = os.path.dirname(os.path.abspath(__file__))
SIMU_PORT = 7625
DONNEES = os.path.join(os.path.expanduser("~"), ".local", "share", "spectro_ekos")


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
        self.kstars_proc: Optional[subprocess.Popen] = None   # KStars lancé par Spectro Ekos
        self.kstars_hidden = False
        self.flow_busy = False
        lay = QVBoxLayout(self)

        # --- Ekos
        g1 = QGroupBox("KStars / Ekos")
        f1 = QGridLayout(g1)
        self.lbl_ekos = state_label("KStars : ?", "neutre")
        self.cb_profil = QComboBox()
        self.btn_profils = QPushButton("Actualiser")
        self.btn_start_ekos = QPushButton("DÉMARRER EKOS")
        self.btn_start_ekos.setObjectName("BoutonGo")
        self.btn_show_kstars = QPushButton("MONTRER KSTARS")
        self.btn_show_kstars.setToolTip("Met KStars et Ekos à l'écran (pour créer ou changer un profil). "
                                        "S'il tournait caché, il redémarre : Ekos et la connexion sont coupés un instant.")
        self.ck_auto = QCheckBox("Démarrer KStars et Ekos tout seuls à l'ouverture")
        self.ck_auto.setChecked(self.e.settings.value("ekos/auto", "true") == "true")
        self.ck_cache = QCheckBox("KStars et Ekos cachés (en arrière-plan, sans fenêtre)")
        self.ck_cache.setChecked(self.e.settings.value("ekos/cache", "true") == "true")
        f1.addWidget(self.lbl_ekos, 0, 0, 1, 3)
        f1.addWidget(QLabel("Profil Ekos :"), 1, 0)
        f1.addWidget(self.cb_profil, 1, 1)
        f1.addWidget(self.btn_profils, 1, 2)
        f1.addWidget(self.btn_start_ekos, 2, 0, 1, 2)
        f1.addWidget(self.btn_show_kstars, 2, 2)
        f1.addWidget(self.ck_auto, 3, 0, 1, 3)
        f1.addWidget(self.ck_cache, 4, 0, 1, 3)
        f1.setColumnStretch(1, 1)
        aide = QLabel("Le profil Ekos doit contenir la monture, la caméra de fente et la caméra spectre. "
                      "Ekos et Spectro Ekos se partagent ensuite les mêmes appareils. "
                      "Si KStars manque, il est téléchargé et installé (mot de passe demandé une fois).")
        aide.setWordWrap(True)
        f1.addWidget(aide, 5, 0, 1, 3)
        lay.addWidget(g1)

        # --- INDI
        g2 = QGroupBox("Serveur INDI")
        f2 = QGridLayout(g2)
        self.ed_host = QLineEdit(self.e.settings.value("indi/host", "localhost"))
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65535)
        self.sp_port.setValue(int(self.e.settings.value("indi/port", 7624)))
        self.btn_connect = QPushButton("SE CONNECTER")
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
        self.btn_use = QPushButton("UTILISER CES APPAREILS")
        f3.addRow("", self.btn_use)
        self.lbl_devs = QLabel("")
        self.lbl_devs.setWordWrap(True)
        f3.addRow("", self.lbl_devs)
        lay.addWidget(g3)
        lay.addStretch(1)

        self.btn_profils.clicked.connect(self.refresh_ekos)
        self.btn_start_ekos.clicked.connect(self.start_ekos)
        self.btn_show_kstars.clicked.connect(self.show_kstars)
        self.ck_auto.toggled.connect(lambda on: self.e.settings.setValue("ekos/auto", "true" if on else "false"))
        self.ck_cache.toggled.connect(lambda on: self.e.settings.setValue("ekos/cache", "true" if on else "false"))
        self.e.bus.ekos_state.connect(lambda t, k: set_state(self.lbl_ekos, t, k))
        self.e.bus.ekos_profiles.connect(self._fill_profiles)
        self.e.bus.ekos_ready.connect(self._ekos_ready)
        self.e.bus.ekos_flow_end.connect(self._flow_end)
        self.btn_connect.clicked.connect(self.toggle_connect)
        self.btn_simu.clicked.connect(self.start_simu)
        self.btn_use.clicked.connect(self.use_devices)
        self.e.bus.disconnected.connect(self.on_disconnected)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_devices)
        self.timer.start(2000)
        self.timer_ekos = QTimer(self)
        self.timer_ekos.timeout.connect(lambda: None if self.flow_busy else self.refresh_ekos())
        self.timer_ekos.start(5000)
        if self.ck_auto.isChecked():
            QTimer.singleShot(300, lambda: self.run_flow(self.e.settings.value("ekos/profil", "") or None))
        else:
            QTimer.singleShot(200, self.refresh_ekos)

    # ---------------------------------------------------------------- Ekos
    def _fill_profiles(self, names) -> None:
        cur = self.cb_profil.currentText() or self.e.settings.value("ekos/profil", "")
        if [self.cb_profil.itemText(i) for i in range(self.cb_profil.count())] != list(names):
            self.cb_profil.blockSignals(True)
            self.cb_profil.clear()
            self.cb_profil.addItems(list(names))
            self.cb_profil.blockSignals(False)
        if cur:
            self.cb_profil.setCurrentText(cur)

    def refresh_ekos(self) -> None:
        if not EK.kstars_running():
            set_state(self.lbl_ekos, "KStars n'est pas lancé" if EK.kstars_command() else "KStars n'est pas installé",
                      "erreur")
            return
        self._fill_profiles(EK.ekos_profiles())
        es, ind = EK.ekos_status()
        cache = " (caché)" if self.kstars_hidden and self.kstars_proc is not None else ""
        if es == 2 and ind == 2:
            set_state(self.lbl_ekos, "Ekos démarré, appareils INDI prêts" + cache, "ok")
        elif es in (1, 2):
            set_state(self.lbl_ekos, f"Ekos {EK.STATUS.get(es, '?')}, INDI {EK.STATUS.get(ind, '?')}" + cache, "attente")
        elif es == 3 or ind == 3:
            set_state(self.lbl_ekos, "Ekos ou INDI en erreur", "erreur")
        else:
            set_state(self.lbl_ekos, "KStars lancé, Ekos à l'arrêt" + cache, "neutre")

    def start_ekos(self) -> None:
        p = self.cb_profil.currentText()
        if p:
            self.e.settings.setValue("ekos/profil", p)
        self.run_flow(p or None)

    def show_kstars(self) -> None:
        if self.flow_busy:
            return
        if EK.kstars_running() and not (self.kstars_hidden and self.kstars_proc is not None):
            self.e.log("KStars est déjà à l'écran (lancé hors de Spectro Ekos)")
            return
        if EK.kstars_running():
            r = QMessageBox.question(self, "KStars", "KStars tourne caché. Il va redémarrer à l'écran : "
                                     "Ekos et la connexion aux appareils sont coupés un instant.\n\nContinuer ?")
            if r != QMessageBox.StandardButton.Yes:
                return
            self.e.client.disconnect()
            self.on_disconnected()
        self.run_flow(self.cb_profil.currentText() or self.e.settings.value("ekos/profil", "") or None,
                      hidden=False, restart=True)

    def run_flow(self, profile: Optional[str], hidden: Optional[bool] = None, restart: bool = False) -> None:
        """Installe KStars s'il manque, le lance (caché ou non), démarre Ekos et prépare la connexion INDI.
        Tout se passe dans un fil à part : la fenêtre reste utilisable."""
        if self.flow_busy:
            return
        self.flow_busy = True
        self.btn_start_ekos.setEnabled(False)
        self.btn_show_kstars.setEnabled(False)
        hide = self.ck_cache.isChecked() if hidden is None else hidden
        threading.Thread(target=self._flow, args=(profile, hide, restart), daemon=True).start()

    def _flow(self, profile: Optional[str], hidden: bool, restart: bool) -> None:
        b = self.e.bus
        try:
            # 1. KStars installé ?
            if EK.kstars_command() is None:
                cmd = EK.install_command()
                if cmd is None:
                    b.ekos_state.emit("KStars manque : l'installer à la main", "erreur")
                    self.e.log("KStars n'est pas installé et aucun moyen d'installation n'a été trouvé "
                               "(apt, dnf, pacman ou flatpak).")
                    return
                b.ekos_state.emit("Téléchargement de KStars et Ekos (quelques minutes)…", "attente")
                self.e.log("KStars n'est pas installé : téléchargement et installation de KStars, Ekos et INDI")
                if not self._install(cmd):
                    return
            # 2. KStars lancé ?
            if restart and EK.kstars_running():
                b.ekos_state.emit("Arrêt de KStars caché…", "attente")
                EK.kstars_quit()
                for _ in range(40):
                    time.sleep(0.5)
                    if not EK.kstars_running():
                        break
                time.sleep(1.0)
            if not EK.kstars_running():
                first = EK.kstars_first_run()
                if first and hidden:
                    hidden = False
                    self.e.log("Premier lancement de KStars : il s'ouvre à l'écran pour ses questions "
                               "(lieu d'observation…). Y répondre, Spectro Ekos attend.")
                b.ekos_state.emit("Lancement de KStars" + (" caché" if hidden else "") + "…", "attente")
                journal_k = os.path.join(DONNEES, "kstars.log")
                debut = os.path.getsize(journal_k) if os.path.exists(journal_k) else 0
                EK.DEMARRAGE.set()
                proc = EK.start_kstars(hidden, journal_k)
                if proc is None:
                    b.ekos_state.emit("KStars introuvable", "erreur")
                    return
                self.kstars_proc, self.kstars_hidden = proc, hidden
                self.e.log(f"KStars lancé {'caché, sans fenêtre' if hidden else 'à l’écran'} (pid {proc.pid})")
                limite = time.time() + (600 if first else 120)
                # KStars répond sur D-Bus dès la 1re seconde, mais tout autre appel pendant qu'il
                # charge ses catalogues le fait planter (3.6.2) : on attend la fin de son démarrage,
                # en ne lui envoyant que des « ping »
                while not (EK.kstars_running() and EK.kstars_loaded(journal_k, debut)):
                    if proc.poll() is not None:
                        b.ekos_state.emit("KStars s'est arrêté au démarrage", "erreur")
                        self.e.log(f"KStars s'est arrêté tout de suite (code {proc.returncode}), "
                                   f"voir {os.path.join(DONNEES, 'kstars.log')}")
                        self.kstars_proc = None
                        return
                    if time.time() > limite:
                        b.ekos_state.emit("KStars ne répond pas", "erreur")
                        return
                    time.sleep(0.5)
                time.sleep(2.0)
                EK.DEMARRAGE.clear()
            # 3. profil
            names: list = []
            for _ in range(20):
                names = EK.ekos_profiles()
                if names:
                    break
                time.sleep(0.5)
            b.ekos_profiles.emit(names)
            if profile not in names:
                vrais = [n for n in names if n.lower() != "simulators"]
                profile = vrais[0] if len(vrais) == 1 else None
            if not profile:
                b.ekos_state.emit("Choisir le profil Ekos, puis DÉMARRER EKOS", "attente")
                self.e.log("Plusieurs profils Ekos (ou aucun) : en choisir un puis toucher DÉMARRER EKOS. "
                           "Pour en créer un : MONTRER KSTARS, puis Ekos.")
                return
            # 4. Ekos
            host, port = EK.profile_server(profile)
            es, _ind = EK.ekos_status()
            if es not in (1, 2):
                b.ekos_state.emit(f"Démarrage d'Ekos (profil « {profile} »)…", "attente")
                if not EK.ekos_start(profile):
                    b.ekos_state.emit(f"Ekos refuse le profil « {profile} »", "erreur")
                    return
                self.e.log(f"Ekos démarre avec le profil « {profile} »")
            # 5. serveur INDI prêt ?
            limite = time.time() + 90
            while True:
                try:
                    socket.create_connection((host, port), timeout=2).close()
                    break
                except OSError:
                    pass
                es, ind = EK.ekos_status()
                if es == 3 or ind == 3:
                    b.ekos_state.emit("Ekos ou INDI en erreur", "erreur")
                    self.e.log("Ekos n'a pas pu démarrer INDI. MONTRER KSTARS pour lire son message.")
                    return
                if time.time() > limite:
                    b.ekos_state.emit("Le serveur INDI ne répond pas", "erreur")
                    self.e.log(f"Pas de serveur INDI sur {host}:{port} après 90 s. Ekos attend peut-être "
                               "une réponse : MONTRER KSTARS pour voir.")
                    return
                time.sleep(1.0)
            b.ekos_state.emit(f"Ekos démarré (profil « {profile} »)", "ok")
            b.ekos_ready.emit(host, port)
        except Exception as exc:          # le fil ne doit jamais mourir en silence
            b.ekos_state.emit("Erreur au démarrage de KStars / Ekos", "erreur")
            self.e.log(f"Démarrage de KStars / Ekos : {exc}")
        finally:
            EK.DEMARRAGE.clear()
            b.ekos_flow_end.emit()

    def _install(self, cmd) -> bool:
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, errors="replace")
        except OSError as exc:
            self.e.bus.ekos_state.emit("Installation impossible", "erreur")
            self.e.log(f"Installation de KStars : {exc}")
            return False
        assert p.stdout is not None
        for line in p.stdout:
            line = line.strip()
            if line:
                self.e.log("  " + line)
        p.wait()
        if p.returncode in (126, 127) and cmd[0] == "pkexec":
            self.e.bus.ekos_state.emit("Installation annulée (mot de passe)", "erreur")
            self.e.log("Installation de KStars annulée : le mot de passe n'a pas été donné.")
            return False
        if p.returncode != 0 or EK.kstars_command() is None:
            self.e.bus.ekos_state.emit("Installation de KStars ratée", "erreur")
            self.e.log(f"Installation de KStars ratée (code {p.returncode}), voir le journal ci-dessus.")
            return False
        self.e.log("KStars, Ekos et INDI sont installés")
        return True

    def _flow_end(self) -> None:
        self.flow_busy = False
        self.btn_start_ekos.setEnabled(True)
        self.btn_show_kstars.setEnabled(True)

    def _ekos_ready(self, host: str, port: int) -> None:
        if self.e.client.connected:
            self.e.log("Ekos est prêt ; Spectro Ekos était déjà connecté ailleurs, il y reste.")
            return
        self.ed_host.setText(host)
        self.sp_port.setValue(port)
        self.toggle_connect()

    def quit_kstars_if_mine(self) -> None:
        """À la fermeture : un KStars caché lancé par Spectro Ekos est fermé (sinon il resterait invisible)."""
        if self.kstars_proc is not None and self.kstars_hidden and self.kstars_proc.poll() is None:
            EK.kstars_quit()
            try:
                self.kstars_proc.wait(8)
            except subprocess.TimeoutExpired:
                self.kstars_proc.terminate()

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
        self.btn_connect.setText("SE DÉCONNECTER")
        self.e.log(f"Connecté au serveur INDI {host}:{port}")
        QTimer.singleShot(1200, self.refresh_devices)
        QTimer.singleShot(2500, self.auto_use)

    def on_disconnected(self) -> None:
        set_state(self.lbl_indi, "non connecté", "neutre")
        self.btn_connect.setText("SE CONNECTER")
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
        self.btn_chercher = QPushButton("CHERCHER")
        self.btn_chercher.setToolTip("Cherche le nom dans les catalogues de KStars")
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
        self.btn_goto = QPushButton("ENVOYER LE GOTO")
        self.btn_goto.setObjectName("BoutonGo")
        self.btn_stop = QPushButton("ARRÊTER LA MONTURE")
        self.btn_stop.setObjectName("BoutonStop")
        self.btn_kstars = QPushButton("Montrer dans KStars")
        self.btn_kstars.setToolTip("Centre la carte du ciel de KStars sur la cible (KStars doit être à l'écran)")
        hb = QHBoxLayout()
        hb.addWidget(self.btn_goto, 2)
        hb.addWidget(self.btn_stop, 2)
        hb.addWidget(self.btn_kstars, 1)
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
        self.e.bus.ekos_flow_end.connect(self.refresh_list)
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
def defilante(page: QWidget) -> QScrollArea:
    """Page qui défile si la fenêtre est trop basse, au lieu de tasser les gros boutons les uns sur les autres."""
    zone = QScrollArea()
    zone.setWidget(page)
    zone.setWidgetResizable(True)
    zone.setFrameShape(QScrollArea.Shape.NoFrame)
    zone.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return zone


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
        self.tabs.addTab(defilante(self.t_conn), "Connexion")
        self.tabs.addTab(defilante(self.t_cible), "Cible")
        self.tabs.addTab(self.t_guide, "Fente et guidage")
        self.tabs.addTab(self.t_spec, "Spectre")
        self.t_spec.guidage = self.t_guide
        self.b_maj = BoutonMaj(self._occupe, self.e.log)
        self.tabs.setCornerWidget(self.b_maj, Qt.Corner.TopRightCorner)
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
        theme95.listes_tactiles(self)
        g = self.e.settings.value("fenetre/geom")
        if g is not None:
            self.restoreGeometry(g)
        else:
            self.resize(1500, 1000)

    def _occupe(self) -> bool:
        """Guidage, étalonnage ou poses en cours."""
        w = self.t_spec.worker
        return self.t_guide.busy() or (w is not None and w.is_alive())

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
        self.t_conn.quit_kstars_if_mine()
        super().closeEvent(ev)
