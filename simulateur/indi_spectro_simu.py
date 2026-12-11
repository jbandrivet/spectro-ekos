#!/usr/bin/env python3
"""Pilote INDI de simulation : monture + caméra de fente + caméra spectre.

Se lance par indiserver comme un vrai pilote :
    indiserver -p 7625 ./indi_spectro_simu.py

- La monture accepte GoTo et impulsions de guidage (nord/sud/est/ouest).
- La caméra de fente voit les mors éclairés, la fente sombre et l'étoile,
  qui dérive (erreur périodique) et bouge avec les impulsions.
- La caméra spectre reçoit la lumière qui passe vraiment par la fente pendant
  la pose : si le guidage est mauvais, le spectre est faible.
"""
from __future__ import annotations

import base64
import io
import math
import random
import sys
import threading
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

import numpy as np

MONTURE = "Monture Simu Spectro"
FENTE = "Camera Fente Simu"
SPECTRE = "Camera Spectre Simu"

_out_lock = threading.Lock()


def send(xml: str) -> None:
    with _out_lock:
        sys.stdout.write(xml + "\n")
        sys.stdout.flush()


def ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def log(dev: str, msg: str) -> None:
    send(f"<message device={quoteattr(dev)} timestamp='{ts()}' message={quoteattr(msg)}/>")


# ================================================================ ciel simulé
class Sky:
    """Position de l'étoile visée sur la caméra de fente (pixels)."""

    SLIT_X, SLIT_Y = 381.3, 288.0
    SLIT_ANGLE = 2.0          # degrés par rapport à la verticale
    SLIT_WIDTH = 3.5
    SLIT_LEN = 420.0
    CAM_ROT = math.radians(23.0)
    RATE = 0.0075             # px par ms d'impulsion (guidage 0,5x)

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ox, self.oy = 60.0, -35.0       # décalage de l'étoile par rapport au centre de fente
        self.t0 = time.time()
        self.last = time.time()
        self.drift = (0.004, -0.002)        # px/s
        self.pe_amp, self.pe_period = 2.5, 300.0
        self.seeing_fwhm = 3.2
        self.ra, self.dec = 5.0, 30.0
        self.field = [(random.uniform(-300, 300), random.uniform(-250, 250), random.uniform(0.05, 0.6))
                      for _ in range(14)]
        self.field.append((-95.0, 70.0, 0.4))   # une voisine pas trop loin pour l'étalonnage

    def ra_vec(self):
        return (math.cos(self.CAM_ROT), math.sin(self.CAM_ROT))

    def dec_vec(self):
        return (-math.sin(self.CAM_ROT), math.cos(self.CAM_ROT))

    def _advance(self) -> None:
        now = time.time()
        dt = now - self.last
        self.last = now
        t = now - self.t0
        pe_rate = self.pe_amp * 2 * math.pi / self.pe_period * math.cos(2 * math.pi * t / self.pe_period)
        rv = self.ra_vec()
        self.ox += (self.drift[0] + pe_rate * rv[0]) * dt
        self.oy += (self.drift[1] + pe_rate * rv[1]) * dt

    def position(self):
        with self.lock:
            self._advance()
            return self.ox, self.oy

    def move(self, we_ms: float, ns_ms: float) -> None:
        with self.lock:
            self._advance()
            rv, dv = self.ra_vec(), self.dec_vec()
            self.ox += self.RATE * (we_ms * rv[0] + ns_ms * dv[0])
            self.oy += self.RATE * (we_ms * rv[1] + ns_ms * dv[1])

    def goto(self, ra: float, dec: float) -> None:
        with self.lock:
            self._advance()
            self.ra, self.dec = ra, dec
            self.ox = random.gauss(0, 30)
            self.oy = random.gauss(0, 30)
            if math.hypot(self.ox, self.oy) < 15:
                self.ox += 25

    def across(self, ox: float, oy: float) -> float:
        a = math.radians(self.SLIT_ANGLE)
        return ox * math.cos(a) - oy * math.sin(a)


SKY = Sky()


