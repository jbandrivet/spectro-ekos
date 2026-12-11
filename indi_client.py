"""Client INDI en Python pur : se branche sur le serveur INDI lancé par Ekos.

Lit les propriétés des appareils, envoie les commandes et reçoit les images
des caméras (BLOB FITS). Plusieurs clients peuvent partager le même serveur :
Ekos et cette appli voient les mêmes appareils en même temps.
"""
from __future__ import annotations

import base64
import io
import queue
import socket
import threading
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape, quoteattr

import numpy as np

# Bits de DRIVER_INTERFACE (indibase.h)
IF_TELESCOPE = 1 << 0
IF_CCD = 1 << 1
IF_GUIDER = 1 << 2


@dataclass
class Prop:
    device: str
    name: str
    kind: str                     # Number, Switch, Text, Light, BLOB
    state: str = "Idle"
    perm: str = "rw"
    label: str = ""
    rule: str = ""
    values: Dict[str, object] = field(default_factory=dict)


@dataclass
class Frame:
    """Image reçue d'une caméra."""
    device: str
    data: np.ndarray              # (H, W) float32
    header: Dict[str, object]
    received: float


class IndiClient:
    """Connexion TCP au serveur INDI, lecture en tâche de fond."""

    def __init__(self) -> None:
        self._sock: Optional[socket.socket] = None
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self.props: Dict[Tuple[str, str], Prop] = {}
        self._frame_queues: Dict[str, "queue.Queue[Frame]"] = {}
        self.on_property: Optional[Callable[[Prop], None]] = None
        self.on_message: Optional[Callable[[str, str], None]] = None
        self.on_frame: Optional[Callable[[Frame], None]] = None
        self.on_disconnect: Optional[Callable[[], None]] = None

    # ------------------------------------------------------------ connexion
    @property
    def connected(self) -> bool:
        return self._sock is not None and self._running

    def connect(self, host: str = "localhost", port: int = 7624, timeout: float = 5.0) -> None:
        self.disconnect()
        s = socket.create_connection((host, port), timeout=timeout)
        s.settimeout(None)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        self._sock = s
        self._running = True
        self.props.clear()
        self._thread = threading.Thread(target=self._read_loop, name="indi-lecture", daemon=True)
        self._thread.start()
        self._send("<getProperties version='1.7'/>")

    def disconnect(self) -> None:
        self._running = False
        s, self._sock = self._sock, None
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()

    def _send(self, xml: str) -> None:
        with self._lock:
            if self._sock is None:
                raise ConnectionError("pas connecté au serveur INDI")
            self._sock.sendall(xml.encode("utf-8"))

    # ------------------------------------------------------------ lecture
    def _read_loop(self) -> None:
        parser = ET.XMLPullParser(events=("start", "end"))
        parser.feed("<racine>")
        depth = 0
        try:
            while self._running and self._sock is not None:
                chunk = self._sock.recv(262144)
                if not chunk:
                    break
                parser.feed(chunk)
                for ev, el in parser.read_events():
                    if ev == "start":
                        depth += 1
                    else:
                        depth -= 1
                        if depth == 1:
                            try:
                                self._handle(el)
                            except Exception as exc:  # une propriété mal formée ne doit pas tout casser
                                if self.on_message:
                                    self.on_message("", f"Erreur de lecture INDI : {exc}")
                            el.clear()
        except OSError:
            pass
        finally:
            was = self._running
            self._running = False
            if was and self.on_disconnect:
                self.on_disconnect()

    def _handle(self, el: ET.Element) -> None:
        tag = el.tag
        dev = el.get("device", "")
        if tag == "message":
            if self.on_message:
                self.on_message(dev, el.get("message", ""))
            return
        if tag == "delProperty":
            name = el.get("name")
            for key in [k for k in self.props if k[0] == dev and (name is None or k[1] == name)]:
                del self.props[key]
            return
        for prefix in ("def", "set"):
            if tag.startswith(prefix) and tag.endswith("Vector"):
                kind = tag[len(prefix):-len("Vector")]
                break
        else:
            return
        name = el.get("name", "")
        key = (dev, name)
        p = self.props.get(key)
        if p is None:
            if prefix == "set":
                return
            p = Prop(dev, name, kind)
            self.props[key] = p
        if el.get("state"):
            p.state = el.get("state")
        if prefix == "def":
            p.perm = el.get("perm", p.perm)
            p.label = el.get("label", name)
            p.rule = el.get("rule", "")
        if el.get("message") and self.on_message:
            self.on_message(dev, el.get("message"))
        for child in el:
            ename = child.get("name", "")
            text = (child.text or "").strip()
            if kind == "Number":
                try:
                    p.values[ename] = float(text)
                except ValueError:
                    p.values[ename] = _sexa(text)
            elif kind in ("Switch", "Light"):
                p.values[ename] = text
            elif kind == "Text":
                p.values[ename] = text
            elif kind == "BLOB" and prefix == "set" and text:
                self._handle_blob(dev, child, text)
        if self.on_property:
            self.on_property(p)

    def _handle_blob(self, dev: str, child: ET.Element, text: str) -> None:
        fmt = child.get("format", "")
        raw = base64.b64decode(text)
        if fmt.endswith(".z"):
            raw = zlib.decompress(raw)
            fmt = fmt[:-2]
        if not fmt.startswith(".fits"):
            if self.on_message:
                self.on_message(dev, f"Image au format {fmt} ignorée (FITS attendu)")
            return
        data, header = decode_fits(raw)
        fr = Frame(dev, data, header, time.time())
        q = self._frame_queues.get(dev)
        if q is not None:
            q.put(fr)
        if self.on_frame:
            self.on_frame(fr)

    # ------------------------------------------------------------ lecture d'état
    def devices(self) -> List[str]:
        return sorted({d for d, _ in self.props})

    def get(self, device: str, name: str) -> Optional[Prop]:
        return self.props.get((device, name))

    def number(self, device: str, name: str, elem: str) -> Optional[float]:
        p = self.get(device, name)
        if p is None:
            return None
        v = p.values.get(elem)
        return float(v) if isinstance(v, (int, float)) else None

    def interface(self, device: str) -> int:
        p = self.get(device, "DRIVER_INFO")
        if p is None:
            return 0
        try:
            return int(str(p.values.get("DRIVER_INTERFACE", "0")))
        except ValueError:
            return 0

    def is_connected(self, device: str) -> bool:
        p = self.get(device, "CONNECTION")
        return bool(p and p.values.get("CONNECT") == "On")

    def cameras(self) -> List[str]:
        return [d for d in self.devices() if self.interface(d) & IF_CCD or self.get(d, "CCD_EXPOSURE")]

    def mounts(self) -> List[str]:
        return [d for d in self.devices()
                if self.interface(d) & IF_TELESCOPE or self.get(d, "EQUATORIAL_EOD_COORD")]

    def guide_ports(self) -> List[str]:
        return [d for d in self.devices() if self.get(d, "TELESCOPE_TIMED_GUIDE_NS")]

    def wait_prop(self, device: str, name: str, timeout: float = 5.0) -> Optional[Prop]:
        t0 = time.time()
        while time.time() - t0 < timeout:
            p = self.get(device, name)
            if p is not None:
                return p
            time.sleep(0.05)
        return None

    # ------------------------------------------------------------ envoi
    def send_number(self, device: str, name: str, values: Dict[str, float]) -> None:
        els = "".join(f"<oneNumber name={quoteattr(k)}>{v:.10g}</oneNumber>" for k, v in values.items())
        self._mark_busy(device, name)
        self._send(f"<newNumberVector device={quoteattr(device)} name={quoteattr(name)}>{els}</newNumberVector>")

    def send_switch(self, device: str, name: str, values: Dict[str, bool]) -> None:
        els = "".join(f"<oneSwitch name={quoteattr(k)}>{'On' if v else 'Off'}</oneSwitch>" for k, v in values.items())
        self._mark_busy(device, name)
        self._send(f"<newSwitchVector device={quoteattr(device)} name={quoteattr(name)}>{els}</newSwitchVector>")

    def send_text(self, device: str, name: str, values: Dict[str, str]) -> None:
        els = "".join(f"<oneText name={quoteattr(k)}>{escape(v)}</oneText>" for k, v in values.items())
        self._send(f"<newTextVector device={quoteattr(device)} name={quoteattr(name)}>{els}</newTextVector>")

    def _mark_busy(self, device: str, name: str) -> None:
        p = self.get(device, name)
        if p is not None:
            p.state = "Busy"

    def connect_device(self, device: str) -> None:
        self.send_switch(device, "CONNECTION", {"CONNECT": True, "DISCONNECT": False})

    def enable_blob(self, device: str) -> None:
        """Demande les images de cette caméra (« Also » : on garde aussi le reste)."""
        self._frame_queues.setdefault(device, queue.Queue())
        self._send(f"<enableBLOB device={quoteattr(device)}>Also</enableBLOB>")


