# FITS headers reference

Everything on this page is written by {mod}`argos.core.imaging.fits_writer`, which
the 0.5.0 server uses for every frame it saves. The data array is `uint16`, linear,
and still in its Bayer mosaic — ARGOS never debayers, stretches or scales what it
writes to disk. On the S30 Pro the values the camera delivers are 12-bit counts
scaled by 16 (99.92 % of the raw values of three nights are multiples of 16:
release notes S73), so the full scale is $4095 \times 16 = 65\,520$ ADU.

```{note}
The writer knows **69 keywords**: 38 on every frame, and 31 written **only when
the acquisition supplied the value**. A frame taken with no site configured has
no `SITELAT`; a frame taken without a solved target has no `TARGRA`. The tables
below mark those *conditional*.
```

````{admonition} Reading one for yourself
:class: tip

```python
from astropy.io import fits

with fits.open("XX_Cyg_ir_light_e020000ms_g080_00024.fit") as hdul:
    print(repr(hdul[0].header))
```

The format is FITS 3.0 ([Pence et al. 2010](https://doi.org/10.1051/0004-6361/201015362));
keyword conventions follow the ASCOM/AAVSO usage common to acquisition software,
so most of what follows will already be familiar from N.I.N.A. or MaxIm DL.
````

## File naming

```text
{OBJECT}_{FILTER}_{TYPE}_e{EXPOSURE_MS}ms_g{GAIN}_{INDEX}.fit
```

For example `XX_Cyg_ir_light_e020000ms_g080_00024.fit`: a 20 s exposure at gain
80 through the IR filter, frame 24 of the series.

- The prefix is fixed for one homogeneous series; only the final index changes,
  which is what Siril's sequence discovery requires.
- Exposure is in **milliseconds**, zero-padded to six digits. The index is
  1-based and padded to five.
- `_g{GAIN}` is omitted when the gain is unknown.
- The extension is `.fit`, not `.fits`.
- There is deliberately **no timestamp in the filename** — the precise time
  belongs in `DATE-OBS`.
- Object, filter and type are sanitised for the filesystem and lower-cased
  (except the object, which keeps its case).

## Session folder

```text
{sessions}/{RUN}_{OBJECT}/
├── lights/
├── darks/
├── flats/
├── biases/
├── session.json
├── targets.json
├── photometry/
├── photometry_quality.json
├── photometry_selection.json
├── diagnostics/
└── photometry_rerun_<UTC>/
```

`{RUN}` is the run identifier, or the first frame's UTC timestamp formatted
`%Y%m%dT%H%M%SZ` when there is none — for example `20260906T213734Z_XX_Cyg`.
Image-type folders are lower-case plurals, as Siril expects. A run with
photometry also writes the target set it measured (`targets.json`), one curve CSV
per star and filter (`photometry/`), the ensemble's vetting report
(`photometry_quality.json`, or `photometry_quality_<filter>.json` for a second
filter) and the comparison choices (`photometry_selection.json`, with its history);
`diagnostics/` holds the flight recorder when **Settings › Privacy & diagnostics**
enables it. A batch re-run writes only a new `photometry_rerun_<UTC>/` folder and
never rewrites the session (release notes S13; {doc}`differential_photometry` §8).

## Structure

| Keyword | Meaning |
|---|---|
| `SIMPLE` | file conforms to FITS standard |
| `BITPIX` | number of bits per data pixel — always 16 |
| `NAXIS`, `NAXIS1`, `NAXIS2` | axis count and lengths (X/columns, Y/rows) |
| `EXTEND` | FITS dataset may contain extensions |
| `IMAGETYP` | `Light Frame`, `Dark Frame`, `Flat Frame` or `Bias Frame` |

`BZERO = 32768` and `BSCALE = 1` are added by astropy for unsigned 16-bit data.

## Timing

| Keyword | Meaning |
|---|---|
| `DATE-OBS` | UTC date/time of exposure **start** |
| `DATE-LOC` | local date/time of exposure start |
| `DATE-AVG` | UTC date/time of exposure **midpoint** |
| `MJD-OBS` | MJD of exposure start (UTC) |
| `MJD-AVG` | MJD of exposure midpoint (UTC) |
| `EXPTIME` | [s] exposure time |
| `EXPOSURE` | [s] exposure time (alias) |
| `TREADY` | [s] from the start command to the camera's "image ready" *(conditional, since 0.5.1)* |

The midpoint headers are the ones photometry uses: a saved frame opened or
re-measured by ARGOS is timed by `DATE-AVG`, else by `DATE-OBS + EXPTIME/2`. One
exception: a frame written by ARGOS before 0.5.0 (`SOFTWARE` = `Argos` or
`Argos v0.4.x`) is always timed by `DATE-OBS + EXPTIME/2`, because a sequence
frame of those versions has a `DATE-AVG` late by half the image download (+5.2 s
median on 10 s subs over Wi-Fi; S36, S39). Other software reading those files
should do the same.

`TREADY` is longer than `EXPTIME` by the camera's own delay, about 1 s on an S30 Pro.
Whether that delay comes before or after the exposure is not measured yet, so the true
midpoint lies between `DATE-OBS + EXPTIME/2` and that plus `TREADY - EXPTIME`;
`DATE-AVG` is the middle of that range.

`DATE-OBS` is the computer's clock, read just before ARGOS tells the camera to
start (S36). Its offset from UTC is not checked: keep the computer's clock
synchronised. `DATE-LOC` is the same instant in the computer's time zone.

## Sensor and gain

| Keyword | Meaning |
|---|---|
| `GAIN` | camera gain **setting**, the driver's dimensionless index, not a physical unit |
| `EGAIN` | [e⁻/ADU] electron gain, with its source named in the comment. Absent when it is not known (S50 Pro without a driver value or your own file) |
| `GAIN_E` | [e⁻/ADU] electron gain (AAVSO alias) |
| `EPERDN` | [e⁻/ADU] electron gain (alias) |
| `RDNOISE` | [e⁻] read noise, measured with `EGAIN` (S30 Pro, or your photon-transfer file) or from the sensor reference; source in the comment. Absent when the sensor is not known (S50 Pro) |
| `FULLWELL` | [e⁻] full-well capacity, from the sensor reference; absent when the sensor is not known (S50 Pro) |
| `XBINNING`, `YBINNING` | binning factors — always 1 |
| `CCD-TEMP` | [°C] sensor temperature *(conditional)* |
| `OFFSET` | electronic offset / bias setting *(conditional)* |
| `READOUTM` | sensor readout mode *(conditional)* |

```{warning}
`GAIN` and `EGAIN` are different quantities. `GAIN` is the dimensionless slider
value; `EGAIN` is the electrons-per-ADU conversion the photometry noise model
needs. Do not use one for the other.
```

```{admonition} Which ADU, and where EGAIN comes from
:class: important

The sensor is a **12-bit ADC whose output is scaled into a 16-bit file** (× 16).
`EGAIN` is in electrons per **16-bit ADU of one raw pixel**: the scale the file's
pixel values carry. On the S30 Pro it is the camera's own photon-transfer
measurement, 0.228 ± 0.005 e⁻/ADU at gain 80 (frame pairs of the owner's lights over
three nights; release notes S73), scaled at 0.1 dB per gain step over gains 0-251
(checked at gain 100); the comment says "S30 Pro PTC" or "S30 Pro PTC scaled". With
a `camera.egain_table` entry for the gain, it is that entry; with an entry at that
gain in your own photon-transfer file (`camera_calibration*.json`, Settings ›
Photon-transfer calibrations), it is that one, before the profile's ("IMX585 PTC
file", and `RDNOISE` the file's `rdnoise`, which `RDNOISE` also names with a gain
table's e⁻/ADU); otherwise, on another camera or above
gain 251, the driver's value or the sensor reference, named in the comment (not a
measurement of your unit).

Frames of 0.4.x carry the driver's 0.8 or the reference's 1.723 e⁻/ADU at gain 80,
3.5 and 7.6 times the measured value; Open FITS image and the batch re-run take the
measurement instead (S73). `FULLWELL` stays a reference value. The errors and the
SNR scale with the e⁻/ADU; the magnitudes barely depend on it, only through the
ensemble's weights and the SNR gates (correcting it moved the RR Lyr 6-comparison
curve by 2.6 mmag against the Siril reduction: S73). The full chain is in {doc}`differential_photometry` §3.3.
```

## Instrument and optics

| Keyword | Meaning |
|---|---|
| `TELESCOP` | telescope name, from the active profile |
| `INSTRUME` | sensor name — `IMX585` for the S30 Pro; "ZWO Seestar S50 Pro camera" for the S50 Pro, whose sensor is not confirmed |
| `APTDIA` | [mm] aperture diameter — 30.0 for the S30 Pro |
| `FOCALLEN` | [mm] focal length — 160.0 for the S30 Pro |
| `FOCRATIO` | focal ratio — f/5.3 for the S30 Pro |
| `XPIXSZ`, `YPIXSZ` | [µm] unbinned pixel size — 2.9 |
| `BAYERPAT` | Bayer pattern — `GRBG` |
| `XBAYROFF`, `YBAYROFF` | Bayer offsets |
| `FOCUSPOS` | [step] focuser position when the frame arrived; left out while the focuser moves *(conditional, since 0.5.1)* |
| `FOCTEMP` | [°C] focuser temperature *(conditional, since 0.5.1)* |
| `EQUINOX`, `RADESYS` | equinox and celestial reference system |

```{admonition} Frames written before 0.4.1
:class: warning

`FOCRATIO` was written as f/3.2 instead of f/5.3, and `APTDIA` was not written
at all. Both are corrected in 0.4.1 — check any frame you already hold.
```

`FOCUSPOS` and `FILTER` are what a flat must share with the lights it corrects: dust
shadows and vignetting move with the focus. Frames written before 0.5.1 do not carry
the focus, so a later flat cannot be matched to them with certainty.

## Target and pointing

| Keyword | Meaning |
|---|---|
| `OBJECT` | target name, truncated to 68 characters *(conditional)* |
| `FILTER` | the **physical filter-wheel** selection: `IR`, `LP` or `Dark` |
| `TARGRA`, `TARGDEC` | [h], [deg] requested target coordinates (J2000) *(conditional)* |
| `RA`, `DEC` | [h], [deg] pointing coordinates (J2000) *(conditional)* |
| `OBJCTRA`, `OBJCTDEC` | the same pointing in sexagesimal *(conditional)* |
| `ALTITUDE`, `AZIMUTH` | [deg] telescope altitude and azimuth *(conditional)* |
| `PIERSIDE` | side of pier *(conditional)* |
| `MNTMODE` | mount mode: `ALTAZ` (the field rotates during a run), `EQ` or `EQ-GEM` *(conditional, since 0.5.1)* |

Sexagesimal formats are `HH MM SS.ss` for `OBJCTRA` (two decimals) and
`±DD MM SS.s` for `OBJCTDEC` (one decimal).

`RA`, `DEC`, `ALTITUDE` and `AZIMUTH` are the mount's last report, not a solved
position (see *What is not in the header*). Since 0.5.0 they, with `OBJCTRA`,
`OBJCTDEC` and `AIRMASS`, are left out once the mount is disconnected or its
connection lost (X1; within the three failed polls, 2 s apart, that detect a lost
connection, the last report is still used).

```{admonition} Frames written before 0.5.0
:class: warning

ARGOS 0.3.0-0.4.2 kept a lost mount's last report: frames saved after the mount
dropped carry a frozen `RA`, `DEC`, `ALTITUDE`, `AZIMUTH` and `AIRMASS` (X1).
Review and the batch re-run recognise them (all five keys equal to those of a
light 60 s or more earlier) and do not trust their `AIRMASS` (S66).
```

```{important}
`FILTER` is the filter wheel's position, never a photometric band. The band used
for differential photometry is a separate setting (`photometry.default_band`,
`TG` by default) and is not stamped into this header.
```

## Sky conditions

| Keyword | Meaning |
|---|---|
| `AIRMASS` | airmass at exposure start, Pickering (2002), from the mount's reported altitude: the field centre's *(conditional)* |
| `MOONSEP` | [deg] angular separation between target and Moon *(conditional)* |
| `MOONALT` | [deg] Moon altitude at the site *(conditional)* |
| `MOONPHAS` | Moon illuminated fraction, 0–1 *(conditional)* |

`AIRMASS` does not depend on the Settings site: it comes from the mount's own
altitude. That is why Review, the AAVSO export and the batch re-run take it for
the target's airmass (S66); on the study runs it is within 0.00044 of astropy at
mid-exposure ({doc}`validation` §3). `MOONALT` is computed for the Settings site,
so a wrong site makes it wrong.

## Observer and site

| Keyword | Meaning |
|---|---|
| `OBSERVER` | observer name *(conditional)* |
| `SITELAT` | [deg] site latitude *(conditional)* |
| `SITELONG` | [deg] site longitude, east positive *(conditional)* |
| `SITEELEV` | [m] site elevation *(conditional)* |

These are the Settings site's. Since 0.5.0 a site left at the 0/0 default counts as
no site and is not written (X2), and the Settings site is compared with the mount's
pointing when the mount connects (X3); a site set but wrong (an earlier trip's, for
example) is still written as set. `SITEELEV` sets the scintillation term of the
errors ({doc}`differential_photometry` §3.3).

```{admonition} These keywords locate you
:class: warning

`OBSERVER`, `SITELAT`, `SITELONG` and `SITEELEV` (and, with the time, `ALTITUDE`
and `AZIMUTH`) say who you are and where you observe. Check them before you share
frames publicly.
```

## Software

| Keyword | Meaning |
|---|---|
| `SOFTWARE` | acquisition software and version: `Argos v0.5.0` |
| `SWCREATE`, `CREATOR` | the same, under their conventional aliases |
| `ANNOTATE` | session annotation *(conditional)* |

The same string opens every AAVSO report ARGOS writes (`#SOFTWARE`, S64), and it is
how ARGOS recognises a frame of a version whose `DATE-AVG` is late (*Timing*).

## Frame quality

Measured on the green plane and written per frame when the metric is available.

| Keyword | Meaning |
|---|---|
| `HFD` | [px] half-flux diameter, at the subsampled scale |
| `FWHM` | [px] mean star FWHM on the green plane |
| `NSTARS` | detected star count |
| `SKYLEVEL` | [ADU] median sky background |
| `ECCENTR` | mean star eccentricity, 0 = round |

```{important}
`HFD` and `FWHM` are both in **green-plane pixels**, which are twice the size of
raw sensor pixels. To convert to arcseconds, multiply by 2 and then by the
full-resolution plate scale — 3.74″/px on an S30 Pro (nominal:
$206.265 \times 2.9\ \mu\text{m} / 160\ \text{mm}$; a plate solution measures the
real one), so one green pixel is 7.48″. Using the full-resolution scale directly
gives an answer a factor of two too small.
```

These describe the frame, not the photometry: they are the trends Review plots
to tell a good hour from a bad one.

## What is *not* in the header

```{admonition} The frames carry no astrometric solution
:class: warning

ARGOS writes no WCS. There is no `CRVAL`, no `CRPIX`, no `CD` matrix, no
`CTYPE`, and no plate-scale keyword of any kind among the 69 keywords above.
`RA`/`DEC` and `OBJCTRA`/`OBJCTDEC` record where the **mount** was pointing —
they are not a solved position and cannot be used to convert pixels to
coordinates.

The practical consequence for your reduction: **every frame must be re-solved
downstream.** Siril will do it, and ASTAP is already on your machine. Budget for
it, and do not assume a stacking script that expects a WCS will work on these
files unmodified.

The solution ARGOS computes during a session lives in the session record and in
the interface, not in the pixels you keep.
```

## The Bayer pattern is not negotiable

The array on disk is the raw CFA mosaic with `BAYERPAT = 'GRBG'`. Any tool that
reads it must debayer with that pattern, or the colours — and the photometry —
are wrong. ARGOS's own measurements never debayer at all: they read the green
plane described in {doc}`differential_photometry`.

```{warning}
If you open one of these frames and it looks grey and grainy at 1:1, nothing is
broken — you are looking at an undebayered mosaic. Siril debayers on import when
`BAYERPAT` is present; check that its *Debayer* setting is reading the header
rather than a forced pattern.
```

```{seealso}
{doc}`references` for the FITS standard, the AAVSO `TG` band definition and the
airmass formula behind the `AIRMASS` keyword.
```
