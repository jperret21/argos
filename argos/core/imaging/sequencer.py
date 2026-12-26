"""Acquisition sequence model and expansion — pure logic, no Qt, no I/O.

Defines the multi-step sequence plan used by the advanced sequencer and the
``expand_plan`` flattener that turns a plan into the ordered list of frames to
shoot. Kept free of PyQt and hardware so it stays unit-testable in isolation
(this is where the business logic of sequencing lives, per CLAUDE.md).
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from argos.core.imaging.fits_writer import IMAGE_TYPE_MAP, filter_token

logger = logging.getLogger(__name__)

#: Frame types accepted in a step (UI-facing short names).
FRAME_TYPES: tuple[str, ...] = ("Light", "Dark", "Flat", "Bias")

#: Name of the wheel's opaque slot (Seestar position 0) — matched
#: case-insensitively by the worker; wheels without one skip the move.
DARK_FILTER_NAME = "Dark"


@dataclass
class SequenceStep:
    """One block of identical frames in a sequence plan.

    Attributes:
        enabled:      Whether this step is included when the plan runs.
        frame_type:   One of ``FRAME_TYPES`` (maps to a FITS ``IMAGETYP``).
        filter_name:  Filter to use (ignored for Dark/Bias frames).
        exposure_s:   Exposure time in seconds.
        gain:         Camera gain value.
        count:        Number of frames to shoot for this step.
        interval_s:   Idle delay inserted after each frame of this step.
        cadence_s:    Optional start-to-start cadence. When set, the sequence
                      waits only for the remaining cadence after acquisition;
                      it never adds ``interval_s`` on top. Used for transit
                      time series, where cadence is a scientific constraint.
        dither_every: Dither cadence (frames). 0 = off. Dithering is not
                      supported on the Seestar (no guiding) — kept for forward
                      compatibility only.
    """

    enabled: bool = True
    frame_type: str = "Light"
    filter_name: str = "LRGB"
    exposure_s: float = 10.0
    gain: int = 80
    count: int = 10
    interval_s: float = 0.0
    cadence_s: float | None = None
    dither_every: int = 0


#: End-of-sequence actions (UI-facing values, stored in the plan).
ON_COMPLETE_CHOICES: tuple[str, ...] = ("Nothing", "Stop tracking", "Park mount")


@dataclass
class SequencePlan:
    """An ordered list of steps plus sequence-level options.

    Attributes:
        steps:                      Ordered acquisition steps.
        object_name:                Target name written to FITS headers/filenames.
        repeat:                     Number of times the whole step list is replayed.
        autofocus_every_n:          Trigger autofocus every N frames (0 = off).
        autofocus_on_filter_change: Trigger autofocus whenever the filter changes.
        on_complete:                One of ``ON_COMPLETE_CHOICES`` — what to do
                                    with the mount when the plan finishes fully
                                    (an explicit user choice, logged when run).
        base_dir:                   Output root (defaults to ``Config.sessions_path``
                                    when ``None``).
        metadata:                   Optional JSON-safe science-planning hand-off
                                    written beside a sequence's raw FITS.
    """

    steps: list[SequenceStep] = field(default_factory=list)
    object_name: str = ""
    repeat: int = 1
    autofocus_every_n: int = 0
    autofocus_on_filter_change: bool = False
    on_complete: str = "Nothing"
    base_dir: Path | None = None
    metadata: dict[str, str | int | float | bool | None] = field(default_factory=dict)


@dataclass
class FrameSpec:
    """A single frame to shoot, produced by :func:`expand_plan`."""

    frame_type: str  # "Light" | "Dark" | "Flat" | "Bias"
    image_type: str  # FITS IMAGETYP, e.g. "Light Frame"
    filter_name: str
    exposure_s: float
    gain: int
    interval_s: float
    cadence_s: float | None
    dither_every: int
    frame_index: int  # 1-based counter within its (image_type, filter) bucket
    step_index: int  # index of the SequenceStep that produced it (0-based)
    is_light: bool

    @property
    def needs_filter(self) -> bool:
        """True for frame types that require a filter selection."""
        return self.frame_type in ("Light", "Flat")

    @property
    def wheel_filter(self) -> str:
        """Filter slot the wheel must sit on for this frame.

        Light/Flat use the step's filter. Dark/Bias go to the opaque
        ``Dark`` slot: on a shutterless camera (Seestar) the wheel is the
        only shutter — leaving it on a light filter turns darks into lights
        (field bug 2026-07-11).
        """
        return self.filter_name if self.needs_filter else DARK_FILTER_NAME


def _image_type_for(frame_type: str) -> str:
    """Map a short frame type ("Light") to a FITS IMAGETYP ("Light Frame")."""
    return IMAGE_TYPE_MAP.get(frame_type.lower(), frame_type)


def expand_plan(plan: SequencePlan) -> Iterator[FrameSpec]:
    """Flatten a plan into the ordered sequence of frames to shoot.

    Honors ``enabled``, ``count`` and ``repeat``. The frame index restarts per
    physically homogeneous ``(type, filter, exposure, gain)`` series and
    increases monotonically across repeats, matching Siril's fixed-basename
    sequence convention.

    Args:
        plan: The sequence plan to expand.

    Yields:
        One :class:`FrameSpec` per frame, in shooting order.
    """
    counters: dict[tuple[str, str, float, int], int] = {}
    for _pass in range(max(1, plan.repeat)):
        for step_index, step in enumerate(plan.steps):
            if not step.enabled or step.count <= 0:
                continue
            image_type = _image_type_for(step.frame_type)
            # ASCOM StartExposure(light=): shutter open. Flats need light —
            # a flat shot with light=False IS a dark on a shuttered camera (P10).
            is_light = step.frame_type in ("Light", "Flat")
            for _ in range(step.count):
                key = (image_type, step.filter_name, step.exposure_s, step.gain)
                counters[key] = counters.get(key, 0) + 1
                yield FrameSpec(
                    frame_type=step.frame_type,
                    image_type=image_type,
                    filter_name=step.filter_name,
                    exposure_s=step.exposure_s,
                    gain=step.gain,
                    interval_s=step.interval_s,
                    cadence_s=step.cadence_s,
                    dither_every=step.dither_every,
                    frame_index=counters[key],
                    step_index=step_index,
                    is_light=is_light,
                )


def total_frames(plan: SequencePlan) -> int:
    """Return the total number of frames the plan will shoot."""
    per_pass = sum(s.count for s in plan.steps if s.enabled and s.count > 0)
    return per_pass * max(1, plan.repeat)


def light_filters(plan: SequencePlan) -> list[str]:
    """The filters the plan's enabled Light steps expose through, in step order.

    Two names that give one filter token (``filter_token``) count once: they
    land in one light curve.
    """
    seen: dict[str, str] = {}
    for step in plan.steps:
        if step.enabled and step.count > 0 and step.frame_type == "Light":
            seen.setdefault(filter_token(step.filter_name), step.filter_name or "no filter")
    return list(seen.values())


def light_filters_warning(plan: SequencePlan) -> str | None:
    """S49: the plan's Light steps use two filters or more, or None.

    Each star then gets one light curve and one CSV per filter (the filter
    in the file name), its comparisons vetted per filter.
    """
    names = light_filters(plan)
    if len(names) < 2:
        return None
    listed = ", ".join(names[:-1]) + f" and {names[-1]}"
    return (
        f"Light steps use {len(names)} filters ({listed}): each star gets one light curve "
        "and one CSV per filter."
    )


#: Per-frame overhead (download + save + bookkeeping) used by the estimate.
_FRAME_OVERHEAD_S = 3.0


def estimated_duration_s(plan: SequencePlan, overhead_s: float | None = None) -> float:
    """Rough pre-run duration: exposures + intervals + per-frame overhead.

    Autofocus passes and filter moves are not counted — the estimate is a
    floor, shown before the run so the user can sanity-check the night.

    ``overhead_s`` (S96): what a frame of this telescope is known to take on top of
    its exposure. A cadence shorter than the frame takes cannot be held, so the frame
    counts then. None: 3 s, and the cadence as asked.
    """
    extra = _FRAME_OVERHEAD_S if overhead_s is None else overhead_s

    def frame_s(s: SequenceStep) -> float:
        if s.cadence_s is None:
            return s.exposure_s + s.interval_s + extra
        return s.cadence_s if overhead_s is None else max(s.cadence_s, s.exposure_s + extra)

    per_pass = sum(s.count * frame_s(s) for s in plan.steps if s.enabled and s.count > 0)
    return per_pass * max(1, plan.repeat)


#: Metadata key: when the run stops, whatever frames are left (a transit's coverage end).
STOP_AT_KEY = "stop_at_utc"


def planned_stop(metadata: dict) -> datetime | None:
    """The plan's stop time (aware UTC), None without a readable one."""
    text = metadata.get(STOP_AT_KEY)
    if not isinstance(text, str):
        return None
    try:
        when = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return when.astimezone(timezone.utc) if when.tzinfo is not None else None


