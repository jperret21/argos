"""Master bias, dark and flat, and their library, on synthetic frames whose truth is known."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from argos.core.calibration import flats, library
from argos.core.calibration.master import CalibrationError, Master, Settings, build
from tests.core.test_calibration_report import (
    JUMP,
    NOISE_ADU,
    PEDESTAL,
    SHAPE,
    UPPER,
    Folder,
    _light,
)

PATTERN = np.random.default_rng(3).normal(0, 3.0, SHAPE)  # the sensor's own, in ADU
RESPONSE = 1 + np.random.default_rng(4).normal(0, 0.01, SHAPE)


@pytest.fixture
def folder(tmp_path) -> Folder:
    return Folder(tmp_path / "set")


def _error(master: Master, truth: np.ndarray) -> np.ndarray:
    """What is left of the master without the truth, its level apart."""
    left = master.data - truth
    return left - np.median(left)


# -- bias and dark ------------------------------------------------------------------------


def test_accuracy_of_the_design_with_100_frames(folder):
    """Design 03, section 5: 1.23 ADU and no bad pixel left, where a median gives 5.3."""
    rng = np.random.default_rng(8)
    for i in range(100):
        rays = np.where(rng.random(SHAPE) < 1e-4, rng.uniform(300, 40_000, SHAPE), 0.0)
        folder.add("bias", offset=PATTERN + JUMP * (i % 5 < 2), light=rays, read=11.4)
    master = build(folder.root, "bias")
    error = _error(master, PATTERN)
    assert error.std() == pytest.approx(1.23, rel=0.03)
    assert np.abs(error).max() < 7
    assert master.manifest["noise_adu"] == pytest.approx(1.23, rel=0.03)
    assert (master.data.dtype, master.data.shape) == (np.float32, SHAPE)


@pytest.mark.parametrize("jump", [0.0, JUMP, 60.0])
@pytest.mark.parametrize("states", [UPPER, (1, 1, 1, 1, 1, 1, 1, 0, 1, 0)])
def test_the_jump_leaves_no_trace(folder, jump, states):
    for i, state in enumerate(states):
        warmer = 0.15 * i  # and 1.5 ADU/degC of drift, as in the first real darks
        offset = PATTERN + jump * state + 1.5 * (warmer - 0.675)
        folder.add("dark", offset=offset, exposure_s=10.0, temperature=24.0 + warmer)
    master = build(folder.root, "dark")
    m = master.manifest
    assert _error(master, PATTERN).std() == pytest.approx(NOISE_ADU / np.sqrt(10), rel=0.02)
    assert m["noise_adu"] == pytest.approx(m["noise_expected_adu"], rel=0.02)
    assert m["frame_noise_adu"] == pytest.approx(NOISE_ADU, rel=0.02)
    # One stated level, which does not depend on how many frames were at each.
    level = PEDESTAL + jump / 2
    assert m["level_adu"] == pytest.approx(level, abs=0.3)
    assert float(np.mean(master.data)) == pytest.approx(m["level_adu"], abs=0.2)
    assert m["level_err_adu"] >= 0.45 * jump
    assert "not a measure of the dark current" in m["level_note"]


def test_the_level_is_half_way_whatever_the_share_of_each(folder):
    folder.biases(states=(1, 1, 1, 1, 1, 1, 1, 0, 1, 0))
    m = build(folder.root, "bias").manifest
    assert m["level_adu"] == pytest.approx(PEDESTAL + JUMP / 2, abs=0.2)
    assert m["jump_adu"] == pytest.approx(JUMP, abs=0.3)


@pytest.mark.parametrize("n, at_once", [(3, 1), (5, 1), (10, 1), (10, 2), (30, 2)])
def test_cosmic_rays_are_rejected(folder, n, at_once):
    """Each frame has its rays; ``at_once``: how many frames are hit on the same pixels."""
    hit = np.zeros(SHAPE, dtype=bool)
    for i in range(n):
        rays = np.zeros(SHAPE)
        rays[(i // at_once) :: 40, 7::40] = 3_000.0 * (1 + i % 3)
        hit |= rays > 0
        folder.add("bias", offset=JUMP * (i % 2), light=rays)
    master = build(folder.root, "bias")
    error = _error(master, np.zeros(SHAPE))
    assert abs(error[hit].mean()) < 5 * NOISE_ADU / np.sqrt(n * hit.sum()) + 0.2
    assert np.abs(error[hit]).max() < 6 * NOISE_ADU / np.sqrt(n - at_once)
    assert master.manifest["clipped_fraction"] >= 0.99 * hit.sum() * at_once / (n * hit.size)


def test_bad_pixels_keep_their_value(folder):
    hot = np.zeros(SHAPE)
    hot[5::50, 5::50] = 9_000.0
    dead = np.zeros(SHAPE)
    dead[9::50, 9::50] = -PEDESTAL
    for _ in range(10):
        folder.add("dark", light=hot, offset=dead, exposure_s=10.0)
    data = build(folder.root, "dark").data
    assert data[hot > 0].mean() == pytest.approx(PEDESTAL + 9_000, rel=0.005)
    assert data[dead < 0].mean() < 10


def test_noise_below_the_adu_step_is_not_clipped(folder):
    """With 2 ADU of noise 0.6 % of the values lie one step of 16 ADU away: they are good values."""
    for _ in range(30):
        folder.add("bias", offset=3.0, read=2.0)
    master = build(folder.root, "bias")
    assert master.manifest["clipped_fraction"] == 0
    # Those that pass 1080 read 1088: the mean of what the camera gives.
    assert master.manifest["level_adu"] == pytest.approx(PEDESTAL + 16 * 0.0062, abs=0.2)


def test_the_gain_cards_are_never_used(tmp_path):
    made = []
    for name, cards in (("a", {}), ("b", {"EGAIN": 0.001, "RDNOISE": 1e6, "GAIN_E": 7.0})):
        folder = Folder(tmp_path / name)
        folder.biases(**cards)
        for _ in range(3):
            folder.add("flat", light=_light(28_000.0), exposure_s=1.0, **cards)
        bias = build(folder.root, "bias")
        made.append((bias.data, build(folder.root, "flat", pedestal=bias).data))
    for one, other in zip(*made):
        np.testing.assert_array_equal(one, other)


# -- what is refused ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "cards, reason",
    [
        ({"gain": 100}, "Mixed gain: 80 .*; 100 "),
        ({"shape": SHAPE[::-1]}, "Mixed shape: 384 x 512 .*; 512 x 384 "),
        ({"BAYERPAT": "RGGB"}, "Mixed Bayer pattern"),
        ({"FILTER": "IR"}, "Mixed filter"),
        ({"exposure_s": 20.0}, "Mixed exposure: 10 s .*; 20 s "),
        ({"TELESCOP": "ZWO Seestar S50"}, "Mixed telescope"),
        ({"OFFSET": 5}, "Mixed offset"),
        ({"XBINNING": 2}, "Mixed binning"),
        ({"folder": "darks_uncovered"}, "Mixed cover"),
        ({"CALSTAT": "D"}, "already calibrated"),
        ({"folder": "biases"}, "file says dark, its folder bias"),
        ({"gain": None}, "no gain setting"),
        ({"offset": 300.0}, "light reach the camera"),
    ],
)
def test_frames_that_do_not_belong_are_refused(folder, cards, reason):
    for _ in range(4):
        folder.add("dark", exposure_s=10.0)
    folder.add("dark", **({"exposure_s": 10.0} | cards))
    with pytest.raises(CalibrationError, match=reason):
        build(folder.root, "dark")


def test_darks_of_two_exposures_are_built_one_at_a_time(folder):
    for exposure, extra in ((10.0, 0.0), (20.0, 40.0)):
        for _ in range(5):
            folder.add("dark", exposure_s=exposure, offset=extra)
    with pytest.raises(CalibrationError, match="Say which exposure"):
        build(folder.root, "dark")
    for exposure, extra in ((10.0, 0.0), (20.0, 40.0)):
        m = build(folder.root, "dark", exposure_s=exposure).manifest
        assert (m["frames"], m["exposure_s"], m["exposures_s"]) == (5, exposure, [exposure])
        assert m["level_adu"] == pytest.approx(PEDESTAL + extra, abs=0.3)
    with pytest.raises(CalibrationError, match="0 usable dark frames of 5 s"):
        build(folder.root, "dark", exposure_s=5.0)


def test_flats_may_change_exposure_after_the_turn(folder):
    """ARGOS can change it then. Each flat is divided by its own light, so nothing shows."""
    folder.biases()
    for exposure, level in ((1.0, 26_000.0), (1.5, 31_000.0)):
        for _ in range(5):
            folder.add("flat", light=_light(level) * RESPONSE, exposure_s=exposure)
    bias = build(folder.root, "bias")
    master = build(folder.root, "flat", pedestal=bias, turn_after=5)
    assert master.manifest["exposures_s"] == [1.0, 1.5]
    assert master.manifest["panel"]["frames"] == [5, 5]
    assert _shape_error(master, _flat_truth()) < 0.001
    for _ in range(3):
        folder.add("dark", exposure_s=1.0)
    dark = build(folder.root, "dark")
    with pytest.raises(CalibrationError, match="exposure 1 s, not 1.5 s"):
        build(folder.root, "flat", pedestal=dark, turn_after=5)


def test_float_data_and_light_frames_are_refused(folder):
    folder.biases()
    path = folder.add("light", exposure_s=10.0)
    with pytest.raises(CalibrationError, match="light frame"):
        build(folder.root, "bias")
    path.unlink()
    fits.writeto(folder.root / "biases" / "calibrated.fit", np.zeros(SHAPE, np.float32))
    with pytest.raises(CalibrationError, match="calibrated.fit: .*"):
        build(folder.root, "bias")


def test_float_data_named_as_a_bias(folder):
    folder.biases()
    header = fits.Header({"IMAGETYP": "Bias Frame", "EXPTIME": 0.01, "GAIN": 80})
    fits.writeto(folder.root / "biases" / "x.fit", np.zeros(SHAPE, np.float32), header)
    with pytest.raises(CalibrationError, match="not raw 16-bit data"):
        build(folder.root, "bias")


def test_broken_files_are_left_out_and_named(folder):
    folder.biases(states=(0, 0, 0))
    (folder.root / "biases" / "bad.fit").write_bytes(b"nothing")
    cut = folder.add("bias")
    cut.write_bytes(cut.read_bytes()[:20_000])
    m = build(folder.root, "bias").manifest
    assert (m["frames"], m["rejected"]) == (3, 2)
    assert {r["file"] for r in m["left_out"]} == {"biases/bad.fit", f"biases/{cut.name}"}
    (folder.root / m["sources"][0]).unlink()
    with pytest.raises(CalibrationError, match="2 usable bias frames, at least 3 .*bad.fit"):
        build(folder.root, "bias")


def test_no_frames(tmp_path):
    with pytest.raises(CalibrationError, match="does not exist"):
        build(tmp_path / "nowhere", "bias")
    with pytest.raises(CalibrationError, match="0 usable dark frames"):
        build(tmp_path, "dark")


# -- flats --------------------------------------------------------------------------------


def _flats(folder: Folder, n: int, level: float = 28_000.0, **light) -> None:
    for i in range(n):
        light_now = _light(level * (1 + 0.01 * (i % 3)), **light)
        folder.add("flat", light=light_now * RESPONSE, offset=JUMP * (i % 2), exposure_s=1.0)


def _shape_error(master: Master, truth: np.ndarray) -> float:
    """Largest error of G1 on 8 x 8 parts of the field, noise averaged out."""
    ratio = (master.data / truth)[0::2, 0::2]
    return float(np.abs(ratio.reshape(8, 32, 8, 24).mean(axis=(1, 3)) - 1).max())


def _flat_truth(**light) -> np.ndarray:
    """1 on average in each colour."""
    truth = _light(1.0, **light) * RESPONSE
    for parts in flats.colours(truth, "GRBG").values():
        mean = np.mean([p.mean() for p in parts])
        for part in parts:
            part /= mean
    return truth


def test_flat_without_pedestal_and_even_in_each_colour(folder):
    folder.biases()
    _flats(folder, 12)
    bias = build(folder.root, "bias")
    master = build(folder.root, "flat", pedestal=bias)
    m = master.manifest
    for colour, parts in flats.colours(master.data, "GRBG").items():
        error = np.concatenate(
            [(p - t).ravel() for p, t in zip(parts, flats.colours(_flat_truth(), "GRBG")[colour])]
        )
        assert np.mean([p.mean() for p in parts]) == pytest.approx(1.0, abs=2e-4)
        assert error.std() == pytest.approx(m["noise_expected_rel"][colour], rel=0.05)
        assert m["noise_rel"][colour] == pytest.approx(m["noise_expected_rel"][colour], rel=0.05)
    # The shape is not flattened by the pedestal: the corner is 10 % below the centre.
    assert _shape_error(master, _flat_truth()) < 6e-4
    assert m["panel"] is None and "not known" in m["warnings"][0]
    assert m["light_adu"]["G"][0] == pytest.approx(0.967 * 28_000, rel=0.01)


def test_two_panel_angles_count_equally(folder):
    """4 flats with the panel's slope one way and 12 the other way: the slope cancels."""
    folder.biases()
    _flats(folder, 4, x_slope=0.03)
    _flats(folder, 12, x_slope=-0.03)
    bias = build(folder.root, "bias")
    master = build(folder.root, "flat", pedestal=bias, turn_after=4)
    truth = _flat_truth()
    assert _shape_error(master, truth) < 1e-3
    panel = master.manifest["panel"]
    assert (panel["frames"], panel["source"]) == ([4, 12], "given")
    assert panel["slope_pct"] == pytest.approx(11.25, abs=0.3)
    assert "differ by" in master.manifest["warnings"][0]
    # Every flat counted the same: half of the slope (12 - 4 of 16) would stay.
    plain = build(folder.root, "flat", pedestal=bias)
    assert _shape_error(plain, truth) > 1e-2
    with pytest.raises(CalibrationError, match="does not cut 16 in two"):
        build(folder.root, "flat", pedestal=bias, turn_after=16)