# ================================================================ images
def fits_bytes(data: np.ndarray, header: dict) -> bytes:
    from astropy.io import fits
    hdu = fits.PrimaryHDU(data.astype(np.uint16))
    for k, v in header.items():
        hdu.header[k] = v
    bio = io.BytesIO()
    hdu.writeto(bio)
    return bio.getvalue()


def gauss_spot(img, x, y, peak, fwhm):
    s = fwhm / 2.3548
    r = int(4 * s + 2)
    h, w = img.shape
    x0, x1 = max(0, int(x) - r), min(w, int(x) + r + 1)
    y0, y1 = max(0, int(y) - r), min(h, int(y) + r + 1)
    if x0 >= x1 or y0 >= y1:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    img[y0:y1, x0:x1] += peak * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * s * s))


def slit_frame(exp: float, binning: int) -> np.ndarray:
    w, h = 752, 580
    img = np.full((h, w), 900.0, dtype=np.float64)
    yy, xx = np.indices((h, w))
    a = math.radians(Sky.SLIT_ANGLE)
    n = (math.cos(a), -math.sin(a))
    u = (math.sin(a), math.cos(a))
    dist = (xx - Sky.SLIT_X) * n[0] + (yy - Sky.SLIT_Y) * n[1]
    along = (xx - Sky.SLIT_X) * u[0] + (yy - Sky.SLIT_Y) * u[1]
    # mors un peu plus éclairés au centre
    img += 250 * np.exp(-((xx - w / 2) ** 2 + (yy - h / 2) ** 2) / (2 * 300 ** 2))
    stars = np.zeros_like(img)
    # position moyenne pendant la pose + agitation
    ox, oy = SKY.position()
    jit = SKY.seeing_fwhm * 0.08
    sx = Sky.SLIT_X + ox + random.gauss(0, jit)
    sy = Sky.SLIT_Y + oy + random.gauss(0, jit)
    fwhm = SKY.seeing_fwhm * random.uniform(0.95, 1.1)
    SKY.last_star = (sx, sy)
    gauss_spot(stars, sx, sy, 9000 * exp, fwhm)
    for fx, fy, rel in SKY.field:
        gauss_spot(stars, sx + fx, sy + fy, 9000 * exp * rel, fwhm)
    in_slit = (np.abs(dist) <= Sky.SLIT_WIDTH / 2) & (np.abs(along) <= Sky.SLIT_LEN / 2)
    img = np.where(in_slit, 70.0 + 0.03 * stars, img + stars)
    img += np.random.normal(0, 12, img.shape) + np.sqrt(np.clip(img, 0, None)) * np.random.normal(0, 1, img.shape)
    if binning > 1:
        h2, w2 = h // binning, w // binning
        img = img[: h2 * binning, : w2 * binning].reshape(h2, binning, w2, binning).mean(axis=(1, 3))
    return np.clip(img, 0, 65535)


def wavelength(x):
    return 3900.0 + 2.6 * x + 1.0e-5 * x * x


BALMER = [6562.79, 4861.35, 4340.47, 4101.74, 3970.07]


def spectrum_frame(exp: float, fraction: float) -> np.ndarray:
    w, h = 1200, 300
    x = np.arange(w)
    lam = wavelength(x)
    T = 9500.0
    lm = lam * 1e-10
    planck = 1.0 / (lm ** 5 * (np.exp(1.4388e-2 / (lm * T)) - 1))
    planck /= planck.max()
    resp = np.exp(-((lam - 5600) / 1900) ** 2)
    sp = planck * resp
    for l0 in BALMER:
        sp *= 1 - 0.55 * np.exp(-((lam - l0) / 9.0) ** 2)
    sp *= 1 - 0.5 * np.exp(-((lam - 6867.2) / 2.0) ** 2)
    sp *= 1 - 0.25 * np.exp(-((lam - 5892.9) / 2.5) ** 2)
    yc = 152.0 + 0.012 * (x - w / 2)
    yy = np.arange(h)[:, None]
    s = 3.0 / 2.3548
    prof = np.exp(-((yy - yc[None, :]) ** 2) / (2 * s * s))
    img = 300.0 + 2500.0 * exp * fraction * sp[None, :] * prof
    img += np.random.normal(0, 6, img.shape) + np.sqrt(np.clip(img, 0, None)) * np.random.normal(0, 1, img.shape)
    return np.clip(img, 0, 65535)


