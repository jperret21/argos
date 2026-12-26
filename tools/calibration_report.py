#!/usr/bin/env python3
"""Measure a folder of calibration frames: pedestal, read noise, gain, darks and flats.

    python tools/calibration_report.py <folder> --out <dir> [--turn-after N]

Reads every raw FITS frame under *folder* (never written to) and writes
``calibration_report.json`` and ``calibration_report.txt`` in *dir*. Each number has its
uncertainty (1 sigma) and the number of frames behind it. What the frames cannot tell is
"not measured", with the reason. The gain and read noise cards of the header are not used.

How the numbers are made:

- **Means, not medians.** Pixel values step by 16 ADU on a Seestar, so a median can only be
  1072 or 1088. The mean of millions of noisy pixels has no such limit. Pixels further than
  5 sigma (hot pixels, cosmic rays) are left out.
- **Noise from pairs.** The variance of the difference of two frames, over two. The fixed
  pattern cancels, and the mean difference is removed first: a whole-frame jump between the
  two frames never counts as noise. The ADC step is part of the noise, as it is in a
  photometry frame.
- **Two levels.** The mean of a whole S30 Pro frame is one of two values about 6.5 ADU apart.
  The jump is fitted together with a drift against temperature.
- **Gain** by photon transfer, colour by colour, from pairs of flats of one exposure.
- **Panel angles.** ARGOS takes half of the flats, asks to turn the panel, then takes the
  other half. A set that ``calibration.json`` calls complete is cut in two; for another
  folder, ``--turn-after N`` says how many flats came before the turn.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from astropy.io import fits

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from argos.core.calibration import flats  # noqa: E402
from argos.core.hardware import detect  # noqa: E402

SCHEMA = 1
#: Pixels further than this many sigma from the mean are left out of levels and noise.
CLIP = 5.0
#: The jump seen on the S30 Pro (2026-12-26), and how close a measured one must be.
KNOWN_JUMP_ADU = 6.5
KNOWN_JUMP_TOLERANCE_ADU = 0.5
#: A jump is only reported from this size, and this many times the scatter left by the fit
#: (more when few frames are left to judge that scatter, see :func:`fit_levels`).
MIN_JUMP_ADU = 1.0
JUMP_SIGMAS = 8.0
MIN_FRAMES_FOR_JUMP = 4
#: From this many frames the drift is fitted together with the jump.
MIN_FRAMES_FOR_BOTH = 6
MIN_TEMPERATURE_RANGE_C = 0.5
#: A flat gives the gain when its shot variance is this many times the read variance.
MIN_SHOT_OVER_READ = 10.0
#: Side of the squares the photon transfer is measured in, in pixels of one colour.
GAIN_CELL = 32
#: The two panel angles must agree within this, once a plane is removed (design 03, 3.4).
PANEL_LIMIT_MMAG = 3.0
MMAG_PER_PCT = 25.0 / math.log(10.0)
BOOTSTRAPS = 200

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


class Skip(Exception):
    """This file is not a raw calibration frame that can be used."""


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
        raise Skip(f"cannot be read ({type(exc).__name__})") from exc
    kind, other = _kind(header, relative)
    if kind == "light":
        raise Skip("light frame")
    if header.get("NAXIS") != 2:
        raise Skip("not a single raw plane")
    if header.get("BITPIX") != 16 or header.get("BZERO") != 32768 or header.get("BSCALE", 1) != 1:
        raise Skip("not raw 16-bit data")
    shape = (int(header["NAXIS2"]), int(header["NAXIS1"]))
    if min(shape) < 2 * GAIN_CELL:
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
    )
    return frame, other


def load(frame: Frame) -> np.ndarray:
    return np.asarray(fits.getdata(frame.path)).astype(np.uint16, copy=False)


def scan(root: Path) -> tuple[list[Frame], list[dict[str, str]], list[str]]:
    """Usable frames in the order they were taken, the files left out, and the warnings."""
    frames: list[Frame] = []
    skipped: list[dict[str, str]] = []
    warnings: list[str] = []
    paths = (p for p in root.rglob("*") if p.suffix.lower() in (".fit", ".fits", ".fts"))
    for path in sorted(paths):
        if path.name.startswith(".") or path.is_symlink():
            continue
        try:
            frame, other = read_frame(path, root)
        except Skip as exc:
            skipped.append({"file": str(path.relative_to(root)), "reason": str(exc)})
            continue
        if other:
            warnings.append(f"{frame.name}: header says {frame.kind}, folder says {other}")
        frames.append(frame)
    frames.sort(key=lambda f: (f.when is None, f.when or datetime.min, f.name))
    return frames, skipped, warnings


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


def _spread(values: list[float]) -> float:
    """Uncertainty of a mean from its scatter (0 for one value)."""
    return float(np.std(values, ddof=1) / math.sqrt(len(values))) if len(values) > 1 else 0.0


def group_noise(frames: list[Frame]) -> dict[str, Quantity]:
    """Noise of one raw pixel, from separate pairs of frames taken one after the other."""
    pairs = list(zip(frames[::2], frames[1::2]))
    if not pairs:
        missing = not_measured("needs at least 2 frames of the same settings")
        return {"noise": missing, "noise_all_pixels": missing}
    values = [pair_noise(load(a), load(b)) for a, b in pairs]
    out = {}
    for i, key in enumerate(("noise", "noise_all_pixels")):
        each = [v[i] for v in values]
        mean = float(np.mean(each))
        counting = mean / math.sqrt(2.0 * sum(v[2] for v in values))
        note = "one pair: counting error only" if len(pairs) == 1 else ""
        out[key] = quantity(mean, max(_spread(each), counting), "ADU", 2 * len(pairs), note)
    return out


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
        err = max(_spread(list(y)), floor / math.sqrt(n))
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


def describe_jump(levels: Levels, s30_pro: bool) -> Quantity:
    if levels.jump is None:
        return not_measured(f"{levels.n} frames cannot show or exclude it")
    if not levels.jump:
        return {"seen": False, "frames": levels.n}
    size = levels.high - levels.low
    upper = sum(levels.states)
    if min(upper, levels.n - upper) == 1:
        note = "a single frame stands apart"
    else:
        note = "two-level jump"
    if s30_pro and abs(size - KNOWN_JUMP_ADU) <= KNOWN_JUMP_TOLERANCE_ADU:
        note += f", the size of the known S30 Pro one ({KNOWN_JUMP_ADU} ADU)"
    out = {"seen": True} | quantity(size, levels.jump_err, "ADU", levels.n, note)
    out["frames_upper"], out["frames_lower"] = upper, levels.n - upper
    out["upper_adu"], out["lower_adu"] = levels.high, levels.low
    return out


def difference(a: Levels, b: Levels) -> Quantity:
    """Level of *a* less level of *b*, the same state of the jump compared when possible."""
    n = a.n + b.n
    err = math.hypot(a.err, b.err)
    if a.jump and b.jump:
        high, low = a.high - b.high, a.low - b.low
        note = "upper level against upper, lower against lower"
        return quantity((high + low) / 2, max(err, abs(high - low) / 2), "ADU", n, note)
    if a.jump or b.jump:
        note = "only one of the two groups shows the jump: half of it is in the uncertainty"
        err = math.hypot(a.uncertainty, b.uncertainty)
        return quantity(a.value - b.value, err, "ADU", n, note)
    note = "a jump between the two groups cannot be told from a real difference"
    return quantity(a.value - b.value, err, "ADU", n, note)


# ---------------------------------------------------------------------------
# Flats
# ---------------------------------------------------------------------------


def _squares(plane: np.ndarray) -> np.ndarray:
    k = GAIN_CELL
    rows, columns = plane.shape[0] // k, plane.shape[1] // k
    cut = plane[: rows * k, : columns * k].astype(np.float32)
    return cut.reshape(rows, k, columns, k).swapaxes(1, 2).reshape(rows * columns, k * k)


def pair_gain(
    a: np.ndarray, b: np.ndarray, pedestal: float, read_adu: float
) -> tuple[float, float]:
    """Photon transfer on one colour of two flats: ``(e-/ADU, shot over read variance)``.

    In each square, *b* is scaled to the light of *a*, so neither a change of light nor the
    pattern of the pixels counts as noise. ``var = S(1 + r)/g + read²(1 + r²)``.
    """
    a, b = _squares(a) - np.float32(pedestal), _squares(b) - np.float32(pedestal)
    signal, other = a.mean(axis=1), b.mean(axis=1)
    if min(signal.min(), other.min()) <= 0:
        return math.nan, 0.0
    ratio = signal / other
    left = a - ratio[:, None] * b
    variance = left.var(axis=1, ddof=2)
    keep = np.abs(left) <= CLIP * np.sqrt(variance)[:, None]
    count = keep.sum(axis=1)
    mean = (left * keep).sum(axis=1) / count
    variance = (((left - mean[:, None]) ** 2) * keep).sum(axis=1) / (count - 2)
    read = read_adu**2 * float((1.0 + ratio.astype(float) ** 2).mean())
    shot = float(variance.mean(dtype=float)) - read
    if shot <= 0:
        return math.nan, 0.0
    light = float((signal.astype(float) * (1.0 + ratio)).mean())
    return light / shot, shot / read if read > 0 else math.inf


def _colour_planes(raw: np.ndarray, bayer: str) -> dict[str, np.ndarray]:
    if sorted(bayer) != ["B", "G", "G", "R"]:
        return {"L": raw}
    names = [c if c != "G" else f"G{1 + bayer[:i].count('G')}" for i, c in enumerate(bayer)]
    h, w = raw.shape[0] // 2 * 2, raw.shape[1] // 2 * 2
    return {name: raw[i // 2 : h : 2, i % 2 : w : 2] for i, name in enumerate(names)}


def measure_gain(
    frames: list[Frame], pedestal: Quantity, read: Quantity, linearity: float | None
) -> tuple[Quantity, dict[str, Quantity]]:
    """The gain in e-/ADU, and the same for each colour."""
    if not frames:
        return not_measured("no flats in this folder"), {}
    for what, q in (("pedestal", pedestal), ("read noise", read)):
        if "not_measured" in q:
            return not_measured(f"the {what} is not measured at this gain"), {}
    if linearity is None:
        return not_measured("telescope not recognised: its linearity limit is unknown"), {}
    alike: dict[Any, list[Frame]] = defaultdict(list)
    for frame in frames:
        alike[(frame.filter, frame.exposure_s)].append(frame)
    pairs = [p for g in alike.values() for p in zip(g[::2], g[1::2])]
    if not pairs:
        return not_measured("needs 2 flats of the same exposure and filter"), {}
    found: dict[str, list[float]] = defaultdict(list)
    signals: list[float] = []
    per_pair: list[float] = []
    refused: set[str] = set()
    for first, second in pairs:
        a, b = (_colour_planes(load(f), first.bayer) for f in (first, second))
        values = []
        for colour in a:
            if max(np.percentile(p[colour], 99.9) for p in (a, b)) > linearity:
                refused.add("above the linearity limit")
                continue
            value, over = pair_gain(a[colour], b[colour], pedestal["value"], read["value"])
            if not math.isfinite(value) or over < MIN_SHOT_OVER_READ:
                refused.add("too dark: read noise is not negligible")
                continue
            found[colour].append(value)
            values.append(value)
            signals.append(float(a[colour].mean()) - pedestal["value"])
        if values:
            per_pair.append(float(np.mean(values)))
    if not found:
        return not_measured("no flat at a suitable level: " + "; ".join(sorted(refused))), {}
    pixels = frames[0].shape[0] * frames[0].shape[1] / (4 if len(a) == 4 else 1)

    def with_error(values: list[float], extra: float) -> tuple[float, float]:
        mean = float(np.mean(values))
        counting = mean * math.sqrt(2.0 / (pixels * len(values)))
        offset = mean * pedestal["uncertainty"] / float(np.mean(signals))
        return mean, math.sqrt(max(_spread(values), counting) ** 2 + offset**2 + extra**2)

    colours = {
        colour: quantity(*with_error(values, 0.0), "e-/ADU", 2 * len(values))
        for colour, values in sorted(found.items())
    }
    between = _spread([q["value"] for q in colours.values()])
    value, err = with_error(per_pair, between)
    note = f"{len(colours)} colour planes, light {min(signals):.0f} to {max(signals):.0f} ADU"
    if refused:
        note += "; left out: " + "; ".join(sorted(refused))
    return quantity(value, err, "e-/ADU", 2 * len(per_pair), note), colours


def _positions(
    frames: list[Frame], turn_after: int | None, sets: dict[str, Any]
) -> tuple[int, str] | str:
    """How many flats came before the panel was turned and who says so, or why unknown."""
    if len({f.filter for f in frames}) > 1:
        return "flats of more than one filter"
    if any(f.when is None for f in frames):
        return "a flat has no DATE-OBS: their order is unknown"
    if turn_after is not None:
        if not 0 < turn_after < len(frames):
            return f"--turn-after {turn_after} does not cut {len(frames)} flats in two"
        return turn_after, "--turn-after"
    row = sets.get("flats")
    if not isinstance(row, dict):
        return "nothing says when the panel was turned (no calibration.json; use --turn-after)"
    done, wanted = row.get("frames"), row.get("frames_wanted")
    if done != wanted or done != len(frames) or len(frames) % 2:
        return (
            f"calibration.json counts {done} flats of {wanted} and {len(frames)} are here: "
            "the turn of the panel cannot be placed"
        )
    return len(frames) // 2, "calibration.json, complete set"


def panel_angles(first: list[np.ndarray], second: list[np.ndarray]) -> dict[str, Any]:
    """The two panel angles compared; uncertainties by drawing the frames again."""
    even = flats.compare_positions(first, second)
    n = len(first) + len(second)
    if min(len(first), len(second)) < 2:
        reason = "needs 2 flats at each panel angle for an uncertainty"
        return {k: not_measured(reason) for k in ("evenness", "slope", "panel_difference")}
    rng = np.random.default_rng(0)
    draws = [
        flats.compare_positions(
            *([g[i] for i in rng.integers(0, len(g), len(g))] for g in (first, second))
        )
        for _ in range(BOOTSTRAPS)
    ]
    # What frames of one same position differ by: the measurement cannot see below this.
    floors = [flats.compare_positions(g[::2], g[1::2]).evenness_pct for g in (first, second)]
    floor = float(np.mean(floors)) * MMAG_PER_PCT
    evenness_err = float(np.std([d.evenness_pct for d in draws], ddof=1))
    slope_err = float(np.std([d.slope_pct for d in draws], ddof=1))
    value, err = even.evenness_pct * MMAG_PER_PCT, evenness_err * MMAG_PER_PCT
    apart = value - PANEL_LIMIT_MMAG
    if abs(apart) <= 2 * err:
        verdict = "too close to the limit to tell"
    else:
        verdict = "within the limit" if apart < 0 else "above the limit"
    mmag = quantity(value, err, "mmag", n, "95 % of the field, plane removed")
    mmag |= {"limit_mmag": PANEL_LIMIT_MMAG, "verdict": verdict, "noise_floor_mmag": floor}
    return {
        "evenness": quantity(even.evenness_pct, evenness_err, "%", n, "95 % of the field"),
        "slope": quantity(
            even.slope_pct,
            slope_err,
            "%",
            n,
            "between the angles, from the first to the last of 16 cells",
        ),
        "panel_difference": mmag,
    }


def measure_flats(
    frames: list[Frame],
    pedestal: Quantity,
    profile: Any,
    turn_after: int | None,
    sets: dict[str, Any],
) -> dict[str, Any]:
    if not frames:
        reason = not_measured("no flats in this folder")
        keys = ("evenness", "slope", "panel_difference", "saturation")
        return {key: dict(reason) for key in keys}
    out: dict[str, Any] = {}
    if "value" in pedestal:
        black = pedestal["value"]
    elif profile is not None:
        black = float(profile.black_level_adu)
        out["pedestal_used"] = f"{black:.0f} ADU from the telescope profile, not measured here"
    else:
        reason = not_measured("the pedestal is not measured and the telescope is not recognised")
        keys = ("evenness", "slope", "panel_difference", "saturation")
        return {key: dict(reason) for key in keys}
    # Only `saturated` depends on the linearity limit; it is not reported when unknown.
    linearity = float(profile.linearity_max_adu) if profile is not None else 65_534.0
    limits = flats.Limits(black, linearity, 65_535.0)
    rows, cells, saturated = [], [], []
    for frame in frames:
        m = flats.measure(load(frame), frame.bayer, limits)
        level = float(m.rows.mean()) + black
        # Upper limit: the scatter of the line means holds the light's own shape.
        err = max(float(v.std(ddof=1)) / math.sqrt(v.size) for v in (m.rows, m.columns))
        frame.level, frame.level_err = level, err
        cells.append(m.cells)
        saturated.append(m.saturated)
        row = {
            "file": frame.name,
            "exposure_s": frame.exposure_s,
            "level": quantity(level, err, "ADU", 1),
        }
        if profile is not None:
            row["above_linearity"] = m.saturated
        rows.append(row)
    if profile is None:
        reason = "telescope not recognised: its linearity limit is unknown"
        out["saturation"] = not_measured(reason)
    else:
        worst = 100.0 * max(saturated)
        out["saturation"] = quantity(
            100.0 * float(np.mean(saturated)),
            100.0 * _spread(saturated),
            "% of pixels",
            len(frames),
            f"worst colour, above the profile's linearity limit of {linearity:.0f} ADU; "
            f"worst frame {worst:.3g} %",
        ) | {"ok": max(saturated) <= flats.SATURATED_FRACTION}
    positions = _positions(frames, turn_after, sets)
    if isinstance(positions, str):
        for key in ("evenness", "slope", "panel_difference"):
            out[key] = not_measured(positions)
    else:
        turn, source = positions
        out["positions"] = {"frames": [turn, len(frames) - turn], "source": source}
        out |= panel_angles(cells[:turn], cells[turn:])
    out["frames"] = rows
    return out


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def _group_report(frames: list[Frame], levels: Levels, s30_pro: bool) -> dict[str, Any]:
    states = levels.states or (None,) * len(frames)
    named = {None: None, 0: "lower", 1: "upper"}
    note = "either level of the jump: half of it is the uncertainty" if levels.jump else ""
    if levels.jump is None:
        note = "too few frames to see a jump: it may add several ADU"
    temperatures = [f.temperature_c for f in frames if f.temperature_c is not None]
    return {
        "exposure_s": frames[0].exposure_s,
        "filter": frames[0].filter,
        "cover": frames[0].cover or None,
        "frames": len(frames),
        "temperature_c": [min(temperatures), max(temperatures)] if temperatures else None,
        "level": quantity(levels.value, levels.uncertainty, "ADU", levels.n, note),
        "jump": describe_jump(levels, s30_pro),
        "drift": levels.drift,
        **group_noise(frames),
        "each_frame": [
            {
                "file": f.name,
                "temperature_c": f.temperature_c,
                "level": quantity(f.level, f.level_err, "ADU", 1),
                "state": named[s],
            }
            for f, s in zip(frames, states)
        ],
    }


def _light_leak(pairs: dict[str, tuple[list[Frame], Levels]]) -> Quantity:
    """Uncovered against covered darks: the level, and the pattern left without it."""
    (open_frames, open_levels), (shut_frames, shut_levels) = pairs["uncovered"], pairs["covered"]
    out: dict[str, Any] = {"level": difference(open_levels, shut_levels)}
    if min(len(open_frames), len(shut_frames)) < 2:
        out["pattern"] = not_measured("needs 2 covered and 2 uncovered frames")
        return out
    a, b = (np.array([f.cells for f in g]) for g in (open_frames, shut_frames))
    change = a.mean(axis=0) - b.mean(axis=0)
    error = np.sqrt(a.var(axis=0, ddof=1) / len(a) + b.var(axis=0, ddof=1) / len(b))
    worst = np.unravel_index(int(np.argmax(np.abs(change))), change.shape)
    out["pattern"] = quantity(
        change[worst],
        math.sqrt(float(np.mean(error**2))),
        "ADU",
        len(a) + len(b),
        f"largest of {change.size} cells once the level is removed, where 3 sigma is chance; "
        "free of the jump",
    )
    return out


def _setup_report(
    frames: list[Frame], turn_after: int | None, sets: dict[str, Any]
) -> dict[str, Any]:
    first = frames[0]
    profile = detect.suggest(
        camera_name=first.telescope, width=first.shape[1], height=first.shape[0]
    )
    s30_pro = getattr(profile, "key", "") == "s30pro"
    linearity = float(profile.linearity_max_adu) if profile is not None else None
    step = measure_levels(f for f in frames if f.kind != "flat")

    groups: dict[Any, list[Frame]] = defaultdict(list)
    for frame in frames:
        if frame.kind != "flat":
            groups[(frame.kind, frame.exposure_s, frame.filter, frame.cover)].append(frame)
    fitted = {key: fit_levels(group) for key, group in groups.items()}
    reports = {key: _group_report(groups[key], fitted[key], s30_pro) for key in groups}
    biases = sorted((k for k in groups if k[0] == "bias"), key=lambda k: (k[1], -len(groups[k])))
    darks = sorted(k for k in groups if k[0] == "dark")

    out: dict[str, Any] = {
        "gain_setting": first.gain,
        "shape": list(first.shape),
        "bayer": first.bayer or None,
        "telescope": first.telescope or None,
        "camera": first.mode[0] or None,
        "adu_step": step if groups else None,
        "frames": {k: sum(f.kind == k for f in frames) for k in ("bias", "dark", "flat")},
    }
    if biases:
        # The shortest exposure; the darks and flats are compared with it.
        out["pedestal"] = dict(reports[biases[0]]["level"])
        read = reports[biases[0]]["noise"]
    else:
        out["pedestal"] = not_measured("no bias frames")
        read = not_measured("no bias frames")
    flat_frames = [f for f in frames if f.kind == "flat"]
    gain, colours = measure_gain(flat_frames, out["pedestal"], read, linearity)
    out["gain"], out["gain_by_colour"] = gain, colours
    out["read_noise_adu"] = dict(read)
    if "value" in gain and "value" in read:
        value = read["value"] * gain["value"]
        relative = math.hypot(*(q["uncertainty"] / q["value"] for q in (read, gain)))
        frames_used = read["frames"] + gain["frames"]
        out["read_noise"] = quantity(value, value * relative, "e-", frames_used)
    else:
        why = read if "not_measured" in read else gain
        out["read_noise"] = not_measured(
            f"needs the read noise in ADU and the gain ({why['not_measured']})"
        )
    out["bias_groups"] = [reports[k] for k in biases]
    out["dark_groups"] = [reports[k] for k in darks]

    out["dark_against_bias"] = []
    for key in darks:
        row: dict[str, Any] = {"exposure_s": key[1], "filter": key[2], "cover": key[3] or None}
        if biases:
            row["level"] = difference(fitted[key], fitted[biases[0]])
            a, b = reports[key]["noise"], reports[biases[0]]["noise"]
            if "value" in a and "value" in b:
                extra = a["value"] ** 2 - b["value"] ** 2
                err = 2 * math.hypot(*(q["value"] * q["uncertainty"] for q in (a, b)))
                row["extra_variance"] = quantity(extra, err, "ADU²", a["frames"] + b["frames"])
            else:
                row["extra_variance"] = not_measured("needs 2 darks and 2 biases")
        else:
            row["level"] = row["extra_variance"] = not_measured("no bias frames")
        out["dark_against_bias"].append(row)
    if not darks:
        out["dark_current"] = not_measured("no dark frames")
    else:
        out["dark_current"] = not_measured(
            "the level difference mixes it with an offset that may change with the exposure "
            "and the temperature"
        )

    out["light_leak"] = []
    for exposure, name in sorted({k[1:3] for k in darks}):
        pair = {
            cover: (groups[k], fitted[k])
            for cover in ("covered", "uncovered")
            if (k := ("dark", exposure, name, cover)) in groups
        }
        if len(pair) == 2:
            row = {"exposure_s": exposure, "filter": name}
            out["light_leak"].append(row | _light_leak(pair))
    if not out["light_leak"]:
        out["light_leak"] = not_measured(
            "no covered and uncovered darks of the same exposure (named so by file or folder)"
        )
    out["flats"] = measure_flats(flat_frames, out["pedestal"], profile, turn_after, sets)
    return out


def _read_sets(root: Path, warnings: list[str]) -> dict[str, Any]:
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


def build_report(root: Path, turn_after: int | None = None) -> dict[str, Any]:
    frames, skipped, warnings = scan(root)
    sets = _read_sets(root, warnings)
    setups: dict[Any, list[Frame]] = defaultdict(list)
    for frame in frames:
        setups[(frame.gain, frame.shape, frame.bayer, frame.telescope, frame.mode)].append(frame)
    if len(setups) > 1:
        warnings.append(f"{len(setups)} camera settings in this folder: each is measured alone")
    usable = []
    for group in setups.values():
        good = []
        for frame in group:  # a cut file has a good header and no pixels
            try:
                load(frame)
                good.append(frame)
            except Exception as exc:
                reason = f"cannot be read ({type(exc).__name__})"
                skipped.append({"file": frame.name, "reason": reason})
        if good:
            usable.append(good)
    return {
        "schema": SCHEMA,
        "folder": root.name,
        "warnings": warnings,
        "skipped": skipped,
        "setups": [_setup_report(group, turn_after, sets) for group in usable],
    }


# ---------------------------------------------------------------------------
# Plain text
# ---------------------------------------------------------------------------


def format_quantity(q: Quantity) -> str:
    if "not_measured" in q:
        return f"not measured: {q['not_measured']}"
    if q.get("seen") is False:
        return f"not seen in {q['frames']} frames"
    value, err = q["value"], q["uncertainty"]
    # Two figures of the uncertainty, between 0 and 6 decimals.
    digits = 3 if err <= 0 else min(6, max(0, 1 - math.floor(math.log10(err))))
    text = f"{value:.{digits}f} +/- {err:.{digits}f} {q['unit']}"
    text += f"  [{q['frames']} frame{'s' if q['frames'] != 1 else ''}]"
    return text + (f"  ({q['note']})" if q.get("note") else "")


def format_report(report: dict[str, Any]) -> str:
    lines = [f"Calibration report: {report['folder']}", "Uncertainties are 1 sigma.", ""]

    def line(name: str, q: Quantity, indent: int = 2) -> None:
        lines.append(f"{' ' * indent}{name:<{30 - indent}}{format_quantity(q)}")

    def title(row: dict[str, Any], kind: str) -> str:
        cover = f", {row['cover']}" if row.get("cover") else ""
        name = f", {row['filter']} filter" if row.get("filter") else ""
        return f"{kind} {row['exposure_s']:g} s{name}{cover}"

    lines += [f"Warning: {w}" for w in report["warnings"]]
    lines += [f"Left out: {s['file']}: {s['reason']}" for s in report["skipped"]]
    if not report["setups"]:
        lines.append("No usable calibration frame.")
    for s in report["setups"]:
        n = s["frames"]
        lines += [
            "",
            f"== {s['telescope'] or 'unknown telescope'}, gain setting {s['gain_setting']}, "
            f"{s['shape'][1]} x {s['shape'][0]} ==",
            f"{n['bias']} bias, {n['dark']} darks, {n['flat']} flats"
            + (f"; pixel values step by {s['adu_step']} ADU" if s["adu_step"] else ""),
            "",
            "Camera",
        ]
        line("Pedestal", s["pedestal"])
        line("Read noise", s["read_noise_adu"])
        line("Read noise", s["read_noise"])
        line("Gain", s["gain"])
        for colour, q in s["gain_by_colour"].items():
            line(colour, q, 4)
        for kind, key in (("Bias", "bias_groups"), ("Dark", "dark_groups")):
            for g in s[key]:
                lines += ["", title(g, kind)]
                line("Whole-frame level", g["level"])
                line("Two-level jump", g["jump"])
                if g["jump"].get("seen"):
                    j = g["jump"]
                    lines.append(
                        f"{'':30}{j['frames_upper']} frames at {j['upper_adu']:.2f} ADU, "
                        f"{j['frames_lower']} at {j['lower_adu']:.2f} ADU"
                    )
                line("Drift", g["drift"])
                line("Noise of one pixel", g["noise"])
                line("  every pixel, no clipping", g["noise_all_pixels"])
                for f in g["each_frame"]:
                    t = f["temperature_c"]
                    lines.append(
                        f"    {f['file']:<50} {'?' if t is None else format(t, '.2f'):>6} degC "
                        f"{f['level']['value']:9.2f} +/- {f['level']['uncertainty']:.2f} ADU"
                        f"  {f['state'] or ''}".rstrip()
                    )
        lines += ["", "Dark against bias"]
        if not s["dark_against_bias"]:
            line("Level", not_measured("no dark frames"))
        for row in s["dark_against_bias"]:
            lines.append(f"  {title(row, 'Dark')}")
            line("Level", row["level"], 4)
            line("Extra variance", row["extra_variance"], 4)
        line("Dark current", s["dark_current"])
        lines += ["", "Light leak, uncovered against covered"]
        if isinstance(s["light_leak"], dict):
            line("Difference", s["light_leak"])
        else:
            for row in s["light_leak"]:
                lines.append(f"  {title(row, 'Dark')}")
                line("Level", row["level"], 4)
                line("Pattern", row["pattern"], 4)
        lines += ["", "Flats"]
        f = s["flats"]
        if "pedestal_used" in f:
            lines.append(f"  Pedestal used: {f['pedestal_used']}")
        if "positions" in f:
            one, two = f["positions"]["frames"]
            lines.append(f"  Panel angles: {one} and {two} frames ({f['positions']['source']})")
        line("Evenness", f["evenness"])
        line("Slope", f["slope"])
        line("Panel angles differ by", f["panel_difference"])
        if "verdict" in f["panel_difference"]:
            p = f["panel_difference"]
            lines.append(
                f"{'':30}{p['verdict']} ({p['limit_mmag']:g} mmag); frames of one angle differ "
                f"by {p['noise_floor_mmag']:.2f} mmag"
            )
        line("Saturated", f["saturation"])
        for row in f.get("frames", []):
            level = row["level"]
            lines.append(
                f"    {row['file']:<50} {row['exposure_s']:g} s "
                f"{level['value']:9.1f} +/- {level['uncertainty']:.1f} ADU"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("folder", type=Path, help="folder of calibration frames (read only)")
    parser.add_argument("--out", type=Path, required=True, help="folder the report is written in")
    parser.add_argument(
        "--turn-after",
        type=int,
        metavar="N",
        help="the flat panel was turned after the first N flats of the folder",
    )
    options = parser.parse_args(argv)
    root, out = options.folder.expanduser().resolve(), options.out.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"not a folder: {options.folder}")
    if out == root or root in out.parents:
        parser.error("--out must be outside the folder that is read")
    report = build_report(root, options.turn_after)
    text = format_report(report)
    out.mkdir(parents=True, exist_ok=True)
    (out / "calibration_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    (out / "calibration_report.txt").write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["setups"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
