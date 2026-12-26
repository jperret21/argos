"""Raw calibration frames: reading a folder, and the level and noise of its frames. Qt-free.

Shared by ``tools/calibration_report.py`` and the master builder
(:mod:`~argos.core.calibration.master`). Files are only read, never written. The gain and read
noise cards of the header are not used.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from astropy.io import fits

from argos.core.calibration import flats

#: Pixels further than this many sigma from the mean are left out of levels and noise.
CLIP = 5.0
#: A jump is only reported from this size, and this many times the scatter left by the fit
#: (more when few frames are left to judge that scatter, see :func:`fit_levels`).
MIN_JUMP_ADU = 1.0
JUMP_SIGMAS = 8.0
MIN_FRAMES_FOR_JUMP = 4
#: From this many frames the drift is fitted together with the jump.
MIN_FRAMES_FOR_BOTH = 6
MIN_TEMPERATURE_RANGE_C = 0.5
#: Smallest side of a frame, in pixels.
MIN_SIDE = 64

_KINDS = {"bias": "bias", "dark": "dark", "flat": "flat", "light": "light"}
_FOLDERS = {"biases": "bias", "bias": "bias", "darks": "dark", "dark": "dark"}
_FOLDERS |= {"flats": "flat", "flat": "flat"}

Quantity = dict[str, Any]


def quantity(value: float, uncertainty: float, unit: str, frames: int, note: str = "") -> Quantity:
    out: Quantity = {
        "value": float(value),
        "uncertainty": float(uncertainty),
        "unit": unit,
        "frames": int(frames),
    }
    return out | ({"note": note} if note else {})


def not_measured(reason: str) -> Quantity:
    return {"not_measured": reason}


# ---------------------------------------------------------------------------
# Reading the folder
# ---------------------------------------------------------------------------


@dataclass
class Frame:
    path: Path
    name: str
    kind: str
    exposure_s: float
    gain: int
    shape: tuple[int, int]
    bayer: str
    filter: str
    telescope: str
    #: Camera, binning, offset and readout mode: frames that differ are never compared.
    mode: tuple[str, ...]
    temperature_c: float | None
    when: datetime | None
    cover: str
    #: Clipped mean of the whole frame and its uncertainty, set by :func:`measure_levels`.
    level: float = math.nan
    level_err: float = math.nan
    cells: np.ndarray | None = field(default=None, repr=False)
    focus_step: float | None = None


class Skip(Exception):
    """This file is not a raw calibration frame that can be used."""


class Unreadable(Skip):
    """This file is broken: nothing can be told from it."""


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _kind(header: fits.Header, relative: Path) -> tuple[str, str | None]:
    """The kind of frame, and the folder's own word when it says something else."""
    word = str(header.get("IMAGETYP", "")).lower()
    said = next((k for text, k in _KINDS.items() if text in word), None)
    folder = next(
        (_FOLDERS[p.lower()] for p in relative.parts[-2::-1] if p.lower() in _FOLDERS), None
    )
    if said is None and folder is None:
        raise Skip("neither IMAGETYP nor the folder name says what it is")
    return said or str(folder), folder if said and folder and folder != said else None


def _cover(relative: Path) -> str:
    text = str(relative).lower()
    return "uncovered" if "uncovered" in text else "covered" if "covered" in text else ""


def read_frame(path: Path, root: Path) -> tuple[Frame, str | None]:
    relative = path.relative_to(root)
    try:
        header = fits.getheader(path)
    except Exception as exc:  # any broken file, whatever astropy says of it
        raise Unreadable(f"cannot be read ({type(exc).__name__})") from exc
    kind, other = _kind(header, relative)
    if kind == "light":
        raise Skip("light frame")
    if header.get("NAXIS") != 2:
        raise Skip("not a single raw plane")
    if str(header.get("CALSTAT", "")).strip():
        raise Skip("already calibrated (CALSTAT card)")
    if header.get("BITPIX") != 16 or header.get("BZERO") != 32768 or header.get("BSCALE", 1) != 1:
        raise Skip("not raw 16-bit data")
    shape = (int(header["NAXIS2"]), int(header["NAXIS1"]))
    if min(shape) < MIN_SIDE:
        raise Skip("frame too small")
    # ARGOS writes both in the file name too: Calib_dark_bias_e000010ms_g080_00001.fit
    exposure = _number(header.get("EXPTIME", header.get("EXPOSURE")))
    found = re.search(r"_e(\d+)ms", path.name)
    if exposure is None and found:
        exposure = int(found[1]) / 1000.0
    gain = _number(header.get("GAIN"))
    found = re.search(r"_g(\d+)", path.name)
    if gain is None and found:
        gain = float(found[1])
    if exposure is None or gain is None:
        raise Skip("no exposure time" if exposure is None else "no gain setting")
    when = None
    try:
        when = datetime.fromisoformat(str(header["DATE-OBS"]).replace("Z", "")[:26])
    except (KeyError, ValueError):
        pass
    frame = Frame(
        path=path,
        name=str(relative),
        kind=kind,
        exposure_s=exposure,
        gain=int(gain),
        shape=shape,
        bayer=str(header.get("BAYERPAT", "")).strip().upper(),
        filter=str(header.get("FILTER", "")).strip(),
        telescope=str(header.get("TELESCOP", "")).strip(),
        mode=tuple(
            str(header.get(k, "")).strip() for k in ("INSTRUME", "XBINNING", "OFFSET", "READOUTM")
        ),
        temperature_c=_number(header.get("CCD-TEMP")),
        when=when,
        cover=_cover(relative),
        focus_step=_number(header.get("FOCUSPOS")),
    )
    return frame, other


