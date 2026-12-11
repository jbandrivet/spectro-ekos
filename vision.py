"""Traitement d'image : étoiles, fente, étoile dans la fente, spectre, étalonnage."""
from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np
from scipy import ndimage


# ================================================================ étoiles
@dataclass
class Star:
    x: float
    y: float
    flux: float
    peak: float
    fwhm: float
    snr: float


def background(img: np.ndarray) -> Tuple[float, float]:
    """Fond de ciel et bruit (médiane, écart robuste)."""
    sub = img[:: max(1, img.shape[0] // 256), :: max(1, img.shape[1] // 256)]
    med = float(np.median(sub))
    mad = float(np.median(np.abs(sub - med))) * 1.4826
    return med, max(mad, 1e-3)


def find_stars(img: np.ndarray, sigma: float = 6.0, max_stars: int = 30,
               mask: Optional[np.ndarray] = None) -> List[Star]:
    """Étoiles les plus brillantes, triées par flux décroissant."""
    sm = ndimage.gaussian_filter(img.astype(np.float32), 1.0)
    bg = ndimage.median_filter(sm[::4, ::4], size=9)
    bg = ndimage.zoom(bg, (img.shape[0] / bg.shape[0], img.shape[1] / bg.shape[1]), order=1)
    bg = bg[: img.shape[0], : img.shape[1]]
    resid = sm - bg
    _, noise = background(resid)
    det = resid > sigma * noise
    if mask is not None:
        det &= ~mask
    lab, n = ndimage.label(det)
    if n == 0:
        return []
    raw = img.astype(np.float32) - bg
    stars: List[Star] = []
    objs = ndimage.find_objects(lab)
    for i, sl in enumerate(objs, start=1):
        if sl is None:
            continue
        h = sl[0].stop - sl[0].start
        w = sl[1].stop - sl[1].start
        if h < 2 or w < 2 or h > img.shape[0] / 3 or w > img.shape[1] / 3:
            continue  # pixel chaud, ou grande structure (bord de fente éclairé)
        if max(h, w) > 4 * min(h, w):
            continue  # trop allongé : ce n'est pas une étoile
        cut = np.clip(raw[sl] * (lab[sl] == i), 0, None)
        flux = float(cut.sum())
        if flux <= 0:
            continue
        yy, xx = np.indices(cut.shape)
        cy = float((yy * cut).sum() / flux) + sl[0].start
        cx = float((xx * cut).sum() / flux) + sl[1].start
        peak = float(cut.max())
        area = float((cut > peak / 2).sum())
        fwhm = 2.0 * math.sqrt(area / math.pi)
        snr = flux / (noise * math.sqrt(max(cut.size, 1)))
        stars.append(Star(cx, cy, flux, peak, fwhm, snr))
    stars.sort(key=lambda s: s.flux, reverse=True)
    return stars[:max_stars]


def refine_centroid(img: np.ndarray, x: float, y: float, radius: int = 10,
                    weight_mask: Optional[np.ndarray] = None) -> Optional[Tuple[float, float, float]]:
    """Barycentre dans une fenêtre autour de (x, y). Renvoie (x, y, flux)."""
    h, w = img.shape
    x0, x1 = int(max(0, round(x) - radius)), int(min(w, round(x) + radius + 1))
    y0, y1 = int(max(0, round(y) - radius)), int(min(h, round(y) + radius + 1))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    win = img[y0:y1, x0:x1].astype(np.float32)
    ring = np.concatenate([win[0], win[-1], win[:, 0], win[:, -1]])
    bgv = float(np.median(ring))
    noise = float(np.median(np.abs(ring - bgv))) * 1.4826 + 1e-3
    v = win - bgv
    v[v < 3 * noise] = 0
    if weight_mask is not None:
        v = v * weight_mask[y0:y1, x0:x1]
    s = float(v.sum())
    if s <= 10 * noise:
        return None
    yy, xx = np.indices(v.shape)
    return float((xx * v).sum() / s) + x0, float((yy * v).sum() / s) + y0, s


# ================================================================ fente
@dataclass
class Slit:
    """Fente vue comme une droite : un point, un angle, une largeur (pixels)."""
    x: float
    y: float
    angle_deg: float          # angle de la fente par rapport à l'axe vertical de l'image
    width: float = 3.0
    length: float = 0.0
    dark: bool = True         # fente sombre sur fond éclairé (cas habituel)

    @property
    def u(self) -> np.ndarray:
        """Vecteur unité le long de la fente."""
        a = math.radians(self.angle_deg)
        return np.array([math.sin(a), math.cos(a)])

    @property
    def n(self) -> np.ndarray:
        """Vecteur unité perpendiculaire à la fente."""
        a = math.radians(self.angle_deg)
        return np.array([math.cos(a), -math.sin(a)])

    def decompose(self, x: float, y: float) -> Tuple[float, float]:
        """Écart d'un point à la fente : (travers, long) en pixels."""
        d = np.array([x - self.x, y - self.y])
        return float(d @ self.n), float(d @ self.u)

    def point(self, along: float, across: float = 0.0) -> Tuple[float, float]:
        p = np.array([self.x, self.y]) + along * self.u + across * self.n
        return float(p[0]), float(p[1])

    def band_mask(self, shape: Tuple[int, int], extra: float = 1.0) -> np.ndarray:
        """Masque des pixels couverts par la fente (largeur + marge)."""
        yy, xx = np.indices(shape)
        dist = (xx - self.x) * self.n[0] + (yy - self.y) * self.n[1]
        return np.abs(dist) <= self.width / 2.0 + extra

    def ends(self, shape: Tuple[int, int]) -> Tuple[Tuple[float, float], Tuple[float, float]]:
        half = self.length / 2 if self.length > 0 else max(shape) * 0.6
        return self.point(-half), self.point(half)


def detect_slit(img: np.ndarray, hint: Optional[Slit] = None) -> Optional[Slit]:
    """Cherche la fente : droite fine, longue, plus sombre (ou plus claire) que le fond.

    1. Angle par transformée de Hough sur l'image lissée (les étoiles s'effacent).
    2. Position et largeur affinées sur le profil perpendiculaire (moyenne le long
       de la fente), au dixième de pixel.
    """
    from skimage.feature import canny
    from skimage.transform import hough_line, hough_line_peaks

    f = img.astype(np.float32)
    p1, p99 = np.percentile(f, [1, 99.5])
    norm = np.clip((f - p1) / max(p99 - p1, 1.0), 0, 1)
    # Les étoiles sont petites : un filtre médian les retire sans abîmer la fente
    clean = ndimage.median_filter(norm, size=5)
    smooth = ndimage.gaussian_filter(clean, 1.5)

    angles = np.deg2rad(np.linspace(-89.5, 90, 360))
    if hint is not None:
        a0 = hint.angle_deg
        angles = np.deg2rad(np.linspace(a0 - 10, a0 + 10, 81))
    edges = canny(smooth, sigma=1.0, low_threshold=0.03, high_threshold=0.1)
    if edges.sum() < 20:
        return None
    hspace, theta, dist = hough_line(edges, theta=angles)
    _, th_peaks, d_peaks = hough_line_peaks(hspace, theta, dist, num_peaks=6,
                                            threshold=0.3 * hspace.max())
    if len(th_peaks) == 0:
        return None

    best: Optional[Slit] = None
    best_score = 0.0
    tried = set()
    for th in th_peaks:
        # hough_line : x*cos(th) + y*sin(th) = d ; la droite a pour direction (-sin, cos)
        ang = round(-math.degrees(th), 1)
        if ang in tried:
            continue
        tried.add(ang)
        cand = _fit_slit_profile(clean, ang)
        if cand is not None and cand[1] > best_score:
            best, best_score = cand[0], cand[1]
    if best is None:
        return None
    best.angle_deg = _norm_angle(best.angle_deg)
    _refine_slit(clean, best)
    return best


def _refine_slit(img: np.ndarray, sl: Slit) -> None:
    """Affine la position en travers et la largeur sur l'image d'origine (pas de rotation)."""
    h, w = img.shape
    yy, xx = np.indices((h, w))
    d = (xx - sl.x) * sl.n[0] + (yy - sl.y) * sl.n[1]
    al = (xx - sl.x) * sl.u[0] + (yy - sl.y) * sl.u[1]
    span = 2 * sl.width + 6
    lim = sl.length * 0.4 if sl.length > 20 else max(h, w)
    sel = (np.abs(d) <= span) & (np.abs(al) <= lim)
    if sel.sum() < 50:
        return
    db = np.round(d[sel] * 5) / 5
    vals = img[sel]
    bins = np.unique(db)
    prof = np.array([np.median(vals[db == b]) for b in bins])
    outer = np.abs(bins) >= sl.width + 2
    if outer.sum() < 4:
        return
    base = float(np.median(prof[outer]))
    dip = (base - prof) if sl.dark else (prof - base)
    core = np.abs(bins) <= sl.width + 1.5
    wgt = np.clip(dip * core, 0, None)
    if wgt.sum() <= 0:
        return
    corr = float((bins * wgt).sum() / wgt.sum())
    sl.x += corr * sl.n[0]
    sl.y += corr * sl.n[1]
    depth = float(wgt.max())
    if depth > 0:
        sl.width = float(np.clip(wgt.sum() * 0.2 / depth, 1.0, 50.0))


def _norm_angle(a: float) -> float:
    while a > 90:
        a -= 180
    while a <= -90:
        a += 180
    return a


def _fit_slit_profile(img: np.ndarray, angle_deg: float) -> Optional[Tuple[Slit, float]]:
    """Fait tourner l'image pour mettre la fente verticale et lit le profil horizontal."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return _fit_slit_profile_(img, angle_deg)


def _fit_slit_profile_(img: np.ndarray, angle_deg: float) -> Optional[Tuple[Slit, float]]:
    h, w = img.shape
    rot = ndimage.rotate(img, -angle_deg, reshape=False, order=1, mode="nearest")
    valid = ndimage.rotate(np.ones_like(img), -angle_deg, reshape=False, order=0, cval=0) > 0.5
    m = np.where(valid, rot, np.nan)
    with np.errstate(invalid="ignore"):
        prof = np.nanmedian(m, axis=0)
    cols = np.where(np.isfinite(prof))[0]
    if len(cols) < 20:
        return None
    prof = np.interp(np.arange(w), cols, prof[cols])
    base = ndimage.median_filter(prof, size=41, mode="nearest")
    resid = prof - base
    noise = float(np.median(np.abs(resid - np.median(resid)))) * 1.4826 + 1e-4
    results = []
    for dark in (True, False):
        r = -resid if dark else resid
        i = int(np.argmax(r[5:-5])) + 5
        depth = float(r[i])
        if depth < 6 * noise:
            continue
        half = depth / 2
        lo = i
        while lo > 0 and r[lo] > half:
            lo -= 1
        hi = i
        while hi < w - 1 and r[hi] > half:
            hi += 1
        width = float(max(hi - lo - 1, 1))
        # sous-pixel : parabole sur les 3 points du creux
        a, b, c = r[i - 1], r[i], r[i + 1]
        den = a - 2 * b + c
        frac = 0.5 * (a - c) / den if abs(den) > 1e-9 else 0.0
        xr = i + float(np.clip(frac, -0.5, 0.5))
        # longueur : partie de la colonne où le creux est visible
        col = m[:, int(round(xr))]
        side = np.nanmedian(m[:, max(0, int(xr - 3 * width - 3)):int(xr - 2 * width)], axis=1) \
            if xr > 3 * width + 3 else np.nanmedian(m[:, int(xr + 2 * width):int(xr + 3 * width + 3)], axis=1)
        contrast = (side - col) if dark else (col - side)
        rows = np.where(np.nan_to_num(contrast, nan=0.0) > half)[0]
        if len(rows) < 10:
            continue
        y0r, y1r = float(rows.min()), float(rows.max())
        length = y1r - y0r
        ymid = (y0r + y1r) / 2
        # retour dans le repère de l'image d'origine
        cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
        a = math.radians(angle_deg)
        dx, dy = xr - cx, ymid - cy
        x0 = cx + dx * math.cos(a) + dy * math.sin(a)
        y0 = cy - dx * math.sin(a) + dy * math.cos(a)
        score = depth / noise * math.sqrt(max(length, 1))
        results.append((Slit(x0, y0, angle_deg, width, length, dark), score))
    if not results:
        return None
    return max(results, key=lambda t: t[1])


def slit_from_points(p1: Tuple[float, float], p2: Tuple[float, float], width: float = 3.0) -> Slit:
    """Fente posée à la main : deux clics sur ses extrémités."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    ang = _norm_angle(math.degrees(math.atan2(dx, dy)))
    return Slit((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2, ang, width, math.hypot(dx, dy))


# ================================================================ étoile dans la fente
@dataclass
class SlitMeasure:
    x: float
    y: float
    across: float             # écart perpendiculaire à la fente (px), + = côté n
    along: float              # écart le long de la fente (px)
    flux: float
    in_slit: bool


def measure_on_slit(img: np.ndarray, slit: Slit, guess: Tuple[float, float],
                    radius: int = 12) -> Optional[SlitMeasure]:
    """Position de l'étoile même quand elle est dans la fente.

    La lumière qui passe dans la fente disparaît : on ne voit que les « ailes »
    de chaque côté. Deux mesures :
    - une étoile en cloche ajustée sur les pixels visibles (hors fente) ;
    - quand l'étoile est à cheval, la comparaison de la lumière qui déborde à
      gauche et à droite, convertie en écart.
    Renvoie None si rien n'est visible (étoile entièrement dans la fente, ou perdue).
    """
    h, w = img.shape
    gx, gy = guess
    g_across, _ = slit.decompose(gx, gy)
    if abs(g_across) > radius + slit.width:
        # loin de la fente : barycentre classique
        r = refine_centroid(img, gx, gy, radius)
        if r is None:
            return None
        r2 = refine_centroid(img, r[0], r[1], radius) or r
        a, b = slit.decompose(r2[0], r2[1])
        return SlitMeasure(r2[0], r2[1], a, b, r2[2], False)

    x0, x1 = int(max(0, round(gx) - radius)), int(min(w, round(gx) + radius + 1))
    y0, y1 = int(max(0, round(gy) - radius)), int(min(h, round(gy) + radius + 1))
    if x1 - x0 < 5 or y1 - y0 < 5:
        return None
    win = img[y0:y1, x0:x1].astype(np.float64)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = (xx - slit.x) * slit.n[0] + (yy - slit.y) * slit.n[1]
    al = (xx - slit.x) * slit.u[0] + (yy - slit.y) * slit.u[1]
    outside = np.abs(d) > slit.width / 2.0 + 0.6
    if outside.sum() < 10:
        return None
    # fond : pixels hors fente les plus éloignés de l'étoile
    far = outside & (np.hypot(xx - gx, yy - gy) > radius * 0.75)
    ref = win[far] if far.sum() > 8 else win[outside]
    bgv = float(np.median(ref))
    noise = float(np.median(np.abs(ref - bgv))) * 1.4826 + 1e-3
    v = win - bgv
    # position le long de la fente : barycentre des ailes
    vw = np.where(outside & (v > 3 * noise), v, 0.0)
    flux = float(vw.sum())
    if flux <= 15 * noise:
        return None
    along = float((al * vw).sum() / flux)
    from scipy.optimize import curve_fit

    # étoile en cloche ajustée en 2D sur les pixels visibles (hors fente)
    xs, ys, vs = xx[outside].astype(float), yy[outside].astype(float), v[outside]
    s_x, s_y = float(gx), float(gy)
    pos_w = np.clip(vs, 0, None)
    if pos_w.sum() > 0:
        s_x = float((xs * pos_w).sum() / pos_w.sum())
        s_y = float((ys * pos_w).sum() / pos_w.sum())

    def g2(c, amp, x0_, y0_, sg):
        return amp * np.exp(-((c[0] - x0_) ** 2 + (c[1] - y0_) ** 2) / (2 * sg * sg))

    best = None
    starts = [(s_x, s_y), (gx, gy)]
    pa_, pl_ = slit.point(along, 0.0)
    starts.append((pa_, pl_))
    for sx0, sy0 in starts:
        try:
            p, _ = curve_fit(g2, (xs, ys), vs, p0=(max(vs.max(), 1.0) * 2, sx0, sy0, 1.5),
                             bounds=([0, x0 - 2, y0 - 2, 0.5], [np.inf, x1 + 2, y1 + 2, radius / 2]),
                             maxfev=3000)
            res = float(np.sum((g2((xs, ys), *p) - vs) ** 2))
            if best is None or res < best[1]:
                best = (p, res)
        except (RuntimeError, ValueError):
            continue
    if best is None:
        return None
    amp_f, fx, fy, sig = (float(t) for t in best[0])
    e_fit, along_fit = slit.decompose(fx, fy)
    across = e_fit
    along = along_fit

    # équilibre gauche / droite : lumière qui déborde de chaque côté de la fente
    hm = slit.width / 2.0 + 0.6
    zone = (np.abs(al - along) <= 3 * sig + 2) & (np.abs(d) <= hm + 4 * sig + 1)
    right = max(float(v[zone & (d > hm)].sum()), 0.0)
    left = max(float(v[zone & (d < -hm)].sum()), 0.0)
    tot = right + left
    if tot > 20 * noise:
        rho = (right - left) / tot
        if abs(rho) < 0.97 and abs(e_fit) < hm + 2 * sig:
            across = _balance_to_offset(rho, sig, hm - 0.5)
    x, y = slit.point(along, across)
    return SlitMeasure(x, y, across, along, flux, abs(across) <= max(slit.width / 2.0, 1.0))


def _balance_to_offset(rho: float, sigma: float, h: float) -> float:
    """Écart de l'étoile (px) d'après le déséquilibre droite/gauche, étoile en cloche."""
    from scipy.special import erfc

    def ratio(e: float) -> float:
        r = 0.5 * erfc((h - e) / (sigma * math.sqrt(2)))
        l_ = 0.5 * erfc((h + e) / (sigma * math.sqrt(2)))
        return (r - l_) / (r + l_ + 1e-300)

    lo, hi = -6 * sigma - h, 6 * sigma + h
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if ratio(mid) < rho:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


# ================================================================ spectre
@dataclass
class Spectrum1D:
    pixels: np.ndarray
    flux: np.ndarray
    trace_y: float
    trace_slope: float
    half_width: float


def find_trace(img: np.ndarray, horizontal: bool = True) -> Optional[Tuple[float, float, float]]:
    """Trace du spectre : ligne centrale, pente, demi-largeur (pixels)."""
    a = img if horizontal else img.T
    a = a.astype(np.float32)
    h, w = a.shape
    med, noise = background(a)
    prof = np.median(a - med, axis=1)
    sm = ndimage.gaussian_filter1d(prof, 1.0)
    y0 = int(np.argmax(sm))
    pnoise = float(np.median(np.abs(prof - np.median(prof)))) * 1.4826 + 1e-3
    if sm[y0] < 5 * pnoise:
        return None
    # pente : centre de la trace sur plusieurs tranches de colonnes
    xs, ys = [], []
    n = 12
    for k in range(n):
        c0, c1 = k * w // n, (k + 1) * w // n
        col = np.median(a[:, c0:c1] - med, axis=1)
        lo, hi = max(0, y0 - 15), min(h, y0 + 16)
        seg = np.clip(col[lo:hi], 0, None)
        if seg.sum() > 3 * pnoise * len(seg):
            ys.append(lo + float((np.arange(len(seg)) * seg).sum() / seg.sum()))
            xs.append((c0 + c1) / 2.0)
    if len(xs) >= 3:
        slope, inter = np.polyfit(xs, ys, 1)
        yc = float(inter + slope * (w - 1) / 2.0)
    else:
        slope, yc = 0.0, float(y0)
    half = sm[y0] / 2
    lo = y0
    while lo > 0 and sm[lo] > half:
        lo -= 1
    hi = y0
    while hi < h - 1 and sm[hi] > half:
        hi += 1
    fwhm = max(hi - lo - 1, 1)
    return yc, float(slope), float(max(2.0, 1.5 * fwhm))


def extract_spectrum(img: np.ndarray, horizontal: bool = True,
                     trace: Optional[Tuple[float, float, float]] = None) -> Optional[Spectrum1D]:
    """Somme des pixels de la trace moins le fond de ciel pris de part et d'autre."""
    a = (img if horizontal else img.T).astype(np.float32)
    h, w = a.shape
    if trace is None:
        trace = find_trace(img, horizontal)
        if trace is None:
            return None
    yc, slope, half = trace
    xs = np.arange(w)
    centers = yc + slope * (xs - (w - 1) / 2.0)
    yy = np.arange(h)[:, None]
    d = yy - centers[None, :]
    obj = np.abs(d) <= half
    sky = (np.abs(d) >= half + 4) & (np.abs(d) <= half + 4 + max(6, 2 * half))
    sky_level = np.array([np.median(a[sky[:, i], i]) if sky[:, i].any() else 0.0 for i in range(w)])
    flux = (np.where(obj, a, 0.0).sum(axis=0) - sky_level * obj.sum(axis=0))
    return Spectrum1D(xs.astype(np.float64), flux.astype(np.float64), yc, slope, half)


def refine_line(pixels: np.ndarray, flux: np.ndarray, x: float, window: int = 6,
                emission: Optional[bool] = None) -> float:
    """Centre précis d'une raie près du pixel cliqué (creux ou pic)."""
    i0 = int(max(0, round(x) - window))
    i1 = int(min(len(flux), round(x) + window + 1))
    seg = flux[i0:i1].astype(np.float64)
    if len(seg) < 3:
        return float(x)
    cont = np.linspace(seg[0], seg[-1], len(seg))
    r = seg - cont
    if emission is None:
        emission = abs(r.max()) > abs(r.min())
    r = r if emission else -r
    r = np.clip(r, 0, None)
    if r.sum() <= 0:
        return float(x)
    return float(i0 + (np.arange(len(r)) * r).sum() / r.sum())


# ================================================================ étalonnage
# Raies utiles (Å, dans l'air)
LINES = {
    "H alpha 6562,8": 6562.79, "H bêta 4861,3": 4861.35, "H gamma 4340,5": 4340.47,
    "H delta 4101,7": 4101.74, "H epsilon 3970,1": 3970.07, "H zêta 3889,1": 3889.05,
    "Na D 5892,9": 5892.94, "Mg b 5172,7": 5172.68, "Ca II K 3933,7": 3933.66, "Ca II H 3968,5": 3968.47,
    "He I 5875,6": 5875.62, "He I 6678,2": 6678.15, "O2 tellurique 6867,2": 6867.19,
    "O2 tellurique 7605": 7605.0,
    "Néon 5852,5": 5852.49, "Néon 5881,9": 5881.90, "Néon 6029,9": 6029.99, "Néon 6074,3": 6074.34,
    "Néon 6143,1": 6143.06, "Néon 6266,5": 6266.50, "Néon 6402,2": 6402.25, "Néon 6506,5": 6506.53,
    "Néon 6598,9": 6598.95, "Néon 6678,3": 6678.28, "Néon 6717,0": 6717.04, "Néon 7032,4": 7032.41,
    "Argon 6965,4": 6965.43, "Argon 7067,2": 7067.22, "Argon 7383,9": 7383.98,
}


@dataclass
class Calibration:
    pairs: List[Tuple[float, float]] = field(default_factory=list)   # (pixel, lambda Å)
    degree: int = 1
    coeffs: Optional[List[float]] = None

    def fit(self) -> Tuple[List[float], float]:
        """Ajuste le polynôme ; renvoie (coefficients, écart moyen en Å)."""
        n = len(self.pairs)
        if n < 2:
            raise ValueError("il faut au moins 2 raies")
        deg = min(self.degree, n - 1)
        px = np.array([p for p, _ in self.pairs])
        wl = np.array([l for _, l in self.pairs])
        c = np.polyfit(px, wl, deg)
        self.coeffs = [float(v) for v in c]
        resid = wl - np.polyval(c, px)
        rms = float(np.sqrt(np.mean(resid ** 2))) if n > deg + 1 else 0.0
        return self.coeffs, rms

    def wavelength(self, px: np.ndarray) -> np.ndarray:
        if not self.coeffs:
            raise ValueError("pas d'étalonnage")
        return np.polyval(self.coeffs, px)

    def dispersion(self, px: float) -> float:
        if not self.coeffs:
            return float("nan")
        return float(np.polyval(np.polyder(self.coeffs), px))


def response_free_normalize(flux: np.ndarray) -> np.ndarray:
    """Normalise le spectre à 1 sur sa médiane (affichage)."""
    m = float(np.median(flux[flux > 0])) if np.any(flux > 0) else 1.0
    return flux / (m if m else 1.0)


def stack_frames(frames: Sequence[np.ndarray], method: str = "median") -> np.ndarray:
    st = np.stack([f.astype(np.float32) for f in frames])
    if method == "moyenne":
        return st.mean(axis=0)
    return np.median(st, axis=0)