# ================================================================ appareils
def num_vec(dev, name, label, group, elems, perm="rw", state="Idle", define=True):
    tag = "defNumberVector" if define else "setNumberVector"
    body = ""
    for e in elems:
        if define:
            en, el, fmt, mn, mx, step, val = e
            body += (f"<defNumber name={quoteattr(en)} label={quoteattr(el)} format={quoteattr(fmt)} "
                     f"min='{mn}' max='{mx}' step='{step}'>{val}</defNumber>")
        else:
            en, val = e
            body += f"<oneNumber name={quoteattr(en)}>{val}</oneNumber>"
    attrs = (f"device={quoteattr(dev)} name={quoteattr(name)} state='{state}' timestamp='{ts()}'")
    if define:
        attrs += f" label={quoteattr(label)} group={quoteattr(group)} perm='{perm}' timeout='60'"
    send(f"<{tag} {attrs}>{body}</{tag}>")


def sw_vec(dev, name, label, group, elems, rule="OneOfMany", state="Idle", define=True):
    tag = "defSwitchVector" if define else "setSwitchVector"
    body = ""
    for en, el, val in elems:
        v = "On" if val else "Off"
        body += (f"<defSwitch name={quoteattr(en)} label={quoteattr(el)}>{v}</defSwitch>" if define
                 else f"<oneSwitch name={quoteattr(en)}>{v}</oneSwitch>")
    attrs = f"device={quoteattr(dev)} name={quoteattr(name)} state='{state}' timestamp='{ts()}'"
    if define:
        attrs += f" label={quoteattr(label)} group={quoteattr(group)} perm='rw' rule='{rule}' timeout='60'"
    send(f"<{tag} {attrs}>{body}</{tag}>")


def txt_vec(dev, name, label, group, elems, perm="ro"):
    body = "".join(f"<defText name={quoteattr(en)} label={quoteattr(el)}>{val}</defText>" for en, el, val in elems)
    send(f"<defTextVector device={quoteattr(dev)} name={quoteattr(name)} label={quoteattr(label)} "
         f"group={quoteattr(group)} state='Idle' perm='{perm}' timeout='0' timestamp='{ts()}'>{body}</defTextVector>")


class Device:
    def __init__(self, name: str, interface: int) -> None:
        self.name = name
        self.interface = interface
        self.connected = False

    def define(self) -> None:
        txt_vec(self.name, "DRIVER_INFO", "Pilote", "General Info", [
            ("DRIVER_NAME", "Nom", self.name), ("DRIVER_EXEC", "Programme", "indi_spectro_simu"),
            ("DRIVER_VERSION", "Version", "1.0"), ("DRIVER_INTERFACE", "Interface", str(self.interface))])
        self._conn(True)
        if self.connected:
            self.define_live()

    def _conn(self, define=False):
        sw_vec(self.name, "CONNECTION", "Connexion", "Main Control",
               [("CONNECT", "Connecter", self.connected), ("DISCONNECT", "Déconnecter", not self.connected)],
               state="Ok", define=define)

    def define_live(self) -> None:
        pass

    def delete_live(self) -> None:
        pass

    def handle(self, kind: str, name: str, vals: dict) -> None:
        if name == "CONNECTION":
            want = vals.get("CONNECT") == "On" or vals.get("DISCONNECT") == "Off"
            if want and not self.connected:
                self.connected = True
                self._conn()
                self.define_live()
                log(self.name, "connecté")
            elif not want and self.connected:
                self.connected = False
                self._conn()
                self.delete_live()
            else:
                self._conn()
            return
        if self.connected:
            self.handle_live(kind, name, vals)

    def handle_live(self, kind, name, vals):
        pass


