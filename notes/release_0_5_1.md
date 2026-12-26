# ARGOS 0.5.1 (in progress)

Fixes found on the first live day with an S30 Pro (2026-12-26) and by a first-time user.
"Live" means seen on the telescope; the rest is covered by tests only.

## Check your old files

- **Focus and mount mode are missing** from every frame written before 0.5.1. A flat taken
  later cannot be matched to them with certainty.
- **RGGB or BGGR files** from another camera, opened or re-run in 0.5.0, were measured on
  (R+B)/2 instead of green. Measure them again. S30 Pro frames (GRBG) are not affected.

## Fixed

| Area | Before | Now |
|---|---|---|
| FITS | no focus, no mount mode | `FOCUSPOS`, `FOCTEMP`, `MNTMODE` |
| `session.json` | the requested pause between subs was lost | `interval_s` and `cadence_s` on each frame |
| Mount mode | read at connect only: EQ to alt-az in the Seestar app left the star tracker without rotation | read again every 30 s |
| Saturation flag | the Qt app's copy of the limit, whatever the telescope | the observer's limit, else the telescope profile's |
| Bayer layout | the green plane assumed GRBG or GBRG | RGGB and BGGR files lose their first column, which puts green where it is read |
| S50 Pro | taken for an S30 Pro (same 3840×2160) | named, with a warning that ARGOS has no profile for it |
| Closed arm | the mount took the move | jog, GoTo and Center refused |
| Jog | a second jog refused as a GoTo (live) | accepted (live) |
| Profile check | false mismatch on a portrait S30 Pro (live) | none (live) |
| First run | no word when Alpaca is off or ASTAP has no star database | both said, and the database downloads from Settings |

## Not covered

- A FITS file stored bottom-up (`ROWORDER`) has its Bayer rows swapped; ARGOS does not read
  that keyword.
- Whether the Seestar reports a new mount mode without a reconnection is not checked live.