def test_the_angles_come_from_a_complete_set(folder):
    folder.biases()
    _flats(folder, 8)
    row = {"state": "done", "problem": None, "frames": 8, "frames_wanted": 8}
    (folder.root / "calibration.json").write_text(json.dumps({"flats": row}))
    bias = build(folder.root, "bias")
    for where in (folder.root, folder.root / "flats"):
        master = build(where, "flat", pedestal=bias)
        assert master.manifest["panel"]["frames"] == [4, 4]
        assert master.manifest["warnings"] == []


def test_saturated_flats_are_refused(folder):
    folder.biases()
    _flats(folder, 4)
    bias = build(folder.root, "bias")
    bright = folder.add("flat", light=_light(55_000.0), exposure_s=1.0)
    m = build(folder.root, "flat", pedestal=bias).manifest
    assert (m["frames"], m["rejected"]) == (4, 1)
    assert m["left_out"][0]["file"] == f"flats/{bright.name}"
    assert "saturated" in m["left_out"][0]["reason"]
    for path in (folder.root / "flats").iterdir():
        if path != bright:
            path.unlink()
    for _ in range(4):
        folder.add("flat", light=_light(55_000.0), exposure_s=1.0)
    with pytest.raises(CalibrationError, match="0 usable flats.*saturated"):
        build(folder.root, "flat", pedestal=bias)