# ---------------------------------------------------------------- caméra
class Camera:
    """Une caméra INDI : pose, réception de l'image."""

    def __init__(self, client: IndiClient, device: str) -> None:
        self.client = client
        self.device = device

    def prepare(self) -> None:
        if not self.client.is_connected(self.device):
            self.client.connect_device(self.device)
            t0 = time.time()
            while not self.client.is_connected(self.device) and time.time() - t0 < 10:
                time.sleep(0.1)
        self.client.enable_blob(self.device)
        up = self.client.get(self.device, "CCD_UPLOAD_MODE")
        # En mode « local » l'image ne serait jamais envoyée : on passe en « les deux »
        if up is not None and up.values.get("UPLOAD_LOCAL") == "On":
            self.client.send_switch(self.device, "CCD_UPLOAD_MODE",
                                    {"UPLOAD_CLIENT": False, "UPLOAD_LOCAL": False, "UPLOAD_BOTH": True})

    def set_binning(self, b: int) -> None:
        if self.client.get(self.device, "CCD_BINNING"):
            self.client.send_number(self.device, "CCD_BINNING", {"HOR_BIN": b, "VER_BIN": b})

    def set_gain(self, gain: float) -> None:
        if self.client.get(self.device, "CCD_GAIN"):
            self.client.send_number(self.device, "CCD_GAIN", {"GAIN": gain})
        elif (p := self.client.get(self.device, "CCD_CONTROLS")) and "Gain" in p.values:
            self.client.send_number(self.device, "CCD_CONTROLS", {"Gain": gain})

    def expose(self, seconds: float, timeout_extra: float = 30.0,
               stop: Optional[threading.Event] = None) -> Optional[Frame]:
        q = self.client._frame_queues.setdefault(self.device, queue.Queue())
        while not q.empty():  # images anciennes (prises par Ekos par exemple)
            q.get_nowait()
        self.client.send_number(self.device, "CCD_EXPOSURE", {"CCD_EXPOSURE_VALUE": max(seconds, 0.001)})
        deadline = time.time() + seconds + timeout_extra
        while time.time() < deadline:
            if stop is not None and stop.is_set():
                self.abort()
                return None
            try:
                return q.get(timeout=0.1)
            except queue.Empty:
                p = self.client.get(self.device, "CCD_EXPOSURE")
                if p is not None and p.state == "Alert":
                    raise RuntimeError(f"{self.device} : la pose a échoué")
        raise TimeoutError(f"{self.device} : pas d'image reçue après {seconds + timeout_extra:.0f} s")

    def abort(self) -> None:
        if self.client.get(self.device, "CCD_ABORT_EXPOSURE"):
            try:
                self.client.send_switch(self.device, "CCD_ABORT_EXPOSURE", {"ABORT": True})
            except ConnectionError:
                pass


