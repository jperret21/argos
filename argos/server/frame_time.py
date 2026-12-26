"""What a frame costs on top of its exposure, measured on the recorded runs (S96).

The plan's estimate added 3 s per frame; an S30 Pro takes about 11 s to hand a frame
over, whatever the exposure. ``session.json`` holds each frame's start, exposure and
planned pause (0.5.1), so the newest run of the same telescope says what the next one
will take. Read only; nothing is written.
"""

from __future__ import annotations

import json
import logging
import math
import statistics
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from argos.core.imaging.session_log import SESSION_FILENAME

if TYPE_CHECKING:
    from argos.server.hub import Hub

logger = logging.getLogger(__name__)

#: ``telescope`` of a run made with the simulated camera: it teaches nothing.
SIMULATOR = "simulator"
#: Before any recorded run: seconds on top of the exposure, seen on one S30 Pro
#: (2026-12-26, 20 darks, median 11.2 s). Other telescopes keep the 3 s of the core.
PROFILE_S = {"s30pro": 11.0}
#: Fewer timed frames than this say nothing.
MIN_FRAMES = 3
#: The newest run folders looked at.
MAX_RUNS = 30


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def measured_overhead(frames: list[Any]) -> float | None:
    """Median seconds per frame on top of its exposure and pause, None when too few.

    Start to start between two frames of a step without a cadence; a frame waiting for
    its cadence counts its own ready, download and write times instead. The median
    leaves out the gaps that hold an autofocus, a dither or a pause.
    """
    rows = [f for f in frames if isinstance(f, dict)]
    extra: list[float] = []
    for row, following in zip(rows, rows[1:] + [{}]):
        exposure, interval = _number(row.get("exposure_s")), _number(row.get("interval_s"))
        if exposure is None or interval is None:
            continue  # written before 0.5.1: its pause is unknown
        if _number(row.get("cadence_s")) is not None:
            parts = [_number(row.get(k)) for k in ("ready_s", "download_s", "save_s")]
            taken = sum(p for p in parts if p is not None) if parts[0] is not None else None
        else:
            try:
                start = datetime.fromisoformat(row["timestamp"])
                taken = (datetime.fromisoformat(following["timestamp"]) - start).total_seconds()
                taken -= interval
            except (KeyError, TypeError, ValueError):
                continue
        if taken is not None and taken >= exposure:
            extra.append(taken - exposure)
    return float(statistics.median(extra)) if len(extra) >= MIN_FRAMES else None


class FrameTime:
    """The per-frame time of the telescope in use; re-read after each run."""

    def __init__(self, hub: "Hub") -> None:
        self._hub = hub
        self._cached: tuple[tuple[str, str], float | None] | None = None

    def telescope(self) -> str:
        """The telescope profile's key, or ``simulator`` with a simulated camera."""
        camera = self._hub._camera
        if camera is not None and getattr(camera, "source", SIMULATOR) == SIMULATOR:
            return SIMULATOR
        return str(self._hub.config.get("hardware.profile", "") or "")

    def forget(self) -> None:
        """A run ended: its frames are the newest."""
        self._cached = None

    def overhead(self) -> tuple[float | None, str]:
        """``(seconds, source)``: ``run`` (measured), ``profile`` or ``default`` (None: the
        core's 3 s)."""
        telescope = self.telescope()
        if telescope == SIMULATOR:
            return None, "default"
        root = self._hub._sessions_root()
        key = (telescope, str(root))
        cached = self._cached
        if cached is None or cached[0] != key:
            cached = self._cached = (key, self._scan(Path(root), telescope))
        if cached[1] is not None:
            return cached[1], "run"
        known = PROFILE_S.get(telescope)
        return known, "default" if known is None else "profile"

    @staticmethod
    def _scan(root: Path, telescope: str) -> float | None:
        try:
            # Run folders start with their UTC time: the names sort by date.
            runs = sorted((p for p in root.iterdir() if p.name[:8].isdigit()), reverse=True)
        except OSError:
            return None
        for run in runs[:MAX_RUNS]:
            try:
                data = json.loads((run / SESSION_FILENAME).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or data.get("telescope") != telescope:
                continue
            frames = data.get("frames")
            value = measured_overhead(frames) if isinstance(frames, list) else None
            if value is not None:
                return value
        return None
