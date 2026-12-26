"""S86: the pixels the telescope repaired, found in its own frames."""

from __future__ import annotations

import numpy as np

from argos.core.imaging.repaired import RepairedPixels, ensemble_exclusion

#: (y, x): two on the green diagonal of a GRBG frame, one red.
REPAIRED = [(40, 60), (81, 33), (50, 71)]


def _frame(seed: int, repair=REPAIRED) -> np.ndarray:
    """12-bit data × 16 with sky noise, the *repair* pixels replaced by their mean."""
    rng = np.random.default_rng(seed)
    a = (np.clip(rng.normal(80, 8, (120, 100)), 0, 4095).astype(np.int64) * 16).astype(np.uint16)
    for y, x in repair:
        around = [int(a[y - 2, x]), int(a[y + 2, x]), int(a[y, x - 2]), int(a[y, x + 2])]
        a[y, x] = sum(around) // 4
    return a


def _learnt(frames: int = 12, **kwargs) -> RepairedPixels:
    found = RepairedPixels()
    for seed in range(frames):
        found.add(_frame(seed, **kwargs))
    return found


def test_the_repaired_green_pixels_are_found_and_only_them():
    found = _learnt()
    assert len(found) == 2
    assert found.near(30.0, 20.0) and found.near(16.0, 40.0)
    assert found.near(30.0, 20.9) and not found.near(30.0, 21.1)
    assert not found.near(35.0, 25.0)  # the red one: the green plane never reads it


def test_ordinary_frames_have_none():
    assert len(_learnt(repair=[])) == 0


def test_data_that_are_not_multiples_of_16_say_nothing():
    found = RepairedPixels()
    found.add(_frame(0) + np.arange(100, dtype=np.uint16))
    assert len(found) == 0 and not found.near(30.0, 20.0)


def test_another_sensor_shape_starts_again():
    found = _learnt()
    found.add(np.full((60, 80), 1600, dtype=np.uint16))
    assert len(found) == 0


def test_a_calibrated_float_frame_is_accepted_and_ignored():
    found = RepairedPixels()
    found.add(np.random.default_rng(1).random((60, 80)).astype(np.float32) * 60000)
    assert len(found) == 0


def test_a_comparison_on_a_repaired_pixel_leaves_the_ensemble_if_enough_remain_s88():
    comps, none = frozenset("abc"), frozenset()
    assert ensemble_exclusion(none, comps, none, 2) == (none, False)
    assert ensemble_exclusion(frozenset("a"), comps, none, 2) == (frozenset("a"), False)
    # two would remain fewer than the minimum: kept, and the frame is doubtful
    assert ensemble_exclusion(frozenset("ab"), comps, none, 2) == (none, True)
    assert ensemble_exclusion(frozenset("a"), comps, frozenset("b"), 2) == (frozenset("b"), True)
    # a target on a repaired pixel is no reason to doubt the zero point
    assert ensemble_exclusion(frozenset("t"), frozenset("a"), none, 2) == (none, False)
