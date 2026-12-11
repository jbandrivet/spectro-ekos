"""Guidage sur la fente : étalonnage, mise sur la fente, maintien.

Aucune dépendance à l'interface : tout passe par des fonctions de rappel,
ce qui permet de tester la logique avec un simulateur.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field, asdict
from typing import Callable, Deque, List, Optional, Tuple

import numpy as np

from vision import Slit, Star, find_stars, measure_on_slit, refine_centroid


class GuideError(RuntimeError):
    pass


class _Stopped(Exception):
    """Arrêt demandé par l'utilisateur pendant une pose."""


@dataclass
class GuideCalibration:
    """Déplacement de l'étoile sur la caméra de fente pour 1 ms d'impulsion."""
    ra_px_per_ms: Tuple[float, float] = (0.0, 0.0)     # impulsion OUEST
    dec_px_per_ms: Tuple[float, float] = (0.0, 0.0)    # impulsion NORD
    done: bool = False
    date: str = ""

    def matrix(self) -> np.ndarray:
        return np.array([[self.ra_px_per_ms[0], self.dec_px_per_ms[0]],
                         [self.ra_px_per_ms[1], self.dec_px_per_ms[1]]])

    def pulses_for(self, dx: float, dy: float) -> Tuple[float, float]:
        """Impulsions (ouest ms, nord ms) pour déplacer l'étoile de (dx, dy) pixels."""
        m = self.matrix()
        if abs(np.linalg.det(m)) < 1e-12:
            raise GuideError("étalonnage inutilisable (axes alignés)")
        we, ns = np.linalg.solve(m, np.array([dx, dy]))
        return float(we), float(ns)

    def angle_between_axes(self) -> float:
        a = np.array(self.ra_px_per_ms)
        b = np.array(self.dec_px_per_ms)
        c = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))
        return math.degrees(math.acos(max(-1.0, min(1.0, c))))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "GuideCalibration":
        return cls(tuple(d.get("ra_px_per_ms", (0, 0))), tuple(d.get("dec_px_per_ms", (0, 0))),
                   bool(d.get("done", False)), str(d.get("date", "")))


@dataclass
class GuideSettings:
    exposure_s: float = 1.0
    aggr_across: float = 0.7        # agressivité en travers de la fente (axe qui compte)
    aggr_along: float = 0.3         # le long de la fente : on peut être plus doux
    min_move_across: float = 0.15   # en dessous (px), pas de correction
    min_move_along: float = 0.8
    max_pulse_ms: float = 2000.0
    calib_pulse_ms: float = 1000.0
    calib_steps: int = 5
    calib_target_px: float = 25.0   # distance visée pendant l'étalonnage
    acquire_tol_px: float = 0.5
    lost_frames_max: int = 5
    hidden_frames_max: int = 60     # étoile cachée dans la fente : on tient sans corriger
    search_radius: int = 14
    target_along: float = 0.0       # point visé le long de la fente (px depuis son centre)


@dataclass
class GuideSample:
    t: float
    across: float
    along: float
    pulse_we: float
    pulse_ns: float
    flux: float
    in_slit: bool


