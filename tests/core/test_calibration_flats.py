"""The exposure search and the checks of a flat (design 09), on synthetic light."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from argos.core.calibration import flats
from argos.core.hardware import catalog

S30 = flats.Limits.of_profile(catalog.S30_PRO)
#: Relative brightness of a white screen in each colour.
WHITE = {"G": 1.0, "R": 0.6, "B": 0.8}


def _frame(
    exposure_s: float,
    rate: float,
    *,
    seed: int = 0,
    pedestal: float = 1024.0,
    colours: dict[str, float] = WHITE,
    shape: tuple[int, int] = (240, 160),
    light: np.ndarray | float = 1.0,
    bands: float = 0.0,
    along: int = 0,
) -> np.ndarray:
    """A GRBG frame, 12 bits × 16, with shot noise at 0.228 e-/ADU."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[-1 : 1 : shape[0] * 1j, -1 : 1 : shape[1] * 1j]
    signal = rate * exposure_s * light * (1.0 - 0.05 * (x * x + y * y))
    signal = signal * (1.0 + bands * np.sin(18 * (y, x)[along] + rng.uniform(0, 6.28)))
    mosaic = np.empty(shape)
    for i, colour in enumerate("GRBG"):
        mosaic[i // 2 :: 2, i % 2 :: 2] = colours[colour]
    signal = signal * mosaic
    adu = pedestal + signal + rng.normal(0, 1, shape) * np.sqrt(signal / 0.228 + 150)
    return (np.clip(np.round(adu / 16), 0, 4095) * 16).astype(np.uint16)


def _measure(*args, limits=S30, **kwargs) -> flats.FlatMeasure:
    return flats.measure(_frame(*args, **kwargs), "GRBG", limits)


def _search(first_s: float, rate: float, **kwargs) -> tuple[str, float, int, float]:
    exposure = first_s
    for n in range(1, flats.MAX_TEST_FRAMES + 1):
        m = _measure(exposure, rate, seed=n, **kwargs)
        step = flats.next_exposure(exposure, m, S30)
        if step.verdict != "expose":
            return step.verdict, exposure, n, m.level
        exposure = step.exposure_s
    return "expose", exposure, n, m.level


@pytest.mark.parametrize("pedestal", [1024.0, 1072.0, 1600.0])
@pytest.mark.parametrize(
    ("first_s", "times_too_bright"),
    [(1.0, 100.0), (1.0, 10.0), (1.0, 2.0), (1.0, 1.0), (1.0, 0.1), (0.1, 0.01)],
)
def test_the_level_is_reached_in_five_frames_or_fewer(first_s, times_too_bright, pedestal):
    """From 100 times too bright to 100 times too dark, with a pedestal not quite known."""
    rate = times_too_bright * 28_976 / first_s
    verdict, _exposure, frames, level = _search(first_s, rate, pedestal=pedestal)
    assert verdict == "ok" and frames <= 5
    assert flats.TARGET_ADU[0] <= level <= flats.TARGET_ADU[1]


def test_the_pedestal_and_the_limits_come_from_the_profile():
    other = dataclasses.replace(catalog.S30_PRO, black_level_adu=9000.0, linearity_max_adu=40000)
    limits = flats.Limits.of_profile(other)
    assert (limits.pedestal, limits.linearity) == (9000.0, 40000.0)
    m = _measure(1.0, 6_000.0, pedestal=9000.0, limits=limits)
    step = flats.next_exposure(1.0, m, limits)
    assert step.exposure_s == pytest.approx(21_000 / (6_000 * 0.966), rel=0.02)


def test_light_out_of_reach_asks_the_observer():
    assert _search(1.0, 1e8)[0] == "too_bright"  # still saturated at 0.01 s
    assert _search(1.0, 6e6)[0] == "too_bright"  # measured at 0.01 s, or known before
    assert _search(1.0, 200.0)[0] == "too_dark"  # 145 s would be needed


def test_a_colour_that_clips_before_green_is_in_range_is_said():
    verdict, *_ = _search(1.0, 28_976.0, colours={"G": 1.0, "R": 0.5, "B": 2.5})
    assert verdict == "saturated"


def test_the_brightest_colour_lowers_the_aim():
    verdict, _t, _n, level = _search(0.5, 28_976.0, colours={"G": 1.0, "R": 0.5, "B": 1.65})
    assert verdict == "ok" and 26_000 <= level < 29_500


def test_measure_reads_each_colour():
    m = _measure(1.0, 28_976.0)
    assert m.level == m.levels["G"]
    for colour, share in WHITE.items():
        assert m.levels[colour] - 1024 == pytest.approx(28_976 * share * 0.966, rel=0.02)
    mono = flats.measure(_frame(1.0, 20_000.0, colours=dict.fromkeys("GRB", 1.0)), None, S30)
    assert set(mono.levels) == {"L"} and mono.level == mono.levels["L"]


def test_check_names_what_is_wrong():
    reference = _measure(1.0, 29_000.0, seed=1)

    def problem(rate=29_000.0, **kwargs):
        return flats.check(_measure(1.0, rate, seed=2, **kwargs), reference, S30)

    assert problem() is None
    assert problem(pedestal=1024.0 + 6.5) is None  # the S30 Pro's two levels
    assert problem(rate=29_000 * 1.01) is None
    assert problem(rate=29_000 * 1.04) == "unstable"
    assert problem(rate=29_000 * 0.96) == "unstable"
    assert problem(rate=40_000.0) == "too_bright"
    assert problem(rate=20_000.0) == "too_dark"
    assert problem(colours={**WHITE, "B": 1.9}) == "saturated"


@pytest.mark.parametrize("along", [0, 1])  # a Seestar's sensor lines are the frame's columns
def test_bands_are_found_on_both_axes(along):
    reference = _measure(1.0, 29_000.0, seed=1, bands=0.03, along=along)
    m = _measure(1.0, 29_000.0, seed=5, bands=0.03, along=along)
    assert flats.check(m, reference, S30) == "flicker"


def test_a_fixed_pattern_is_not_a_flicker():
    y = np.linspace(-1, 1, 240)[:, None]
    x = np.linspace(-1, 1, 160)[None, :]
    pattern = 1.0 + 0.05 * np.sin(18 * y) + 0.3 * x  # the same in every frame
    a = _measure(1.0, 29_000.0, seed=1, light=pattern)
    b = _measure(1.0, 29_000.0, seed=2, light=pattern)
    assert flats.check(b, a, S30) is None


def _position(light, seeds):
    return [_measure(1.0, 29_000.0, seed=s, light=light) for s in seeds]


def test_evenness_ignores_the_telescope_and_takes_the_plane_apart():
    y, x = np.mgrid[-1:1:240j, -1:1:160j]
    even = flats.compare_positions(_position(1.0, range(4)), _position(1.0, range(10, 14)))
    assert even.ok and even.evenness_pct < 0.5 and even.slope_pct < 0.5
    # A straight slope of the panel, 4 % edge to edge, turned by a quarter turn.
    sloped = flats.compare_positions(
        _position(1 + 0.02 * x, range(4)), _position(1 + 0.02 * y, range(10, 14))
    )
    # Half of it would stay in the flats: refused.
    assert not sloped.ok and sloped.evenness_pct < 0.5
    assert sloped.disagreement_pct == pytest.approx(sloped.slope_pct / 2)
    assert sloped.slope_pct == pytest.approx(100 * 0.04 * 2**0.5, rel=0.1)
    # A curved one is not a plane: 0.04 (x² - y²), 95 % of the field within about 3.4 %.
    curved = flats.compare_positions(
        _position(1 + 0.04 * x * x, range(4)), _position(1 + 0.04 * y * y, range(10, 14))
    )
    assert not curved.ok and curved.evenness_pct == pytest.approx(3.0, abs=0.6)


def test_a_frame_that_is_not_raw_is_refused():
    with pytest.raises(ValueError):
        flats.measure(np.zeros((100, 100), np.float32), None, S30)