def load(frame: Frame) -> np.ndarray:
    return np.asarray(fits.getdata(frame.path)).astype(np.uint16, copy=False)


def fits_files(root: Path) -> list[Path]:
    """The FITS files under *root*, by name; hidden files and links are left out."""
    paths = (p for p in root.rglob("*") if p.suffix.lower() in (".fit", ".fits", ".fts"))
    return sorted(p for p in paths if not p.name.startswith(".") and not p.is_symlink())


def in_order(frames: Iterable[Frame]) -> list[Frame]:
    """The frames in the order they were taken; those without a date come last."""
    return sorted(frames, key=lambda f: (f.when is None, f.when or datetime.min, f.name))


def scan(root: Path) -> tuple[list[Frame], list[dict[str, str]], list[str]]:
    """Usable frames in the order they were taken, the files left out, and the warnings."""
    frames: list[Frame] = []
    skipped: list[dict[str, str]] = []
    warnings: list[str] = []
    for path in fits_files(root):
        try:
            frame, other = read_frame(path, root)
        except Skip as exc:
            skipped.append({"file": str(path.relative_to(root)), "reason": str(exc)})
            continue
        if other:
            warnings.append(f"{frame.name}: header says {frame.kind}, folder says {other}")
        frames.append(frame)
    return in_order(frames), skipped, warnings


