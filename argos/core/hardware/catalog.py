"""The built-in telescope profiles — data, not logic.

Adding a model means adding an entry here and nothing else. Every number is
either measured on the instrument or taken from the manufacturer's published
specification; anything neither measured nor published belongs in ``caveats``,
not in a plausible-looking field.

Only the **S30 Pro** is validated: it is the model Argos was built against and
every one of its values is confirmed by the code it replaces. The S30 and S50
entries carry published optics and sensor geometry — the plate scales they
imply match the manufacturer's own field-of-view figures, which is a real
cross-check. Their sensor reference curves are available as fallbacks, but
their CFA layout and Seestar-specific gain scaling still need hardware
verification before precision photometry.

The **S50 Pro** (since 0.5.1) has its published optics and pixel geometry, enough for a
plate scale (about 2.30 arcsec/pixel). Its sensor model is named differently from one source
to the next, so it is left empty: no reference curve, read noise or full well of another
sensor stands in for it.
"""

from __future__ import annotations

from argos.core.hardware.profile import GainMeasurement, TelescopeProfile

#: Fields that no unvalidated profile has confirmed. The CFA layout matters
#: most: a wrong Bayer pattern does not fail loudly, it quietly measures the
#: wrong photosites and poisons every magnitude derived from them.
_UNSEEN = (
    "Bayer pattern assumed GRBG — confirm before trusting photometry",
    "Seestar gain scale and EGAIN curve require a photon-transfer calibration",
    "ADC depth and saturation thresholds inherited from the S30 Pro",
)

#: The one warning for an unvalidated profile, on every page that shows one
#: (followed by its caveats). Unvalidated profiles are usable, but flagged.
UNVALIDATED_WARNING = "Not validated on this hardware: do not use it for scientific photometry."

#: Appended to an unvalidated profile's name in every profile picker.
UNVALIDATED_SUFFIX = " (unvalidated)"

#: Why every profile picker is locked while equipment is connected.
PROFILE_LOCKED_HINT = (
    "Disconnect equipment before changing telescope model. The model controls "
    "plate scale, sensor geometry and FITS metadata."
)


S30_PRO = TelescopeProfile(
    key="s30pro",
    name="ZWO Seestar S30 Pro",
    validated=True,
    aperture_mm=30.0,
    focal_length_mm=160.0,
    sensor="IMX585",
    pixel_size_um=2.9,
    sensor_width_px=3840,
    sensor_height_px=2160,
    bayer_pattern="GRBG",
    adc_bits=12,
    full_well_adu=60000,
    linearity_max_adu=50000,
    # Measured (S87): the median of 10 bias (0.01 s) and 10 darks (10 s) at gain 80,
    # 24-25 degC. S72's 1024 came from the sky's photon-transfer line, which cannot
    # separate the black level from the read noise.
    black_level_adu=1072.0,
    # Measured (S73): photon transfer of the owner's frames at gain 80 (frame-pair
    # differences of raw G1 and G2 pixels, 14 sessions over three nights, one line
    # var = (level - black) / g + R^2): g = 0.228 +/- 0.005 e-/ADU, the three nights
    # 0.232, 0.230 and 0.231 (+/- 0.005 each); read noise 4.2 e-
    # from pairs of bias frames (S87; 4.3 e- with the 16-ADU rounding of the 12-bit
    # data), measured with the black level above: change both or neither. The driver's 0.8
    # and the IMX585 reference's 1.723 are 3.5x and 7.6x too high.
    gain_measurements=(
        GainMeasurement(
            gain=80, e_per_adu=0.228, e_per_adu_err=0.005, read_noise_e=4.2, method="S30 Pro PTC"
        ),
    ),
    # 0.1 dB per gain step: gain 100 measures 0.183 e-/ADU where 0.228 x 10^(-20/200)
    # gives 0.181, and gain 0 gives 0.573 e-/ADU, 37.6 ke- at the 12-bit full scale
    # against the IMX585's 38 ke- full well. Below 252, where the IMX585 switches to
    # its high-conversion-gain mode; above it no frame measures anything.
    gain_step_db=0.1,
    gain_scaling_range=(0, 251),
    # Gain 100's photon transfer confirms the scaling there (0.183 measured, 0.181
    # scaled); every other scaled gain is logged "scaled, not measured". The one gain-65
    # light fits its scaled 0.271 e-/ADU less well (model / measured sky sigma
    # 0.82; notes S87).
    gain_scaling_checked=(100,),
    filter_names=("Dark", "IR", "LP"),
    ap_host="10.0.0.1",
)

S30 = TelescopeProfile(
    key="s30",
    name="ZWO Seestar S30",
    validated=False,
    caveats=_UNSEEN,
    aperture_mm=30.0,
    focal_length_mm=150.0,
    sensor="IMX662",
    pixel_size_um=2.9,
    sensor_width_px=1920,
    sensor_height_px=1080,
    bayer_pattern="GRBG",
    adc_bits=12,
    full_well_adu=60000,
    linearity_max_adu=50000,
    filter_names=("Dark", "IR", "LP"),
    ap_host="10.0.0.1",
)

S50 = TelescopeProfile(
    key="s50",
    name="ZWO Seestar S50",
    validated=False,
    caveats=_UNSEEN,
    aperture_mm=50.0,
    focal_length_mm=250.0,
    sensor="IMX462",
    pixel_size_um=2.9,
    sensor_width_px=1920,
    sensor_height_px=1080,
    bayer_pattern="GRBG",
    adc_bits=12,
    full_well_adu=60000,
    linearity_max_adu=50000,
    filter_names=("Dark", "IR", "LP"),
    ap_host="10.0.0.1",
)

S50_PRO = TelescopeProfile(
    key="s50pro",
    name="ZWO Seestar S50 Pro",
    validated=False,
    caveats=(
        "Sensor model not confirmed; gain, read noise and black level never measured",
        *_UNSEEN,
    ),
    aperture_mm=50.0,
    focal_length_mm=260.0,
    pixel_size_um=2.9,
    sensor_width_px=3840,
    sensor_height_px=2160,
    bayer_pattern="GRBG",
    adc_bits=12,
    full_well_adu=60000,
    linearity_max_adu=50000,
    filter_names=("Dark", "IR", "LP"),
    ap_host="10.0.0.1",
)


#: Ordered registry, keyed by :attr:`TelescopeProfile.key`. The reference model
#: comes first so pickers default to the one that is actually validated.
PROFILES: dict[str, TelescopeProfile] = {p.key: p for p in (S30_PRO, S30, S50, S50_PRO)}

#: Used whenever config names a profile that does not exist.
DEFAULT_PROFILE = S30_PRO


def get(key: str) -> TelescopeProfile | None:
    """Return the profile registered under *key*, or ``None``."""
    return PROFILES.get(key)


def keys() -> tuple[str, ...]:
    """Registered profile keys, in display order."""
    return tuple(PROFILES)