def test_the_pedestal_of_a_flat_must_match(folder, tmp_path):
    folder.biases()
    _flats(folder, 3)
    for exposure_s in (1.0, 10.0):
        for _ in range(3):
            folder.add("dark", exposure_s=exposure_s, folder=f"{exposure_s:g}/darks")
    bias = build(folder.root, "bias")

    def flat(pedestal):
        return build(folder.root, "flat", pedestal=pedestal)

    with pytest.raises(CalibrationError, match="needs a matching master"):
        flat(None)
    with pytest.raises(CalibrationError, match="exposure 10 s, not 1 s"):
        flat(build(folder.root / "10", "dark"))
    assert flat(build(folder.root / "1", "dark")).manifest["pedestal"]["kind"] == "dark"
    with pytest.raises(CalibrationError, match="flat is not a pedestal"):
        flat(flat(bias))
    other = Folder(tmp_path / "other")
    other.biases(gain=100)
    with pytest.raises(CalibrationError, match="gain 100, not 80"):
        flat(build(other.root, "bias"))


def test_flats_need_a_known_saturation_level_and_light(folder, tmp_path):
    folder.biases(TELESCOP="Another")
    for _ in range(3):
        folder.add("flat", light=_light(28_000.0), exposure_s=1.0, TELESCOP="Another")
    with pytest.raises(CalibrationError, match="not recognised"):
        build(folder.root, "flat", pedestal=build(folder.root, "bias"))
    dark = Folder(tmp_path / "unlit")
    dark.biases()
    for _ in range(3):
        dark.add("flat", exposure_s=1.0)
    with pytest.raises(CalibrationError, match="no light"):
        build(dark.root, "flat", pedestal=build(dark.root, "bias"))