def read_sets(root: Path, warnings: list[str]) -> dict[str, Any]:
    path = root / "calibration.json"
    if not path.exists():
        warnings.append("no calibration.json: settings come from the headers and folder names")
        return {}
    try:
        sets = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(sets, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as exc:
        warnings.append(f"calibration.json cannot be read ({type(exc).__name__})")
        return {}
    for kind, row in sets.items():
        if isinstance(row, dict) and row.get("state") != "done":
            problem = row.get("problem") or "no reason given"
            warnings.append(f"calibration.json: {kind} {row.get('state')} ({problem})")
    return sets


# ---------------------------------------------------------------------------
# One frame, one pair
# ---------------------------------------------------------------------------


def clipped(histogram: np.ndarray, first: int = 0) -> tuple[float, float, int]:
    """Mean, standard deviation and number of the values within ``CLIP`` sigma.

    *histogram* counts whole values from *first* on. It starts from the 5-95 % range, so a
    few saturated pixels do not open the window.
    """
    values = np.arange(first, first + histogram.size, dtype=float)
    cumulative = np.cumsum(histogram)
    total = int(cumulative[-1])
    low, high = (values[np.searchsorted(cumulative, q * total)] for q in (0.05, 0.95))
    mean, sigma = (low + high) / 2.0, max((high - low) / 3.29, 1.0)
    # An ADC step wider than the noise makes low == high: look at one step on each side.
    used = values[histogram > 0]
    if low == high and used.size > 1:
        sigma = max(sigma, float(np.diff(used).min()))
    n = 0
    for _ in range(50):
        keep = (np.abs(values - mean) <= CLIP * sigma) & (histogram > 0)
        n_new = int(histogram[keep].sum())
        mean = float((values[keep] * histogram[keep]).sum() / n_new)
        sigma = float(np.sqrt((histogram[keep] * (values[keep] - mean) ** 2).sum() / n_new))
        if n_new == n or sigma == 0:
            n = n_new
            break
        n = n_new
    return mean, sigma, n


def _cell_means(raw: np.ndarray, low: float, high: float) -> np.ndarray:
    rows, columns = (np.linspace(0, n, flats.CELLS + 1).astype(int)[:-1] for n in raw.shape)
    keep = (raw >= low) & (raw <= high)

    def total(a: np.ndarray) -> np.ndarray:
        return np.add.reduceat(np.add.reduceat(a, rows, axis=0, dtype=float), columns, axis=1)

    return total(np.where(keep, raw, 0)) / np.maximum(total(keep), 1)


def measure_levels(frames: Iterable[Frame]) -> int:
    """Whole-frame level of each frame, in place. Returns the ADU step of the pixel values:
    that of 99 % of them, since the pixels a Seestar repairs hold the mean of four others.

    The noise of a sensor line is shared by its pixels, so the uncertainty comes from the
    scatter of the line means. It includes the fixed pattern: an upper limit.
    """
    every = np.zeros(65_536, dtype=np.int64)
    for frame in frames:
        raw = load(frame)
        histogram = np.bincount(raw.ravel(), minlength=65_536)
        every += histogram
        frame.level, sigma, _ = clipped(histogram)
        low, high = frame.level - CLIP * sigma, frame.level + CLIP * sigma
        inside = np.clip(raw, low, high)
        lines = (inside.mean(axis=a, dtype=float) for a in (0, 1))
        frame.level_err = max(float(m.std(ddof=1) / math.sqrt(m.size)) for m in lines)
        if frame.cover:
            frame.cells = _cell_means(raw, low, high) - frame.level
    steps = (256, 128, 64, 32, 16, 8, 4, 2)
    return next((s for s in steps if every[::s].sum() >= 0.99 * every.sum()), 1)


def pair_noise(a: np.ndarray, b: np.ndarray) -> tuple[float, float, int]:
    """Noise of one frame from two: ``(within 5 sigma, every pixel, pixels)`` in ADU."""
    difference = a.astype(np.int32) - b.astype(np.int32)
    _, sigma, n = clipped(np.bincount(difference.ravel() + 65_535, minlength=131_071), -65_535)
    return sigma / math.sqrt(2.0), float(difference.std(dtype=float)) / math.sqrt(2.0), n


def spread(values: list[float]) -> float:
    """Uncertainty of a mean from its scatter (0 for one value)."""
    return float(np.std(values, ddof=1) / math.sqrt(len(values))) if len(values) > 1 else 0.0


# ---------------------------------------------------------------------------
# The level of a group: two levels and drift
# ---------------------------------------------------------------------------


@dataclass
class Levels:
    """The level of a group of frames at its mean temperature."""

    n: int
    #: Mean level without a jump; with one, the lower and the upper level.
    low: float
    high: float
    err: float
    #: ``None``: too few frames to tell.
    jump: bool | None
    jump_err: float = 0.0
    states: tuple[int, ...] = ()
    drift: Quantity = field(default_factory=dict)

    @property
    def value(self) -> float:
        return (self.low + self.high) / 2.0

    @property
    def uncertainty(self) -> float:
        """With a jump, one frame may be at either level: half of the jump."""
        return max(self.err, (self.high - self.low) / 2.0)


def _split(y: np.ndarray, x: np.ndarray | None) -> np.ndarray:
    """The two groups (0 and 1) that leave the least scatter, with a common slope on *x*."""
    slopes = np.zeros(1)
    if x is not None:
        i, j = np.triu_indices(y.size, 1)
        apart = np.abs(x[i] - x[j]) > 1e-3 * np.ptp(x)
        slopes = np.append(0.0, (y[i] - y[j])[apart] / (x[i] - x[j])[apart])
        slopes = slopes[:: max(1, slopes.size // 5000)]
    left = y - (slopes[:, None] * (x if x is not None else 0.0))
    left = left - left.mean(axis=1, keepdims=True)
    order = np.argsort(left, axis=1)
    ranked = np.take_along_axis(left, order, axis=1)
    k = np.arange(1, y.size)
    # Between-group variance; what is left inside the groups is the total less this.
    below = np.cumsum(ranked, axis=1)[:, :-1]
    inside = (ranked**2).sum(axis=1)[:, None] - below**2 / k - below**2 / (y.size - k)
    s, cut = np.unravel_index(int(np.argmin(inside)), inside.shape)
    states = np.zeros(y.size)
    states[order[s, cut + 1 :]] = 1.0
    return states


def _least_squares(
    columns: list[np.ndarray], y: np.ndarray
) -> tuple[np.ndarray, np.ndarray, float]:
    """Coefficients, their uncertainties and the scatter left."""
    design = np.column_stack(columns)
    best, *_ = np.linalg.lstsq(design, y, rcond=None)
    left = y - design @ best
    sigma = math.sqrt(float(left @ left) / max(1, y.size - design.shape[1]))
    return best, sigma * np.sqrt(np.diag(np.linalg.pinv(design.T @ design))), sigma


def fit_levels(frames: list[Frame]) -> Levels:
    y = np.array([f.level for f in frames])
    n = y.size
    floor = float(np.median([f.level_err for f in frames]))
    temperatures = [f.temperature_c for f in frames]
    known = all(t is not None for t in temperatures)
    x, warmth = None, np.zeros(n)
    if known and np.ptp(temperatures) > 0:
        warmth = np.array(temperatures, dtype=float)
        x = warmth - warmth.mean()
    ones = np.ones(n)

    result = None
    if n >= MIN_FRAMES_FOR_JUMP:
        both = x if n >= MIN_FRAMES_FOR_BOTH else None
        states = _split(y, both)
        columns = [ones, states] + ([both] if both is not None else [])
        best, errors, sigma = _least_squares(columns, y)
        # With few frames the best split of plain noise looks like a jump: ask for more.
        sigmas = JUMP_SIGMAS * (1.0 + 12.0 / (n - len(columns)) ** 2)
        if best[1] >= max(MIN_JUMP_ADU, sigmas * max(sigma, floor)):
            result = Levels(
                n=n,
                low=float(best[0]),
                high=float(best[0] + best[1]),
                err=max(float(errors[0]), floor / math.sqrt(n)),
                jump=True,
                jump_err=max(float(errors[1]), floor / math.sqrt(n)),
                states=tuple(int(s) for s in states),
            )
            slope = (best[2], errors[2]) if both is not None else None
    if result is None:
        mean = float(y.mean())
        err = max(spread(list(y)), floor / math.sqrt(n))
        # Few frames that disagree: a jump is neither shown nor excluded.
        unsure = n < MIN_FRAMES_FOR_JUMP
        if n < MIN_FRAMES_FOR_BOTH and np.ptp(y) >= MIN_JUMP_ADU:
            unsure, err = True, max(err, float(np.ptp(y)) / 2.0)
        result = Levels(n, mean, mean, err, None if unsure else False)
        slope = None
        if x is not None and not unsure:
            best, errors, _ = _least_squares([ones, x], y)
            slope = (best[1], errors[1])

    if not known:
        result.drift = not_measured("a frame has no sensor temperature")
    elif np.ptp(temperatures) < MIN_TEMPERATURE_RANGE_C:
        result.drift = not_measured(
            f"temperature changed by {np.ptp(temperatures):.2f} degC only "
            f"(needs {MIN_TEMPERATURE_RANGE_C})"
        )
    elif slope is None:
        result.drift = not_measured("too few frames to tell a drift from a jump")
    else:
        note = f"{warmth.min():.2f} to {warmth.max():.2f} degC"
        if all(f.when for f in frames):
            seconds = [(f.when - frames[0].when).total_seconds() for f in frames]
            if np.ptp(seconds) > 0 and abs(np.corrcoef(seconds, warmth)[0, 1]) > 0.9:
                note += "; temperature followed time, so either may be the cause"
        result.drift = quantity(slope[0], slope[1], "ADU/degC", n, note)
    return result


# ---------------------------------------------------------------------------
# The panel of the flats
# ---------------------------------------------------------------------------


def panel_turn(
    frames: list[Frame], turn_after: int | None, sets: dict[str, Any]
) -> tuple[int, str] | str:
    """How many flats came before the panel was turned and who says so, or why unknown."""
    if len({f.filter for f in frames}) > 1:
        return "flats of more than one filter"
    if any(f.when is None for f in frames):
        return "a flat has no DATE-OBS: their order is unknown"
    if turn_after is not None:
        if not 0 < turn_after < len(frames):
            return f"{turn_after} flats before the turn does not cut {len(frames)} in two"
        return turn_after, "given"
    row = sets.get("flats")
    if not isinstance(row, dict):
        return "nothing says when the panel was turned (no calibration.json, no number given)"
    done, wanted = row.get("frames"), row.get("frames_wanted")
    if done != wanted or done != len(frames) or len(frames) % 2:
        return (
            f"calibration.json counts {done} flats of {wanted} and {len(frames)} are here: "
            "the turn of the panel cannot be placed"
        )
    return len(frames) // 2, "calibration.json, complete set"
