"""The Calibrate mode: darks, biases and flats on a server thread (protocol.md "Calibrate").

Built on the pattern of ``autofocus.py``: one record, one thread that owns the camera, Stop at
any moment, refusals before anything moves. The judgement of a flat is in
``argos.core.calibration.flats``; this file drives the devices and the observer:

- **darks**: the biases, then the darks matching the last run (``wrapup.calibration``), behind
  the wheel's Dark slot when there is one. The observer also covers the telescope: that the
  slot is opaque enough is not proven. The wheel then goes back where it was;
- **flats**: the run's filter and focus, the exposure found on test frames, 10 flats, a quarter
  turn of the tablet, 10 more, and the comparison of the two halves. A bad frame is retaken
  once, then the observer is asked. Bad frames and test frames are not saved.

Gain, filter, exposure and focus are those of the last run on disk; without one, the camera
settings. Frames go to ``calibration/<night>_<model>_g<gain>/{biases,darks,flats}`` beside the
sessions folder. The mount is never moved and tracking never switched on. Nothing is built
from these frames and no photometry uses them.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import numpy as np

from argos import SOFTWARE_ID
from argos.core.calibration import flats
from argos.core.hardware import active
from argos.core.imaging.fits_writer import FITSWriter
from argos.core.imaging.sequencer import SequencePlan, SequenceStep
from argos.core.imaging.session_log import SESSION_FILENAME, FrameRecord, SessionLog
from argos.server import wrapup
from argos.server.capture import (
    FrameSettings,
    frame_context,
    image_type,
    is_dark_slot,
    is_light_frame,
    wheel_filter_name,
)
from argos.server.devices.base import ExposureCancelled
from argos.server.errors import ApiError
from argos.server.frames import encode_frame
from argos.server.state import CAMERA_BUSY, utc_iso

if TYPE_CHECKING:  # pragma: no cover
    from argos.server.hub import Hub

logger = logging.getLogger(__name__)

#: Download and save of one frame on a Seestar (2.4 GHz Wi-Fi, 2026-12-26), until one is timed.
FRAME_COST_S = 11.0
#: The object name of the frames, as in the first calibration folder (2026-12-26).
OBJECT_NAME = "Calib"
#: What was asked, checked and found for each kind, next to ``session.json``.
SETS_FILENAME = "calibration.json"
#: A dark this far above the biases saw light: the telescope is not covered.
DARK_LEAK_ADU = 100.0
#: The focuser is at the run's step within this many steps.
FOCUS_TOLERANCE = 2
RUN_BUSY = "Available when the run ends."
OWNED = "Calibration frames are being taken — stop them first."
_FOLDERS = {"flat": "flats", "dark": "darks", "bias": "biases"}
_STOP_JOIN_S = 2.0
_LOST_JOIN_S = 5.0


@dataclass
class Options:
    """Counts and limits; tests shorten them."""

    per_position: int = 10
    darks: int = wrapup.DEFAULT_DARKS
    biases: int = wrapup.DEFAULT_BIASES
    test_frames: int = flats.MAX_TEST_FRAMES
    first_exposure_s: float = 1.0
    preferred_s: float = flats.PREFERRED_EXPOSURE_S
    longest_s: float = flats.MAX_EXPOSURE_S
    focus_deadline_s: float = 30.0
    poll_s: float = 0.1


@dataclass(frozen=True)
class Match:
    """What the frames must match: the last run, or the camera settings."""

    #: ``(exposure_s, gain, filter)`` of the run's Light series, the longest one first.
    series: tuple[tuple[float, int, str], ...]
    source: str
    focus: int | None = None

    def to_dict(self) -> dict[str, Any]:
        exposure_s, gain, name = self.series[0]
        return {"gain": gain, "filter": name, "exposure_s": exposure_s, "source": self.source}


class _Stopped(Exception):
    """The observer stopped the set, or a device it needs was disconnected."""


class _Failed(Exception):
    """The set cannot go on: ``problem`` of the contract, and the server's words."""

    def __init__(self, problem: str, message: str) -> None:
        super().__init__(message)
        self.problem = problem
        self.message = message


@dataclass(frozen=True)
class _Shot:
    pixels: np.ndarray
    frame: FrameSettings
    start: datetime
    end: datetime
    seq: int
    ready_s: float | None


