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
  8 of 1365 recorded measurements are concerned, one of them of RR Lyr itself. A re-run
  also leaves such a comparison out of the zero point (S88).
- **Proper motions (S89).** A re-run made while Gaia was down measured fast stars at their
  old position. `pm_source` is absent from the star in the re-run's `targets.json`.

- **Live curves guided by 1 or 2 stars (S95).** Their apertures could be several pixels off
  the stars, unflagged. Re-run those sessions.
- **Aperture (S97).** Curves made before 0.5.1 used a wider aperture. Re-run a session before
  you join it to a new one.
- **Several telescopes (S90).** A re-run made with another telescope selected than the one
  that took the frames has wrong errors and slightly wrong magnitudes. Run it again.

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
**Not changed.** Other cameras: only data in multiples of 16 are read. Comparisons: S88.

## S87: the S30 Pro's black level and read noise are measured on dark frames

**What was wrong.** The profile had 1024 ADU and 2.6 e-, both from the sky's photon-transfer
line, which cannot separate them (S73).
**Evidence.** 10 bias (0.01 s) and 10 darks (10 s) at gain 80, 24-25 °C, wheel on Dark:
median 1072 ADU in every pair; read noise 4.21-4.26 e- on the bias pairs (4.34-4.39 with
the 16 ADU rounding), 4.43-4.48 e- at 10 s.
**What changed.** 1072 ADU and 4.2 e-, together (owner's decision, 2026-12-26). `RDNOISE` in
new files says 4.2.
**Effect.** None on results at gain 80: the two old errors compensated. RR Lyr 2026-09-25,
195 frames: magnitudes and errors within 0.1 mmag, no flag changed. Model / measured sky
noise: gain 80, 27 lights, median 0.988 before, 0.987 after; gain 100, 6 lights, 0.965 and
0.970; the one gain-65 light 0.863 and 0.819. **Only gain 80 is measured.**

## S88: a comparison on a repaired pixel leaves that frame's zero point

**What was wrong.** After S86 such a comparison was flagged but still used, about 0.1 mag
too faint, for the frame's zero point.
**What changed.** It is left out of that frame, live and in a re-run (owner's decision,
2026-12-26). If fewer than the minimum number of comparisons would remain, it stays in and
every point of the frame is flagged `suspect`.
**Effect.** RR Lyr 2026-09-25: 4 of 195 points of RR Lyr move, by 3 to 11 mmag. Over the 27
unflagged points that move (all stars), the rms distance to the neighbouring points goes
from 21.5 to 18.8 mmag: better, on few points. XX Cyg 2026-09-07 (24 frames): none moves.

## S89: a re-run says when Gaia did not give the proper motions

**What was wrong.** RR Lyr has moved about 6" since 2000; a re-run asks Gaia for its proper
motion. On 2026-12-26 Gaia answered 503 now and then: two re-runs of the same night, one
with an answer and one without, differed by 1 to 5 mmag on most points. The one without
said nothing the observer would see.
**What changed.** A refusal is asked again twice, and a re-run left without an answer says
so in its result (`stars_no_proper_motion`).

## S90: a saved frame is measured as its own telescope

**What was wrong.** A re-run or an opened file took the black level, the aperture (for
scintillation), the linearity limit and the plate-solve scale of the telescope selected in
Settings, not of the one that took the frame. A frame without a usable `EGAIN` also took
the selected telescope's e-/ADU, at the Camera form's gain.
**What changed.** All of them follow the frame's `TELESCOP`. The observer's own linearity
limit is kept. The same files give the same curves whatever telescope is selected (test).
The curve CSV has a new last column, `gain_status`. When the camera's e-/ADU is not known (an
S50 Pro without a driver value or a photon-transfer file) it says `unknown`, and the AAVSO
report has `MERR` = `na`. When it was never measured for that telescope (driver, file or
reference curve: S30, S50, S50 Pro) it says `unverified`, and `MERR` is still written. The
export preview warns in both cases: on the S30 Pro the driver says 0.8 where 0.228 is
measured.
**Before any AAVSO report from an S50 Pro, measure its gain** (S73's method on its frames):
a wrong gain also moves the magnitudes, see Limits.
**Effect.** RR Lyr 2026-09-25, 24 frames, 7 stars, 168 points. With the S50 selected, 0.5.0's
rule moved the magnitudes by up to 16 mmag (rms 3.1) and the errors by a factor of 0.84 to
1.42; now nothing moves. With the S30 Pro selected, nothing changes.
**Limits.** The 3-sigma detection rule and the comparisons' weights still use the
placeholder of 1.0 e-/ADU when the gain is not known. Forced on the same frames (true value
0.228), it moves the magnitudes by up to 19 mmag (rms 3.7). A file that names no telescope ARGOS knows is
measured as the selected one, as before.

## S91: a re-run solves every frame guided by 1 or 2 stars

**What was wrong.** One guide star shows that the field moved, not that it turned. A re-run
solved every other such frame and carried the solution over to the next one. On an alt-az
mount the apertures then left the stars, more so far from the guide star, and nothing said it.
**What changed.** Each of these frames is solved (about 0.1 s here), and the 1 or 2 guide
stars only correct its shift. If a solve fails, the previous frame's solution is used as before,
and the re-run's result counts those frames and says so.
**Effect.** Against each frame's own solution, XX Cyg 2026-08-29 050148Z (22 frames): the worst
aperture error over the field goes from 12.7 to 0.3 green px; over the measured stars, near
the centre, from 0.8 to 0.3. XX Cyg itself moves by 21 mmag rms, 79 at most. Point-to-point
scatter falls for 5 of the 6 stars and rises for one faint star (000-BJV-178). XX Cyg
2026-09-07 040723Z (3 to 5 guide stars): nothing changes.
**Limits.** Live photometry follows the same rule since S95.

## S92: transit plans accept "BJD" epochs and stop at the end of the window

**What was wrong.** ARGOS refused any epoch not labelled BJD_TDB. In the NASA archive on
2026-12-26, 925 of the 1762 transiting planets brighter than V 13 say "BJD" alone, WASP-33 b
among them; 552 say BJD-TDB. And a transit run ended only on its frame count: 13 s planned
and 20 s real turned 3.8 h into about 6 h.
**What changed.** A "BJD" epoch is read as BJD_TDB, and the card and the plan say the transit
may come 69 s later (if the epoch is in UTC). HJD, JD, BJD-UTC and unlabelled epochs are
still refused. A prepared transit run stops at the end of its coverage, and its end action
runs. The plan warns when the frames would end before it, or when the window has passed.
**Not changed.** `observation.json` keeps the key `epoch_bjd_tdb`; `epoch_system`, new, says what
the archive wrote. Simulator only: no transit has been run on the telescope.

## S93: a field that moves during a run is said

**What was wrong.** On RR Lyr 2026-09-25 the target crossed 789 px of the sensor (green plane)
in 2.8 h and ARGOS said nothing. The sensor does not respond evenly, so such a move adds a
slow trend to the curve.
**What changed.** A new alert, "The target moved 110 px on the sensor since the run's first
frames (309 px/h)", past 100 px for 3 frames in a row (Settings > Alerts). It changes no
measurement and never moves the mount.
**Checked.** The rule fed with the re-run's positions: RR Lyr, 280 px/h over the night, alert
after 23 min; XX Cyg 2026-08-29 (17 px) and 2026-09-07 (5 px), none. Not yet seen live.
**Limit.** It needs a target set, and says nothing of a field that only turns.

## S94: the computer's clock is checked before a run

**What was wrong.** Every time in the files is the computer's, and nothing checked it.
**What changed.** The run checks ask an internet time server and say "right to 0.1 s", "3.0 s
fast", or "not checked" when offline. It never blocks a run. `session.json` keeps the offset,
the server and the time of the check (`clock`), or nothing when it was not checked; no time is
corrected. ARGOS asks time.cloudflare.com, then pool.ntp.org: one packet with nothing about
the observer. `clock.check_online` in Settings turns it off.
**Checked.** Against macOS's own `sntp`, less than 5 ms apart.
**Limit.** The shutter delay of the telescope, up to about 1 s, is a separate question.

## Fixed

| Area | Before | Now |
|---|---|---|
| FITS | no focus, no mount mode, no camera delay | `FOCUSPOS`, `FOCTEMP`, `MNTMODE`, `TREADY` (live) |
| `session.json` | the requested pause between subs was lost | `interval_s` and `cadence_s` on each frame |
| `session.json` | nothing on where the time goes between two subs | `ready_s`, `download_s` and `save_s` on each frame |
| Mount mode | read at connect only: EQ to alt-az in the Seestar app left the star tracker without rotation | read again every 30 s |
| Saturation flag | the Qt app's copy of the limit, whatever the telescope | the observer's limit, else the telescope profile's |
| Bayer layout | the green plane assumed GRBG or GBRG | RGGB and BGGR files lose their first column, which puts green where it is read |
| S50 Pro | taken for an S30 Pro (same 3840×2160) | its own profile, not validated: published optics, no gain or noise taken from another sensor. Its error bars are not reliable until its gain is measured, and the log says so |
| Wrong telescope profile | a warning; the run started all the same | the run is refused until the right telescope is chosen or "Run anyway" is pressed, which `session.json` records |
| Closed arm | the mount took the move | jog, GoTo and Center refused |
| Jog | a second jog refused as a GoTo (live) | accepted (live) |
| Mount site | a driver that answers 0/0 (never set) was taken at its word: a false "site mismatch" thousands of km away | ignored; the mount's pointing is still compared with the Settings site. Asked again every 30 s: a Seestar gives its site once its arm has opened (S98, not seen live) |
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

## S95: a live run solves every sub guided by 1 or 2 stars

**What was wrong.** The live curves had the fault that S91 removed from a re-run: with 1 or 2
guide stars, a sub was measured through the previous sub's solution, which does not have the
field's rotation since then. The points were not flagged.
**What changed.** Such a sub is solved before it is measured. If it does not solve, or if three
subs are already waiting, it is measured through the previous solution and its points are flagged
suspect. Separately, the tracker's search radius no longer shrinks with the aperture: it stays at
15 green px or more. With the default settings it is the same as before.
**Effect.** Two recorded runs were replayed through the live code, with the best case for the old
rule (every sub's solve ready before the next sub). Worst aperture error against each sub's own
solution, over the measured stars: 5.4 to 0.3 green px (XX Cyg 2026-08-29 050148Z, 22 subs) and
5.9 to 0.2 (XX Cyg 2026-09-07 040723Z, 24 subs). A solve takes about 0.1 s on the test computer.
**Limits.** Replayed, not yet seen on the telescope. Curves recorded live before this fix keep
their error: re-run those sessions.

## S96: a plan's duration uses the time a frame really takes

**What was wrong.** The estimate added 3 s per frame to the exposure. An S30 Pro took about 11 s
on 2026-12-26 (20 darks, median 11.2 s), so a run of 10 s frames lasted 1.6 times longer than
announced, and a transit's 13 s cadence could not be held without the plan saying so.
**What changed.** The time per frame is measured on the newest recorded run of the same
telescope. Before the first one it is 11 s for an S30 Pro and 3 s for other telescopes. A
cadence shorter than a frame takes counts as the frame's time. The estimate's tooltip says which
figure is used. `session.json` names the telescope; simulated runs are left out.
**Limits.** The 11 s come from one telescope on one Wi-Fi network. Runs recorded before this
version are not used: they do not name the telescope. Autofocus and filter moves are still not
counted.

## S97: the default aperture is smaller, 1.8 × FWHM

**What was wrong.** The default radius, 2.5 × FWHM, took in more sky than needed, so faint stars
were noisier, and more of a close neighbour's light.
**What changed.** The default is 1.8 × FWHM, 4 green px at least: 4.0 px on the three nights
below, 5.3 to 5.6 before. A saved setting of 2.5 moves to 1.8 once, since every saved file holds
the old default. Any other value is kept, and 2.5 can be set again in Settings › Photometry.
**Effect.** Re-runs of three S30 Pro nights, before and after:

| Stars | Scatter |
|---|---|
| Constant stars fainter than magnitude 10 | 21 to 37 % less |
| RR Lyr 2026-09-25, 195 frames | 16.8 ± 1.1 and 16.1 ± 1.1 mmag: no proven change |
| XX Cyg 2026-08-29, 22 frames | 151 ± 16 and 127 ± 19 mmag |
| XX Cyg 2026-09-07, 24 frames | 210 ± 53 and 150 ± 20 mmag |

XX Cyg has a neighbour 6 px away that the wider aperture partly took in: on 2026-09-07 it is
63 ± 25 mmag fainter now. A few faint stars more can guide the apertures.
**Limits.** One telescope, one filter. Not tried live, nor on defocused frames; slow errors were
checked on one long night only. Do not join curves made with the two apertures.
