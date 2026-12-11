"""Enregistrement des images (FITS) et des spectres (.dat + FITS 1D lisibles par ISIS, VisualSpec...)."""
from __future__ import annotations

import os
import re
import time
from typing import Dict, Optional

import numpy as np


def safe_name(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s.strip())
    return s.strip("_") or "objet"


def night_folder(base: str) -> str:
    """Dossier de la nuit : la date change à midi, pas à minuit."""
    t = time.time() - 12 * 3600
    d = os.path.join(os.path.expanduser(base), time.strftime("%Y-%m-%d", time.localtime(t)))
    os.makedirs(d, exist_ok=True)
    return d


def save_fits(path: str, data: np.ndarray, header: Dict[str, object]) -> str:
    from astropy.io import fits
    arr = data
    if np.issubdtype(arr.dtype, np.floating) and arr.min() >= 0 and arr.max() <= 65535 \
            and np.allclose(arr, np.round(arr)):
        arr = arr.astype(np.uint16)
    hdu = fits.PrimaryHDU(arr)
    for k, v in header.items():
        if v is None:
            continue
        key = k[:8].upper()
        try:
            hdu.header[key] = v
        except (ValueError, KeyError):
            pass
    hdu.writeto(path, overwrite=True)
    return path


def save_spectrum(base_path: str, pixels: np.ndarray, flux: np.ndarray,
                  coeffs: Optional[list], meta: Dict[str, object]) -> list:
    """Écrit base.dat (2 colonnes) et base.fits (1D, pas constant si étalonné)."""
    from astropy.io import fits
    written = []
    if coeffs:
        wl = np.polyval(coeffs, pixels)
        order = np.argsort(wl)
        wl, fl = wl[order], flux[order]
        step = float(np.median(np.diff(wl)))
        grid = np.arange(wl[0], wl[-1], step)
        fgrid = np.interp(grid, wl, fl)
        with open(base_path + ".dat", "w") as f:
            for a, b in zip(grid, fgrid):
                f.write(f"{a:.3f}\t{b:.6g}\n")
        hdu = fits.PrimaryHDU(fgrid.astype(np.float32))
        hdu.header["CRVAL1"] = float(grid[0])
        hdu.header["CDELT1"] = step
        hdu.header["CRPIX1"] = 1.0
        hdu.header["CTYPE1"] = "Wavelength"
        hdu.header["CUNIT1"] = "Angstrom"
    else:
        with open(base_path + ".dat", "w") as f:
            for a, b in zip(pixels, flux):
                f.write(f"{a:.1f}\t{b:.6g}\n")
        hdu = fits.PrimaryHDU(flux.astype(np.float32))
        hdu.header["CRVAL1"] = float(pixels[0])
        hdu.header["CDELT1"] = 1.0
        hdu.header["CRPIX1"] = 1.0
        hdu.header["CTYPE1"] = "Pixel"
    for k, v in meta.items():
        if v is not None:
            try:
                hdu.header[k[:8].upper()] = v
            except (ValueError, KeyError):
                pass
    hdu.writeto(base_path + ".fits", overwrite=True)
    written += [base_path + ".dat", base_path + ".fits"]
    return written


def load_fits_image(path: str) -> tuple[np.ndarray, dict]:
    from astropy.io import fits
    with fits.open(path, memmap=False) as hdul:
        hdu = next((h for h in hdul if getattr(h, "data", None) is not None), hdul[0])
        data = np.asarray(hdu.data, dtype=np.float32)
        hdr = {k: hdu.header[k] for k in hdu.header if k}
    if data.ndim == 3:
        data = data.mean(axis=0)
    return data, hdr
