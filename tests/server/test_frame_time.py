"""S96: the plan's estimate uses what a frame of this telescope was measured to take."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from argos.core.imaging.sequencer import SequencePlan, SequenceStep, estimated_duration_s
from argos.server.frame_time import measured_overhead
from tests.server.conftest import AUTH, science_client

T0 = datetime(2026, 12, 26, 20, 0, 0, tzinfo=timezone.utc)


def _frames(gaps, *, exposure=10.0, interval=0.0, **more) -> list[dict]:
    t, rows = T0, []
    for gap in [*gaps, 0.0]:
        rows.append(
            {"timestamp": t.isoformat(), "exposure_s": exposure, "interval_s": interval, **more}
        )
        t += timedelta(seconds=gap)
    return rows


def _write_run(root, name: str, telescope: str | None, gaps) -> None:
    folder = root / name
    folder.mkdir(parents=True)
    data = {"schema": 1, "frames": _frames(gaps)}
    if telescope is not None:
        data["telescope"] = telescope
    (folder / "session.json").write_text(json.dumps(data), encoding="utf-8")


def test_the_overhead_is_what_a_frame_takes_beyond_its_exposure_and_pause():
    assert measured_overhead(_frames([21.0, 21.2, 21.4])) == pytest.approx(11.2)
    assert measured_overhead(_frames([26.0] * 4, interval=5.0)) == pytest.approx(11.0)
    # An autofocus between two frames is not the frame's time.
    assert measured_overhead(_frames([21.0, 21.0, 300.0, 21.0, 21.0])) == pytest.approx(11.0)
    assert measured_overhead(_frames([21.0, 21.0])) is None  # two gaps say nothing


def test_a_frame_that_waits_for_its_cadence_counts_its_own_times():
    rows = _frames([60.0] * 4, cadence_s=60.0, ready_s=14.0, download_s=6.5, save_s=0.5)
    assert measured_overhead(rows) == pytest.approx(11.0)  # not 50
    assert measured_overhead(_frames([60.0] * 4, cadence_s=60.0)) is None


def test_a_run_written_before_the_pause_was_recorded_teaches_nothing():
    rows = _frames([55.0] * 5)
    for row in rows:
        row["interval_s"] = None
    assert measured_overhead([*rows, "damaged", None]) is None


def test_a_cadence_the_telescope_cannot_hold_counts_the_frame():
    plan = SequencePlan(steps=[SequenceStep(count=10, exposure_s=10.0, cadence_s=13.0)])
    assert estimated_duration_s(plan) == 130.0  # nothing known
    assert estimated_duration_s(plan, 11.0) == 210.0
    assert estimated_duration_s(plan, 2.0) == 130.0
    plain = SequencePlan(steps=[SequenceStep(count=10, exposure_s=10.0, interval_s=1.0)])
    assert estimated_duration_s(plain, 11.0) == 220.0


def test_the_newest_run_of_this_telescope_gives_the_estimate(make_client, tmp_path, monkeypatch):
    client = science_client(make_client, tmp_path)
    hub = client.app.state.hub
    assert hub.frame_time.overhead() == (11.0, "profile")  # an S30 Pro, no run yet
    root = client.sessions_path
    _write_run(root, "20261224T200000Z_A", "s30pro", [22.5] * 4)
    _write_run(root, "20261225T200000Z_B", "s30pro", [18.0] * 4)
    _write_run(root, "20261226T200000Z_C", "simulator", [10.1] * 4)
    _write_run(root, "20261227T200000Z_D", "s50", [15.0] * 4)
    _write_run(root, "20261228T200000Z_E", None, [70.0] * 4)
    (root / "20261229T200000Z_F").mkdir()
    (root / "20261229T200000Z_F" / "session.json").write_text("{", encoding="utf-8")
    assert hub.frame_time.overhead() == (11.0, "profile")  # read again after a run only
    hub.frame_time.forget()
    assert hub.frame_time.overhead() == (8.0, "run")
    derived = client.get("/api/sequence/plan", headers=AUTH).json()["derived"]
    assert (derived["overhead_s"], derived["overhead_source"]) == (8.0, "run")
    assert derived["estimate_s"] == 180.0  # 10 x (10 + 8); 130 before
    monkeypatch.setattr(type(hub), "_camera", SimpleNamespace(source="simulator"))
    assert hub.frame_time.overhead() == (None, "default")