# ---------------------------------------------------------------- monture
class Mount:
    """Monture INDI : GoTo, position, arrêt."""

    def __init__(self, client: IndiClient, device: str) -> None:
        self.client = client
        self.device = device

    def radec(self) -> Optional[Tuple[float, float]]:
        ra = self.client.number(self.device, "EQUATORIAL_EOD_COORD", "RA")
        dec = self.client.number(self.device, "EQUATORIAL_EOD_COORD", "DEC")
        if ra is None or dec is None:
            return None
        return ra, dec

    def slewing(self) -> bool:
        p = self.client.get(self.device, "EQUATORIAL_EOD_COORD")
        return bool(p and p.state == "Busy")

    def goto(self, ra_hours_jnow: float, dec_deg_jnow: float) -> None:
        # Toujours armer TRACK juste avant (sinon un ancien SYNC resterait actif)
        self.client.send_switch(self.device, "ON_COORD_SET", {"TRACK": True, "SLEW": False, "SYNC": False})
        time.sleep(0.2)
        self.client.send_number(self.device, "EQUATORIAL_EOD_COORD",
                                {"RA": ra_hours_jnow, "DEC": dec_deg_jnow})

    def wait_goto(self, timeout: float = 300.0, stop: Optional[threading.Event] = None) -> bool:
        time.sleep(1.0)
        t0 = time.time()
        while time.time() - t0 < timeout:
            if stop is not None and stop.is_set():
                return False
            p = self.client.get(self.device, "EQUATORIAL_EOD_COORD")
            if p is not None and p.state == "Ok":
                return True
            if p is not None and p.state == "Alert":
                return False
            time.sleep(0.5)
        return False

    def abort(self) -> None:
        self.client.send_switch(self.device, "TELESCOPE_ABORT_MOTION", {"ABORT": True})

    def tracking(self) -> Optional[bool]:
        p = self.client.get(self.device, "TELESCOPE_TRACK_STATE")
        if p is None:
            return None
        return p.values.get("TRACK_ON") == "On"