class SimMount(Device):
    def __init__(self) -> None:
        super().__init__(MONTURE, 1 | 4)
        self.coord_set = "TRACK"
        self.tracking = True

    def define_live(self) -> None:
        num_vec(self.name, "EQUATORIAL_EOD_COORD", "Coordonnées (date)", "Main Control", [
            ("RA", "AD (h)", "%010.6m", 0, 24, 0, SKY.ra), ("DEC", "Déc (°)", "%010.6m", -90, 90, 0, SKY.dec)],
            state="Ok")
        sw_vec(self.name, "ON_COORD_SET", "Action", "Main Control", [
            ("TRACK", "GoTo et suivi", True), ("SLEW", "GoTo", False), ("SYNC", "Sync", False)])
        sw_vec(self.name, "TELESCOPE_ABORT_MOTION", "Arrêt", "Main Control", [("ABORT", "Arrêt", False)],
               rule="AtMostOne")
        sw_vec(self.name, "TELESCOPE_TRACK_STATE", "Suivi", "Main Control", [
            ("TRACK_ON", "Oui", True), ("TRACK_OFF", "Non", False)], state="Ok")
        num_vec(self.name, "TELESCOPE_TIMED_GUIDE_NS", "Guidage N/S", "Guide", [
            ("TIMED_GUIDE_N", "Nord (ms)", "%.0f", 0, 60000, 1, 0), ("TIMED_GUIDE_S", "Sud (ms)", "%.0f", 0, 60000, 1, 0)])
        num_vec(self.name, "TELESCOPE_TIMED_GUIDE_WE", "Guidage O/E", "Guide", [
            ("TIMED_GUIDE_W", "Ouest (ms)", "%.0f", 0, 60000, 1, 0), ("TIMED_GUIDE_E", "Est (ms)", "%.0f", 0, 60000, 1, 0)])

    def delete_live(self) -> None:
        for p in ("EQUATORIAL_EOD_COORD", "ON_COORD_SET", "TELESCOPE_ABORT_MOTION", "TELESCOPE_TRACK_STATE",
                  "TELESCOPE_TIMED_GUIDE_NS", "TELESCOPE_TIMED_GUIDE_WE"):
            send(f"<delProperty device={quoteattr(self.name)} name='{p}'/>")

    def handle_live(self, kind, name, vals):
        if name == "ON_COORD_SET":
            for k, v in vals.items():
                if v == "On":
                    self.coord_set = k
            sw_vec(self.name, name, "", "", [(k, "", k == self.coord_set) for k in ("TRACK", "SLEW", "SYNC")],
                   state="Ok", define=False)
        elif name == "EQUATORIAL_EOD_COORD":
            ra = float(vals.get("RA", SKY.ra))
            dec = float(vals.get("DEC", SKY.dec))
            if self.coord_set == "SYNC":
                SKY.ra, SKY.dec = ra, dec
                num_vec(self.name, name, "", "", [("RA", ra), ("DEC", dec)], state="Ok", define=False)
                return
            threading.Thread(target=self._slew, args=(ra, dec), daemon=True).start()
        elif name == "TELESCOPE_ABORT_MOTION":
            sw_vec(self.name, name, "", "", [("ABORT", "", False)], state="Ok", define=False)
        elif name == "TELESCOPE_TRACK_STATE":
            self.tracking = vals.get("TRACK_ON") == "On"
            sw_vec(self.name, name, "", "", [("TRACK_ON", "", self.tracking), ("TRACK_OFF", "", not self.tracking)],
                   state="Ok", define=False)
        elif name in ("TELESCOPE_TIMED_GUIDE_NS", "TELESCOPE_TIMED_GUIDE_WE"):
            threading.Thread(target=self._pulse, args=(name, vals), daemon=True).start()

    def _slew(self, ra, dec):
        num_vec(self.name, "EQUATORIAL_EOD_COORD", "", "", [("RA", SKY.ra), ("DEC", SKY.dec)], state="Busy",
                define=False)
        time.sleep(3.0)
        SKY.goto(ra, dec)
        num_vec(self.name, "EQUATORIAL_EOD_COORD", "", "", [("RA", ra), ("DEC", dec)], state="Ok", define=False)
        log(self.name, "GoTo terminé")

    def _pulse(self, name, vals):
        if name.endswith("NS"):
            n, s = float(vals.get("TIMED_GUIDE_N", 0)), float(vals.get("TIMED_GUIDE_S", 0))
            ms = n - s
            keys = ("TIMED_GUIDE_N", "TIMED_GUIDE_S")
        else:
            w, e = float(vals.get("TIMED_GUIDE_W", 0)), float(vals.get("TIMED_GUIDE_E", 0))
            ms = w - e
            keys = ("TIMED_GUIDE_W", "TIMED_GUIDE_E")
        num_vec(self.name, name, "", "", [(k, vals.get(k, 0)) for k in keys], state="Busy", define=False)
        steps = max(1, int(abs(ms) / 50))
        for _ in range(steps):
            if name.endswith("NS"):
                SKY.move(0, ms / steps)
            else:
                SKY.move(ms / steps, 0)
            time.sleep(abs(ms) / steps / 1000.0)
        num_vec(self.name, name, "", "", [(k, 0) for k in keys], state="Ok", define=False)


