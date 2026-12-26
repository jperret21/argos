"""The one calibration function: the plain green plane without masters, the truth with them."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from argos.core.calibration.apply import prepare, science_plane
from argos.core.calibration.master import CalibrationError, Master, Settings
from argos.core.imaging.green import green_plane, on_green_diagonal
from argos.core.photometry.aperture import measure_aperture

SHAPE = (240, 200)
SETTINGS = Settings(
    telescope="ZWO Seestar S30 Pro", sensor="IMX585", shape=SHAPE, bayer="GRBG",
    binning="1", readout="", gain=80, offset=0, filter="IR", exposure_s=10.0,
)  # fmt: skip
ROWS, COLUMNS = np.mgrid[: SHAPE[0], : SHAPE[1]]
RNG = np.random.default_rng(5)
PEDESTAL = 1072.0 + RNG.normal(0, 4.0, SHAPE)
#: 30 % of vignetting from one corner to the other, and a pattern of 1 % from pixel to pixel.
RESPONSE = (1.15 - 0.3 * (ROWS / SHAPE[0] + COLUMNS / SHAPE[1]) / 2) * RNG.normal(1, 0.01, SHAPE)


def _master(kind: str, data: np.ndarray, **changes) -> Master:
    settings = dataclasses.replace(SETTINGS, shape=data.shape, **changes)
    manifest = {"kind": kind, "id": f"{kind}_1", "sha256": "0", **settings.to_manifest()}
    return Master(data.astype(np.float32), manifest)


def _star(x: float, y: float, flux: float = 60_000.0) -> np.ndarray:
    """The light of a star at green (x, y), on the full mosaic; *flux* on the green plane."""
    r2 = ((COLUMNS - 0.5) / 2 - x) ** 2 + ((ROWS - 0.5) / 2 - y) ** 2
    return flux * np.exp(-r2 / 2) / (2 * np.pi)


def test_without_masters_it_is_the_green_plane():
    raw = RNG.integers(0, 65_536, (241, 201)).astype(np.uint16)
    plane = science_plane(raw)
    assert plane.green.dtype == np.float32
    assert plane.green.tobytes() == green_plane(raw).tobytes()
    assert plane.raw_green is plane.green and not plane.calibrated


def test_masters_recover_the_light():
    light = 500.0 + _star(30.0, 40.0)
    raw = light * RESPONSE + PEDESTAL
    calibration = prepare(_master("dark", PEDESTAL), _master("flat", RESPONSE, exposure_s=1.0))
    plane = science_plane(raw, calibration)
    np.testing.assert_allclose(plane.green, green_plane(light), atol=0.02)
    np.testing.assert_array_equal(plane.raw_green, green_plane(raw))
    assert plane.calibrated and calibration.undivided == 0
    assert [m["id"] for m in calibration.masters] == ["dark_1", "flat_1"]


def test_a_pedestal_alone_is_only_subtracted():
    raw = 500.0 + PEDESTAL
    green = science_plane(raw, prepare(_master("bias", PEDESTAL))).green
    np.testing.assert_allclose(green, 500.0, atol=0.01)


def test_the_same_star_has_the_same_flux_over_the_field():
    calibration = prepare(_master("dark", PEDESTAL), _master("flat", RESPONSE))
    raw_flux, flux = [], []
    for x, y in ((20.0, 20.0), (50.3, 60.7), (80.0, 100.0)):
        raw = (500.0 + _star(x, y)) * RESPONSE + PEDESTAL
        plane = science_plane(raw, calibration)
        raw_flux.append(measure_aperture(plane.raw_green, x, y, 5, 8, 12).flux_adu)
        flux.append(measure_aperture(plane.green, x, y, 5, 8, 12).flux_adu)
    assert np.ptp(raw_flux) / np.mean(raw_flux) > 0.15
    np.testing.assert_allclose(flux, 60_000.0, rtol=1e-3)


@pytest.mark.parametrize("bayer", ["GRBG", "GBRG", "RGGB", "BGGR"])
def test_masters_follow_the_green_pixels_of_the_pattern(bayer):
    """An RGGB or BGGR frame loses its first column first: so must its masters."""
    light = np.full(SHAPE, 90_000.0)  # red and blue: wrong if ever used
    for i, colour in enumerate(bayer):
        if colour == "G":
            light[i // 2 :: 2, i % 2 :: 2] = 700.0
    raw, _ = on_green_diagonal(light * RESPONSE + PEDESTAL, bayer)
    masters = (_master("dark", PEDESTAL, bayer=bayer), _master("flat", RESPONSE, bayer=bayer))
    np.testing.assert_allclose(science_plane(raw, prepare(*masters)).green, 700.0, atol=0.05)


def test_a_dead_pixel_is_not_blown_up():
    flat = RESPONSE.copy()
    flat[10, 10], flat[21, 31] = 0.0, -0.01
    calibration = prepare(_master("dark", PEDESTAL), _master("flat", flat))
    green = science_plane(PEDESTAL + 5.0, calibration).green
    assert calibration.undivided == 2
    assert np.isfinite(green).all() and np.abs(green).max() < 10


def test_saturation_is_read_on_the_raw_plane():
    """Where the flat is above 1, a saturated star falls below the limit once divided."""
    x, y = 20.0, 20.0
    raw = np.minimum((500.0 + _star(x, y, 600_000.0)) * RESPONSE + PEDESTAL, 60_500.0)
    plane = science_plane(raw, prepare(_master("dark", PEDESTAL), _master("flat", RESPONSE)))
    settings = dict(sat_adu=60_000.0, plane_pixels=2)
    assert not measure_aperture(plane.green, x, y, 5, 8, 12, **settings).saturated
    phot = measure_aperture(plane.green, x, y, 5, 8, 12, peak_plane=plane.raw_green, **settings)
    assert phot.saturated and phot.peak_adu == pytest.approx(60_500.0)


def test_masters_that_do_not_fit_are_refused():
    dark, flat = _master("dark", PEDESTAL), _master("flat", RESPONSE)
    with pytest.raises(CalibrationError, match="not a pedestal"):
        prepare(flat)
    with pytest.raises(CalibrationError, match="not a flat"):
        prepare(dark, dark)
    with pytest.raises(CalibrationError, match="gain 80, not 100"):
        prepare(dark, _master("flat", RESPONSE, gain=100))
    with pytest.raises(CalibrationError, match="240 x 200, the masters 200 x 240"):
        science_plane(PEDESTAL.T, prepare(dark))
