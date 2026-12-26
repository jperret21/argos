"""A master bias, dark or flat from a folder of raw frames. Qt-free.

- **One offset per frame.** The mean of a whole S30 Pro frame is one of two values about
  6.5 ADU apart, the same step over the whole field. Each bias or dark is brought to zero by
  its own level first, so neither the jump nor a drift is left in the master. The master then
  gets one level back: that of the group, half-way between the two values when the jump is
  seen (``level_adu``). **The level of a dark is not its dark current**: in the first real set
  the 10 s darks lie 2.9 ADU *below* the biases.
- **Flats.** The matching bias or dark is subtracted, then each colour of each frame is
  divided by its own light. With two known panel angles, each angle has its own mean and both
  count equally. The master is about 1 in every colour. The jump stays in a flat: 3 ADU of
  30 000, nothing in its shape.
- **Clipped mean, never a median.** Pixel values step by 16 ADU, so a median is several times
  worse. The files are read twice: a first pass gives a reference for each pixel without its
  extreme values, a second one the mean of the values near that reference (:func:`_combine`).
- **Nothing is repaired.** A bad pixel keeps its measured value. The gain and read noise cards
  of the header are not used.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

import numpy as np

from argos import SOFTWARE_ID
from argos.core.calibration import flats
from argos.core.calibration.frames import (
    CLIP,
    Frame,
    Skip,
    Unreadable,
    clipped,
    fit_levels,
    fits_files,
    in_order,
    load,
    measure_levels,
    panel_turn,
    read_frame,
    read_sets,
)
from argos.core.hardware import detect

SCHEMA = 1
Kind = Literal["bias", "dark", "flat"]
KINDS: tuple[Kind, ...] = ("bias", "dark", "flat")
#: Two frames cannot tell which of them a cosmic ray hit.
MIN_FRAMES = 3
#: A bias or dark this far from the others saw light.
LEAK_ADU = 100.0
#: A pixel's own scatter replaces that of its colour from this ratio on (a noisy pixel). Below
#: it, the scatter of a few values is too uncertain to be of use.
NOISY_PIXEL = 2.0


class CalibrationError(Exception):
    """Why no master is made or read. The message is for the observer."""


@dataclass(frozen=True)
class Settings:
    """What a master and the frames it calibrates are compared on."""

    telescope: str
    sensor: str
    shape: tuple[int, int]
    bayer: str
    binning: str
    readout: str
    gain: int
    offset: int | None
    filter: str
    exposure_s: float
    #: Coldest and warmest frame; twice the same value for a single frame.
    temp_c: tuple[float, float] | None = None
    focus_step: float | None = None

    @classmethod
    def of_frames(cls, frames: list[Frame]) -> "Settings":
        """Settings of frames already known to be alike (:func:`_check_alike`)."""
        first = frames[0]
        sensor, binning, offset, readout = first.mode
        temperatures = [f.temperature_c for f in frames if f.temperature_c is not None]
        steps = [f.focus_step for f in frames if f.focus_step is not None]
        return cls(
            telescope=first.telescope,
            sensor=sensor,
            shape=first.shape,
            bayer=first.bayer,
            binning=binning,
            readout=readout,
            gain=first.gain,
            offset=int(float(offset)) if offset else None,
            filter=first.filter,
            exposure_s=first.exposure_s,
            temp_c=(min(temperatures), max(temperatures)) if temperatures else None,
            focus_step=float(np.median(steps)) if steps else None,
        )

    @classmethod
    def of_manifest(cls, manifest: dict[str, Any]) -> "Settings":
        camera, temperatures = manifest["camera"], manifest["temp_c"]
        rows, columns = camera["shape"]
        step = manifest["focus_step"]
        return cls(
            telescope=str(camera["telescope"]),
            sensor=str(camera["sensor"]),
            shape=(int(rows), int(columns)),
            bayer=str(camera["bayer"]),
            binning=str(camera["binning"]),
            readout=str(camera["readout"]),
            gain=int(manifest["gain"]),
            offset=None if manifest["offset"] is None else int(manifest["offset"]),
            filter=str(manifest["filter"]),
            exposure_s=float(manifest["exposure_s"]),
            temp_c=(float(temperatures[0]), float(temperatures[1])) if temperatures else None,
            focus_step=None if step is None else float(step),
        )

    def to_manifest(self) -> dict[str, Any]:
        return {
            "camera": {
                "telescope": self.telescope,
                "sensor": self.sensor,
                "shape": list(self.shape),
                "bayer": self.bayer,
                "binning": self.binning,
                "readout": self.readout,
            },
            "gain": self.gain,
            "offset": self.offset,
            "exposure_s": self.exposure_s,
            "temp_c": list(self.temp_c) if self.temp_c else None,
            "filter": self.filter,
            "focus_step": self.focus_step,
        }


def differences(kind: str, master: Settings, wanted: Settings) -> list[str]:
    """Why a master cannot be used on frames of the *wanted* settings; empty when it can.

    The exposure counts for a dark only and the filter for a flat only: darks are taken behind
    the Dark slot, and a flat has its own exposure.
    """
    names = ["telescope", "sensor", "shape", "bayer", "binning", "readout", "gain", "offset"]
    names += {"dark": ["exposure_s"], "flat": ["filter"]}.get(kind, [])
    out = []
    for name in names:
        have, want = getattr(master, name), getattr(wanted, name)
        if have != want:
            out.append(f"{_LABELS.get(name, name)} {_text(have)}, not {_text(want)}")
    return out


_LABELS = {"bayer": "Bayer pattern", "exposure_s": "exposure", "readout": "readout mode"}


def _text(value: Any) -> str:
    if isinstance(value, tuple):
        return f"{value[1]} x {value[0]}"  # width first, as the camera is described
    if isinstance(value, float):
        return f"{value:g} s"  # the exposure is the only one
    return "unknown" if value in (None, "") else str(value)


@dataclass
class Master:
    #: float32, the full mosaic in the orientation of the raw frames.
    data: np.ndarray
    manifest: dict[str, Any]

    @property
    def kind(self) -> str:
        return str(self.manifest["kind"])

    @property
    def settings(self) -> Settings:
        return Settings.of_manifest(self.manifest)


# ---------------------------------------------------------------------------
# Choosing the frames
# ---------------------------------------------------------------------------


def _read_folder(folder: Path, kind: str) -> tuple[list[Frame], list[dict[str, str]]]:
    """The frames of *kind* in the order they were taken, and the broken files."""
    frames, left_out = [], []
    for path in fits_files(folder):
        try:
            frame, other = read_frame(path, folder)
        except Unreadable as exc:
            left_out.append({"file": str(path.relative_to(folder)), "reason": str(exc)})
            continue
        except Skip as exc:
            raise CalibrationError(f"{path.relative_to(folder)}: {exc}") from exc
        if other and kind in (other, frame.kind):
            raise CalibrationError(f"{frame.name}: the file says {frame.kind}, its folder {other}")
        if frame.kind == kind:
            frames.append(frame)
    return in_order(frames), left_out


def _check_alike(frames: list[Frame], kind: str) -> None:
    """Refuse frames whose settings differ, naming one file of each. Flats may have several
    exposures: each is divided by its own light, and ARGOS may change the exposure once the
    panel is turned."""
    what: dict[str, Callable[[Frame], Any]] = {
        "telescope": lambda f: f.telescope,
        "shape": lambda f: f.shape,
        "Bayer pattern": lambda f: f.bayer,
        "gain": lambda f: f.gain,
        "exposure": lambda f: f.exposure_s,
        "filter": lambda f: f.filter,
        "sensor": lambda f: f.mode[0],
        "binning": lambda f: f.mode[1],
        "offset": lambda f: f.mode[2],
        "readout mode": lambda f: f.mode[3],
        "cover": lambda f: f.cover,
    }
    if kind == "flat":
        del what["exposure"]
    for name, get in what.items():
        seen: dict[Any, str] = {}
        for frame in frames:
            seen.setdefault(get(frame), frame.name)
        if len(seen) > 1:
            each = "; ".join(f"{_text(value)} ({file})" for value, file in seen.items())
            hint = ". Say which exposure to use" if name == "exposure" else ""
            raise CalibrationError(f"Mixed {name}: {each}{hint}")


def _enough(frames: list[Frame], what: str, left_out: list[dict[str, str]]) -> None:
    if len(frames) < MIN_FRAMES:
        text = f"{len(frames)} usable {what}, at least {MIN_FRAMES} are needed"
        if left_out:
            text += ". Left out: " + "; ".join(f"{r['file']}: {r['reason']}" for r in left_out)
        raise CalibrationError(text)


# ---------------------------------------------------------------------------
# The two-pass clipped mean
# ---------------------------------------------------------------------------


@dataclass
class _Combined:
    data: np.ndarray
    #: Noise of one frame and of the mean, for each colour, noisy pixels left out. That of the
    #: mean is measured: the means of the odd and of the even frames are compared.
    frame_noise: dict[str, float]
    noise: dict[str, float]
    #: Part of the pixel values that were left out.
    clipped: float


def _extremes(n: int) -> tuple[int, int]:
    """Lowest and highest values of each pixel kept out of the reference. Cosmic rays only add
    light, and with many frames two of them can hit the same pixel."""
    return (1, 2) if n >= 8 else (1, 1) if n >= 5 else (0, 1)


def _low_mean(variances: np.ndarray) -> float:
    """Mean of the lowest 98 %: hot and noisy pixels are left out."""
    ranked = np.sort(variances, axis=None)
    return float(ranked[: max(1, int(0.98 * ranked.size))].mean(dtype=float))


def _trimmed_variance(n: int) -> float:
    """What :func:`_low_mean` gives for the trimmed values of *n* frames of noise 1."""
    low, high = _extremes(n)
    draws = np.random.default_rng(0).normal(size=(min(50_000, 2_000_000 // n), n))
    return _low_mean(np.sort(draws, axis=1)[:, low : n - high].var(axis=1, ddof=1))


def _rms(values: np.ndarray) -> float:
    """Clipped scatter about zero."""
    sigma = float(np.sqrt(np.mean(values**2, dtype=float)))
    for _ in range(20):
        kept = values[np.abs(values) <= CLIP * sigma]
        before, sigma = sigma, float(np.sqrt(np.mean(kept**2, dtype=float)))
        if abs(before - sigma) <= 1e-4 * sigma:
            break
    return sigma


def _combine(
    frames: list[Frame], corrected: Callable[[Frame], np.ndarray], bayer: str, step: float = 0.0
) -> _Combined:
    """Mean of the *corrected* frames (new float32 arrays), outliers left out.

    With 10 values, no one of them can lie more than 2.8 of their own sigma from their mean: a
    plain sigma clip would never reject a cosmic ray. So the reference and the scatter of each
    pixel are taken without its extreme values, and the scatter is that of the whole colour
    unless the pixel is clearly noisier.

    *step* is that of the pixel values: where the noise is smaller, two values one step apart
    are both good.
    """
    n = len(frames)
    low, high = _extremes(n)
    lowest: list[np.ndarray] = []
    highest: list[np.ndarray] = []
    reference = squares = None
    k = 0
    for frame in frames:
        x = corrected(frame)
        if len(highest) < high:
            highest.append(x)
            continue
        for held in highest:
            smaller = np.minimum(held, x)
            np.maximum(held, x, out=held)
            x = smaller
        if len(lowest) < low:
            lowest.append(x)
            continue
        for held in lowest:
            larger = np.maximum(held, x)
            np.minimum(held, x, out=held)
            x = larger
        if reference is None or squares is None:
            reference, squares = np.zeros_like(x), np.zeros_like(x)
        k += 1
        change = x - reference
        reference += change / k
        squares += change * (x - reference)
    assert reference is not None and squares is not None and k >= 2
    del highest, lowest, x, change

    squares /= (k - 1) * _trimmed_variance(n)  # now the variance of one frame
    scatter = {}
    for colour, parts in flats.colours(squares, bayer).items():
        usual = _low_mean(np.concatenate([p[::3, ::5].ravel() for p in parts]))
        usual = scatter[colour] = max(usual, (step / 4.0) ** 2)
        for part in parts:
            part[part <= NOISY_PIXEL**2 * usual] = usual
    limit = squares
    limit *= CLIP**2
    del squares

    sums = [np.zeros_like(reference) for _ in range(2)]
    counts = [np.zeros(reference.shape, dtype=np.uint16) for _ in range(2)]
    squares = np.zeros_like(reference)
    for i, frame in enumerate(frames):
        x = corrected(frame)
        x -= reference
        keep = x * x <= limit
        x *= keep
        sums[i % 2] += x
        squares += x * x
        counts[i % 2] += keep
    del limit, x, keep
    used = counts[0] + counts[1]
    mean = (sums[0] + sums[1]) / used
    squares -= used * mean * mean
    squares /= np.maximum(used, 2) - 1
    frame_noise = {
        colour: math.sqrt(
            np.mean([p[p <= CLIP**2 * scatter[colour]].mean(dtype=float) for p in parts])
        )
        for colour, parts in flats.colours(squares, bayer).items()
    }
    del squares
    data = reference + mean
    if not np.isfinite(data).all():
        raise CalibrationError("The master has pixels without a value.")
    for total, count in zip(sums, counts):
        total /= np.maximum(count, 1)
    between = sums[0] - sums[1]
    between[(counts[0] == 0) | (counts[1] == 0)] = 0.0
    share = math.sqrt((n - n // 2) * (n // 2)) / n
    noise = {
        colour: share * _rms(np.concatenate([p.ravel() for p in parts]))
        for colour, parts in flats.colours(between, bayer).items()
    }
    return _Combined(data, frame_noise, noise, 1.0 - float(used.mean(dtype=float)) / n)


# ---------------------------------------------------------------------------
# Bias, dark and flat
# ---------------------------------------------------------------------------


def _measured(
    frames: list[Frame], measure: Callable[[Frame], str | None], left_out: list[dict[str, str]]
) -> list[Frame]:
    """The frames *measure* accepts. The others go to *left_out* with their reason."""
    good = []
    for frame in frames:
        try:
            reason = measure(frame)
        except Exception as exc:  # a cut file has a good header and no pixels
            reason = f"cannot be read ({type(exc).__name__})"
        if reason is None:
            good.append(frame)
        else:
            left_out.append({"file": frame.name, "reason": reason})
    return good


def _offset_master(
    frames: list[Frame], kind: str, left_out: list[dict[str, str]]
) -> tuple[list[Frame], np.ndarray, dict[str, Any]]:
    """Bias or dark: ``(frames used, master, its part of the manifest)``."""
    steps = []

    def measure(frame: Frame) -> None:
        steps.append(measure_levels([frame]))

    frames = _measured(frames, measure, left_out)
    _enough(frames, f"{kind} frames", left_out)
    middle = float(np.median([f.level for f in frames]))
    for frame in frames:
        if abs(frame.level - middle) > LEAK_ADU:
            raise CalibrationError(
                f"{frame.name}: level {frame.level:.0f} ADU, the others {middle:.0f}. "
                "Did light reach the camera?"
            )
    levels = fit_levels(frames)

    def corrected(frame: Frame) -> np.ndarray:
        return load(frame).astype(np.float32) - np.float32(frame.level)

    result = _combine(frames, corrected, frames[0].bayer, step=max(steps))
    result.data += np.float32(levels.value)
    if levels.jump:
        note = "half-way between the two levels of the camera"
    elif levels.jump is None:
        note = "mean of the frames: too few to see the camera's two levels"
    else:
        note = "mean of the frames: only one of the camera's levels was seen"
    if kind == "dark":
        note += "; not a measure of the dark current"
    single = _quadratic_mean(result.frame_noise)
    return (
        frames,
        result.data,
        {
            "level_adu": round(levels.value, 3),
            "level_err_adu": round(levels.uncertainty, 3),
            "level_note": note,
            "jump_adu": round(levels.high - levels.low, 3) if levels.jump else None,
            "frame_levels_adu": [round(f.level, 2) for f in frames],
            "noise_adu": round(_quadratic_mean(result.noise), 3),
            "noise_expected_adu": round(single / math.sqrt(len(frames)), 3),
            "frame_noise_adu": round(single, 3),
            "clipped_fraction": result.clipped,
        },
    )


def _quadratic_mean(noise: dict[str, float]) -> float:
    weights = {"G": 2.0}  # two pixels in four
    total = sum(weights.get(c, 1.0) for c in noise)
    return math.sqrt(sum(weights.get(c, 1.0) * v * v for c, v in noise.items()) / total)


def _check_pedestal(pedestal: Master | None, frames: list[Frame]) -> Master:
    if pedestal is None:
        raise CalibrationError("A master flat needs a matching master bias or dark.")
    if pedestal.kind not in ("bias", "dark"):
        raise CalibrationError(f"A master {pedestal.kind} is not a pedestal.")
    found: list[str] = []
    for frame in {f.exposure_s: f for f in frames}.values():  # a dark fits one exposure only
        reasons = differences(pedestal.kind, pedestal.settings, Settings.of_frames([frame]))
        found += [reason for reason in reasons if reason not in found]
    if found:
        raise CalibrationError(
            f"The master {pedestal.kind} does not match the flats: {'; '.join(found)}"
        )
    return pedestal


def _flat_master(
    frames: list[Frame],
    pedestal: Master,
    turn_after: int | None,
    sets: dict[str, Any],
    left_out: list[dict[str, str]],
) -> tuple[list[Frame], np.ndarray, dict[str, Any]]:
    """Flat: ``(frames used, master, its part of the manifest)``."""
    first = frames[0]
    profile = detect.suggest(
        camera_name=first.telescope, width=first.shape[1], height=first.shape[0]
    )
    if profile is None:
        raise CalibrationError("Telescope not recognised: its saturation level is unknown.")
    linearity = int(profile.linearity_max_adu)
    black = {
        colour: float(np.mean([p.mean(dtype=float) for p in parts]))
        for colour, parts in flats.colours(pedestal.data, first.bayer).items()
    }
    lights: dict[str, dict[str, float]] = {}

    def measure(frame: Frame) -> str | None:
        light = {}
        for colour, parts in flats.colours(load(frame), frame.bayer).items():
            counts = flats.histogram(parts)
            over = float(counts[linearity + 1 :].sum() / counts.sum())
            if over > flats.SATURATED_FRACTION:
                return f"saturated: {100 * over:.2g} % of the {colour} pixels"
            light[colour] = clipped(counts)[0] - black[colour]
            if light[colour] < flats.MIN_SIGNAL_ADU:
                return f"no light in {colour}"
        lights[frame.name] = light
        return None

    positions = panel_turn(frames, turn_after, sets)
    if isinstance(positions, str) and turn_after is not None:
        raise CalibrationError(positions)
    order = {frame.name: i for i, frame in enumerate(frames)}
    frames = _measured(frames, measure, left_out)
    _enough(frames, "flats", left_out)
    groups = [frames]
    warnings = []
    if isinstance(positions, str):
        warnings.append(f"Panel angles not known, every flat counts the same: {positions}")
    else:
        turn = positions[0]
        groups = [
            [f for f in frames if order[f.name] < turn],
            [f for f in frames if order[f.name] >= turn],
        ]
        for i, group in enumerate(groups, 1):
            _enough(group, f"flats at panel angle {i}", left_out)

    def corrected(frame: Frame) -> np.ndarray:
        x = load(frame).astype(np.float32)
        x -= pedestal.data
        for colour, parts in flats.colours(x, frame.bayer).items():
            for part in parts:
                part /= np.float32(lights[frame.name][colour])
        return x

    data = np.zeros(first.shape, dtype=np.float32)
    noise: dict[str, float] = defaultdict(float)
    expected: dict[str, float] = defaultdict(float)
    left, maps = 0.0, []
    for group in groups:
        result = _combine(group, corrected, first.bayer)
        data += result.data / np.float32(len(groups))
        left += result.clipped * len(group) / len(frames)
        planes = flats.colours(result.data, first.bayer)
        judged = planes.get("G") or planes["L"]
        maps.append(flats.cells(sum(judged[1:], judged[0]) / len(judged)))
        for colour in result.noise:
            noise[colour] += (result.noise[colour] / len(groups)) ** 2
            expected[colour] += (result.frame_noise[colour] / len(groups)) ** 2 / len(group)
    light = {c: [lights[f.name][c] for f in frames] for c in black}
    panel = None
    if not isinstance(positions, str):
        even = flats.compare_positions([maps[0]], [maps[1]])
        panel = {
            "frames": [len(g) for g in groups],
            "source": positions[1],
            "evenness_pct": round(even.evenness_pct, 3),
            "slope_pct": round(even.slope_pct, 3),
        }
        if not even.ok:
            warnings.append(
                f"The two panel angles differ by {even.disagreement_pct:.1f} % "
                f"(limit {flats.EVENNESS_PCT:g} %)."
            )
    return (
        frames,
        data,
        {
            "light_adu": {c: [round(min(v), 1), round(max(v), 1)] for c, v in light.items()},
            "noise_rel": {c: round(math.sqrt(v), 6) for c, v in sorted(noise.items())},
            "noise_expected_rel": {c: round(math.sqrt(v), 6) for c, v in sorted(expected.items())},
            "clipped_fraction": left,
            "pedestal": {k: pedestal.manifest.get(k) for k in ("kind", "id", "sha256")},
            "panel": panel,
            "warnings": warnings,
        },
    )


def build(
    folder: Path,
    kind: Kind,
    *,
    pedestal: Master | None = None,
    turn_after: int | None = None,
    exposure_s: float | None = None,
) -> Master:
    """The master of the *kind* frames under *folder*, which is only read.

    Frames of the other kinds are ignored. Broken files and saturated flats are left out and
    named in the manifest; anything else that does not belong raises :class:`CalibrationError`.

    *pedestal*: for a flat, a master bias, or a master dark of the flats' exposure.
    *turn_after*: how many flats came before the panel was turned; without it, a complete set
    in ARGOS's ``calibration.json`` says so.
    *exposure_s*: for a bias or a dark, the exposure to use when the folder holds several.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown kind: {kind}")
    if kind == "flat" and exposure_s is not None:
        raise ValueError("a flat is made of all its exposures")
    folder = Path(folder)
    if not folder.is_dir():
        raise CalibrationError("The folder of calibration frames does not exist.")
    frames, left_out = _read_folder(folder, kind)
    if exposure_s is not None:
        frames = [f for f in frames if math.isclose(f.exposure_s, exposure_s, rel_tol=1e-6)]
    what = f"{kind} frames" + ("" if exposure_s is None else f" of {exposure_s:g} s")
    _enough(frames, what, left_out)
    _check_alike(frames, kind)
    bayer, shape = frames[0].bayer, frames[0].shape
    if bayer and (shape[0] % 2 or shape[1] % 2):
        raise CalibrationError(f"A colour frame of an odd size: {_text(shape)}")
    if kind == "flat":
        ours = _check_pedestal(pedestal, frames)
        sets = read_sets(folder, []) or read_sets(folder.parent, [])
        frames, data, found = _flat_master(frames, ours, turn_after, sets, left_out)
    else:
        frames, data, found = _offset_master(frames, kind, left_out)
    settings = Settings.of_frames(frames).to_manifest()
    if kind != "flat":
        settings["focus_step"] = None  # no light: the focus does not matter
    dates = [f.when for f in frames if f.when is not None]
    manifest = {
        "schema": SCHEMA,
        "kind": kind,
        **settings,
        "exposures_s": sorted({f.exposure_s for f in frames}),
        "frames": len(frames),
        "rejected": len(left_out),
        "warnings": [],
        **found,
        "taken_utc": min(dates).isoformat(timespec="seconds") if dates else None,
        "created_utc": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        "software": SOFTWARE_ID,
        "sources": [Path(f.name).as_posix() for f in frames],
        "left_out": left_out,
    }
    return Master(data, manifest)