class GuidePort:
    """Envoi des impulsions de guidage (par la monture ou par une caméra ST4).

    ns_ms > 0 : vers le nord ; we_ms > 0 : vers l'ouest.
    """

    MAX_PULSE_MS = 5000.0

    def __init__(self, client: IndiClient, device: str) -> None:
        self.client = client
        self.device = device

    def pulse(self, ns_ms: float, we_ms: float) -> float:
        """Envoie les deux impulsions en même temps ; renvoie la durée la plus longue (ms)."""
        ns_ms = float(np.clip(ns_ms, -self.MAX_PULSE_MS, self.MAX_PULSE_MS))
        we_ms = float(np.clip(we_ms, -self.MAX_PULSE_MS, self.MAX_PULSE_MS))
        if abs(ns_ms) >= 1:
            self.client.send_number(self.device, "TELESCOPE_TIMED_GUIDE_NS",
                                    {"TIMED_GUIDE_N": max(ns_ms, 0), "TIMED_GUIDE_S": max(-ns_ms, 0)})
        if abs(we_ms) >= 1:
            self.client.send_number(self.device, "TELESCOPE_TIMED_GUIDE_WE",
                                    {"TIMED_GUIDE_W": max(we_ms, 0), "TIMED_GUIDE_E": max(-we_ms, 0)})
        return max(abs(ns_ms) if abs(ns_ms) >= 1 else 0, abs(we_ms) if abs(we_ms) >= 1 else 0)

    def wait_done(self, max_ms: float, stop: Optional[threading.Event] = None) -> None:
        """Attend la fin des impulsions (état des propriétés ou durée écoulée)."""
        t_end = time.time() + max_ms / 1000.0
        while time.time() < t_end:
            if stop is not None and stop.is_set():
                return
            time.sleep(0.02)
        t0 = time.time()
        while time.time() - t0 < 2.0:
            busy = False
            for name in ("TELESCOPE_TIMED_GUIDE_NS", "TELESCOPE_TIMED_GUIDE_WE"):
                p = self.client.get(self.device, name)
                if p is not None and p.state == "Busy":
                    busy = True
            if not busy:
                return
            time.sleep(0.02)


# ---------------------------------------------------------------- outils
def decode_fits(raw: bytes) -> Tuple[np.ndarray, Dict[str, object]]:
    from astropy.io import fits
    with fits.open(io.BytesIO(raw), memmap=False) as hdul:
        hdu = next((h for h in hdul if getattr(h, "data", None) is not None), hdul[0])
        data = np.asarray(hdu.data, dtype=np.float32)
        header = {k: hdu.header[k] for k in hdu.header if k}
    if data.ndim == 3:  # caméra couleur : on garde la luminance
        data = data.mean(axis=0) if data.shape[0] in (3, 4) else data[..., 0]
    return np.ascontiguousarray(data), header


def _sexa(text: str) -> float:
    try:
        parts = [float(x) for x in text.replace(":", " ").split()]
    except ValueError:
        return float("nan")
    if not parts:
        return float("nan")
    sign = -1.0 if text.strip().startswith("-") else 1.0
    v = abs(parts[0])
    for i, p in enumerate(parts[1:], start=1):
        v += abs(p) / (60 ** i)
    return sign * v
