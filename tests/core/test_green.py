"""Tests for the canonical green plane (Qt-free, no hardware)."""

from __future__ import annotations

import numpy as np
import pytest

from argos.core.imaging.debayer import VIEW_G, extract_plane
from argos.core.imaging.green import green_plane, green_shape, on_green_diagonal


def test_green_shape_is_half() -> None:
    assert green_shape(np.zeros((100, 80), np.uint16)) == (50, 40)


def test_green_shape_floors_odd_dims() -> None:
    # Odd dimensions floor-divide (the spare row/col is dropped on extraction).
    assert green_shape(np.zeros((101, 81), np.uint16)) == (50, 40)


def test_green_plane_is_g1_g2_average() -> None:
    # GRBG tile: G1 = [0::2, 0::2], G2 = [1::2, 1::2].
    raw = np.zeros((4, 4), np.uint16)
    raw[0::2, 0::2] = 100  # G1
    raw[1::2, 1::2] = 200  # G2
    g = green_plane(raw)
    assert g.dtype == np.float32
    assert g.shape == (2, 2)
    assert np.allclose(g, 150.0)  # (100 + 200) / 2


def test_green_plane_matches_extract_plane_grid() -> None:
    # The float (G1+G2)/2 plane must agree with the uint16 ``extract_plane(VIEW_G)``
    # sibling on the same grid, to within integer-floor vs float-round (≤1 ADU).
    rng = np.random.default_rng(0)
    raw = rng.integers(0, 60000, (64, 48), dtype=np.uint16)
    g = green_plane(raw)
    eg = extract_plane(raw, VIEW_G).astype(np.float32)
    assert g.shape == eg.shape
    assert float(np.max(np.abs(g - eg))) <= 1.0


def _mosaic(pattern: str) -> np.ndarray:
    """A 6×8 mosaic with R = 100, G = 200, B = 300."""
    level = {"R": 100, "G": 200, "B": 300}
    tile = np.array([[level[c] for c in pattern[:2]], [level[c] for c in pattern[2:]]])
    return np.tile(tile, (3, 4)).astype(np.uint16)


@pytest.mark.parametrize("pattern", ["GRBG", "GBRG", "RGGB", "BGGR"])
def test_the_green_plane_is_green_whatever_the_pattern(pattern):
    raw, laid_out = on_green_diagonal(_mosaic(pattern), pattern)
    assert np.all(green_plane(raw) == 200)
    np.testing.assert_array_equal(raw[:2, :2], _mosaic(laid_out)[:2, :2])


def test_bayer_offsets_shift_the_pattern():
    raw, laid_out = on_green_diagonal(_mosaic("GRBG"), "RGGB", x_offset=1)
    assert laid_out == "GRBG" and raw.shape == (6, 8)
    raw, laid_out = on_green_diagonal(_mosaic("GBRG"), "RGGB", y_offset=1.0)
    assert laid_out == "GBRG" and raw.shape == (6, 8)


@pytest.mark.parametrize("pattern", [None, "", "mono"])
def test_a_frame_without_a_known_pattern_is_untouched(pattern):
    mono = np.arange(48, dtype=np.uint16).reshape(6, 8)
    assert on_green_diagonal(mono, pattern)[0] is mono