def plan_to_dict(plan: SequencePlan) -> dict:
    """Serialize a plan to a JSON-safe dict (for preset save)."""
    return {
        "object_name": plan.object_name,
        "repeat": plan.repeat,
        "autofocus_every_n": plan.autofocus_every_n,
        "autofocus_on_filter_change": plan.autofocus_on_filter_change,
        "on_complete": plan.on_complete,
        "base_dir": str(plan.base_dir) if plan.base_dir is not None else None,
        "metadata": plan.metadata,
        "steps": [asdict(s) for s in plan.steps],
    }


def plan_from_dict(data: dict) -> SequencePlan:
    """Rebuild a plan from a dict produced by :func:`plan_to_dict`.

    Frame types are matched case-insensitively (a hand-edited ``"dark"`` is
    ``"Dark"``); an unknown type raises ``ValueError`` rather than loading
    as a Light step.
    """
    canonical = {name.casefold(): name for name in FRAME_TYPES}
    steps = []
    for number, raw in enumerate(data.get("steps", []), start=1):
        step = SequenceStep(**raw)
        frame_type = canonical.get(str(step.frame_type).casefold())
        if frame_type is None:
            raise ValueError(
                f"step {number}: unknown frame type {step.frame_type!r} "
                f"(expected one of {', '.join(FRAME_TYPES)})"
            )
        step.frame_type = frame_type
        steps.append(step)
    base = data.get("base_dir")
    return SequencePlan(
        steps=steps,
        object_name=data.get("object_name", ""),
        repeat=data.get("repeat", 1),
        autofocus_every_n=data.get("autofocus_every_n", 0),
        autofocus_on_filter_change=data.get("autofocus_on_filter_change", False),
        on_complete=data.get("on_complete", "Nothing"),
        base_dir=Path(base) if base else None,
        metadata=dict(data.get("metadata") or {}),
    )