# -- the library --------------------------------------------------------------------------


def _hashes(root: Path) -> dict[str, str]:
    files = sorted(p for p in root.rglob("*") if p.is_file())
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def test_store_and_read_back(folder, tmp_path):
    folder.biases()
    before = _hashes(folder.root)
    master = build(folder.root, "bias")
    root = tmp_path / "calibration"
    entry = library.store(root, master)
    assert _hashes(folder.root) == before
    assert entry.id == "bias_20260101_g80_0.01s_24C"
    assert entry.folder.relative_to(root).parts[:2] == ("ZWO-Seestar-S30-Pro-IMX585", "bias")
    assert sorted(p.name for p in entry.folder.iterdir()) == ["manifest.json", "master.fit"]
    found, problems = library.entries(root)
    assert (found, problems) == ([entry], [])
    again = library.load(found[0])
    np.testing.assert_array_equal(again.data, master.data)
    assert again.data.dtype == np.float32
    assert again.settings == master.settings
    assert again.manifest["camera"]["shape"] == list(SHAPE)
    assert len(again.manifest["sources"]) == 10
    # Neither the observer nor a path of the computer goes in the library.
    header = fits.getheader(entry.folder / "master.fit")
    assert header["BITPIX"] == -32
    text = (entry.folder / "manifest.json").read_text() + repr(header)
    for secret in ("TST01", "12.3456", str(tmp_path)):
        assert secret not in text