class SimCamera(Device):
    def __init__(self, name: str, kind: str) -> None:
        super().__init__(name, 2)
        self.kind = kind
        self.binning = 1
        self.busy = False
        self.abort = threading.Event()
        self.w, self.h = (752, 580) if kind == "fente" else (1200, 300)

    def define_live(self) -> None:
        num_vec(self.name, "CCD_EXPOSURE", "Pose", "Main Control", [
            ("CCD_EXPOSURE_VALUE", "Durée (s)", "%5.2f", 0.001, 3600, 0.1, 1)], state="Idle")
        sw_vec(self.name, "CCD_ABORT_EXPOSURE", "Interrompre", "Main Control", [("ABORT", "Interrompre", False)],
               rule="AtMostOne")
        num_vec(self.name, "CCD_INFO", "Capteur", "Image Info", [
            ("CCD_MAX_X", "Largeur", "%4.0f", 1, 16000, 0, self.w), ("CCD_MAX_Y", "Hauteur", "%4.0f", 1, 16000, 0, self.h),
            ("CCD_PIXEL_SIZE", "Pixel", "%5.2f", 1, 40, 0, 6.0 if self.kind == "fente" else 2.4),
            ("CCD_PIXEL_SIZE_X", "Pixel X", "%5.2f", 1, 40, 0, 6.0 if self.kind == "fente" else 2.4),
            ("CCD_PIXEL_SIZE_Y", "Pixel Y", "%5.2f", 1, 40, 0, 6.0 if self.kind == "fente" else 2.4),
            ("CCD_BITSPERPIXEL", "Bits", "%3.0f", 8, 64, 0, 16)], perm="ro", state="Ok")
        num_vec(self.name, "CCD_BINNING", "Binning", "Image Settings", [
            ("HOR_BIN", "X", "%2.0f", 1, 4, 1, 1), ("VER_BIN", "Y", "%2.0f", 1, 4, 1, 1)], state="Ok")
        num_vec(self.name, "CCD_GAIN", "Gain", "Main Control", [("GAIN", "Gain", "%3.0f", 0, 500, 1, 100)], state="Ok")
        sw_vec(self.name, "CCD_UPLOAD_MODE", "Envoi", "Options", [
            ("UPLOAD_CLIENT", "Client", True), ("UPLOAD_LOCAL", "Local", False), ("UPLOAD_BOTH", "Les deux", False)],
            state="Ok")
        send(f"<defBLOBVector device={quoteattr(self.name)} name='CCD1' label='Image' group='Image Info' "
             f"state='Idle' perm='ro' timeout='60' timestamp='{ts()}'><defBLOB name='CCD1' label='Image'/>"
             f"</defBLOBVector>")

    def delete_live(self) -> None:
        for p in ("CCD_EXPOSURE", "CCD_ABORT_EXPOSURE", "CCD_INFO", "CCD_BINNING", "CCD_GAIN",
                  "CCD_UPLOAD_MODE", "CCD1"):
            send(f"<delProperty device={quoteattr(self.name)} name='{p}'/>")

    def handle_live(self, kind, name, vals):
        if name == "CCD_EXPOSURE":
            if self.busy:
                return
            exp = float(vals.get("CCD_EXPOSURE_VALUE", 1))
            self.abort.clear()
            self.busy = True
            threading.Thread(target=self._expose, args=(exp,), daemon=True).start()
        elif name == "CCD_ABORT_EXPOSURE":
            self.abort.set()
            sw_vec(self.name, name, "", "", [("ABORT", "", False)], state="Ok", define=False)
        elif name == "CCD_BINNING":
            self.binning = int(float(vals.get("HOR_BIN", 1)))
            num_vec(self.name, name, "", "", [("HOR_BIN", self.binning), ("VER_BIN", self.binning)], state="Ok",
                    define=False)
        elif name == "CCD_GAIN":
            num_vec(self.name, name, "", "", [("GAIN", vals.get("GAIN", 100))], state="Ok", define=False)
        elif name == "CCD_UPLOAD_MODE":
            mode = next((k for k, v in vals.items() if v == "On"), "UPLOAD_CLIENT")
            sw_vec(self.name, name, "", "", [(k, "", k == mode) for k in ("UPLOAD_CLIENT", "UPLOAD_LOCAL",
                                                                         "UPLOAD_BOTH")], state="Ok", define=False)

    def _expose(self, exp: float) -> None:
        try:
            num_vec(self.name, "CCD_EXPOSURE", "", "", [("CCD_EXPOSURE_VALUE", exp)], state="Busy", define=False)
            t_end = time.time() + exp
            fractions = []
            while time.time() < t_end:
                if self.abort.is_set():
                    num_vec(self.name, "CCD_EXPOSURE", "", "", [("CCD_EXPOSURE_VALUE", 0)], state="Idle",
                            define=False)
                    return
                if self.kind == "spectre":
                    ox, oy = SKY.position()
                    a = SKY.across(ox, oy)
                    s = SKY.seeing_fwhm / 2.3548
                    hw = Sky.SLIT_WIDTH / 2
                    fractions.append(0.5 * (math.erf((hw - a) / (s * math.sqrt(2)))
                                            - math.erf((-hw - a) / (s * math.sqrt(2)))))
                time.sleep(min(0.1, max(0.0, t_end - time.time())))
            if self.kind == "fente":
                data = slit_frame(exp, self.binning)
            else:
                frac = float(np.mean(fractions)) if fractions else 0.0
                data = spectrum_frame(exp, frac)
            hdr = {"EXPTIME": exp, "INSTRUME": self.name, "DATE-OBS": ts(),
                   "XBINNING": self.binning, "YBINNING": self.binning}
            if self.kind == "fente":
                hdr["SIM_X"], hdr["SIM_Y"] = SKY.last_star   # vraie position (pour les essais)
            else:
                hdr["SIM_FRAC"] = frac                        # part de lumière passée par la fente
            raw = fits_bytes(data, hdr)
            b64 = base64.b64encode(raw).decode("ascii")
            send(f"<setBLOBVector device={quoteattr(self.name)} name='CCD1' state='Ok' timestamp='{ts()}'>"
                 f"<oneBLOB name='CCD1' size='{len(raw)}' format='.fits' len='{len(b64)}'>{b64}</oneBLOB>"
                 f"</setBLOBVector>")
            num_vec(self.name, "CCD_EXPOSURE", "", "", [("CCD_EXPOSURE_VALUE", 0)], state="Ok", define=False)
        finally:
            self.busy = False


DEVICES = {d.name: d for d in (SimMount(), SimCamera(FENTE, "fente"), SimCamera(SPECTRE, "spectre"))}


def main() -> None:
    parser = ET.XMLPullParser(events=("start", "end"))
    parser.feed("<racine>")
    depth = 0
    stdin = sys.stdin.buffer
    while True:
        line = stdin.read1(65536) if hasattr(stdin, "read1") else stdin.readline()
        if not line:
            break
        parser.feed(line)
        for ev, el in parser.read_events():
            if ev == "start":
                depth += 1
                continue
            depth -= 1
            if depth != 1:
                continue
            tag = el.tag
            dev = el.get("device")
            if tag == "getProperties":
                for d in DEVICES.values():
                    if dev in (None, "", d.name):
                        d.define()
            elif tag.startswith("new") and dev in DEVICES:
                kind = tag[3:-6]
                vals = {c.get("name"): (c.text or "").strip() for c in el}
                DEVICES[dev].handle(kind, el.get("name"), vals)
            el.clear()


if __name__ == "__main__":
    main()
