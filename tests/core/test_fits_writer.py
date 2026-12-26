"""End-to-end checks for science-grade FITS output."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from argos.core.hardware import active, catalog
from argos.core.imaging.fits_writer import FITSWriter, FrameContext

# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #


def _write_frame(
    tmp_path: Path,
    context: FrameContext | None = None,
    gain: int = 80,
) -> fits.Header:
    arr = np.zeros((50, 80), dtype=np.uint16)
    arr[20:30, 30:50] = 30_000
    start = datetime(2026, 5, 29, 22, 30, 0, tzinfo=timezone.utc)
    end = start + timedelta(seconds=10)

    path = tmp_path / "frame.fits"
    FITSWriter.write(arr, path, start, end, 10.0, gain, context=context)
    return fits.getheader(path)


# --------------------------------------------------------------------------- #
# Mandatory science headers                                                    #
# --------------------------------------------------------------------------- #


def test_minimal_write_still_carries_electron_gain(tmp_path: Path) -> None:
    """Even without a FrameContext, EGAIN comes from the active sensor reference."""
    hdr = _write_frame(tmp_path)
    assert "EGAIN" in hdr
    assert "EPERDN" in hdr
    assert "GAIN_E" in hdr
    assert 0.05 < float(hdr["EGAIN"]) < 30


def test_siril_filename_has_a_fixed_ascii_basename_and_final_index() -> None:
    start = datetime(2026, 5, 29, 22, 30, 0, tzinfo=timezone.utc)
    first = FITSWriter.build_filename("M 42 é", "Light Frame", start, 10.0, "IR", 1, gain=80)
    second = FITSWriter.build_filename("M 42 é", "Light Frame", start, 10.0, "IR", 2, gain=80)
    assert first.endswith("_00001.fit") and second.endswith("_00002.fit")
    assert first.rsplit("_", 1)[0] == second.rsplit("_", 1)[0]
    assert first.isascii()


def test_siril_folder_uses_the_exact_sessions_path_and_lowercase_types(tmp_path: Path) -> None:
    start = datetime(2026, 5, 29, 22, 30, 0, tzinfo=timezone.utc)
    folder = FITSWriter.session_folder(
        tmp_path / "my_sessions", "M42", start, "Light Frame", "IR", run_id="run-01"
    )
    assert folder == tmp_path / "my_sessions" / "run-01_M42" / "lights"


def test_quality_headers_written_when_metrics_present(tmp_path: Path) -> None:
    """Per-frame QA metrics (§7) land in the FITS header when provided."""
    ctx = FrameContext(hfd=3.4, star_count=42, sky_adu=812.5)
    hdr = _write_frame(tmp_path, ctx)
    assert float(hdr["HFD"]) == 3.4
    assert int(hdr["NSTARS"]) == 42
    assert float(hdr["SKYLEVEL"]) == 812.5


def test_quality_headers_absent_without_metrics(tmp_path: Path) -> None:
    hdr = _write_frame(tmp_path)
    assert "HFD" not in hdr
    assert "NSTARS" not in hdr
    assert "SKYLEVEL" not in hdr


def test_postprod_pipeline_can_extract_egain(tmp_path: Path) -> None:
    """varstar postprod's get_gain_eadu() accepts 0.05 < g < 30 — verify range."""
    hdr = _write_frame(tmp_path, gain=80)
    g = float(hdr["EGAIN"])
    # Replicates the bounds check in star_var_script/pipeline.py:706
    assert 0.05 < g < 30


def test_software_identity_headers_present(tmp_path: Path) -> None:
    ctx = FrameContext(software="Argos v1.2.3")
    hdr = _write_frame(tmp_path, context=ctx)
    assert hdr["SOFTWARE"] == "Argos v1.2.3"
    assert hdr["SWCREATE"] == "Argos v1.2.3"
    assert hdr["CREATOR"] == "Argos v1.2.3"


def test_astrometry_frame_headers(tmp_path: Path) -> None:
    hdr = _write_frame(tmp_path)
    assert hdr["EQUINOX"] == 2000.0
    assert hdr["RADESYS"] == "ICRS"
    assert hdr["BAYERPAT"] == catalog.S30_PRO.bayer_pattern