def test_a_master_is_not_taken_for_a_raw_frame(folder, tmp_path):
    folder.biases()
    library.store(folder.root, build(folder.root, "bias"))
    with pytest.raises(CalibrationError, match="master.fit"):
        build(folder.root, "bias")


def test_an_existing_master_is_never_overwritten(folder, tmp_path):
    folder.biases()
    master = build(folder.root, "bias")
    first = library.store(tmp_path / "library", master)
    before = _hashes(first.folder)
    second = library.store(tmp_path / "library", master)
    assert second.id == f"{first.id}-2"
    assert second.manifest["id"] == second.id
    assert _hashes(first.folder) == before
    assert len(library.entries(tmp_path / "library")[0]) == 2


def test_another_writer_takes_the_name_first(folder, tmp_path, monkeypatch):
    folder.biases()
    master = build(folder.root, "bias")
    rename, raced = os.rename, []

    def racing(source, target):
        if not raced:
            raced.append(target)
            Path(target).mkdir()
            (Path(target) / "master.fit").write_bytes(b"theirs")
        rename(source, target)

    monkeypatch.setattr(library.os, "rename", racing)
    entry = library.store(tmp_path / "library", master)
    assert entry.id.endswith("-2")
    assert (Path(raced[0]) / "master.fit").read_bytes() == b"theirs"


