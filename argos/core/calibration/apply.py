"""A raw frame to the green plane that photometry measures, calibrated or not. Qt-free.

The only place where masters are applied: live photometry and a re-run must call the same
function. Without masters the plane is :func:`~argos.core.imaging.green.green_plane`, bit for bit.

With masters, each green pixel is ``(raw - pedestal) / flat`` and the two greens of a tile are
averaged, as without them. What depends on the masters alone is computed once per run, so a
frame costs about the same with and without them.

- The saturation test needs the raw plane: a flat lowers a saturated pixel in a bright corner.
- The black level is gone from a calibrated plane: the noise model must use ``black_adu`` 0.
- A whole S30 Pro frame may sit about 3 ADU above or below the master's level. The sky
  annulus removes it from a star; it is not corrected here.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from argos.core.calibration.master import CalibrationError, Master, differences
from argos.core.imaging.green import green_plane, on_green_diagonal

#: Below this response the flat says nothing of a pixel (dead, or shaded by dust): it is left
#: undivided rather than multiplied by a large number.
MIN_RESPONSE = 0.2


@dataclass(frozen=True)
class SciencePlane:
    #: What is measured.
    green: np.ndarray
    #: For the saturation test only. The same array as ``green`` without masters.
    raw_green: np.ndarray
    calibrated: bool


@dataclass(frozen=True)
class FrameCalibration:
    """The masters of a run, ready to use: ``green = w1 * G1 + w2 * G2 - offset``."""

    #: Of the raw frames, as :func:`on_green_diagonal` lays them out.
    shape: tuple[int, int]
    w1: np.ndarray
    w2: np.ndarray
    offset: np.ndarray
    #: ``{"kind", "id", "sha256"}`` of each master, for the record of the run.
    masters: tuple[dict[str, str | None], ...]
    #: Green pixels the flat could not correct (:data:`MIN_RESPONSE`).
    undivided: int = 0


def prepare(pedestal: Master, flat: Master | None = None) -> FrameCalibration:
    """*pedestal*: a master dark of the frames' exposure, or a master bias.

    That the masters fit the frames is for :func:`argos.core.calibration.library.match`; here
    they must only fit each other.
    """
    if pedestal.kind not in ("bias", "dark"):
        raise CalibrationError(f"A master {pedestal.kind} is not a pedestal.")
    masters = [pedestal]
    if flat is not None:
        if flat.kind != "flat":
            raise CalibrationError(f"A master {flat.kind} is not a flat.")
        # As a bias: the dark has the exposure of the frames, not that of the flat.
        found = differences("bias", pedestal.settings, flat.settings)
        if found:
            raise CalibrationError(
                f"The master {pedestal.kind} and the flat differ: {'; '.join(found)}"
            )
        masters.append(flat)
    bayer = pedestal.settings.bayer
    level, _ = on_green_diagonal(pedestal.data, bayer)
    shape = (level.shape[0], level.shape[1])
    dark1, dark2 = _greens(level)
    undivided = 0
    if flat is None:
        w1 = w2 = np.full(dark1.shape, 0.5, dtype=np.float32)
    else:
        weights = []
        for response in _greens(on_green_diagonal(flat.data, bayer)[0]):
            good = response >= MIN_RESPONSE
            undivided += int(good.size - np.count_nonzero(good))
            weights.append(np.float32(0.5) / np.where(good, response, np.float32(1.0)))
        w1, w2 = weights
    return FrameCalibration(
        shape=shape,
        w1=w1,
        w2=w2,
        offset=w1 * dark1 + w2 * dark2,
        masters=tuple({k: m.manifest.get(k) for k in ("kind", "id", "sha256")} for m in masters),
        undivided=undivided,
    )


def science_plane(raw: np.ndarray, calibration: FrameCalibration | None = None) -> SciencePlane:
    """*raw*: one raw frame, already through :func:`on_green_diagonal` as for ``green_plane``."""
    raw_green = green_plane(raw)
    if calibration is None:
        return SciencePlane(raw_green, raw_green, False)
    if raw.shape != calibration.shape:
        raise CalibrationError(
            f"The frame is {raw.shape[1]} x {raw.shape[0]}, "
            f"the masters {calibration.shape[1]} x {calibration.shape[0]}"
        )
    g1, g2 = _greens(raw)
    green = g1 * calibration.w1
    green += g2 * calibration.w2
    green -= calibration.offset
    return SciencePlane(green, raw_green, True)


def _greens(mosaic: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The main diagonal of each tile, as :func:`green_plane` takes it."""
    h, w = (n - n % 2 for n in mosaic.shape)
    a = mosaic[:h, :w]
    return a[0::2, 0::2].astype(np.float32), a[1::2, 1::2].astype(np.float32)