# --------------------------------------------------------------------------- #
# Instrument headers — sourced from the active telescope profile               #
# --------------------------------------------------------------------------- #


def test_focal_ratio_is_derived_from_the_aperture(tmp_path: Path) -> None:
    """Regression: FOCRATIO was FOCALLEN / 50.0, so every frame said f/3.2.

    50 mm is the S50's aperture, left behind in code driving a 30 mm scope.
    The S30 Pro is f/5.3 and the header must say so.
    """
    hdr = _write_frame(tmp_path)
    assert hdr["FOCRATIO"] == pytest.approx(5.3, abs=0.05)
    assert hdr["APTDIA"] == pytest.approx(30.0)


def test_instrument_headers_follow_the_active_profile(tmp_path: Path) -> None:
    """Switch telescope, and the frame describes the telescope it came from."""
    active.set_profile(catalog.S50)
    try:
        hdr = _write_frame(tmp_path)
    finally:
        active.set_profile(catalog.S30_PRO)

    assert hdr["TELESCOP"] == "ZWO Seestar S50"
    assert hdr["INSTRUME"] == "IMX462"
    assert hdr["FOCALLEN"] == pytest.approx(250.0)
    assert hdr["APTDIA"] == pytest.approx(50.0)
    assert hdr["FOCRATIO"] == pytest.approx(5.0, abs=0.05)
    assert "IMX462 reference" in hdr.comments["RDNOISE"]
    assert "IMX462 reference" in hdr.comments["FULLWELL"]


def test_s30_uses_the_imx662_reference_when_driver_has_no_egain(tmp_path: Path) -> None:
    active.set_profile(catalog.S30)
    try:
        hdr = _write_frame(tmp_path, gain=200)
    finally:
        active.set_profile(catalog.S30_PRO)

    assert hdr["INSTRUME"] == "IMX662"
    assert "IMX662 ref" in hdr.comments["EGAIN"]
    assert "IMX662 reference" in hdr.comments["RDNOISE"]


def test_an_unnamed_sensor_gets_no_other_sensors_noise(tmp_path: Path) -> None:
    """The S50 Pro's gain, read noise and full well are unknown: no card, not the IMX585's."""
    active.set_profile(catalog.get("s50pro"))
    try:
        hdr = _write_frame(tmp_path)
    finally:
        active.set_profile(catalog.S30_PRO)

    assert hdr["INSTRUME"] == "ZWO Seestar S50 Pro camera"
    assert not {"EGAIN", "EPERDN", "GAIN_E", "RDNOISE", "FULLWELL"} & set(hdr)


def test_default_profile_headers_are_the_s30_pro(tmp_path: Path) -> None:
    hdr = _write_frame(tmp_path)
    assert hdr["TELESCOP"] == "ZWO Seestar S30 Pro"
    assert hdr["INSTRUME"] == "IMX585"
    assert hdr["FOCALLEN"] == pytest.approx(160.0)
    assert hdr["XPIXSZ"] == pytest.approx(2.9)
    assert hdr["YPIXSZ"] == pytest.approx(2.9)


# --------------------------------------------------------------------------- #
# Optional headers — written only when data available                          #
# --------------------------------------------------------------------------- #


def test_pointing_headers_added_when_position_known(tmp_path: Path) -> None:
    ctx = FrameContext(ra=5.59, dec=-5.39, altitude=40.0, azimuth=180.0)
    hdr = _write_frame(tmp_path, context=ctx)
    assert hdr["RA"] == pytest.approx(5.59)
    assert hdr["DEC"] == pytest.approx(-5.39)
    assert hdr["ALTITUDE"] == pytest.approx(40.0)
    assert hdr["AZIMUTH"] == pytest.approx(180.0)
    assert hdr["OBJCTRA"] == "05 35 24.00"
    assert hdr["OBJCTDEC"] == "-05 23 24.0"