@pytest.mark.parametrize("step", ["_sync", "_sha256"])
def test_a_failed_write_leaves_nothing(folder, tmp_path, monkeypatch, step):
    folder.biases()
    master = build(folder.root, "bias")

    def full(_path):
        raise OSError("disk full")

    monkeypatch.setattr(library, step, full)
    with pytest.raises(OSError, match="disk full"):
        library.store(tmp_path / "library", master)
    assert [p for p in (tmp_path / "library").rglob("*") if p.is_file()] == []
    assert library.entries(tmp_path / "library") == ([], [])


def test_damaged_entries_are_told_apart(folder, tmp_path):
    folder.biases()
    master, root = build(folder.root, "bias"), tmp_path / "library"
    entries = [library.store(root, master) for _ in range(6)]
    data = bytearray((entries[0].folder / "master.fit").read_bytes())
    data[-3000] ^= 1
    (entries[0].folder / "master.fit").write_bytes(data)
    (entries[1].folder / "master.fit").unlink()
    (entries[2].folder / "manifest.json").write_text("{")
    newer = entries[3].manifest | {"schema": 2}
    (entries[3].folder / "manifest.json").write_text(json.dumps(newer))
    (entries[4].folder / "manifest.json").write_text("[]")
    # Unfinished or foreign folders are no one's masters.
    entries[5].folder.rename(entries[5].folder.with_name(".123.tmp"))
    (root / "20260101_S30Pro_g080" / "flats").mkdir(parents=True)
    found, problems = library.entries(root)
    assert [e.id for e in found] == [entries[0].id]
    reasons = {Path(p["folder"]).name: p["reason"] for p in problems}
    assert "missing" in reasons[entries[1].id]
    assert "cannot be read" in reasons[entries[2].id]
    assert "version 2" in reasons[entries[3].id]
    assert "cannot be read" in reasons[entries[4].id]
    with pytest.raises(CalibrationError, match="changed since it was made"):
        library.load(found[0])
    assert library.entries(tmp_path / "nowhere") == ([], [])


# -- matching -----------------------------------------------------------------------------

RUN = Settings(
    telescope="ZWO Seestar S30 Pro",
    sensor="IMX585",
    shape=(3840, 2160),
    bayer="GRBG",
    binning="1",
    readout="0",
    gain=80,
    offset=0,
    filter="IR",
    exposure_s=10.0,
    temp_c=(20.0, 20.0),
    focus_step=1240.0,
)


def _entry(name: str, kind: str = "dark", taken: str = "2026-12-01T20:00:00", **changes):
    settings = dataclasses.replace(RUN, **({"filter": "Dark"} if kind != "flat" else {}))
    if kind != "dark":
        settings = dataclasses.replace(settings, exposure_s=0.5)
    settings = dataclasses.replace(settings, **changes)
    created = "2026-12-20T10:00:00"
    manifest = {"kind": kind, "taken_utc": taken, "created_utc": created}
    return library.Entry(Path(name), manifest | settings.to_manifest(), settings)


