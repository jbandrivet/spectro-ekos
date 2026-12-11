"""Lien avec KStars et Ekos par D-Bus (commande gdbus).

- Ekos : liste des profils, choix du profil, démarrage, état.
- KStars : recherche d'un objet par son nom (coordonnées du jour et J2000),
  centrage de la carte du ciel sur la cible.
"""
from __future__ import annotations

import ast
import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import List, Optional

SERVICE = "org.kde.kstars"
STATUS = {0: "à l'arrêt", 1: "en cours", 2: "prêt", 3: "erreur"}


def _gdbus(path: str, method: str, *args: str, timeout: float = 5.0) -> Optional[str]:
    cmd = ["gdbus", "call", "--session", "--dest", SERVICE, "--object-path", path,
           "--method", method, *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip()


def _first_int(out: Optional[str]) -> Optional[int]:
    if not out:
        return None
    m = re.search(r"-?\d+", out)
    return int(m.group()) if m else None


def kstars_running() -> bool:
    return _gdbus("/KStars", "org.freedesktop.DBus.Peer.Ping") is not None


# ------------------------------------------------------------------ Ekos
def ekos_profiles() -> List[str]:
    out = _gdbus("/KStars/Ekos", "org.kde.kstars.Ekos.getProfiles")
    if not out:
        return []
    try:
        val = ast.literal_eval(out.replace("@as ", ""))
        return list(val[0]) if val else []
    except (ValueError, SyntaxError):
        return re.findall(r"'([^']*)'", out)


def ekos_status() -> tuple[Optional[int], Optional[int]]:
    """(état d'Ekos, état d'INDI) : 0 arrêt, 1 en cours, 2 prêt, 3 erreur."""
    e = _first_int(_gdbus("/KStars/Ekos", "org.freedesktop.DBus.Properties.Get",
                          "org.kde.kstars.Ekos", "ekosStatus"))
    i = _first_int(_gdbus("/KStars/Ekos", "org.freedesktop.DBus.Properties.Get",
                          "org.kde.kstars.Ekos", "indiStatus"))
    return e, i


def ekos_start(profile: str) -> bool:
    out = _gdbus("/KStars/Ekos", "org.kde.kstars.Ekos.setProfile", profile)
    if out is None or "true" not in out:
        return False
    return _gdbus("/KStars/Ekos", "org.kde.kstars.Ekos.start") is not None


def ekos_connect_devices() -> bool:
    return _gdbus("/KStars/Ekos", "org.kde.kstars.Ekos.connectDevices") is not None


def ekos_guide_status() -> Optional[int]:
    """État du module Guidage d'Ekos (0 = inactif). Sert à éviter deux guidages à la fois."""
    return _first_int(_gdbus("/KStars/Ekos/Guide", "org.freedesktop.DBus.Properties.Get",
                             "org.kde.kstars.Ekos.Guide", "status"))


# ------------------------------------------------------------------ KStars
@dataclass
class SkyObject:
    name: str
    long_name: str
    ra_now_h: float
    dec_now: float
    ra_j2000_h: float
    dec_j2000: float
    kind: str = ""
    magnitude: str = ""


def _name_variants(name: str) -> List[str]:
    n = name.strip()
    out = [n]
    m = re.match(r"^(M|NGC|IC|HD|HIP|SAO)\s*(\d+)$", n, re.I)
    if m:
        out.append(f"{m.group(1).upper()} {m.group(2)}")
        out.append(f"{m.group(1).upper()}{m.group(2)}")
    if n[:1].islower():
        out.append(n[:1].upper() + n[1:])
    # « Vega » -> « Véga » (noms français de KStars)
    accents = {"Vega": "Véga", "Betelgeuse": "Bételgeuse", "Deneb": "Déneb", "Regulus": "Régulus",
               "Altair": "Altaïr", "Pollux": "Pollux", "Rigel": "Rigel", "Procyon": "Procyon"}
    for a, b in accents.items():
        if n.lower() == a.lower():
            out.append(b)
    seen, res = set(), []
    for v in out:
        if v not in seen:
            seen.add(v)
            res.append(v)
    return res


def resolve(name: str, internet: bool = False) -> Optional[SkyObject]:
    """Cherche un objet dans les catalogues de KStars (et sur Internet si demandé)."""
    for n in _name_variants(name):
        args = [n, "true" if internet else "false", "false"]
        out = _gdbus("/KStars", "org.kde.kstars.getObjectDataXML", *args, timeout=20 if internet else 5)
        if out is None:
            out = _gdbus("/KStars", "org.kde.kstars.getObjectDataXML", n)
        obj = _parse_object(out)
        if obj is not None:
            return obj
    return None


def _parse_object(out: Optional[str]) -> Optional[SkyObject]:
    if not out or "<object>" not in out:
        return None
    try:
        xml = ast.literal_eval(out)[0]
        root = ET.fromstring(xml)
    except (ValueError, SyntaxError, ET.ParseError):
        return None

    def f(tag: str) -> str:
        el = root.find(tag)
        return (el.text or "").strip() if el is not None else ""

    try:
        return SkyObject(
            name=f("Name"), long_name=f("Long_Name") or f("Name"),
            ra_now_h=float(f("RA_Degrees")) / 15.0, dec_now=float(f("Dec_Degrees")),
            ra_j2000_h=float(f("RA_J2000_Degrees")) / 15.0, dec_j2000=float(f("Dec_J2000_Degrees")),
            kind=f("Type"), magnitude=f("Magnitude"))
    except ValueError:
        return None


def show_in_kstars(name: str) -> None:
    _gdbus("/KStars", "org.kde.kstars.lookTowards", name)


def wishlist() -> List[str]:
    out = _gdbus("/KStars", "org.kde.kstars.getObservingWishListObjectNames")
    if not out:
        return []
    try:
        s = ast.literal_eval(out)[0]
    except (ValueError, SyntaxError):
        return []
    return [x for x in s.splitlines() if x.strip()]


# ------------------------------------------------------------------ outils
def j2000_to_now(ra_h: float, dec_deg: float) -> tuple[float, float]:
    """Précession J2000 -> date du jour (pour le GoTo d'une monture INDI)."""
    from astropy.coordinates import FK5, SkyCoord
    from astropy.time import Time
    import astropy.units as u
    c = SkyCoord(ra=ra_h * 15 * u.deg, dec=dec_deg * u.deg, frame=FK5(equinox="J2000"))
    n = c.transform_to(FK5(equinox=Time.now()))
    return float(n.ra.deg) / 15.0, float(n.dec.deg)


def fmt_ra(h: float) -> str:
    h = h % 24
    hh = int(h)
    m = (h - hh) * 60
    mm = int(m)
    ss = (m - mm) * 60
    return f"{hh:02d}h {mm:02d}m {ss:04.1f}s"


def fmt_dec(d: float) -> str:
    s = "-" if d < 0 else "+"
    d = abs(d)
    dd = int(d)
    m = (d - dd) * 60
    mm = int(m)
    ss = (m - mm) * 60
    return f"{s}{dd:02d}° {mm:02d}' {ss:04.1f}\""


def parse_ra(text: str) -> float:
    """« 18h36m56 », « 18:36:56 », « 18 36 56 » ou « 18.615 » -> heures."""
    parts = [p for p in re.split(r"[hms:\s]+", text.strip()) if p]
    vals = [float(p.replace(",", ".")) for p in parts]
    if not vals:
        raise ValueError("ascension droite vide")
    h = vals[0] + (vals[1] / 60 if len(vals) > 1 else 0) + (vals[2] / 3600 if len(vals) > 2 else 0)
    if not 0 <= h < 24:
        raise ValueError("ascension droite hors de 0-24 h")
    return h


def parse_dec(text: str) -> float:
    t = text.strip()
    neg = t.startswith("-")
    parts = [p for p in re.split(r"[°'\"d:\s+-]+", t) if p]
    vals = [float(p.replace(",", ".")) for p in parts]
    if not vals:
        raise ValueError("déclinaison vide")
    d = abs(vals[0]) + (vals[1] / 60 if len(vals) > 1 else 0) + (vals[2] / 3600 if len(vals) > 2 else 0)
    d = -d if neg else d
    if not -90 <= d <= 90:
        raise ValueError("déclinaison hors de -90/+90°")
    return d
