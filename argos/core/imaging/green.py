"""The canonical green plane — one definition for the whole science stack.

See ``notes/photometry_plan.md`` §1.4. Star detection, FWHM/HFD, ``measure_star_at``
and the plate-solver all measure on the **green half-res plane**. Historically two
slightly different greens were used (``metrics`` sampled G1 only, the solver used
``debayer.extract_plane(VIEW_G)`` = (G1+G2)/2). They shared the same pixel grid but
not the same values. This module is the single source of truth so they can never
drift again.

Definition: the per-tile average of the two GRBG green samples, **(G1+G2)/2**, on
the **G1 grid** (top-left green of each 2×2 tile), shape ``(H//2, W//2)``, float32.

Why averaged (not G1 only): ≈√2 better SNR for the detector and the solver — the
difference between a short live sub solving or not. The two greens are sampled one
pixel apart on the diagonal, so the averaged plane is the G1 grid broadened by
≤0.5 green px (≈1 raw px ≈ 3.7″) — an accepted, documented systematic.

``debayer.extract_plane(VIEW_G)`` is the uint16 sibling of :func:`green_plane`
(same grid, integer floor instead of float round); it is what the display "G"
channel and the solver's FITS use. Keep the two in lock-step.
"""

from __future__ import annotations

import numpy as np

GRBG_BAYER = "GRBG"


def green_shape(raw: np.ndarray) -> tuple[int, int]:
    """Return the green plane's ``(h, w)`` = ``(H//2, W//2)``."""
    return raw.shape[0] // 2, raw.shape[1] // 2


def green_plane(raw: np.ndarray) -> np.ndarray:
    """Return the ``(G1+G2)/2`` green plane as float32, shape ``(H//2, W//2)``.

    GRBG tile: ``G1 = raw[0::2, 0::2]``, ``G2 = raw[1::2, 1::2]``. Odd dimensions
    are cropped by one row/column so the two greens line up (same convention as
    :func:`argos.core.imaging.debayer.split_cfa`).
    """
    h = raw.shape[0] - (raw.shape[0] % 2)
    w = raw.shape[1] - (raw.shape[1] % 2)
    a = raw[:h, :w]
    g1 = a[0::2, 0::2].astype(np.float32)
    g2 = a[1::2, 1::2].astype(np.float32)
    return (g1 + g2) * 0.5


def on_green_diagonal(
    raw: np.ndarray, bayer: object, x_offset: object = 0, y_offset: object = 0
) -> tuple[np.ndarray, str | None]:
    """A saved frame and its Bayer pattern, laid out so :func:`green_plane` reads green.

    :func:`green_plane` averages the main diagonal of each tile: green for GRBG and
    GBRG, red and blue for RGGB and BGGR. Those two lose their first column, which
    makes them GRBG and GBRG with every pixel value untouched. A frame without a
    known pattern (mono, or no ``BAYERPAT``) is returned as it is.
    """
    pattern = str(bayer or "").strip().upper()
    if sorted(pattern) != ["B", "G", "G", "R"]:
        return raw, pattern or None
    if _odd(y_offset):
        pattern = pattern[2:] + pattern[:2]
    if _odd(x_offset):
        pattern = pattern[1] + pattern[0] + pattern[3] + pattern[2]
    if pattern[0] == "G":
        return raw, pattern
    return raw[:, 1:], pattern[1] + pattern[0] + pattern[3] + pattern[2]


def _odd(offset: object) -> bool:
    try:
        return int(float(offset or 0)) % 2 == 1  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