@pytest.mark.parametrize("kind", ["bias", "dark", "flat"])
def test_a_matching_master_has_no_warning(kind):
    entry = _entry("a", kind)
    assert library.match([entry], kind, RUN) == library.Match(entry, [], [])


@pytest.mark.parametrize(
    "kind, changes, reason",
    [
        ("dark", {"shape": (2160, 3840)}, "shape 3840 x 2160, not 2160 x 3840"),
        ("dark", {"bayer": "RGGB"}, "Bayer pattern RGGB, not GRBG"),
        ("dark", {"gain": 100}, "gain 100, not 80"),
        ("dark", {"offset": 5}, "offset 5, not 0"),
        ("dark", {"offset": None}, "offset unknown, not 0"),
        ("dark", {"exposure_s": 20.0}, "exposure 20 s, not 10 s"),
        ("dark", {"telescope": "ZWO Seestar S50"}, "telescope ZWO Seestar S50, not"),
        ("flat", {"filter": "LP"}, "filter LP, not IR"),
        ("flat", {"gain": 100}, "gain 100, not 80"),
        ("bias", {"gain": 100}, "gain 100, not 80"),
    ],
)
def test_different_settings_are_refused_with_the_reason(kind, changes, reason):
    found = library.match([_entry("a", kind, **changes)], kind, RUN)
    assert found.entry is None
    [(entry, reasons)] = found.refused
    assert entry.id == "a" and len(reasons) == 1 and reason in reasons[0]


def test_other_kinds_are_not_considered():
    found = library.match([_entry("a", "bias"), _entry("b", "flat")], "dark", RUN)
    assert found == library.Match(None, [], [])


def test_temperature_the_nearest_wins_then_the_newest():
    far = _entry("far", temp_c=(24.0, 25.0), taken="2026-12-24T20:00:00")
    near = _entry("near", temp_c=(21.0, 22.0))
    assert library.match([far, near], "dark", RUN).entry is near
    assert library.match([far, near], "dark", RUN).warnings == []  # 1 degC
    assert library.match([far], "dark", RUN).warnings == ["Sensor temperature 4.0 degC away."]
    edge = _entry("edge", temp_c=(22.0, 23.0))
    assert library.match([edge], "dark", RUN).warnings == []  # within 2 degC
    newer = _entry("newer", temp_c=(21.0, 23.0), taken="2026-12-02T20:00:00")
    assert library.match([near, newer, far], "dark", RUN).entry is newer
    rebuilt = _entry("rebuilt", temp_c=(21.0, 22.0))
    rebuilt.manifest["created_utc"] = "2026-12-20T10:00:01"
    assert library.match([near, rebuilt], "dark", RUN).entry is rebuilt


def test_unknown_temperature_comes_last_and_is_said():
    unknown = _entry("unknown", temp_c=None, taken="2026-12-24T20:00:00")
    far = _entry("far", temp_c=(35.0, 35.0))
    assert library.match([unknown, far], "dark", RUN).entry is far
    assert "unknown" in library.match([unknown], "dark", RUN).warnings[0]


def test_focus_counts_for_a_flat_only():
    moved = _entry("moved", "flat", focus_step=1300.0, taken="2026-12-24T20:00:00")
    same = _entry("same", "flat", focus_step=1245.0, temp_c=(21.0, 21.0))
    assert library.match([moved], "flat", RUN).warnings == ["Focus moved 60 steps."]
    assert library.match([moved], "flat", RUN, focus_tolerance=60).warnings == []
    # The right focus comes before the nearest temperature.
    assert library.match([moved, same], "flat", RUN) == library.Match(same, [], [])
    blind = _entry("blind", "flat", focus_step=None)
    assert "Focus position unknown" in library.match([blind], "flat", RUN).warnings[0]
    assert library.match([_entry("d", focus_step=None)], "dark", RUN).warnings == []
