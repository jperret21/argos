"""Tests for profile/driver cross-checking (Qt-free, no hardware).

The failure this guards against is silent: with the wrong profile selected,
frames keep arriving and solves keep succeeding while every magnitude is
computed against the wrong plate scale. These tests pin both halves of the
contract — that a real disagreement is reported, and that weak evidence
produces no answer at all rather than a confident wrong one.
"""

from __future__ import annotations

from argos.core.hardware import catalog, detect

# --------------------------------------------------------------------------- #
# mismatches                                                                   #
# --------------------------------------------------------------------------- #


def test_matching_camera_reports_nothing():
    assert (
        detect.mismatches(
            catalog.S30_PRO, camera_name="ZWO Seestar S30 Pro", width=3840, height=2160
        )
        == ()
    )


def test_wrong_resolution_is_reported():
    found = detect.mismatches(catalog.S30_PRO, width=1920, height=1080)
    assert len(found) == 1
    assert "1920×1080" in found[0]
    assert "3840×2160" in found[0]


def test_a_different_known_sensor_in_the_name_is_reported():
    found = detect.mismatches(catalog.S30_PRO, camera_name="Seestar IMX462 camera")
    assert any("IMX462" in f for f in found)


def test_a_loose_driver_name_is_not_a_contradiction():
    """Only a positive contradiction counts — drivers name cameras loosely."""
    assert (
        detect.mismatches(catalog.S30_PRO, camera_name="Seestar camera", width=3840, height=2160)
        == ()
    )


def test_unknown_values_are_not_treated_as_conflicts():
    """A driver that reports nothing is not evidence of a wrong profile."""
    assert detect.mismatches(catalog.S30_PRO, camera_name="", width=None, height=None) == ()


# --------------------------------------------------------------------------- #
# suggest                                                                      #
# --------------------------------------------------------------------------- #


def test_sensor_name_identifies_the_profile():
    assert detect.suggest(camera_name="ZWO Seestar (IMX585)").key == "s30pro"


def test_unique_resolution_identifies_the_profile(monkeypatch):
    monkeypatch.setattr(catalog, "PROFILES", {"s30pro": catalog.S30_PRO, "s50": catalog.S50})
    assert detect.suggest(width=3840, height=2160).key == "s30pro"
    assert detect.suggest(width=2160, height=3840).key == "s30pro"  # portrait


def test_ambiguous_resolution_suggests_nothing():
    """Two models share each size — a coin flip here would be trusted."""
    assert detect.suggest(width=3840, height=2160) is None
    assert detect.suggest(width=1920, height=1080) is None


def test_unknown_camera_suggests_nothing():
    assert detect.suggest(camera_name="Some other telescope", width=640, height=480) is None


def test_a_portrait_frame_is_the_same_sensor():
    """The S30 Pro's own driver reports 2160×3840."""
    assert detect.mismatches(catalog.S30_PRO, width=2160, height=3840) == ()
    assert detect.mismatches(catalog.S30_PRO, width=1080, height=1920)


def test_an_s50_pro_is_not_taken_for_an_s30_pro():
    """Both have 3840×2160 pixels, at 2.30 and 3.74 arcsec each."""
    name = "ZWO Seestar S50 Pro Telephoto Camera"
    assert detect.suggest(camera_name=name, width=2160, height=3840).key == "s50pro"
    assert detect.suggest(width=2160, height=3840) is None  # the size alone names neither
    found = detect.mismatches(catalog.S30_PRO, camera_name=name, width=2160, height=3840)
    assert len(found) == 1 and "S50 Pro" in found[0]


def test_the_model_in_the_name_separates_the_s30_and_the_s50():
    assert detect.suggest(camera_name="Seestar S50", width=1080, height=1920).key == "s50"
    assert detect.suggest(camera_name="Seestar S30", width=1080, height=1920).key == "s30"
    assert detect.mismatches(catalog.S30, camera_name="Seestar S50", width=1080, height=1920)
    assert not detect.mismatches(catalog.S50, camera_name="Seestar S50", width=1080, height=1920)


def test_the_names_the_seestar_driver_really_uses():
    """The serial after "_" made an S30 Pro read as an S30."""

    def suggested(name):
        found = detect.suggest(camera_name=name, width=2160, height=3840)
        return found.key if found else None

    s30_pro = "Seestar S30 Pro_ab12cd34 Telephoto Camera"
    assert suggested(s30_pro) == "s30pro"
    assert detect.mismatches(catalog.S30_PRO, camera_name=s30_pro, width=2160, height=3840) == ()
    assert suggested("Seestar S50_ab12cd34 Telephoto Camera") == "s50"
    assert suggested("Seestar S50 Pro_ab12cd34 Telephoto Camera") == "s50pro"
    assert suggested("Seestar S30 Plus_ab12cd34 Telephoto Camera") is None


def test_the_wide_angle_camera_matches_no_telescope():
    name = "Seestar S30 Pro_ab12cd34 Wide Angle Camera"
    assert detect.suggest(camera_name=name, width=2160, height=3840) is None
    assert detect.mismatches(catalog.S30_PRO, camera_name=name, width=2160, height=3840)
