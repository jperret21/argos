"""Pixels the telescope repaired before ARGOS received the frame (S86).

The Seestar S30 Pro replaces a fixed set of bad pixels (8 464, 0.1 % of the sensor, the
same on three nights) by the mean of their four nearest same-colour neighbours. Under a
star's core that mean is far too low: on RR Lyr 2026-09-25 stars centred within 0.5
green px of one read 0.1 mag too faint, and scatter twice as much out to 1 px. The star's
light is lost, so the point can only be flagged.

The set is found in the frames themselves. The camera's data are multiples of 16; a
repaired pixel is a plain mean, so three times in four it is not, and it equals its
neighbours' mean in *every* frame.
"""

from __future__ import annotations

import numpy as np

#: A star whose aperture centre is this near a repaired green pixel is flagged (green px).
REPAIRED_RADIUS_PX = 1.0
#: The camera's 12-bit data are stored × 16.
_STEP = 16
#: A frame with more off-step pixels than this is not such data (another camera, a
#: calibrated or registered file): nothing can be told from it.
_MAX_OFF_STEP = 0.01
#: Frames that refine the set; the later ones are not read.
_FRAMES = 12


class RepairedPixels:
    """The repaired pixels of one camera, learnt from its raw frames as they come."""

    def __init__(self) -> None:
        self._always_mean: np.ndarray | None = None
        self._off_step: np.ndarray | None = None
        self._frames = 0
        self._green = np.empty((0, 2), dtype=np.float32)

    def add(self, raw: np.ndarray) -> None:
        """Learn from one raw frame. The first gives about three quarters of the set."""
        if self._always_mean is not None and self._always_mean.shape != raw.shape:
            self.__init__()  # type: ignore[misc]  # another camera or orientation
        if self._frames >= _FRAMES or raw.ndim != 2 or min(raw.shape) < 6:
            return
        a = np.asarray(raw).astype(np.int32)
        off_step = (a % _STEP) != 0
        if np.count_nonzero(off_step) > _MAX_OFF_STEP * off_step.size:
            return
        mean = np.zeros(a.shape, dtype=bool)
        around = a[:-4, 2:-2] + a[4:, 2:-2] + a[2:-2, :-4] + a[2:-2, 4:]
        mean[2:-2, 2:-2] = np.abs(4 * a[2:-2, 2:-2] - around) < 4
        if self._always_mean is None or self._off_step is None:
            self._always_mean, self._off_step = mean, off_step
        else:
            self._always_mean &= mean
            self._off_step |= off_step
        self._frames += 1
        y, x = np.nonzero(self._always_mean & self._off_step)
        green = (x % 2) == (y % 2)  # the diagonal ``green_plane`` averages
        self._green = np.column_stack((x[green] // 2, y[green] // 2)).astype(np.float32)

    def __len__(self) -> int:
        return len(self._green)

    def near(self, x: float, y: float, radius: float = REPAIRED_RADIUS_PX) -> bool:
        """Is a repaired pixel within *radius* of ``(x, y)``, in green px?"""
        if not len(self._green):
            return False
        d2 = (self._green[:, 0] - x) ** 2 + (self._green[:, 1] - y) ** 2
        return bool(d2.min() <= radius * radius)

    def stars_on(self, wcs, stars) -> frozenset[str]:
        """Keys of the *stars* that ``wcs`` places on a repaired pixel."""
        if not len(self._green):
            return frozenset()
        return frozenset(
            s.key()
            for s in stars
            if self.near(*map(float, wcs.world_to_pixel_deg(s.ra_deg, s.dec_deg)))
        )


def ensemble_exclusion(
    repaired: frozenset[str],
    comparisons: frozenset[str],
    excluded: frozenset[str],
    min_comps: int,
) -> tuple[frozenset[str], bool]:
    """``(stars to leave out of the frame's ensemble, is the zero point doubtful)`` (S88).

    A comparison on a repaired pixel is left out, unless fewer than *min_comps* would
    remain: it then stays in, and the frame's points are to be flagged suspect.
    *excluded* (S69) is left out in any case.
    """
    usable = comparisons - excluded
    if len(usable - repaired) >= min_comps:
        return excluded | repaired, False
    return excluded, bool(usable & repaired)