class SlitGuider:
    """Boucle de guidage. camera.expose() et port.pulse() viennent d'indi_client."""

    def __init__(self, camera, port, slit: Slit, calib: GuideCalibration,
                 settings: GuideSettings) -> None:
        self.camera = camera
        self.port = port
        self.slit = slit
        self.calib = calib
        self.s = settings
        self.stop_event = threading.Event()
        self.history: Deque[GuideSample] = deque(maxlen=3000)
        self.on_log: Callable[[str], None] = lambda m: None
        self.on_frame: Callable[[np.ndarray, Optional[Tuple[float, float]]], None] = lambda img, pos: None
        self.on_sample: Callable[[GuideSample], None] = lambda s: None
        self.on_state: Callable[[str], None] = lambda s: None
        self.star_pos: Optional[Tuple[float, float]] = None
        self.last_header: dict = {}
        self.locked = False         # étoile tenue sur la fente
        self._stable = 0

    # ------------------------------------------------------------ outils
    def stop(self) -> None:
        self.stop_event.set()

    def _expose(self) -> np.ndarray:
        fr = self.camera.expose(self.s.exposure_s, stop=self.stop_event)
        if fr is None:
            raise _Stopped()
        self.last_header = fr.header
        return fr.data

    def _pulse(self, we: float, ns: float) -> None:
        lim = self.s.max_pulse_ms
        we = float(np.clip(we, -lim, lim))
        ns = float(np.clip(ns, -lim, lim))
        dur = self.port.pulse(ns, we)
        if dur > 0:
            self.port.wait_done(dur, self.stop_event)

    def target_xy(self) -> Tuple[float, float]:
        return self.slit.point(self.s.target_along, 0.0)

    def pick_star(self, img: np.ndarray, near: Optional[Tuple[float, float]] = None) -> Optional[Star]:
        mask = self.slit.band_mask(img.shape, extra=1.0)
        stars = find_stars(img, mask=mask)
        if not stars:
            stars = find_stars(img)
        if not stars:
            return None
        if near is not None:
            return min(stars, key=lambda s: math.hypot(s.x - near[0], s.y - near[1]))
        return stars[0]

    def _locate(self, img: np.ndarray) -> Optional[Tuple[float, float, float]]:
        """Position de l'étoile suivie (dans la fente ou en dehors)."""
        if self.star_pos is None:
            return None
        m = measure_on_slit(img, self.slit, self.star_pos, self.s.search_radius)
        if m is not None:
            return m.x, m.y, m.flux
        r = refine_centroid(img, self.star_pos[0], self.star_pos[1], self.s.search_radius * 2)
        return r

    # ------------------------------------------------------------ étalonnage
    def calibrate(self, start: Optional[Tuple[float, float]] = None) -> GuideCalibration:
        """Impulsions ouest puis nord, mesure du déplacement, retour au départ.

        L'étoile choisie (si pas de clic) est la plus brillante loin de la fente,
        et on part dans le sens qui éloigne de la fente : une étoile qui passe dans
        la fente fausserait la mesure.
        """
        self.on_state("étalonnage")
        img = self._expose()
        star = self.pick_star(img, start) if start is not None else self._pick_far_star(img)
        if star is None:
            raise GuideError("aucune étoile trouvée pour l'étalonnage")
        # même mesure que pendant les pas : sinon le premier pas compte la différence entre les deux
        c = self._centre(img, star.x, star.y)
        x0, y0 = (c[0], c[1]) if c is not None else (star.x, star.y)
        self.on_log(f"Étalonnage sur l'étoile en ({x0:.1f}, {y0:.1f})")
        self.on_frame(img, (x0, y0))
        vecs = []
        for axis, (we, ns) in (("ouest", (1, 0)), ("nord", (0, 1))):
            v, (x0, y0) = self._calib_axis(axis, we, ns, x0, y0)
            vecs.append(v)
        cal = GuideCalibration(vecs[0], vecs[1], True, time.strftime("%Y-%m-%d %H:%M"))
        ang = cal.angle_between_axes()
        self.on_log(f"Étalonnage fini : angle entre les axes {ang:.0f}° (idéal 90°)")
        if abs(ang - 90) > 20:
            self.on_log("Attention : axes loin de 90°, le guidage risque d'être mauvais. "
                        "Refaire l'étalonnage sur une autre étoile, loin de la fente.")
        self.calib = cal
        self.star_pos = None
        return cal

    def _pick_far_star(self, img: np.ndarray) -> Optional[Star]:
        mask = self.slit.band_mask(img.shape, extra=1.0)
        stars = find_stars(img, mask=mask) or find_stars(img)
        if not stars:
            return None
        h, w = img.shape
        margin = self.s.calib_target_px + 10
        far = [st for st in stars
               if abs(self.slit.decompose(st.x, st.y)[0]) > self.s.calib_target_px + 12
               and margin < st.x < w - margin and margin < st.y < h - margin
               and st.peak < 0.9 * float(img.max())]
        # une voisine dans la fenêtre de mesure fausserait le centre de l'étoile
        isole = 2 * self.s.search_radius + 8
        seules = [st for st in far
                  if all(o is st or math.hypot(o.x - st.x, o.y - st.y) > isole for o in stars)]
        return (seules or far or stars)[0]

    def _centre(self, img: np.ndarray, x: float, y: float, large: float = 2.0):
        """Centre de l'étoile : grande fenêtre pour la retrouver, puis petite pour ne pas mêler une voisine."""
        r = refine_centroid(img, x, y, int(self.s.search_radius * large))
        if r is None:
            return None
        return refine_centroid(img, r[0], r[1], self.s.search_radius) or r

    def _too_close(self, x: float, y: float) -> bool:
        return abs(self.slit.decompose(x, y)[0]) < self.slit.width / 2 + 8

    def _calib_axis(self, axis: str, we: int, ns: int, x0: float, y0: float):
        sign = 1
        for attempt in range(2):
            pos = (x0, y0)
            pulse = self.s.calib_pulse_ms
            steps = 0
            total_ms = 0.0
            reversed_ = False
            while steps < self.s.calib_steps * 3:
                self._pulse(sign * we * pulse, sign * ns * pulse)
                total_ms += pulse
                steps += 1
                img = self._expose()
                r = self._centre(img, pos[0], pos[1])
                if r is None:
                    raise GuideError(f"étoile perdue pendant l'étalonnage ({axis})")
                pos = (r[0], r[1])
                self.on_frame(img, pos)
                dist = math.hypot(pos[0] - x0, pos[1] - y0)
                if steps == 1 and attempt == 0 and dist > 1.0:
                    # où arriverait l'étoile au bout du trajet prévu ?
                    ux, uy = (pos[0] - x0) / dist, (pos[1] - y0) / dist
                    ex = x0 + ux * self.s.calib_target_px
                    ey = y0 + uy * self.s.calib_target_px
                    a0 = self.slit.decompose(x0, y0)[0]
                    a1 = self.slit.decompose(ex, ey)[0]
                    if self._too_close(ex, ey) or (a0 * a1 < 0):
                        reversed_ = True
                        break
                if dist >= self.s.calib_target_px and steps >= 2:
                    break
                if steps == 2 and dist < 2.0:
                    pulse *= 2.5  # monture lente : on allonge les impulsions
            # retour au point de départ
            back = total_ms
            while back > 0 and not self.stop_event.is_set():
                step = min(back, self.s.max_pulse_ms)
                self._pulse(-sign * we * step, -sign * ns * step)
                back -= step
            if reversed_:
                self.on_log(f"  {axis} : la fente est de ce côté, on part dans l'autre sens")
                img = self._expose()
                r = self._centre(img, x0, y0, 3.0)
                if r is not None:
                    x0, y0 = r[0], r[1]
                sign = -1
                continue
            dist = math.hypot(pos[0] - x0, pos[1] - y0)
            if dist < 3.0:
                raise GuideError(f"l'étoile n'a presque pas bougé vers le {axis} ({dist:.1f} px) : "
                                 "vérifier le câble de guidage et le suivi de la monture")
            v = ((pos[0] - x0) / (sign * total_ms), (pos[1] - y0) / (sign * total_ms))
            self.on_log(f"  {axis} : {dist:.1f} px en {total_ms:.0f} ms "
                        f"({math.hypot(*v) * 1000:.2f} px/s)")
            img = self._expose()
            r = self._centre(img, x0, y0, 3.0)
            if r is not None:
                x0, y0 = r[0], r[1]
            self.on_frame(img, (x0, y0))
            return v, (x0, y0)
        raise GuideError(f"étalonnage {axis} impossible")

    # ------------------------------------------------------------ mise sur la fente
    def acquire(self, start: Optional[Tuple[float, float]] = None, max_iter: int = 12) -> bool:
        """Amène l'étoile sur le point visé de la fente."""
        if not self.calib.done:
            raise GuideError("faire l'étalonnage d'abord")
        self.on_state("mise sur la fente")
        img = self._expose()
        star = self.pick_star(img, start)
        if star is None:
            raise GuideError("aucune étoile trouvée")
        self.star_pos = (star.x, star.y)
        tx, ty = self.target_xy()
        for it in range(max_iter):
            if self.stop_event.is_set():
                return False
            loc = self._locate(img)
            if loc is None:
                if self.star_pos is not None and abs(self.slit.decompose(*self.star_pos)[0]) <= self.slit.width:
                    self.on_log("Étoile entièrement dans la fente")
                    return True
                raise GuideError("étoile perdue pendant la mise sur la fente")
            x, y, _ = loc
            self.star_pos = (x, y)
            self.on_frame(img, (x, y))
            across, along = self.slit.decompose(x, y)
            err_across = -across
            err_along = self.s.target_along - along
            self.on_log(f"Mise sur la fente {it + 1} : écart {err_across:+.2f} px en travers, "
                        f"{err_along:+.2f} px le long")
            if abs(err_across) <= self.s.acquire_tol_px and abs(err_along) <= max(2.0, 4 * self.s.acquire_tol_px):
                self.on_log("Étoile sur la fente")
                return True
            dx, dy = tx - x, ty - y
            if math.hypot(dx, dy) < 4:
                # près du but : correction partielle, pour ne pas sauter par-dessus à cause de l'agitation
                dx, dy = 0.7 * dx, 0.7 * dy
            we, ns = self.calib.pulses_for(dx, dy)
            # grand déplacement : on le découpe en impulsions successives
            while (abs(we) > 0.5 or abs(ns) > 0.5) and not self.stop_event.is_set():
                swe = float(np.clip(we, -self.s.max_pulse_ms, self.s.max_pulse_ms))
                sns = float(np.clip(ns, -self.s.max_pulse_ms, self.s.max_pulse_ms))
                self._pulse(swe, sns)
                we -= swe
                ns -= sns
            # l'étoile devrait être près du point visé
            self.star_pos = (tx, ty) if math.hypot(dx, dy) > self.s.search_radius else (x + dx, y + dy)
            img = self._expose()
        return False

    # ------------------------------------------------------------ guidage
    def guide(self) -> None:
        """Garde l'étoile sur la fente jusqu'à stop()."""
        try:
            self._guide_loop()
        except _Stopped:
            pass
        self.locked = False
        self.on_state("arrêté")
        self.on_log("Guidage arrêté")

    def calibrate_safe(self, start=None) -> Optional[GuideCalibration]:
        try:
            return self.calibrate(start)
        except _Stopped:
            self.on_log("Étalonnage interrompu")
            return None

    def acquire_safe(self, start=None) -> bool:
        try:
            return self.acquire(start)
        except _Stopped:
            self.on_log("Mise sur la fente interrompue")
            return False

    def _guide_loop(self) -> None:
        if not self.calib.done:
            raise GuideError("faire l'étalonnage d'abord")
        self.on_state("guidage")
        lost = 0
        hidden = 0
        last_across: Optional[float] = None
        self.on_log("Guidage sur la fente démarré")
        while not self.stop_event.is_set():
            img = self._expose()
            if self.star_pos is None:
                star = self.pick_star(img, self.target_xy())
                if star is None:
                    raise GuideError("aucune étoile")
                self.star_pos = (star.x, star.y)
            m = measure_on_slit(img, self.slit, self.star_pos, self.s.search_radius)
            if m is None:
                self.on_frame(img, None)
                if last_across is not None and abs(last_across) <= self.slit.width:
                    # étoile entièrement passée dans la fente : rien à corriger
                    hidden += 1
                    self._stable += 1
                    self.locked = self._stable >= 3
                    if hidden == 1:
                        self.on_log("Étoile entièrement dans la fente (rien ne déborde) : pas de correction")
                    if hidden >= self.s.hidden_frames_max:
                        self.on_state("étoile perdue")
                        raise GuideError("étoile invisible depuis trop longtemps (nuage ?) : guidage arrêté")
                    continue
                lost += 1
                self.locked = False
                self._stable = 0
                self.on_log(f"Étoile perdue ({lost}/{self.s.lost_frames_max})")
                if lost >= self.s.lost_frames_max:
                    self.on_state("étoile perdue")
                    raise GuideError("étoile perdue : guidage arrêté (nuage, ou monture qui a bougé ?)")
                continue
            hidden = 0
            last_across = m.across
            lost = 0
            self.star_pos = (m.x, m.y)
            self.on_frame(img, (m.x, m.y))
            err_across = -m.across
            err_along = self.s.target_along - m.along
            c_across = self.s.aggr_across * err_across if abs(err_across) > self.s.min_move_across else 0.0
            c_along = self.s.aggr_along * err_along if abs(err_along) > self.s.min_move_along else 0.0
            dx, dy = c_across * self.slit.n + c_along * self.slit.u
            we = ns = 0.0
            if c_across or c_along:
                we, ns = self.calib.pulses_for(float(dx), float(dy))
                self._pulse(we, ns)
            ok = abs(m.across) <= max(self.slit.width / 2, 1.0)
            self._stable = self._stable + 1 if ok else 0
            self.locked = self._stable >= 3
            sample = GuideSample(time.time(), m.across, m.along - self.s.target_along, we, ns, m.flux, ok)
            self.history.append(sample)
            self.on_sample(sample)

    def rms(self, n: int = 30) -> Tuple[float, float]:
        h = list(self.history)[-n:]
        if not h:
            return float("nan"), float("nan")
        a = np.array([s.across for s in h])
        b = np.array([s.along for s in h])
        return float(np.sqrt(np.mean(a ** 2))), float(np.sqrt(np.mean(b ** 2)))
