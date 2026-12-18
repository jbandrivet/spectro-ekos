"""Mise à jour de Spectro Ekos par Internet, depuis les versions publiées sur GitHub.

Rien ici ne dépend de Qt : l'interface appelle ces fonctions depuis un fil d'exécution à part.

Trois cas :
  - appli installée par son .deb : téléchargement et installation du .deb de la version (pkexec) ;
  - dossier cloné avec git : « git pull » sur l'étiquette de la dernière version ;
  - dossier copié (zip) : téléchargement de l'archive de la version, contrôle (fichiers présents,
    Python qui se compile), ancienne version gardée dans .version_precedente/, puis remplacement
    des fichiers un par un (écriture à côté puis renommage).
Les réglages (~/.config/SpectroEkos) ne sont jamais touchés.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional, Tuple

DEPOT = "jbandrivet/spectro-ekos"
PAGE_DERNIERE = f"https://github.com/{DEPOT}/releases/latest"
ARCHIVE = "https://github.com/" + DEPOT + "/archive/refs/tags/{tag}.zip"
API_VERSION = "https://api.github.com/repos/" + DEPOT + "/releases/tags/{tag}"
OBLIGATOIRES = ("main.py", "app.py", "guider.py", "mise_a_jour.py", "VERSION")
DOSSIER_PRECEDENTE = ".version_precedente"
AGENT = "Spectro-Ekos-mise-a-jour"
# Posé par le paquet .deb (paquet/faire_deb.rs), avec la commande qui installe le .deb suivant
MARQUE_DEB = ".paquet_deb"
COMMANDE_DEB = "/usr/libexec/spectro-ekos/auto-maj"


class ErreurMaj(Exception):
    """Message lisible par l'utilisateur : rien n'a été changé."""


def dossier_appli() -> Path:
    return Path(__file__).resolve().parent


def version_locale(dossier: Optional[Path] = None) -> str:
    try:
        return (Path(dossier or dossier_appli()) / "VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def _nombres(version: str) -> Tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version)[:3]) or (0,)


def plus_recente(distante: str, locale: str) -> bool:
    return _nombres(distante) > _nombres(locale)


def copie_git(dossier: Optional[Path] = None) -> bool:
    return (Path(dossier or dossier_appli()) / ".git").exists()


def paquet_deb(dossier: Optional[Path] = None) -> bool:
    """Appli installée par son .deb (dans /usr/share) : elle se met à jour par le .deb suivant."""
    return (Path(dossier or dossier_appli()) / MARQUE_DEB).exists()


def _installer_deb(version: str) -> None:
    """Télécharge et installe le .deb de cette version (commande du paquet, mot de passe demandé par pkexec)."""
    try:
        r = subprocess.run(["pkexec", COMMANDE_DEB, version], capture_output=True, text=True, timeout=900)
    except FileNotFoundError:
        raise ErreurMaj("La commande pkexec manque sur cette machine.")
    except subprocess.TimeoutExpired:
        raise ErreurMaj("L'installation n'a pas répondu en 15 minutes.")
    if r.returncode in (126, 127):
        raise ErreurMaj("Mot de passe refusé ou demande annulée.")
    if r.returncode != 0:
        raise ErreurMaj(r.stderr.strip()[-400:] or "Installation impossible.")


def _ouvrir(url: str, delai: float):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    return urllib.request.urlopen(req, timeout=delai)


def derniere_version(delai: float = 8.0) -> Optional[str]:
    """Étiquette de la dernière version publiée (ex. « v1.0.0 »), None s'il n'y en a pas.

    Passe par la redirection de la page « latest » (pas de limite de requêtes comme l'API).
    Lève OSError si Internet n'est pas joignable.
    """
    with _ouvrir(PAGE_DERNIERE, delai) as rep:
        finale = rep.geturl()
    m = re.search(r"/releases/tag/([^/?#]+)$", finale)
    return m.group(1) if m else None


def notes_version(tag: str, delai: float = 8.0) -> str:
    try:
        with _ouvrir(API_VERSION.format(tag=tag), delai) as rep:
            return str(json.load(rep).get("body") or "").strip()
    except Exception:
        return ""


def _telecharger(url: str, progres: Optional[Callable[[int, int], None]], delai: float) -> bytes:
    with _ouvrir(url, delai) as rep:
        total = int(rep.headers.get("Content-Length") or 0)
        morceaux, recu = [], 0
        while True:
            bloc = rep.read(65536)
            if not bloc:
                break
            morceaux.append(bloc)
            recu += len(bloc)
            if progres:
                progres(recu, total)
    return b"".join(morceaux)


def _extraire(contenu: bytes, cible: Path) -> Path:
    """Décompresse l'archive dans cible et renvoie le dossier de l'appli qu'elle contient."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(contenu))
    except zipfile.BadZipFile:
        raise ErreurMaj("L'archive téléchargée est abîmée.")
    for nom in archive.namelist():
        p = Path(nom)
        if p.is_absolute() or ".." in p.parts:
            raise ErreurMaj("L'archive téléchargée contient un chemin interdit.")
    archive.extractall(cible)
    dossiers = [d for d in cible.iterdir() if d.is_dir()]
    if len(dossiers) != 1:
        raise ErreurMaj("L'archive téléchargée n'a pas la forme attendue.")
    return dossiers[0]


def _controler(neuf: Path, tag: str) -> None:
    for f in OBLIGATOIRES:
        if not (neuf / f).is_file():
            raise ErreurMaj(f"Il manque {f} dans la nouvelle version.")
    if _nombres(version_locale(neuf)) != _nombres(tag):
        raise ErreurMaj(f"La nouvelle version annonce {version_locale(neuf)} au lieu de {tag}.")
    for py in neuf.glob("*.py"):
        try:
            compile(py.read_bytes(), py.name, "exec")
        except (SyntaxError, ValueError) as e:
            raise ErreurMaj(f"{py.name} ne se compile pas : {e}")


def _remplacer(neuf: Path, ici: Path) -> int:
    """Garde la version en place dans .version_precedente/, puis copie la nouvelle par-dessus."""
    garde = ici / DOSSIER_PRECEDENTE
    if garde.exists():
        shutil.rmtree(garde)
    garde.mkdir()
    n = 0
    for src in sorted(neuf.rglob("*")):
        rel = src.relative_to(neuf)
        if src.is_dir() or rel.parts[0] in (".git", ".github", DOSSIER_PRECEDENTE, "__pycache__"):
            continue
        dst = ici / rel
        if dst.exists():
            (garde / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, garde / rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".neuf")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        n += 1
    return n


def installer(tag: str, progres: Optional[Callable[[int, int], None]] = None,
              dossier: Optional[Path] = None, delai: float = 30.0) -> str:
    """Installe la version tag. Renvoie un texte pour l'utilisateur ; lève ErreurMaj si rien n'a changé."""
    ici = Path(dossier or dossier_appli())
    if paquet_deb(ici):
        _installer_deb(tag.lstrip("vV"))
        return f"Spectro Ekos {tag.lstrip('vV')} installé."
    if copie_git(ici):
        etat = subprocess.run(["git", "-C", str(ici), "status", "--porcelain", "--untracked-files=no"],
                              capture_output=True, text=True)
        if etat.returncode != 0:
            raise ErreurMaj("git ne répond pas dans le dossier de Spectro Ekos.")
        if etat.stdout.strip():
            raise ErreurMaj("Des fichiers de Spectro Ekos ont été modifiés à la main : mise à jour laissée de côté.")
        r = subprocess.run(["git", "-C", str(ici), "pull", "--ff-only", "--tags", "origin", "main"],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise ErreurMaj("git pull a échoué : " + (r.stderr.strip().splitlines() or ["?"])[-1])
        return f"Spectro Ekos est passé en {version_locale(ici)} (git pull)."
    if not os.access(ici, os.W_OK):
        raise ErreurMaj(f"Pas le droit d'écrire dans {ici}.")
    try:
        contenu = _telecharger(ARCHIVE.format(tag=tag), progres, delai)
    except OSError as e:
        raise ErreurMaj(f"Téléchargement impossible : {e}")
    with tempfile.TemporaryDirectory(prefix="spectro-ekos-maj-") as t:
        neuf = _extraire(contenu, Path(t))
        _controler(neuf, tag)
        n = _remplacer(neuf, ici)
    return f"Spectro Ekos {tag.lstrip('v')} installé ({n} fichiers). L'ancienne version est dans {DOSSIER_PRECEDENTE}."
