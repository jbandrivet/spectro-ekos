"""Bouton « Mise à jour » : cherche une version plus récente sur GitHub et l'installe."""
from __future__ import annotations

import threading
from typing import Callable

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtWidgets import QMessageBox, QPushButton

import mise_a_jour as MAJ

TITRE = "Spectro Ekos : mise à jour"


class BoutonMaj(QPushButton):
    trouve = pyqtSignal(str, str)           # étiquette (vide = à jour), nouveautés
    echec = pyqtSignal(str)
    installe = pyqtSignal(bool, str)        # réussi, message

    def __init__(self, occupe: Callable[[], bool], log: Callable[[str], None], parent=None) -> None:
        super().__init__("Mise à jour", parent)
        self._occupe, self._log = occupe, log
        self._fil = None
        self._tag = self._notes = ""
        self._demandee = False              # recherche demandée par un clic : la réponse s'affiche
        self.setToolTip(f"Version {MAJ.version_locale()} : chercher une version plus récente sur Internet")
        self.clicked.connect(self._clic)
        self.trouve.connect(self._trouvee)
        self.echec.connect(self._echec)
        self.installe.connect(self._installee)
        QTimer.singleShot(4000, lambda: self.chercher(silencieux=True))

    # ------------------------------------------------------------ fils d'exécution à part
    def _lancer(self, travail: Callable[[], None]) -> None:
        def run() -> None:
            try:
                travail()
            except RuntimeError:            # fenêtre fermée entre-temps
                pass
        self._fil = threading.Thread(target=run, daemon=True)
        self._fil.start()

    def chercher(self, silencieux: bool) -> None:
        if not silencieux:
            self._demandee = True
            self.setText("Recherche…")
        if self._fil is not None and self._fil.is_alive():
            return                          # recherche du démarrage en cours : sa réponse s'affichera

        def travail() -> None:
            try:
                tag = MAJ.derniere_version()
                neuve = bool(tag) and MAJ.plus_recente(tag, MAJ.version_locale())
                notes = MAJ.notes_version(tag) if neuve else ""
            except Exception as e:          # pas d'Internet, GitHub absent…
                self.echec.emit(str(e))
                return
            self.trouve.emit(tag if neuve else "", notes)
        self._lancer(travail)

    def _installer(self, tag: str) -> None:
        def travail() -> None:
            try:
                ok, message = True, MAJ.installer(tag)
            except Exception as e:
                ok, message = False, str(e)
            self.installe.emit(ok, message)
        self._lancer(travail)

    # ------------------------------------------------------------ dialogues
    def _clic(self) -> None:
        if self._tag:
            self._proposer()
        else:
            self.chercher(silencieux=False)

    def _fin_recherche(self) -> bool:
        """Remet le bouton en état ; True si la réponse est attendue à l'écran."""
        demandee, self._demandee = self._demandee, False
        self.setText("Mise à jour")
        return demandee

    def _echec(self, erreur: str) -> None:
        if self._fin_recherche():
            QMessageBox.information(self.window(), TITRE, f"Impossible de joindre GitHub : {erreur}")

    def _trouvee(self, tag: str, notes: str) -> None:
        demandee = self._fin_recherche()
        if not tag:
            if demandee:
                QMessageBox.information(self.window(), TITRE,
                                        f"Spectro Ekos est à jour (version {MAJ.version_locale()}).")
            return
        self._tag, self._notes = tag, notes
        self.setText(f"{tag} disponible")
        self.setStyleSheet("color: #006400;")
        self._log(f"Nouvelle version de Spectro Ekos ({tag}) : bouton en haut à droite")
        if demandee:
            self._proposer()

    def _proposer(self) -> None:
        if self._occupe():
            QMessageBox.information(self.window(), TITRE,
                                    "Arrêter le guidage et les poses avant de mettre à jour.")
            return
        texte = f"Version installée : {MAJ.version_locale()}\nNouvelle version : {self._tag.lstrip('vV')}"
        if self._notes:
            texte += "\n\nNouveautés :\n" + self._notes[:1500]
        texte += "\n\nInstaller maintenant ?"
        if MAJ.paquet_deb():
            texte += " Le mot de passe de l'ordinateur sera demandé."
        if QMessageBox.question(self.window(), TITRE, texte) != QMessageBox.StandardButton.Yes:
            return
        self.setEnabled(False)
        self.setText("Installation…")
        self._installer(self._tag)

    def _installee(self, ok: bool, message: str) -> None:
        self.setEnabled(True)
        if not ok:
            self.setText(f"{self._tag} disponible")
            self._log(f"Mise à jour non faite : {message}")
            QMessageBox.warning(self.window(), TITRE, f"Mise à jour non faite : {message}")
            return
        self._tag = self._notes = ""
        self.setText("Mise à jour")
        self.setStyleSheet("")
        self._log(message)
        QMessageBox.information(self.window(), TITRE, message + "\n\nFermer et rouvrir Spectro Ekos pour s'en servir.")