@dataclass
class _Run:
    kind: str
    number: int
    match: Match
    camera: Any
    generation: int
    options: Options
    cancel: threading.Event = field(default_factory=threading.Event)
    answered: threading.Event = field(default_factory=threading.Event)
    #: Set when a device was disconnected: the set ends ``failed``, with these words.
    lost: str | None = None
    thread: threading.Thread | None = None
    slot_before: str | None = None
    roots: dict[int, Path] = field(default_factory=dict)
    logs: dict[Path, SessionLog] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)

    def check(self) -> None:
        if self.cancel.is_set():
            raise _Stopped()


def _idle(number: int = 0) -> dict[str, Any]:
    return {
        "state": "idle",
        "kind": None,
        "run": number,
        "step": None,
        "message": None,
        "problem": None,
        "done": 0,
        "total": 0,
        "position": 1,
        "exposure_s": None,
        "level_adu": None,
        "folder": None,
        "result": None,
        "started_utc": None,
        "ended_utc": None,
    }


# ---------------------------------------------------------------------------
# The last run, and the calibration folder
# ---------------------------------------------------------------------------


def _read_run(root: Path) -> Match | None:
    """The Light series of one session folder, and the focus of its last Light."""
    counts: dict[tuple[float, int, str], int] = {}
    last = ""
    try:
        document = json.loads((root / SESSION_FILENAME).read_text(encoding="utf-8"))
        for f in document["frames"]:
            if str(f["image_type"]).startswith("Light"):
                key = (float(f["exposure_s"]), int(f["gain"]), str(f["filter_name"]))
                counts[key] = counts.get(key, 0) + 1
                last = str(f["filename"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not counts:
        return None
    focus = None
    try:
        from astropy.io import fits

        focus = int(fits.getheader(root / "lights" / last)["FOCUSPOS"])
    except Exception:  # not recorded before 0.5.1, or the frame was moved
        logger.debug("No focus position in the last light of %s", root.name)
    return Match(tuple(sorted(counts, key=lambda k: -counts[k])), "last_run", focus)


def find_last_run(sessions: Path, first: Path | None = None) -> Match | None:
    """The newest run with Lights: *first* (this process's last run), else by folder name."""
    if first is not None and (found := _read_run(first)) is not None:
        return found
    try:
        folders = [p for p in sessions.iterdir() if re.match(r"\d{8}T\d{6}Z", p.name)]
    except OSError:
        return None
    for folder in sorted(folders, key=lambda p: p.name, reverse=True):
        if (found := _read_run(folder)) is not None:
            return found
    return None


def _night(when: datetime) -> str:
    """The date of the evening the night began: noon to noon, local time."""
    return (when.astimezone() - timedelta(hours=12)).strftime("%Y%m%d")


def _open_log(root: Path) -> SessionLog | None:
    """The folder's ``session.json``, a new one, or None when it cannot be continued."""
    path = root / SESSION_FILENAME
    if not path.exists():
        return SessionLog(OBJECT_NAME, SOFTWARE_ID, datetime.now(timezone.utc).isoformat())
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return SessionLog(
            object_name=str(data["object"]),
            software=str(data["software"]),
            started_utc=str(data["started_utc"]),
            observer=str(data.get("observer") or ""),
            frames=[FrameRecord(**f) for f in data["frames"]],
            profile_mismatch=str(data.get("profile_mismatch") or ""),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def calibration_folder(base: Path, when: datetime, gain: int, kinds: tuple[str, ...]) -> Path:
    """``<night>_<model>_g<gain>``, or the first of ``-2``, ``-3``… without any *kinds* yet.

    Darks and flats of one night share a folder; two sets of flats never mix. A folder that
    ARGOS's own sets did not make (no ``calibration.json``) is never written to.
    """
    model = re.sub(r"[^A-Za-z0-9]", "", active.profile().name.replace("ZWO Seestar", ""))
    name = f"{_night(when)}_{model}_g{int(gain):03d}"
    n = 1
    while True:
        root = base / (name if n == 1 else f"{name}-{n}")
        ours = not root.exists() or (root / SETS_FILENAME).exists()
        if ours and not any((root / k).exists() for k in kinds) and _open_log(root) is not None:
            return root
        n += 1


# ---------------------------------------------------------------------------
# The service
# ---------------------------------------------------------------------------


class CalibrateService:
    """One set at a time; its record, its thread, its controls."""

    def __init__(self, hub: "Hub") -> None:
        self._hub = hub
        self.options = Options()
        self._run: _Run | None = None
        self._runs = 0
        self._state = _idle()
        self._last_run: Match | None = None
        #: ``(start to pixels, exposure)`` of the last frames, for the estimates.
        self._frame_costs: list[tuple[float, float]] = []
        self._sequence_was_active = False
        self._published: dict[str, Any] | None = None
        hub.bus.add_tap(self._on_event)

    # -- record ------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return self._run is not None

    def _match(self) -> Match:
        """Lock held: the last run, else the camera settings."""
        if self._last_run is not None:
            return self._last_run
        s = self._hub._capture_settings
        name = s.filter
        if is_dark_slot(name):  # a dark was the last thing taken: its slot is not a filter
            name = next((n for n in active.profile().filter_names if not is_dark_slot(n)), name)
        return Match(((s.exposure_s, s.gain, name),), "camera")

    def _rows(self, match: Match) -> dict[str, Any]:
        """The darks and biases of the end-of-run card, for these settings."""
        hub, options = self._hub, self.options
        steps = [
            SequenceStep(exposure_s=e, gain=g, filter_name=f, count=1) for e, g, f in match.series
        ]
        limits = hub._camera_limits
        return wrapup.calibration(
            SequencePlan(steps=steps),
            tonight=[],
            # This set's own frames, else the telescope's last run (S96).
            overhead=wrapup.overhead_s(self._frame_costs)
            or self._hub.frame_time.overhead()[0]
            or FRAME_COST_S,
            cadence=None,
            min_exposure_s=limits.exposure_min_s if limits is not None else None,
            dark_slot=hub.wheel.has_dark_slot,
            darks=options.darks,
            biases=options.biases,
        )

    def _refusal(self) -> ApiError | None:
        """Lock held: why no set can start now."""
        hub = self._hub
        if hub._slots["camera"].state != "connected" or hub._camera is None:
            return ApiError(409, "not_connected", "Connect the camera first.")
        if hub.sequence.active or hub._camera_state.owner == "sequence":
            return ApiError(409, "run_active", RUN_BUSY, details={"owner": "sequence"})
        if hub._autofocus is not None:
            return ApiError(
                409,
                "busy",
                "Autofocus is running — it owns the camera. Wait for it to finish.",
                details={"owner": "autofocus"},
            )
        conflict, accepted = hub.profile_conflict()
        if conflict and not accepted:  # the limits and the folder name come from the profile
            return ApiError(
                409,
                "profile_mismatch",
                f"The camera does not match the telescope profile: {conflict}. Disconnect and "
                "choose the right telescope in Connection.",
            )
        return None

    def _build(self) -> dict[str, Any]:
        """Lock held: the whole record."""
        match = self._run.match if self._run is not None else self._match()
        rows = self._rows(match)
        refusal = self._refusal() if self._run is None else None
        frames = 2 * self.options.per_position
        exposure = self._state["exposure_s"] if self._state["kind"] == "flats" else None
        flats_s = (frames + 2) * ((exposure or self.options.first_exposure_s) + rows["overhead_s"])
        return {
            **self._state,
            "target_adu": [int(v) for v in flats.TARGET_ADU],
            "settings": match.to_dict(),
            "estimate_s": {
                "darks": round(sum(r["estimate_s"] for r in rows["darks"] + rows["biases"])),
                "flats": round(flats_s),
            },
            "available": refusal is None,
            "reason": refusal.message if refusal is not None else None,
        }

    def record(self) -> dict[str, Any]:
        """``GET /api/calibrate``."""
        if self._run is None:
            self._read_last_run()
        with self._hub._lock:
            return self._build()

    def snapshots(self, seq: int) -> list[tuple[str, int, dict[str, Any]]]:
        """Lock held: what a new ``/ws/events`` client receives."""
        return [("calibrate", seq, {"type": "calibrate", **self._build()})]

    def _publish(self) -> dict[str, Any]:
        with self._hub._lock:
            record = self._build()
            if record != self._published:
                self._published = record
                self._hub._publish("calibrate", record)
            return dict(record)

    def _set(self, **changes: Any) -> dict[str, Any]:
        with self._hub._lock:
            self._state = {**self._state, **changes}
            return self._publish()

    def _on_event(self, kind: str, _payload: dict[str, Any]) -> None:
        """Bus tap: a run, an autofocus or a device change moves ``available`` and ``settings``."""
        if kind != "status":
            return
        with self._hub._lock:
            running = self._hub.sequence.active
            ended, self._sequence_was_active = self._sequence_was_active and not running, running
            self._publish()
        if ended:  # its settings are read from the disk, never on the publishing thread

            def refresh() -> None:
                self._read_last_run()
                self._publish()

            threading.Thread(target=refresh, name="argos-calibrate-last-run", daemon=True).start()

    def _read_last_run(self) -> None:
        hub = self._hub
        root = (hub.sequence.record().get("last_result") or {}).get("run_root")
        self._last_run = find_last_run(hub._sessions_root(), Path(root) if root else None)

    def _log(self, level: str, message: str) -> None:
        self._hub.log(level, message, source="calibrate", topic="camera")  # type: ignore[arg-type]

    # -- commands (request threads) ------------------------------------------------

    def refuse_if_active(self) -> None:
        """409 ``busy`` for anything that needs the camera, the focuser or a still mount."""
        if self._run is not None:
            raise ApiError(409, "busy", OWNED, details={"owner": "calibrate"})

    def start(self, kind: str) -> dict[str, Any]:
        """``POST /api/calibrate/darks`` and ``/flats``."""
        hub = self._hub
        if self._run is None:
            self._read_last_run()
        with hub._lock:
            self.refuse_if_active()
            refusal = self._refusal()
            if refusal is not None:
                raise refusal
            self._runs += 1
            run = _Run(
                kind=kind,
                number=self._runs,
                match=self._match(),
                camera=hub._camera,
                generation=hub._slots["camera"].generation,
                options=self.options,
            )
            self._run = run  # from here every other camera user is refused
        try:
            if kind == "flats":
                self._check_wheel(run)
                self._check_arm()
            self._check_disk()
            self._take_camera(run)
        except _Failed as exc:
            self._run = None
            raise ApiError(409, exc.problem, exc.message) from exc
        except BaseException:
            self._run = None
            raise
        try:
            return self._launch(run)
        except Exception as exc:
            # Never leave a set registered without its thread: the camera would stay taken.
            logger.exception("Calibration start failed")
            text = f"The set could not start: {exc}"
            self._finish(run, {"state": "failed", "problem": "device", "message": text})
            raise ApiError(500, "internal_error", text) from exc

    def _launch(self, run: _Run) -> dict[str, Any]:
        hub = self._hub
        if run.kind == "flats":
            total = 2 * run.options.per_position
        else:
            rows = self._rows(run.match)
            total = sum(r["count"] for r in rows["darks"] + rows["biases"])
        run.thread = threading.Thread(
            target=self._main, args=(run,), name="argos-calibrate", daemon=True
        )
        record = self._set(
            **{
                **_idle(run.number),
                "state": "running",
                "kind": run.kind,
                "step": "light" if run.kind == "flats" else "frames",
                "total": total,
                "started_utc": utc_iso(),
            }
        )
        hub.focuser.lock("calibrate")
        hub.keep_awake.want("Calibration frames are being taken")
        self._log("cmd", f"Taking {run.kind}: {total} frames.")
        hub.set_activity(f"Taking {run.kind}…", source="calibrate", topic="camera", log=False)
        run.thread.start()
        return record

    def _take_camera(self, run: _Run) -> None:
        """Live view and a single capture give way, as for an autofocus."""
        hub = self._hub
        with hub._lock:
            preempt = hub._job is not None
        if preempt:
            hub._stop_job(join_s=_STOP_JOIN_S)
            self._log("info", "Live view stopped: the calibration owns the camera.")
        with hub._lock:
            if hub._slots["camera"].generation != run.generation:
                raise ApiError(409, "not_connected", "The camera was disconnected.")
            if hub._job is not None:
                raise ApiError(409, "busy", "Camera is still stopping — try again in a moment")
            hub._save = None
            hub._refresh_camera(
                state="idle", owner="calibrate", current=None, save_pending=0, waiting_for=None
            )

    def _check_wheel(self, run: _Run) -> None:
        """A flat belongs to one filter: a wheel that is not connected could sit on any slot."""
        wheel, name = self._hub.wheel, run.match.series[0][2]
        if not wheel.connected:
            if active.profile().filter_names:
                raise _Failed("wheel", "Connect the filter wheel first.")
        elif wheel.canonical(name) is None:
            raise _Failed("wheel", f"The filter wheel has no '{name}' slot, used by the last run.")

    def _check_arm(self) -> None:
        """A Seestar's arm is closed at home (``AtHome``) or parked. Nothing here moves it."""
        hub = self._hub
        with hub._lock:
            mount = hub._mount
            closed = hub._mount_state.state == "parked"
        if mount is None:
            return
        reader = getattr(mount, "arm_closed", None)
        if closed or (reader is not None and reader()):
            raise _Failed("arm_closed", "Open the arm in the Seestar app first.")

    def _check_disk(self) -> None:
        with self._hub._lock:
            sensor = self._hub._camera_state.sensor
        folder = self._base()
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        need = 100 * 2 * sensor.width * sensor.height if sensor is not None else 0
        if not os.access(folder, os.W_OK) or shutil.disk_usage(folder).free < need:
            raise _Failed("device", f"No room to save the frames in {folder}.")

    def proceed(self) -> dict[str, Any]:
        """``POST /api/calibrate/continue``: the observer did what was asked."""
        with self._hub._lock:
            run = self._run
            if run is None or self._state["state"] != "waiting":
                raise ApiError(409, "not_waiting", "Nothing is waiting for an answer.")
            record = self._set(state="running", problem=None, message=None)
            run.answered.set()
        return record

    def stop(self) -> dict[str, Any]:
        """``POST /api/calibrate/stop``: the frames saved are kept. Harmless when idle."""
        run = self._run
        if run is not None:
            run.cancel.set()
            if run.thread is not None and run.thread.is_alive():
                run.thread.join(_STOP_JOIN_S)
        with self._hub._lock:
            return self._build()

    def device_lost(self, device_id: str) -> None:
        """The hub is disconnecting a device (no lock held)."""
        run = self._run
        if run is None or device_id not in ("camera", "filterwheel"):
            return
        label = "camera" if device_id == "camera" else "filter wheel"
        run.lost = f"The {label} was disconnected."
        run.cancel.set()
        if run.thread is not None and run.thread.is_alive():
            run.thread.join(_LOST_JOIN_S)

    # -- the thread --------------------------------------------------------------------

    def _main(self, run: _Run) -> None:
        end: dict[str, Any] = {"state": "failed", "problem": "device", "message": "Unexpected end."}
        try:
            end = self._darks(run) if run.kind == "darks" else self._flats(run)
        except _Stopped:
            if run.lost is not None:
                end = {"state": "failed", "problem": "device", "message": run.lost}
            else:
                end = {"state": "stopped", "problem": None, "message": None}
        except _Failed as exc:
            end = {"state": "failed", "problem": exc.problem, "message": exc.message}
        except Exception as exc:
            logger.exception("Calibration failed")
            text = str(exc) or type(exc).__name__
            end = {"state": "failed", "problem": "device", "message": text}
        finally:
            self._finish(run, end)

    def _finish(self, run: _Run, end: dict[str, Any]) -> None:
        hub = self._hub
        self._write_set(run, end)
        if hub.focuser.record().get("locked_by") == "calibrate":
            hub.focuser.lock(None)
            hub.focuser.wake()
        with hub._lock:
            if hub._camera_state.owner == "calibrate":
                changes: dict[str, Any] = {"owner": "idle", "current": None}
                if hub._camera_state.state in CAMERA_BUSY:
                    changes["state"] = "idle"
                hub._refresh_camera(**changes)
            hub.keep_awake.want(None)
            self._run = None
            self._set(**{"step": None, "ended_utc": utc_iso(), **end})
            done, total = self._state["done"], self._state["total"]
        if run.slot_before is not None and run.lost is None:
            try:  # nothing else turns the wheel back from Dark
                hub.wheel.select(run.slot_before)
            except ApiError as exc:
                self._log("warning", f"Filter wheel not returned: {exc.message}")
        what, state = run.kind.capitalize(), end["state"]
        if state == "done":
            self._log("ok", f"{what} done: {done} frames.")
        elif state == "stopped":
            self._log("info", f"{what} stopped at {done} of {total}: frames kept.")
        else:
            words = end.get("message") or end.get("problem")
            self._log("error", f"{what} failed: {words}")
        hub.set_activity(f"{what} {state}", source="calibrate", topic="camera", log=False)

    def _ask(
        self, run: _Run, step: str, problem: str | None = None, message: str | None = None
    ) -> None:
        """Wait for the observer (Continue), whatever the time it takes."""
        run.answered.clear()
        run.check()
        self._set(state="waiting", step=step, problem=problem, message=message)
        while not run.answered.wait(run.options.poll_s):
            run.check()
        run.check()

    # -- darks ------------------------------------------------------------------------

    def _darks(self, run: _Run) -> dict[str, Any]:
        hub = self._hub
        with hub._lock:
            rows = self._rows(run.match)
            dark = hub.wheel.canonical("Dark") if hub.wheel.has_dark_slot else None
            before = hub.wheel.slot or hub.wheel.target
        name = run.match.series[0][2]
        if dark is not None:
            if before is not None and not is_dark_slot(before):
                run.slot_before = before
            self._turn_wheel(run, dark)
            name = dark
        else:
            self._log("warning", "No Dark slot: the frames are only dark if the lens is covered.")
        bias_level: dict[int, float] = {}
        level = 0.0
        for frame_type, row in [("bias", r) for r in rows["biases"]] + [
            ("dark", r) for r in rows["darks"]
        ]:
            exposure_s, gain = float(row["exposure_s"]), int(row["gain"])
            self._set(exposure_s=exposure_s)
            for _ in range(row["count"]):
                for attempt in (1, 2):
                    shot = self._expose(run, frame_type, exposure_s, gain, name)
                    level = float(np.median(shot.pixels))
                    self._set(level_adu=round(level))
                    if frame_type == "bias" or level <= bias_level[gain] + DARK_LEAK_ADU:
                        break
                    if attempt == 2:
                        raise _Failed(
                            "device",
                            "Light reaches the camera: cover the telescope, then start again.",
                        )
                if frame_type == "bias":
                    bias_level[gain] = level
                self._save(run, shot)
        return {
            "state": "done",
            "result": {
                "ok": True,
                "frames": self._state["done"],
                "evenness_pct": None,
                "level_adu": round(level),
            },
        }

    # -- flats ------------------------------------------------------------------------

    def _flats(self, run: _Run) -> dict[str, Any]:
        options = run.options
        limits = flats.Limits.of_profile(active.profile())
        _exposure, gain, name = run.match.series[0]
        with self._hub._lock:
            sensor = self._hub._camera_state.sensor
        bayer = sensor.bayer if sensor is not None else None
        self._turn_wheel(run, name)
        self._return_focus(run)

        exposure_s = options.first_exposure_s
        short_accepted = False
        cells: tuple[list[np.ndarray], list[np.ndarray]] = ([], [])
        levels: list[float] = []

        def shoot(t: float) -> tuple[_Shot, flats.FlatMeasure]:
            shot = self._expose(run, "flat", t, gain, name)
            m = flats.measure(shot.pixels, bayer, limits)
            self._set(exposure_s=t, level_adu=round(m.level))
            return shot, m

        def set_light(t: float) -> tuple[float, flats.FlatMeasure]:
            """Find the exposure, asking for more or less light as often as needed."""
            nonlocal short_accepted
            while True:
                self._set(step="light")
                verdict, t, m = self._search(shoot, t, limits, options)
                if verdict == "ok" and t < options.preferred_s and not short_accepted:
                    short_accepted = True  # asked once: a screen may not dim further
                    verdict = "too_bright"
                if verdict == "ok":
                    self._set(step="frames")
                    return t, m
                self._ask(run, "adjust", verdict)
                self._check_arm()

        for position in (1, 2):
            if position == 2:
                self._ask(run, "turn")
                self._check_arm()
                self._set(position=2)
            exposure_s, reference = set_light(exposure_s)
            retaken = False
            while len(cells[position - 1]) < options.per_position:
                shot, m = shoot(exposure_s)
                problem = flats.check(m, reference, limits)
                if problem is None:
                    self._save(run, shot)
                    cells[position - 1].append(m.cells)
                    levels.append(m.level)
                    retaken = False
                elif not retaken:
                    self._log("warning", f"Flat not kept ({problem}): taking it again.")
                    retaken = True
                else:
                    self._ask(run, "adjust", problem)
                    self._check_arm()
                    exposure_s, reference = set_light(exposure_s)
                    retaken = False

        even = flats.compare_positions(*cells)
        run.summary = {
            "evenness_pct": round(even.evenness_pct, 2),
            "slope_pct": round(even.slope_pct, 2),
        }
        message = None
        self._log("info", f"Flats: the two positions agree within {even.disagreement_pct:.1f} %.")
        if even.slope_pct > flats.SLOPE_PCT:
            message = (
                f"The tablet's light also has a slope of {even.slope_pct:.1f} % from edge to "
                "edge; half of it stays in these flats."
            )
            self._log("warning", message)
        return {
            "state": "done" if even.ok else "failed",
            "problem": None if even.ok else "uneven",
            "message": message,
            "result": {
                "ok": even.ok,
                "frames": len(levels),
                "evenness_pct": round(even.disagreement_pct, 1),
                "level_adu": round(float(np.mean(levels))),
            },
        }

    @staticmethod
    def _search(
        shoot: Callable[[float], tuple[Any, flats.FlatMeasure]],
        exposure_s: float,
        limits: flats.Limits,
        options: Options,
    ) -> tuple[str, float, flats.FlatMeasure]:
        """At most ``test_frames`` test frames: ``("ok" or a problem, exposure, measure)``."""
        tried = exposure_s
        for _ in range(options.test_frames):
            tried = exposure_s
            _shot, m = shoot(tried)
            step = flats.next_exposure(tried, m, limits, longest=options.longest_s)
            if step.verdict != "expose":
                return step.verdict, tried, m
            exposure_s = step.exposure_s
        # The level does not follow the exposure: the light changed during the search.
        return "unstable", tried, m

    # -- devices ----------------------------------------------------------------------

    def _turn_wheel(self, run: _Run, name: str) -> None:
        """The wheel on *name*, read back (no wheel: a camera without one)."""
        hub, wheel = self._hub, self._hub.wheel
        if not wheel.connected:
            return
        wheel.wait_settled(run.cancel)
        run.check()
        target = wheel.canonical(name)
        if wheel.moving or wheel.slot != target:
            try:
                wheel.select(name)
            except ApiError as exc:
                raise _Failed("wheel", exc.message) from exc
            wheel.wait_settled(run.cancel)
            run.check()
        with hub._lock:
            there = None if wheel.moving else wheel.slot
        if there is None or there != target:
            raise _Failed("wheel", f"The filter wheel is on '{there or '?'}', not on '{name}'.")

    def _return_focus(self, run: _Run) -> None:
        """The focuser back to the last run's step; asks once when it does not get there."""
        target = run.match.focus
        if target is None:
            self._log("info", "The focus of the last run is not known: the focus is left as it is.")
            return
        if self._hub.focuser.handle is None:
            self._log("warning", "No focuser connected: its position is not checked.")
            return
        problem = self._move_focus(run, target)
        run.check()
        if problem is None:
            return
        self._ask(run, "adjust", "focus_moved", problem)
        problem = self._move_focus(run, target)
        run.check()
        if problem is not None:  # Continue pressed on it: the observer's choice
            self._log("warning", f"Flats taken at another focus than the last run's: {problem}")

    def _move_focus(self, run: _Run, target: int) -> str | None:
        """Why the focuser is not at *target*, or ``None``.

        A stop does not cut the move: the run's focus is a better place than half-way.
        """
        service = self._hub.focuser
        focuser = service.handle
        try:
            position = int(focuser.get_position())
            if abs(position - target) <= FOCUS_TOLERANCE:
                return None
            self._log("cmd", f"Focus {position} → {target} (the last run's).")
            focuser.move_to(target)
            service.note_target(target)
            deadline = time.monotonic() + run.options.focus_deadline_s
            while (moving := bool(focuser.is_moving())) and time.monotonic() < deadline:
                time.sleep(run.options.poll_s)
            position = int(focuser.get_position())
            service.note_position(position, moving)
        except Exception as exc:
            return f"Focuser: {exc}"
        if abs(position - target) <= FOCUS_TOLERANCE:
            return None
        return f"The focuser is at {position}, not at {target}."

    def _expose(self, run: _Run, frame_type: str, exposure_s: float, gain: int, name: str) -> _Shot:
        """One frame, shown to the clients. A camera error is tried again once (a Wi-Fi cut)."""
        try:
            return self._expose_once(run, frame_type, exposure_s, gain, name)
        except (ExposureCancelled, _Stopped):
            raise _Stopped() from None
        except Exception as exc:
            run.check()
            self._log("warning", f"Camera: {exc} — trying once more.")
        try:
            return self._expose_once(run, frame_type, exposure_s, gain, name)
        except (ExposureCancelled, _Stopped):
            raise _Stopped() from None
        except Exception as exc:
            run.check()
            raise _Failed("device", f"Camera: {exc}") from exc

    def _expose_once(
        self, run: _Run, frame_type: str, exposure_s: float, gain: int, name: str
    ) -> _Shot:
        hub = self._hub
        run.check()
        times: dict[str, datetime] = {}

        def on_start() -> None:
            times["start"] = datetime.now(timezone.utc)

        def on_readout() -> None:
            times["end"] = datetime.now(timezone.utc)
            with hub._lock:
                if hub._camera_state.owner == "calibrate":
                    hub._set_camera(state="downloading")

        values: dict[str, Any] = {
            "exposure_s": exposure_s,
            "gain": gain,
            "frame_type": frame_type,
            "filter": name,
            "object_name": OBJECT_NAME,
            "light": is_light_frame(frame_type),
            "origin": "calibrate",
        }
        with hub._lock:
            hub._refresh_camera(state="exposing", current=FrameSettings(**values).to_dict())
        began = time.monotonic()
        try:
            pixels = run.camera.expose(
                exposure_s, gain, run.cancel, on_readout, light=values["light"], on_start=on_start
            )
        finally:
            with hub._lock:
                if hub._camera_state.owner == "calibrate":
                    hub._refresh_camera(state="idle", current=None)
        run.check()
        self._frame_costs = [*self._frame_costs[-19:], (time.monotonic() - began, exposure_s)]
        end = times.get("end") or datetime.now(timezone.utc)
        start = times.get("start") or end - timedelta(seconds=exposure_s)
        frame = FrameSettings(**values, started_utc=utc_iso(start))
        with hub._lock:
            hub._frame_seq += 1
            seq = hub._frame_seq
            sensor = hub._camera_state.sensor
        encoded = encode_frame(
            pixels,
            seq=seq,
            exposure_s=exposure_s,
            timestamp=utc_iso(end),
            source=getattr(run.camera, "source", "simulator"),
            extra={
                "bayer": sensor.bayer if sensor is not None else None,
                "origin": "calibrate",
                "frame_type": frame_type,
                "gain": gain,
                "filter": name,
                "started_utc": frame.started_utc,
                "save": False,
            },
        )
        with hub._lock:
            hub.bus.publish_frame(encoded)
            hub._refresh_camera(last_frame_seq=seq)
        # Not metered: "stars" found on a flat would change the photometry aperture.
        ready_s = (end - start).total_seconds() if len(times) == 2 else None
        return _Shot(pixels, frame, start, end, seq, ready_s)

    # -- files ------------------------------------------------------------------------

    def _base(self) -> Path:
        """Beside the sessions folder, never inside it."""
        return self._hub._sessions_root().parent / "calibration"

    def _root(self, run: _Run, gain: int, when: datetime) -> Path:
        if gain not in run.roots:
            kinds = ("flats",) if run.kind == "flats" else ("darks", "biases")
            root = calibration_folder(self._base(), when, gain, kinds)
            log = _open_log(root)
            assert log is not None  # calibration_folder checked it
            log.profile_mismatch = self._hub.profile_conflict()[0] or log.profile_mismatch
            run.roots[gain], run.logs[root] = root, log
            self._set(folder=str(root))
        return run.roots[gain]

    def _save(self, run: _Run, shot: _Shot) -> None:
        """Write one kept frame and its ``session.json`` row, and count it."""
        hub, frame = self._hub, shot.frame
        with hub._lock:
            job = hub._save_job(shot.pixels, shot.start, shot.end, frame, shot.seq)
        job.setup["ready_s"] = shot.ready_s
        readings: dict[str, Any] = {}
        try:
            readings = dict(run.camera.fits_readings())
        except Exception as exc:  # best effort, as for a Take shot
            logger.warning("Camera reads for the FITS header failed: %s", exc)
        name = wheel_filter_name(job.wheel, frame.filter, self._log)
        context = frame_context(job, name, readings)
        context.sky_adu = float(np.median(shot.pixels))
        kind = image_type(frame.frame_type)
        try:
            root = self._root(run, frame.gain, shot.start)
            log = run.logs[root]
            filename = FITSWriter.build_filename(
                OBJECT_NAME,
                kind,
                shot.start,
                frame.exposure_s,
                name,
                1 + sum(1 for f in log.frames if f.image_type == kind),
                frame.gain,
            )
            FITSWriter.write(
                shot.pixels,
                root / _FOLDERS[frame.frame_type] / filename,
                shot.start,
                shot.end,
                frame.exposure_s,
                frame.gain,
                kind,
                context=context,
                overwrite=False,
            )
            log.add(
                FrameRecord(
                    filename=filename,
                    image_type=kind,
                    filter_name=name,
                    exposure_s=frame.exposure_s,
                    gain=frame.gain,
                    timestamp=shot.start.isoformat(),
                    sky_adu=context.sky_adu,
                    peak_adu=int(shot.pixels.max()),
                )
            )
            log.write(root / SESSION_FILENAME)
        except OSError as exc:
            raise _Failed("device", f"The frame could not be saved: {exc}") from exc
        self._set(done=self._state["done"] + 1)

    def _write_set(self, run: _Run, end: dict[str, Any]) -> None:
        """Whether the set is complete and good, for whoever reads the folder later."""
        for root in run.roots.values():
            path = root / SETS_FILENAME
            try:
                sets = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
                sets[run.kind] = {
                    "state": end["state"],
                    "problem": end.get("problem"),
                    "frames": self._state["done"],
                    "frames_wanted": self._state["total"],
                    "matches": run.match.to_dict(),
                    "ended_utc": utc_iso(),
                    **run.summary,
                }
                path.write_text(json.dumps(sets, indent=2), encoding="utf-8")
            except (OSError, ValueError, TypeError) as exc:
                logger.warning("%s not written: %s", path, exc)
