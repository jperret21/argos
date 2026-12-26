"""Flat frames: the exposure search and the checks, without any hardware access.

What a good flat needs, and how it is judged here:

- **Level.** The green pixels' median between 25 000 and 35 000 ADU (:data:`TARGET_ADU`),
  the brightest colour below the camera's linearity limit. Signal is proportional to the
  exposure above the pedestal, so one measured frame gives the next exposure
  (:func:`next_exposure`). Pedestal, linearity limit and full scale come from the telescope
  profile (:meth:`Limits.of_profile`), never from this file.
- **Stability.** The level stays within 2 % of the reference frame of its position. The S30
  Pro's whole-frame mean jumps by about 6.5 ADU between frames (2026-12-26): 0.02 % of a
  flat, far below that limit.
- **Bands.** A screen dimmed by flickering, read line by line, leaves bands whose phase
  changes from one frame to the next. The ratio of the line profiles of two frames keeps
  only what changed, so the telescope's vignetting and the screen's own pattern never count.
  Both axes are looked at: a Seestar frame is portrait, its sensor lines are columns.
- **Evenness.** Two sets, the light panel turned a quarter turn in between. The telescope's
  pattern stays on the same pixels and cancels in their ratio; what is left belongs to the
  panel (:func:`compare_positions`).

The 2 % and 1 % limits are starting values, to be tuned on real flats.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

#: Accepted level of the green pixels (ADU, pedestal included), and what is aimed at.
TARGET_ADU = (25_000.0, 35_000.0)
AIM_ADU = 30_000.0
#: The search accepts a level this far inside the range: the frames may then drift by 2 %.
SEARCH_MARGIN_ADU = 1_000.0
MIN_EXPOSURE_S = 0.01
#: Shorter than this a flickering screen can show bands: the observer is asked to dim.
PREFERRED_EXPOSURE_S = 0.5
MAX_EXPOSURE_S = 30.0
MAX_TEST_FRAMES = 5
#: A saturated frame only says "at least this bright": divide the exposure by this.
CLIPPED_STEP = 16.0
#: Below this the pedestal's own uncertainty (about 50 ADU) dominates: the signal is taken
#: as this much, so the next exposure is never far too long.
MIN_SIGNAL_ADU = 100.0
#: Below this, noise makes the brightest pixels say nothing about the brightest colour.
_COLOUR_SIGNAL_ADU = 2_000.0
#: Part of the pixels that may pass the linearity limit (hot pixels).
SATURATED_FRACTION = 1e-3
STABILITY = 0.02
BANDS = 0.01
EVENNESS_PCT = 2.0
#: A brightness slope of the panel (edge to edge) worth telling the observer.
SLOPE_PCT = 2.0
#: Cells along each axis of the coarse map the two positions are compared on.
CELLS = 16

Problem = Literal["too_bright", "too_dark", "saturated", "flicker", "unstable"]


@dataclass(frozen=True)
class Limits:
    """The camera's numbers, in 16-bit ADU."""

    pedestal: float
    linearity: float
    full_scale: float

    @classmethod
    def of_profile(cls, profile: Any) -> "Limits":
        return cls(
            pedestal=float(profile.black_level_adu),
            linearity=float(profile.linearity_max_adu),
            full_scale=float(profile.full_well_adu),
        )


@dataclass(frozen=True)
class FlatMeasure:
    """What one frame says. Levels in ADU, pedestal included."""

    #: Median of each colour: ``{"G", "R", "B"}``, or ``{"L"}`` for a mono camera.
    levels: dict[str, float]
    #: The level that is judged: green, or the mono pixels.
    level: float
    #: The 99.9th percentile of the brightest colour.
    bright: float
    #: Part of the pixels above the linearity limit, in the worst colour.
    saturated: float
    #: Mean of each row and of each column of the judged plane, above the pedestal (a median
    #: would be noisy where the light has a slope).
    rows: np.ndarray
    columns: np.ndarray
    #: ``CELLS`` × ``CELLS`` medians above the pedestal, divided by their mean.
    cells: np.ndarray


