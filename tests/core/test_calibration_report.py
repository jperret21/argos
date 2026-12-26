"""tools/calibration_report.py, on synthetic frames whose every number is known."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

_PATH = Path(__file__).resolve().parents[2] / "tools" / "calibration_report.py"
_SPEC = importlib.util.spec_from_file_location("calibration_report", _PATH)
report = importlib.util.module_from_spec(_SPEC)
sys.modules["calibration_report"] = report  # its dataclasses look themselves up here
_SPEC.loader.exec_module(report)

SHAPE = (512, 384)
PEDESTAL, READ_ADU, GAIN, JUMP = 1072.0, 18.0, 0.228, 6.5
#: The 16 ADU step is part of the noise of a frame.
NOISE_ADU = float(np.hypot(READ_ADU, 16 / np.sqrt(12)))
UPPER = (1, 0, 1, 0, 1, 0, 1, 0, 1, 1)
START = datetime(2026, 1, 1, 20)


class Folder:
    """Writes frames as ARGOS does, one every 10 s."""

    def __init__(self, root: Path) -> None:
        self.root, self.n = root, 0
        self.rng = np.random.default_rng(5)

    def add(
        self,
        kind: str,
        *,
        offset: float = 0.0,
        light: np.ndarray | float = 0.0,
        exposure_s: float = 0.01,
        gain: int | None = 80,
        shape: tuple[int, int] = SHAPE,
        read: float = READ_ADU,
        temperature: float | None = 24.0,
        folder: str | None = None,
        **cards,
    ) -> Path:
        self.n += 1
        electrons = self.rng.poisson(np.broadcast_to(np.asarray(light) * GAIN, shape))
        adu = PEDESTAL + offset + electrons / GAIN + self.rng.normal(0, read, shape)
        raw = (np.clip(np.round(adu / 16), 0, 4095) * 16).astype(np.uint16)
        header = fits.Header()
        header["IMAGETYP"] = f"{kind.capitalize()} Frame"
        header["DATE-OBS"] = (START + timedelta(seconds=10 * self.n)).isoformat()
        header["EXPTIME"] = exposure_s
        if gain is not None:
            header["GAIN"] = gain
        header["EGAIN"], header["RDNOISE"] = 0.8, 99.0  # wrong on purpose: never used
        if temperature is not None:
            header["CCD-TEMP"] = temperature
        header["TELESCOP"], header["INSTRUME"] = "ZWO Seestar S30 Pro", "IMX585"
        header["BAYERPAT"] = "GRBG"
        header["FILTER"] = "IR" if kind == "flat" else "Dark"
        header["OBSERVER"], header["SITELAT"] = "TST01", 12.3456
        header.update(cards)
        names = {"bias": "biases", "dark": "darks", "flat": "flats"}
        path = self.root / (folder or names.get(kind, kind)) / f"{kind}_{self.n:04d}.fit"
        path.parent.mkdir(parents=True, exist_ok=True)
        fits.writeto(path, raw, header)
        return path

    def biases(self, states=UPPER, **kwargs) -> None:
        for state in states:
            self.add("bias", offset=JUMP * state, **kwargs)

    def setup(self, turn_after: int | None = None) -> dict:
        found = report.build_report(self.root, turn_after)
        report.format_report(found)  # every shape of the result has a text
        json.dumps(found, allow_nan=False)
        assert len(found["setups"]) == 1
        return found["setups"][0]


@pytest.fixture
def folder(tmp_path) -> Folder:
    return Folder(tmp_path / "set")


def _light(level: float, shape=SHAPE, x_slope: float = 0.0, curve: float = 0.0) -> np.ndarray:
    """A white panel seen through a vignetting lens, in ADU on each colour of a GRBG frame."""
    y, x = np.mgrid[-1 : 1 : shape[0] * 1j, -1 : 1 : shape[1] * 1j]
    light = level * (1 - 0.05 * (x * x + y * y)) * (1 + x_slope * x) * (1 + curve * (x * x - y * y))
    light[0::2, 1::2] *= 0.6
    light[1::2, 0::2] *= 0.8
    return light


# -- pedestal, noise, jump, drift ---------------------------------------------------------


def test_bias_gives_pedestal_noise_and_the_two_levels(folder):
    folder.biases()
    s = folder.setup()
    jump = s["bias_groups"][0]["jump"]
    assert jump["value"] == pytest.approx(JUMP, abs=0.3)
    assert "known S30 Pro" in jump["note"]
    assert (jump["frames_upper"], jump["frames_lower"]) == (6, 4)
    assert jump["lower_adu"] == pytest.approx(PEDESTAL, abs=0.2)
    assert jump["upper_adu"] == pytest.approx(PEDESTAL + JUMP, abs=0.2)
    states = [f["state"] for f in s["bias_groups"][0]["each_frame"]]
    assert states == ["upper" if u else "lower" for u in UPPER]
    # One frame may be at either level: the pedestal is the middle, half the jump apart.
    assert s["pedestal"]["value"] == pytest.approx(PEDESTAL + JUMP / 2, abs=0.2)
    assert s["pedestal"]["uncertainty"] == pytest.approx(JUMP / 2, abs=0.2)
    assert s["pedestal"]["frames"] == 10
    assert s["read_noise_adu"]["value"] == pytest.approx(NOISE_ADU, rel=0.005)
    assert s["adu_step"] == 16


@pytest.mark.parametrize("jump", [0.0, 6.5, 60.0])
def test_a_jump_between_two_frames_is_not_noise(folder, jump):
    for state in (1, 0) * 4:
        folder.add("bias", offset=jump * state)
    noise = folder.setup()["read_noise_adu"]
    assert noise["value"] == pytest.approx(NOISE_ADU, rel=0.005)
    assert noise["uncertainty"] < 0.1


@pytest.mark.parametrize("pedestal", [0.0, 3.0, 8.0, 13.0])
def test_the_pedestal_is_not_rounded_to_the_16_adu_step(folder, pedestal):
    for _ in range(6):
        folder.add("bias", offset=pedestal)
    q = folder.setup()["pedestal"]
    assert q["value"] == pytest.approx(PEDESTAL + pedestal, abs=0.15)


def test_hot_pixels_change_neither_level_nor_noise(folder):
    hot = np.zeros(SHAPE)
    hot[::37, ::41] = 60_000.0
    for _ in range(6):
        folder.add("bias", light=hot)
    s = folder.setup()
    assert s["pedestal"]["value"] == pytest.approx(PEDESTAL, abs=0.15)
    assert s["read_noise_adu"]["value"] == pytest.approx(NOISE_ADU, rel=0.005)


def test_drift_is_measured_through_the_jump(folder):
    folder.biases()
    for i, state in enumerate((1, 1, 1, 1, 1, 1, 1, 0, 1, 0)):
        t = 24.0 + 0.15 * i
        folder.add(
            "dark", exposure_s=10.0, temperature=t, offset=-3.0 + 1.5 * (t - 24) + JUMP * state
        )
    s = folder.setup()
    dark = s["dark_groups"][0]
    assert dark["drift"]["value"] == pytest.approx(1.5, abs=4 * dark["drift"]["uncertainty"])
    assert dark["drift"]["value"] == pytest.approx(1.5, abs=0.2)
    assert "temperature followed time" in dark["drift"]["note"]
    assert (dark["jump"]["frames_upper"], dark["jump"]["frames_lower"]) == (8, 2)
    # Compared state by state: the 8/2 and 6/4 shares do not count. -3 + 1.5 × 0.675.
    level = s["dark_against_bias"][0]["level"]
    assert level["value"] == pytest.approx(-1.99, abs=0.3)
    assert level["uncertainty"] < 0.5
    assert "not_measured" in s["dark_current"]
    assert "0.00 degC only" in s["bias_groups"][0]["drift"]["not_measured"]


def test_dark_noise_above_the_bias_noise(folder):
    folder.biases()
    for _ in range(6):
        folder.add("dark", exposure_s=10.0, read=20.0)
    extra = folder.setup()["dark_against_bias"][0]["extra_variance"]
    assert extra["value"] == pytest.approx(20.0**2 - READ_ADU**2, abs=8)


def test_no_jump_is_invented(folder):
    rng = np.random.default_rng(0)
    seen = 0
    for _ in range(300):
        t = 24 + np.cumsum(rng.uniform(0, 0.3, 10))
        frames = [
            report.Frame(
                Path(), "", "bias", 0.01, 80, SHAPE, "", "", "", (), ti, None, "", level, 0.03
            )
            for ti, level in zip(t, 1.5 * t + rng.normal(0, 1.0, 10))
        ]
        seen += bool(report.fit_levels(frames).jump)
    assert seen <= 6


def test_few_frames_never_claim_a_sure_level(folder):
    folder.biases(states=(1, 0))
    s = folder.setup()
    assert "not_measured" in s["bias_groups"][0]["jump"]
    assert s["pedestal"]["uncertainty"] >= 0.45 * JUMP


# -- gain and flats -----------------------------------------------------------------------


def _flats(folder: Folder, n: int = 4, level: float = 28_000.0, **light) -> None:
    pattern = 1 + np.random.default_rng(9).normal(0, 0.01, SHAPE)  # the pixels' own response
    for i in range(n):
        flicker = 1.0 + 0.01 * (i % 2)
        folder.add("flat", light=_light(level * flicker, **light) * pattern, exposure_s=1.0)


def test_gain_from_flat_pairs(folder):
    folder.biases()
    _flats(folder, n=6)
    s = folder.setup()
    assert s["gain"]["value"] == pytest.approx(GAIN, rel=0.01)
    assert abs(s["gain"]["value"] - GAIN) < 4 * s["gain"]["uncertainty"]
    assert s["gain"]["frames"] == 6
    assert set(s["gain_by_colour"]) == {"G1", "G2", "R", "B"}
    assert s["read_noise"]["value"] == pytest.approx(NOISE_ADU * GAIN, rel=0.015)
    assert s["read_noise"]["unit"] == "e-"


def test_gain_needs_a_suitable_level(folder):
    folder.biases()
    _flats(folder, level=300.0)
    s = folder.setup()
    assert "too dark" in s["gain"]["not_measured"]
    assert "not_measured" in s["read_noise"]
    assert "value" in s["read_noise_adu"]


def test_clipped_flats_give_no_gain_and_are_called_saturated(folder):
    folder.biases()
    _flats(folder, level=90_000.0)
    s = folder.setup()
    assert "linearity" in s["gain"]["not_measured"]
    assert s["flats"]["saturation"]["ok"] is False
    assert s["flats"]["saturation"]["value"] > 50


def test_flats_without_bias_give_no_gain(folder):
    _flats(folder)
    s = folder.setup()
    assert "pedestal is not measured" in s["gain"]["not_measured"]
    assert s["pedestal"] == {"not_measured": "no bias frames"}
    assert "not measured here" in s["flats"]["pedestal_used"]


def test_nothing_is_taken_from_the_header(folder):
    """EGAIN 0.8 and RDNOISE 99 are in every header."""
    folder.biases()
    s = folder.setup()
    assert s["gain"] == {"not_measured": "no flats in this folder"}
    assert "not_measured" in s["read_noise"]
    assert s["flats"]["evenness"] == {"not_measured": "no flats in this folder"}


def _two_angles(folder: Folder, n: int = 10, **second) -> None:
    folder.biases()
    for light in ({}, second):
        for _ in range(n):
            folder.add("flat", light=_light(28_000.0, **light), exposure_s=1.0)


def test_slope_between_the_panel_angles(folder):
    _two_angles(folder, x_slope=0.02)
    f = folder.setup(turn_after=10)["flats"]
    # 4 % from edge to edge, 15/16 of it between the centres of the outer cells.
    assert f["slope"]["value"] == pytest.approx(3.75, abs=0.1)
    assert abs(f["slope"]["value"] - 3.75) < 5 * f["slope"]["uncertainty"]
    # A plane is removed before the angles are judged: this panel passes.
    assert f["panel_difference"]["verdict"] == "within the limit"
    assert f["saturation"]["ok"] is True


def test_a_curved_panel_is_above_3_mmag(folder):
    _two_angles(folder, curve=0.02)
    f = folder.setup(turn_after=10)["flats"]
    d = f["panel_difference"]
    assert d["verdict"] == "above the limit"
    assert d["value"] == pytest.approx(f["evenness"]["value"] * 10.857, rel=1e-3)
    # x² - y² passes 0.75 on 5 % of the field: 0.02 × 0.75 = 16 mmag.
    assert d["value"] == pytest.approx(16, abs=2.5)


def test_the_turn_is_never_guessed(folder):
    _two_angles(folder, n=3)
    assert "calibration.json" in folder.setup()["flats"]["evenness"]["not_measured"]
    sets = folder.root / "calibration.json"
    row = {"state": "stopped", "problem": None, "frames": 6, "frames_wanted": 20}
    sets.write_text(json.dumps({"flats": row}))
    assert "cannot be placed" in folder.setup()["flats"]["evenness"]["not_measured"]
    sets.write_text(json.dumps({"flats": row | {"state": "done", "frames_wanted": 6}}))
    f = folder.setup()["flats"]
    assert f["positions"] == {"frames": [3, 3], "source": "calibration.json, complete set"}
    assert "value" in f["evenness"]


# -- covered and uncovered ----------------------------------------------------------------


def test_uncovered_against_covered_darks(folder):
    y = np.mgrid[-1 : 1 : SHAPE[0] * 1j, 0 : 1 : SHAPE[1] * 1j][0]
    leak = 10.0 * (1 + y)  # 10 ADU on average, 20 at one end
    for cover, light in (("covered", 0.0), ("uncovered", leak)):
        for state in UPPER:
            folder.add(
                "dark",
                exposure_s=10.0,
                offset=JUMP * state,
                light=light,
                folder=f"darks_{cover}",
            )
    row = folder.setup()["light_leak"][0]
    assert row["level"]["value"] == pytest.approx(10.0, abs=0.4)
    assert abs(row["pattern"]["value"]) == pytest.approx(9.4, abs=2.5)
    assert row["pattern"]["frames"] == 20


# -- folders that are not tidy ------------------------------------------------------------


def test_mixed_and_broken_files(folder):
    folder.biases(states=(0, 0))
    folder.biases(states=(0, 0), exposure_s=0.02)
    folder.biases(states=(0, 0), gain=0)
    folder.biases(states=(0, 0), shape=(256, 128))
    folder.add("light", exposure_s=10.0)
    folder.add("bias", gain=None)
    folder.add("dark", folder="biases", exposure_s=10.0)
    cut = folder.add("bias")
    cut.write_bytes(cut.read_bytes()[:20_000])
    (folder.root / "biases" / "bad.fit").write_bytes(b"nothing")
    fits.writeto(folder.root / "biases" / "master.fit", np.zeros(SHAPE, np.float32))
    found = report.build_report(folder.root)
    text = report.format_report(found)
    assert len(found["setups"]) == 3
    assert [s["frames"]["bias"] for s in found["setups"]] == [4, 2, 2]
    # Two bias exposures are two groups, and the shortest is the pedestal.
    assert [g["exposure_s"] for g in found["setups"][0]["bias_groups"]] == [0.01, 0.02]
    reasons = " / ".join(sorted(s["reason"] for s in found["skipped"]))
    assert len(found["skipped"]) == 5, reasons
    for word in ("light frame", "no gain setting", "not raw 16-bit data", "cannot be read"):
        assert word in reasons
    assert any("folder says bias" in w for w in found["warnings"])
    assert "3 camera settings" in text


def test_one_bias_has_no_noise(folder):
    folder.add("bias", temperature=None)
    s = folder.setup()
    assert "at least 2 frames" in s["read_noise_adu"]["not_measured"]
    assert "no sensor temperature" in s["bias_groups"][0]["drift"]["not_measured"]


def test_command_line_reads_only_and_names_nobody(folder, tmp_path, capsys):
    folder.biases()

    def state() -> dict:
        files = sorted(p for p in folder.root.rglob("*") if p.is_file())
        return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}

    before = state()
    out = tmp_path / "out"
    assert report.main([str(folder.root), "--out", str(out)]) == 0
    assert state() == before
    text = (out / "calibration_report.txt").read_text(encoding="utf-8")
    data = (out / "calibration_report.json").read_text(encoding="utf-8")
    assert capsys.readouterr().out == text
    assert json.loads(data)["schema"] == report.SCHEMA
    for secret in ("TST01", "12.3456", str(tmp_path)):
        assert secret not in text + data
    with pytest.raises(SystemExit):
        report.main([str(folder.root), "--out", str(folder.root / "report")])
    assert state() == before


def test_empty_folder(tmp_path):
    (tmp_path / "set").mkdir()
    assert report.main([str(tmp_path / "set"), "--out", str(tmp_path / "out")]) == 1