def test_target_distinct_from_pointing(tmp_path: Path) -> None:
    """TARGRA/TARGDEC track the requested coords even after a slight slew miss."""
    ctx = FrameContext(ra=5.59, dec=-5.39, target_ra=5.60, target_dec=-5.40)
    hdr = _write_frame(tmp_path, context=ctx)
    assert hdr["RA"] == pytest.approx(5.59)
    assert hdr["TARGRA"] == pytest.approx(5.60)


def test_airmass_only_above_horizon(tmp_path: Path) -> None:
    above = _write_frame(tmp_path, context=FrameContext(altitude=45.0))
    below = _write_frame(tmp_path, context=FrameContext(altitude=-5.0))
    assert "AIRMASS" in above
    assert above["AIRMASS"] == pytest.approx(1.41, abs=0.05)
    assert "AIRMASS" not in below


def test_camera_runtime_state_when_provided(tmp_path: Path) -> None:
    ctx = FrameContext(ccd_temp=12.5, offset=10, readout_mode="HCG", egain_driver=0.42)
    hdr = _write_frame(tmp_path, context=ctx, gain=300)
    assert hdr["CCD-TEMP"] == pytest.approx(12.5)
    assert hdr["OFFSET"] == 10
    assert hdr["READOUTM"] == "HCG"
    # Driver value should override the lookup table
    assert hdr["EGAIN"] == pytest.approx(0.42)


def test_camera_runtime_state_omitted_when_absent(tmp_path: Path) -> None:
    """Driver may not expose CCDTemperature — header simply absent, no crash."""
    hdr = _write_frame(tmp_path, context=FrameContext())
    assert "CCD-TEMP" not in hdr
    assert "OFFSET" not in hdr
    assert "READOUTM" not in hdr


def test_moon_info_when_site_and_target_provided(tmp_path: Path) -> None:
    ctx = FrameContext(
        ra=5.59,
        dec=-5.39,
        target_ra=5.59,
        target_dec=-5.39,
        site_lat=48.85,
        site_lon=2.35,
        site_elev=35.0,
    )
    hdr = _write_frame(tmp_path, context=ctx)
    assert "MOONSEP" in hdr
    assert "MOONALT" in hdr
    assert "MOONPHAS" in hdr
    assert 0.0 <= float(hdr["MOONPHAS"]) <= 1.0


def test_egain_header_is_the_value_the_photometry_uses(tmp_path: Path) -> None:
    """S42: the photometry's e-/ADU is the camera.egain_table entry for the gain,
    else the driver's, else the sensor reference; EGAIN skipped the table, so a
    calibrated table left a header EGAIN that the errors never used."""
    ctx = FrameContext(egain_driver=0.42, egain_table={"300": 0.37, "80": 1.9})
    hdr = _write_frame(tmp_path, context=ctx, gain=300)
    assert hdr["EGAIN"] == pytest.approx(0.37)  # 0.42 (the driver) before the fix
    assert "egain_table" in hdr.comments["EGAIN"]
    (tmp_path / "b").mkdir()
    ctx = FrameContext(egain_driver=0.42, egain_table={"80": 1.9, "300": "bad"})
    assert _write_frame(tmp_path / "b", context=ctx, gain=300)["EGAIN"] == pytest.approx(0.42)


def test_egain_header_is_the_measured_one_at_gain_80_s73(tmp_path: Path) -> None:
    """S73: an S30 Pro frame at gain 80 carried the driver's 0.8 (or, without one, the
    IMX585 reference's 1.723) e-/ADU, 3.5x and 7.6x the camera's photon transfer
    (0.228); RDNOISE the reference's 2.8 e-. Both now come from the profile's
    measurement, named in their comments; the observer's table still comes first."""
    ctx = FrameContext(egain_driver=0.8)
    hdr = _write_frame(tmp_path, context=ctx, gain=80)
    assert hdr["EGAIN"] == pytest.approx(0.228)  # 0.8 (the driver) before the fix
    assert "S30 Pro PTC" in hdr.comments["EGAIN"]
    assert hdr["RDNOISE"] == pytest.approx(4.2)
    assert "S30 Pro PTC" in hdr.comments["RDNOISE"]
    (tmp_path / "b").mkdir()
    assert _write_frame(tmp_path / "b", gain=80)["EGAIN"] == pytest.approx(0.228)  # not 1.723
    (tmp_path / "c").mkdir()
    scaled = _write_frame(tmp_path / "c", context=FrameContext(egain_driver=0.8), gain=100)
    assert scaled["EGAIN"] == pytest.approx(0.1811, abs=1e-4)
    assert "S30 Pro PTC scaled" in scaled.comments["EGAIN"]
    # the read noise measured at gain 80, used at a scaled gain (owner's call, S73)
    assert scaled["RDNOISE"] == pytest.approx(4.2)
    assert "S30 Pro PTC scaled" in scaled.comments["RDNOISE"]
    (tmp_path / "d").mkdir()
    table = FrameContext(egain_driver=0.8, egain_table={"80": 0.25})
    assert _write_frame(tmp_path / "d", context=table, gain=80)["EGAIN"] == pytest.approx(0.25)