def colours(raw: np.ndarray, bayer: str | None) -> dict[str, list[np.ndarray]]:
    """The pixels of each colour, as views: ``{"G": [G1, G2], "R": [...], "B": [...]}``, or
    ``{"L": [raw]}`` for a mono camera."""
    pattern = str(bayer or "").strip().upper()
    if sorted(pattern) != ["B", "G", "G", "R"]:
        return {"L": [raw]}
    h, w = raw.shape[0] // 2 * 2, raw.shape[1] // 2 * 2
    planes: dict[str, list[np.ndarray]] = {}
    for i, colour in enumerate(pattern):
        planes.setdefault(colour, []).append(raw[i // 2 : h : 2, i % 2 : w : 2])
    return planes


def histogram(parts: list[np.ndarray]) -> np.ndarray:
    """How many 16-bit pixels of one colour have each value."""
    return np.sum([np.bincount(p.ravel(), minlength=65_536) for p in parts], axis=0)


def cells(plane: np.ndarray) -> np.ndarray:
    """Medians of ``CELLS`` × ``CELLS`` parts of a plane."""
    rows = np.array_split(np.arange(plane.shape[0]), CELLS)
    columns = np.array_split(np.arange(plane.shape[1]), CELLS)
    return np.array(
        [[np.median(plane[r[0] : r[-1] + 1, c[0] : c[-1] + 1]) for c in columns] for r in rows]
    )


def measure(raw: np.ndarray, bayer: str | None, limits: Limits) -> FlatMeasure:
    """Measure one raw 16-bit frame (at least ``2·CELLS`` pixels on each side)."""
    raw = np.asarray(raw)
    if raw.ndim != 2 or raw.dtype != np.uint16 or min(raw.shape) < 2 * CELLS:
        raise ValueError(f"not a raw 16-bit frame: {raw.dtype} {raw.shape}")
    planes = colours(raw, bayer)
    levels: dict[str, float] = {}
    bright = saturated = 0.0
    for colour, parts in planes.items():
        cumulative = np.cumsum(histogram(parts))
        n = int(cumulative[-1])
        levels[colour] = float(np.searchsorted(cumulative, 0.5 * n))
        bright = max(bright, float(np.searchsorted(cumulative, 0.999 * n)))
        above = n - int(cumulative[min(65_535, int(limits.linearity))])
        saturated = max(saturated, above / n)
    judged = "G" if "G" in planes else "L"
    parts = planes[judged]
    plane = sum(p.astype(np.float32) for p in parts) / len(parts) - limits.pedestal
    levels_map = cells(plane)
    mean = float(levels_map.mean())
    return FlatMeasure(
        levels=levels,
        level=levels[judged],
        bright=bright,
        saturated=saturated,
        rows=plane.mean(axis=1),
        columns=plane.mean(axis=0),
        cells=levels_map / mean if mean > 0 else np.ones_like(levels_map),
    )


# ---------------------------------------------------------------------------
# The exposure search
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """What to do after a test frame: keep its exposure, try another, or ask the observer."""

    verdict: Literal["ok", "expose", "too_bright", "too_dark", "saturated"]
    exposure_s: float


def round_exposure(exposure_s: float) -> float:
    """Whole milliseconds (the file name's unit), hundredths of a second from 1 s."""
    return round(float(exposure_s), 3 if exposure_s < 1.0 else 2)


def next_exposure(
    exposure_s: float,
    m: FlatMeasure,
    limits: Limits,
    *,
    shortest: float = MIN_EXPOSURE_S,
    longest: float = MAX_EXPOSURE_S,
) -> Step:
    """The step after a test frame of *exposure_s* measured as *m*.

    ``t × (target − pedestal) / (level − pedestal)``, the target lowered when another colour
    would pass the linearity limit first.
    """
    low = TARGET_ADU[0] + SEARCH_MARGIN_ADU
    high = TARGET_ADU[1] - SEARCH_MARGIN_ADU
    if m.level >= limits.full_scale:
        if exposure_s <= shortest:
            return Step("too_bright", exposure_s)
        return Step("expose", round_exposure(max(shortest, exposure_s / CLIPPED_STEP)))
    signal = m.level - limits.pedestal
    aim = AIM_ADU - limits.pedestal
    if signal >= _COLOUR_SIGNAL_ADU:
        room = 0.97 * (limits.linearity - limits.pedestal)
        aim = min(aim, signal * room / max(m.bright - limits.pedestal, signal))
        if aim < low - limits.pedestal:
            return Step("saturated", exposure_s)  # a colour clips before green is in range
    if low <= m.level <= high and m.saturated <= SATURATED_FRACTION:
        return Step("ok", exposure_s)
    signal = max(signal, MIN_SIGNAL_ADU)
    wanted = exposure_s * aim / signal
    if wanted < shortest:
        if limits.pedestal + signal * shortest / exposure_s > high:
            return Step("too_bright", exposure_s)
        wanted = shortest
    elif wanted > longest:
        if limits.pedestal + signal * longest / exposure_s < low:
            return Step("too_dark", exposure_s)
        wanted = longest
    return Step("expose", round_exposure(wanted))


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------


def bands(m: FlatMeasure, reference: FlatMeasure) -> float:
    """Amplitude of the bands that differ between two frames, as a fraction of the light.

    The larger of the two axes; a straight slope (the panel moved a little) is taken out.
    """
    worst = 0.0
    for a, b in ((m.rows, reference.rows), (m.columns, reference.columns)):
        if min(float(a.min()), float(b.min())) <= 0:
            return 1.0  # a line without light: nothing to divide by
        ratio = a / b
        ratio = ratio / ratio.mean()
        x = np.arange(ratio.size, dtype=float)
        ratio = ratio - np.polyval(np.polyfit(x, ratio, 1), x)
        low, high = np.percentile(ratio, (2.5, 97.5))
        worst = max(worst, float(high - low) / 2.0)
    return worst


def check(m: FlatMeasure, reference: FlatMeasure, limits: Limits) -> Problem | None:
    """Why a flat is not kept, or ``None``. *reference*: a frame of the same exposure taken
    at the same position (the test frame that ended the search)."""
    if m.level > TARGET_ADU[1]:
        return "too_bright"
    if m.saturated > SATURATED_FRACTION:
        return "saturated"
    if m.level < TARGET_ADU[0]:
        return "too_dark"
    if bands(m, reference) > BANDS:
        return "flicker"
    if abs(m.level - reference.level) > STABILITY * (reference.level - limits.pedestal):
        return "unstable"
    return None


@dataclass(frozen=True)
class Evenness:
    """How far the two positions agree.

    ``evenness_pct``: over 95 % of the field, the light of the two positions agrees within
    this many percent, once a plane is taken out. It measures the curved part of the panel's
    unevenness. It says nothing of the telescope (its pattern is common to both positions)
    and nothing of the plane, given apart as ``slope_pct``: the difference of brightness from
    edge to edge along the steepest direction, which only the panel or the way it lies can
    cause. Half of that slope stays in the mean of the two positions.

    ``disagreement_pct`` is the worse of the two, the slope counted from the middle of the
    field to an edge, as the curved part is. It is what the observer is told and judged on.
    """

    evenness_pct: float
    slope_pct: float

    @property
    def disagreement_pct(self) -> float:
        return max(self.evenness_pct, self.slope_pct / 2.0)

    @property
    def ok(self) -> bool:
        return self.disagreement_pct <= EVENNESS_PCT


def compare_positions(
    first: list[FlatMeasure] | list[np.ndarray], second: list[FlatMeasure] | list[np.ndarray]
) -> Evenness:
    """Compare the mean maps of the two positions (measures, or their ``cells``)."""
    a, b = (
        np.mean([getattr(m, "cells", m) for m in position], axis=0) for position in (first, second)
    )
    ratio = (a / b).ravel()
    ratio = ratio / ratio.mean()
    y, x = (axis.ravel() for axis in np.mgrid[-1 : 1 : a.shape[0] * 1j, -1 : 1 : a.shape[1] * 1j])
    design = np.column_stack([np.ones_like(x), x, y])
    plane, *_ = np.linalg.lstsq(design, ratio, rcond=None)
    left = np.abs(ratio - design @ plane)
    return Evenness(
        evenness_pct=float(100.0 * np.percentile(left, 95)),
        slope_pct=float(200.0 * np.hypot(plane[1], plane[2])),
    )
