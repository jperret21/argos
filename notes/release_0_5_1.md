# ARGOS 0.5.1 (in progress)

Fixes found on the first live day with an S30 Pro (2026-12-26) and by a first-time user.
"Live" means seen on the telescope; the rest is covered by tests only.

## Check your old files

- **Focus and mount mode are missing** from every frame written before 0.5.1. A flat taken
  later cannot be matched to them with certainty.
- **RGGB or BGGR files** from another camera, opened or re-run in 0.5.0, were measured on
  (R+B)/2 instead of green. Measure them again. S30 Pro frames (GRBG) are not affected.

- **Repaired pixels (S86).** Points of a star centred on a pixel the S30 Pro repaired are
  about 0.1 mag too faint and were not flagged. A re-run flags them. On RR Lyr 2026-09-25,
  8 of 1365 recorded measurements are concerned, one of them of RR Lyr itself.

## S86: a star centred on a repaired pixel is flagged

**What was wrong.** The S30 Pro replaces 8 464 pixels by the mean of their four same-colour
neighbours. ARGOS did not know, and took the loss of light for the star's.
**Evidence.** 8 frames of each of three nights (XX Cyg 2026-08-29 and 2026-09-07, RR Lyr
2026-09-25): the same 8 464 pixels in all. RR Lyr, 84 stars followed over 195 frames:
within 0.5 green px, median +96 mmag, 17 of 18 points faint; 0.5 to 1 px, no bias but a
scatter of 40 mmag against 17; two shifted lists give -1 and +1 mmag. The detector finds
4135 of the 4137 green ones by the seventh frame, none wrong.
**What changed.** The star's own point is flagged `suspect` (live, sequence, re-run), and the
flight recorder gets a `repaired_pixel` event. No magnitude changes, but `sigma_syst` is
estimated without the flagged points, so a curve's `mag_err` can change slightly.
**Not changed.** A comparison on a repaired pixel stays in the ensemble and can shift that
frame's zero point: taking it out changes magnitudes, which is the owner's decision. Other
cameras: only data in multiples of 16 are read.

## Fixed

| Area | Before | Now |
|---|---|---|
| FITS | no focus, no mount mode, no camera delay | `FOCUSPOS`, `FOCTEMP`, `MNTMODE`, `TREADY` (live) |
| `session.json` | the requested pause between subs was lost | `interval_s` and `cadence_s` on each frame |
| Mount mode | read at connect only: EQ to alt-az in the Seestar app left the star tracker without rotation | read again every 30 s |
| Saturation flag | the Qt app's copy of the limit, whatever the telescope | the observer's limit, else the telescope profile's |
| Bayer layout | the green plane assumed GRBG or GBRG | RGGB and BGGR files lose their first column, which puts green where it is read |
| S50 Pro | taken for an S30 Pro (same 3840×2160) | named, with a warning that ARGOS has no profile for it |
| Closed arm | the mount took the move | jog, GoTo and Center refused |
| Jog | a second jog refused as a GoTo (live) | accepted (live) |
| Profile check | false mismatch on a portrait S30 Pro (live) | none (live) |
| First run | no word when Alpaca is off or ASTAP has no star database | both said, and the database downloads from Settings |
| ASTAP | to find and install by hand, with its star database | **Install ASTAP** in Settings downloads both from the ASTAP project (macOS arm64, Linux x86-64; the Linux program has not been run here) |
| Offline catalogue | a field saved at home was found again only within 0.05° of the same centre | found up to half a field radius away |
| AAVSO outage | VSX down (504 on 2026-12-26) also lost the comparison stars, a separate service | comparison stars kept, the missing part named (seen with VSX really down: 71 kept) |
| Catalogue and ASTAP messages | raw Python errors; no word on where to get ASTAP | plain sentences |

## Not covered

- A FITS file stored bottom-up (`ROWORDER`) has its Bayer rows swapped; ARGOS does not read
  that keyword.
- Whether the Seestar reports a new mount mode without a reconnection is not checked live.
