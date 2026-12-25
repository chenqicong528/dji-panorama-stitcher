"""sRGB <-> linear-light transfer helpers (LUT based, fast and banding-free).

Both functions work on the familiar 0..255 numeric scale: ``srgb_to_linear``
maps 255 -> 255 (white stays 255 in linear units).  This makes it trivial to
compute multiplicative exposure gains in true linear radiance while blending
in perceptual sRGB space afterwards.
"""
from __future__ import annotations

import numpy as np

_N = 8192
_T = np.arange(_N + 1, dtype=np.float64) / _N  # sRGB in [0, 1]
_LIN = np.where(_T <= 0.04045, _T / 12.92, ((_T + 0.055) / 1.055) ** 2.4)
LUT_S2L = (_LIN * 255.0).astype(np.float32)

_Y = np.arange(_N + 1, dtype=np.float64) / _N  # linear in [0, 1]
_SRGB = np.where(_Y <= 0.0031308, _Y * 12.92, 1.055 * (_Y ** (1.0 / 2.4)) - 0.055)
LUT_L2S = (_SRGB * 255.0).astype(np.float32)


_T8 = np.arange(256, dtype=np.float64) / 255.0
_LUT8_S2L = (np.where(_T8 <= 0.04045, _T8 / 12.92, ((_T8 + 0.055) / 1.055) ** 2.4) * 255.0).astype(np.float32)


def srgb_to_linear(arr: np.ndarray) -> np.ndarray:
    """sRGB float/uint8 on 0..255 -> linear float32 on 0..255."""
    if arr.dtype == np.uint8:
        return _LUT8_S2L[arr]  # direct 256-entry lookup, zero float temporaries
    idx = np.clip(np.rint(np.clip(np.nan_to_num(arr, nan=0.0), 0.0, 255.0) * (_N / 255.0)), 0, _N).astype(np.int32)
    return LUT_S2L[idx]


def linear_to_srgb(lin: np.ndarray) -> np.ndarray:
    """Linear float on 0..255 -> sRGB float32 on 0..255 (clipped)."""
    l = np.clip(np.nan_to_num(lin, nan=0.0, posinf=255.0, neginf=0.0), 0.0, 255.0)
    idx = np.clip(np.round(l * (_N / 255.0)), 0, _N).astype(np.int32)
    return LUT_L2S[idx]


_LUT8_L2S_F = np.array([
    (lambda v: (v * 12.92 if v <= 0.0031308 else 1.055 * (v ** (1.0 / 2.4)) - 0.055) * 255.0)(i / 255.0)
    for i in range(256)
], dtype=np.float32)


def linear_to_srgb_inplace(lin: np.ndarray) -> np.ndarray:
    """Convert linear float32 (0..255) to sRGB float32 using the 8193-entry precise LUT.

    Computes the LUT index in place in ``lin`` to avoid an extra float32 array, then
    gathers from ``LUT_L2S`` (14-bit input precision). Unlike a 256-entry linear LUT
    (which rounds linear radiance to 1/255 steps and creates 2-4 level sRGB banding
    steps in midtones/skies), this is smooth and matches ``linear_to_srgb`` exactly.
    """
    np.clip(lin, 0.0, 255.0, out=lin)
    lin *= (_N / 255.0)
    np.rint(lin, out=lin)
    return LUT_L2S[lin.astype(np.int32)]