def test_egain_header_takes_the_observers_photon_transfer_file_first_s73(
    tmp_path: Path, monkeypatch
) -> None:
    """S73 amended (the owner's call of 2026-11-16): the observer's own photon-transfer
    file at the frame's gain comes before the profile's measurement (another unit) and
    the driver; ``EGAIN`` and ``RDNOISE`` name it. Before the fix the profile's 0.228
    and 4.2 e- were written whatever the file said."""
    import json

    from argos.core.imaging import imx585

    calib = tmp_path / "calib"
    calib.mkdir()
    (calib / "camera_calibration.json").write_text(
        json.dumps({"80": {"egain": 0.25, "rdnoise": 2.0}})
    )
    monkeypatch.setattr(imx585, "_USER_CALIB_PATH", calib / "camera_calibration.json")
    hdr = _write_frame(tmp_path, context=FrameContext(egain_driver=0.8), gain=80)
    assert hdr["EGAIN"] == pytest.approx(0.25)  # 0.228 (S30 Pro PTC) before the fix
    assert hdr.comments["EGAIN"] == "[e-/ADU] electron gain (IMX585 PTC file)"
    assert hdr["RDNOISE"] == pytest.approx(2.0)
    assert "IMX585 PTC file" in hdr.comments["RDNOISE"]


def test_rdnoise_names_the_observers_photon_transfer_file_s73(tmp_path: Path, monkeypatch) -> None:
    """S73 amended (validation F2, review): with an e-/ADU that carries no read noise of
    its own (the gain table's here), ``RDNOISE`` is the observer's photon-transfer file's
    ``rdnoise`` at that gain and says so. Before the fix the file's 3.0 e- was written
    as the "IMX585 reference"."""
    import json

    from argos.core.imaging import imx585

    calib = tmp_path / "calib"
    calib.mkdir()
    (calib / "camera_calibration.json").write_text(
        json.dumps({"80": {"egain": 0.25, "rdnoise": 3.0}})
    )
    monkeypatch.setattr(imx585, "_USER_CALIB_PATH", calib / "camera_calibration.json")
    hdr = _write_frame(tmp_path, context=FrameContext(egain_table={"80": 0.3}), gain=80)
    assert hdr["EGAIN"] == pytest.approx(0.3)
    assert hdr.comments["EGAIN"] == "[e-/ADU] electron gain (egain_table)"
    assert hdr["RDNOISE"] == pytest.approx(3.0)
    assert hdr.comments["RDNOISE"] == "[e-] read noise (IMX585 PTC file)"


def test_focuser_and_mount_mode_are_recorded(tmp_path: Path) -> None:
    """A flat can only be matched to lights whose focus and mount mode are known."""
    ctx = FrameContext(mount_mode="altaz", focus_position=1240, focus_temp=17.456)
    hdr = _write_frame(tmp_path, context=ctx)
    assert hdr["MNTMODE"] == "ALTAZ"
    assert hdr["FOCUSPOS"] == 1240
    assert hdr["FOCTEMP"] == pytest.approx(17.46)


def test_focuser_and_mount_mode_are_left_out_when_unknown(tmp_path: Path) -> None:
    hdr = _write_frame(tmp_path, context=FrameContext(mount_mode="unheard-of"))
    assert not {"MNTMODE", "FOCUSPOS", "FOCTEMP"} & set(hdr)
