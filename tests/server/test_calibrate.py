"""The Calibrate mode (design 09): darks and flats taken by the server, in the simulator."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from argos.core.hardware import active, catalog
from argos.server import calibrate
from argos.server.devices.alpaca import AlpacaMount
from argos.server.devices.sim_camera import LightPanel, SimCamera
from tests.server.conftest import (
    AUTH,
    TOKEN,
    log_messages,
    receive_until,
    science_client,
    status,
    wait_for,
)

ALL = ("mount", "camera", "filterwheel", "focuser")
#: ADU/s that put a flat at about 30 000 ADU in 0.05 s, the first exposure of these tests.
GOOD = 28_400 / 0.05


def _get(client) -> dict:
    return client.get("/api/calibrate", headers=AUTH).json()


def _post(client, what: str):
    return client.post(f"/api/calibrate/{what}", headers=AUTH)


def _ok(client, what: str) -> dict:
    response = _post(client, what)
    assert response.status_code == 200, response.text
    return response.json()


def _until(client, *states: str, timeout: float = 20.0) -> dict:
    return wait_for(lambda: (r := _get(client))["state"] in states and r, timeout=timeout)


def _refused(client, what: str) -> tuple[int, str]:
    response = _post(client, what)
    return response.status_code, response.json()["error"]["code"]


def _hub(client):
    return client.app.state.hub


def _panel(client) -> LightPanel:
    return _hub(client)._slots["camera"].handle.panel


def _prepare(client, **options) -> None:
    values = {"per_position": 3, "darks": 2, "biases": 3, "first_exposure_s": 0.05}
    values.update({"preferred_s": 0.02, "longest_s": 2.0, "poll_s": 0.01, **options})
    _hub(client).calibrate.options = calibrate.Options(**values)


def _open_arm(client) -> None:
    assert client.post("/api/mount/unpark", headers=AUTH).status_code == 200


@pytest.fixture
def bench(make_client, tmp_path):
    """Every device, the arm open, a good light on the lens, short sets."""
    client = science_client(make_client, tmp_path / "data", connect=ALL)
    _open_arm(client)
    _prepare(client)
    _panel(client).brightness = GOOD
    return client


def _write_run(client, focus: int | None = 5_600, **light) -> Path:
    """A finished run on the disk: two Lights (their *light* values) and their focus."""
    root = client.sessions_path / "20260925T200453Z_RR_Lyr"
    row = {"exposure_s": 0.03, "gain": 100, "filter_name": "LP", **light}
    frames = [
        {"filename": f"l_{i}.fit", "image_type": "Light Frame", "timestamp": "", **row}
        for i in (1, 2)
    ]
    (root / "lights").mkdir(parents=True)
    (root / "session.json").write_text(json.dumps({"frames": frames}))
    hdu = fits.PrimaryHDU(np.zeros((2, 2), np.uint16))
    if focus is not None:
        hdu.header["FOCUSPOS"] = focus
    hdu.writeto(root / "lights" / "l_2.fit")
    return root


# -- the whole path ----------------------------------------------------------------------


def test_flats_from_start_to_end(bench):
    record = _get(bench)
    assert record["state"] == "idle" and record["available"] and record["reason"] is None
    assert record["target_adu"] == [25000, 35000]
    assert record["settings"]["source"] == "camera"
    mount_before = status(bench)["mount"]
    started = _ok(bench, "flats")
    assert (started["state"], started["kind"], started["step"]) == ("running", "flats", "light")
    assert (started["run"], started["total"]) == (1, 6)
    turn = _until(bench, "waiting")
    assert (turn["step"], turn["problem"], turn["done"], turn["position"]) == ("turn", None, 3, 1)
    assert status(bench)["camera"]["owner"] == "calibrate"
    assert status(bench)["focuser"]["locked_by"] == "calibrate"
    _panel(bench).turns = 1
    assert _ok(bench, "continue")["state"] == "running"
    done = _until(bench, "done", "failed", "waiting")
    assert done["state"] == "done" and done["position"] == 2 and done["done"] == 6
    result = done["result"]
    assert result["ok"] and result["frames"] == 6 and result["evenness_pct"] < 1.0
    assert 25_000 < result["level_adu"] < 35_000
    camera = status(bench)["camera"]
    assert (camera["owner"], camera["state"]) == ("idle", "idle")
    assert status(bench)["focuser"]["locked_by"] is None
    mount = status(bench)["mount"]
    assert mount["tracking"] is False and mount["state"] == mount_before["state"]

    root = Path(done["folder"])
    assert root.parent == bench.sessions_path.parent / "calibration"
    files = sorted((root / "flats").iterdir())
    assert len(files) == 6 and files[0].name.startswith("Calib_ir_flat_e")
    header = fits.getheader(files[0])
    assert header["IMAGETYP"] == "Flat Frame" and header["FILTER"] == "IR"
    assert header["FOCUSPOS"] == 5000 and header["OBJECT"] == "Calib" and "TREADY" in header
    log = json.loads((root / "session.json").read_text())
    assert [f["filename"] for f in log["frames"]] == [p.name for p in files]
    note = json.loads((root / "calibration.json").read_text())["flats"]
    assert note["state"] == "done" and note["frames"] == note["frames_wanted"] == 6


def test_darks_use_the_dark_slot_then_give_the_wheel_back(bench):
    _panel(bench).brightness = 0.0
    bench.put("/api/camera/settings", json={"exposure_s": 0.03, "gain": 90}, headers=AUTH)
    assert _ok(bench, "darks")["total"] == 5
    done = _until(bench, "done", "failed")
    assert done["state"] == "done" and done["done"] == 5 and done["result"]["ok"]
    root = Path(done["folder"])
    assert root.name.endswith("_S30Pro_g090")
    assert (len(list((root / "biases").iterdir())), len(list((root / "darks").iterdir()))) == (3, 2)
    header = fits.getheader(next((root / "darks").iterdir()))
    assert (header["IMAGETYP"], header["FILTER"]) == ("Dark Frame", "Dark")
    assert (header["EXPTIME"], header["GAIN"]) == (0.03, 90)
    wait_for(lambda: status(bench)["filterwheel"]["slot"] == "IR")


def test_flats_join_the_darks_of_the_night_but_never_another_set(bench):
    folders = []
    for kind in ("darks", "flats", "flats"):
        _ok(bench, kind)
        if kind == "flats":
            _until(bench, "waiting")
            _ok(bench, "continue")
        folders.append(Path(_until(bench, "done")["folder"]))
    darks, first, second = folders
    assert first == darks and second.name == f"{first.name}-2"
    assert len(json.loads((first / "session.json").read_text())["frames"]) == 5 + 6


def test_the_folder_is_the_one_already_in_use(tmp_path):
    """The names of the first set taken on the telescope, 2026-12-26."""
    active.set_profile(catalog.S30_PRO)
    when = datetime(2026, 12, 26, 12, 53, tzinfo=timezone.utc)
    root = calibrate.calibration_folder(tmp_path, when, 80, ("flats",))
    assert root.name == "20261226_S30Pro_g080"
    (root / "darks").mkdir(parents=True)
    # Frames put there by hand are never joined, nor their session.json rewritten.
    by_hand = calibrate.calibration_folder(tmp_path, when, 80, ("flats",))
    assert by_hand.name == "20261226_S30Pro_g080-2"
    (root / "calibration.json").write_text("{}")
    assert calibrate.calibration_folder(tmp_path, when, 80, ("flats",)) == root
    (root / "session.json").write_text("not json")  # never overwritten
    again = calibrate.calibration_folder(tmp_path, when, 80, ("flats",))
    assert again.name == "20261226_S30Pro_g080-2"


# -- the light ---------------------------------------------------------------------------


def _spy_flats(monkeypatch) -> list[float]:
    exposures: list[float] = []
    real = SimCamera.expose

    def spy(self, exposure_s, *args, **kwargs):
        exposures.append(exposure_s)
        return real(self, exposure_s, *args, **kwargs)

    monkeypatch.setattr(SimCamera, "expose", spy)
    return exposures


@pytest.mark.parametrize(("first_s", "wrong"), [(1.0, 100.0), (0.01, 0.01)])
def test_a_light_100_times_wrong_is_set_in_five_frames(bench, monkeypatch, first_s, wrong):
    exposures = _spy_flats(monkeypatch)
    _prepare(bench, first_exposure_s=first_s, preferred_s=0.0, per_position=1)
    _panel(bench).brightness = 28_400 / first_s * wrong
    _ok(bench, "flats")
    turn = _until(bench, "waiting", "failed")
    assert (turn["step"], turn["done"]) == ("turn", 1)
    assert len(exposures) - 1 <= 5  # the last one is the flat itself
    assert 25_000 <= turn["level_adu"] <= 35_000
    _ok(bench, "stop")


def test_a_light_out_of_reach_waits_for_the_observer(bench):
    for brightness, problem in ((GOOD * 1e4, "too_bright"), (GOOD / 1e4, "too_dark")):
        _panel(bench).brightness = brightness
        _ok(bench, "flats")
        asked = _until(bench, "waiting", "failed")
        assert (asked["state"], asked["step"]) == ("waiting", "adjust")
        assert (asked["problem"], asked["done"]) == (problem, 0)
        _panel(bench).brightness = GOOD
        assert _ok(bench, "continue")["problem"] is None
        assert _until(bench, "waiting", "failed")["step"] == "turn"
        _ok(bench, "stop")


def test_a_short_exposure_asks_once_to_dim(bench):
    _prepare(bench, preferred_s=0.2)
    _ok(bench, "flats")
    asked = _until(bench, "waiting")
    assert (asked["step"], asked["problem"]) == ("adjust", "too_bright")
    _ok(bench, "continue")  # the tablet does not dim further
    assert _until(bench, "waiting")["step"] == "turn"


def test_a_flicker_is_seen_and_a_longer_exposure_hides_it(bench):
    _prepare(bench, preferred_s=0.0)
    panel = _panel(bench)
    panel.flicker, panel.brightness = 1.0, GOOD * 2.5  # 0.02 s: bands of 7 %
    _ok(bench, "flats")
    asked = _until(bench, "waiting", "failed")
    assert (asked["step"], asked["problem"]) == ("adjust", "flicker")
    assert any("Flat not kept (flicker)" in m for m in log_messages(bench))  # retaken once
    panel.brightness = GOOD / 10  # 0.5 s
    _ok(bench, "continue")
    assert _until(bench, "waiting", "failed")["step"] == "turn"


def test_a_tablet_that_leans_is_uneven(bench):
    _panel(bench).tilt = 0.2
    _ok(bench, "flats")
    _until(bench, "waiting")
    _panel(bench).turns = 1
    _ok(bench, "continue")
    ended = _until(bench, "done", "failed")
    assert (ended["state"], ended["problem"]) == ("failed", "uneven")
    assert ended["result"]["ok"] is False and ended["result"]["evenness_pct"] > 2.0
    note = json.loads((Path(ended["folder"]) / "calibration.json").read_text())
    assert note["flats"]["problem"] == "uneven"


def test_flats_and_darks_are_refused_on_the_wrong_telescope_profile(bench):
    hub = _hub(bench)
    said = "the camera is 'Seestar S50 Pro', the profile is ZWO Seestar S30 Pro"
    hub._camera.profile_conflicts = lambda: (said,)
    for kind in ("flats", "darks"):
        assert _refused(bench, kind) == (409, "profile_mismatch")
    assert _get(bench)["available"] is False and said in _get(bench)["reason"]
    hub.accept_profile()
    assert _get(bench)["available"] is True
    _ok(bench, "darks")
    ended = _until(bench, "done", "failed")
    session = json.loads((Path(ended["folder"]) / "session.json").read_text())
    assert session["profile_mismatch"] == said


def test_a_plain_slope_too_steep_is_uneven(bench):
    """A plane leaves nothing to the curved part, yet half of it would stay in the flats."""
    _panel(bench).tilt = 0.05
    _ok(bench, "flats")
    _until(bench, "waiting")
    _panel(bench).turns = 1
    _ok(bench, "continue")
    ended = _until(bench, "done", "failed")
    note = json.loads((Path(ended["folder"]) / "calibration.json").read_text())["flats"]
    assert note["evenness_pct"] < 2.0 < note["slope_pct"] / 2
    assert (ended["state"], ended["problem"]) == ("failed", "uneven")
    assert ended["result"]["evenness_pct"] > 2.0  # what the panel shows


def test_a_small_slope_is_accepted_and_said(bench):
    _panel(bench).tilt = 0.006
    _ok(bench, "flats")
    _until(bench, "waiting")
    _panel(bench).turns = 1
    _ok(bench, "continue")
    ended = _until(bench, "done", "failed")
    assert ended["state"] == "done" and ended["result"]["evenness_pct"] < 2.0
    assert "slope" in ended["message"]


def _patch_frames(monkeypatch, change) -> None:
    """*change(pixels, n)* on the n-th frame of the camera from now on."""
    real, count = SimCamera.render, iter(range(1, 10_000))

    def render(self, *args, **kwargs):
        return change(real(self, *args, **kwargs), next(count))

    monkeypatch.setattr(SimCamera, "render", render)


def test_a_saturated_patch_is_refused(bench, monkeypatch):
    def change(pixels, n):
        if n >= 2:  # after the test frame: a reflection
            pixels[:20, :20] = 65_520
        return pixels

    _patch_frames(monkeypatch, change)
    _ok(bench, "flats")
    asked = _until(bench, "waiting")
    assert (asked["problem"], asked["done"]) == ("saturated", 0)


def test_one_bad_frame_is_retaken_and_not_saved(bench, monkeypatch):
    def change(pixels, n):
        return (pixels * 0.95).astype(np.uint16) if n == 3 else pixels

    _patch_frames(monkeypatch, change)
    _ok(bench, "flats")
    turn = _until(bench, "waiting")
    assert (turn["step"], turn["done"]) == ("turn", 3)
    assert sum("Flat not kept (unstable)" in m for m in log_messages(bench)) == 1
    assert len(list((Path(turn["folder"]) / "flats").iterdir())) == 3


def test_a_light_that_changes_asks_the_observer(bench, monkeypatch):
    _patch_frames(monkeypatch, lambda p, n: (p * (0.95 if n > 2 else 1.0)).astype(np.uint16))
    _ok(bench, "flats")
    asked = _until(bench, "waiting")
    assert (asked["problem"], asked["done"]) == ("unstable", 1)
    _ok(bench, "continue")  # it stays as it is now: a new reference
    assert _until(bench, "waiting")["step"] == "turn"


# -- the last run: settings, filter, focus -------------------------------------------------


def test_the_last_run_gives_gain_filter_exposure_and_focus(bench):
    _write_run(bench)
    settings = _get(bench)["settings"]
    assert settings == {"gain": 100, "filter": "LP", "exposure_s": 0.03, "source": "last_run"}
    _ok(bench, "flats")
    turn = _until(bench, "waiting", "failed")
    assert turn["step"] == "turn"
    header = fits.getheader(next((Path(turn["folder"]) / "flats").iterdir()))
    assert (header["GAIN"], header["FILTER"], header["FOCUSPOS"]) == (100, "LP", 5600)
    assert status(bench)["focuser"]["position"] == 5600


def test_a_run_without_its_focus_leaves_the_focus_alone(bench):
    _write_run(bench, focus=None)
    _ok(bench, "flats")
    assert _until(bench, "waiting")["step"] == "turn"
    assert status(bench)["focuser"]["position"] == 5000
    assert any("focus of the last run is not known" in m for m in log_messages(bench))


def test_a_focuser_that_does_not_come_back_is_asked_about(bench, monkeypatch):
    _write_run(bench)
    focuser = _hub(bench).focuser.handle
    monkeypatch.setattr(focuser, "move_to", lambda position: None)
    _ok(bench, "flats")
    asked = _until(bench, "waiting")
    assert (asked["step"], asked["problem"]) == ("adjust", "focus_moved")
    assert "5600" in asked["message"]
    _ok(bench, "continue")  # the observer keeps it
    assert _until(bench, "waiting")["step"] == "turn"


def test_the_estimates_follow_the_frames(bench):
    hub = _hub(bench)
    hub.calibrate.options = calibrate.Options()
    _write_run(bench, exposure_s=10.0)
    # 30 × (0.01 + 11) + 20 × (10 + 11); 22 × (1 + 11).
    assert _get(bench)["estimate_s"] == {"darks": 750, "flats": 264}


# -- refusals ------------------------------------------------------------------------------


def test_no_camera(make_client, tmp_path):
    client = science_client(make_client, tmp_path)
    record = _get(client)
    assert record["available"] is False and record["reason"] == "Connect the camera first."
    assert _refused(client, "flats") == (409, "not_connected")
    assert _refused(client, "continue") == (409, "not_waiting")
    assert _ok(client, "stop")["state"] == "idle"


def test_a_closed_arm_refuses_flats_not_darks(bench):
    bench.post("/api/mount/park", headers=AUTH)
    wait_for(lambda: status(bench)["mount"]["state"] == "parked")
    assert _refused(bench, "flats") == (409, "arm_closed")
    assert _get(bench)["state"] == "idle" and status(bench)["camera"]["owner"] == "idle"
    _panel(bench).brightness = 0.0
    _ok(bench, "darks")
    assert _until(bench, "done", "failed")["state"] == "done"


@pytest.mark.parametrize(("at_home", "closed"), [(True, True), (False, False)])
def test_a_seestar_at_home_but_not_parked_is_closed(at_home, closed):
    """S30 Pro, 2026-12-26: arm closed = ``AtHome`` True while ``AtPark`` is False."""
    mount = AlpacaMount.__new__(AlpacaMount)
    mount.name = "Seestar S30 Pro_x Telescope"
    device = type("Device", (), {"AtHome": at_home})()
    mount._scope = type("Scope", (), {"_scope": device})()
    assert mount.arm_closed() is closed


def test_the_arm_is_checked_again_after_the_turn(bench, monkeypatch):
    _ok(bench, "flats")
    _until(bench, "waiting")
    monkeypatch.setattr(type(_hub(bench)._mount), "arm_closed", lambda self: True, raising=False)
    _ok(bench, "continue")
    ended = _until(bench, "failed", "done")
    assert (ended["state"], ended["problem"], ended["done"]) == ("failed", "arm_closed", 3)


def test_no_wheel(make_client, tmp_path):
    client = science_client(make_client, tmp_path / "data", connect=("camera", "focuser"))
    _prepare(client)
    client.put("/api/camera/settings", json={"exposure_s": 0.03}, headers=AUTH)
    _panel(client).brightness = GOOD
    assert _refused(client, "flats") == (409, "wheel")  # which filter is in front?
    _panel(client).brightness = 0.0
    _ok(client, "darks")  # the observer covers the telescope
    done = _until(client, "done", "failed")
    assert done["state"] == "done"
    assert any("only dark if the lens is covered" in m for m in log_messages(client))


def test_uncovered_darks_without_a_wheel_fail(make_client, tmp_path):
    client = science_client(make_client, tmp_path / "data", connect=("camera",))
    _prepare(client)
    client.put("/api/camera/settings", json={"exposure_s": 0.05}, headers=AUTH)
    _panel(client).brightness = 20_000.0
    _ok(client, "darks")
    ended = _until(client, "done", "failed")
    assert (ended["state"], ended["problem"]) == ("failed", "device")
    assert "cover the telescope" in ended["message"]


def test_a_wheel_that_stops_elsewhere_fails(bench, monkeypatch):
    monkeypatch.setattr(_hub(bench).wheel.handle, "set_position", lambda index: None)
    _ok(bench, "darks")
    ended = _until(bench, "failed", "done")
    assert (ended["state"], ended["problem"]) == ("failed", "wheel")


def test_a_run_in_progress(bench):
    plan = {
        "schema": 2,
        "object_name": "Sim",
        "steps": [
            {
                "frame_type": "Light",
                "filter_name": "IR",
                "exposure_s": 0.3,
                "gain": 80,
                "count": 50,
            }
        ],
    }
    assert bench.put("/api/sequence/plan", json=plan, headers=AUTH).status_code == 200
    response = bench.post("/api/sequence/start", headers=AUTH)
    assert response.status_code == 200, response.text
    record = _get(bench)
    assert (record["available"], record["reason"]) == (False, "Available when the run ends.")
    for kind in ("darks", "flats"):
        assert _refused(bench, kind) == (409, "run_active")
    wait_for(lambda: bench.get("/api/sequence", headers=AUTH).json()["frames_done"] >= 2)
    bench.post("/api/sequence/stop", headers=AUTH)
    after = wait_for(lambda: (r := _get(bench))["available"] and r)
    assert after["settings"]["source"] == "last_run" and after["settings"]["exposure_s"] == 0.3


@pytest.mark.parametrize("route", ["/api/autofocus/start", "/api/sequence/start"])
def test_a_set_started_while_live_view_stops_keeps_the_camera(bench, monkeypatch, route):
    """The other command let go of the lock to stop live view: the set got in first."""
    hub = _hub(bench)
    step = {"frame_type": "Light", "filter_name": "IR", "exposure_s": 0.3, "gain": 80, "count": 1}
    plan = {"schema": 2, "object_name": "Sim", "steps": [step]}
    assert bench.put("/api/sequence/plan", json=plan, headers=AUTH).status_code == 200
    assert bench.post("/api/camera/live", headers=AUTH).status_code == 200
    real, seen = hub._stop_job, []

    def stop_job(join_s):
        real(join_s)
        if not seen:
            seen.append(hub.calibrate.start("darks"))

    monkeypatch.setattr(hub, "_stop_job", stop_job)
    answer = bench.post(route, headers=AUTH)
    assert seen and answer.status_code == 409
    assert answer.json()["error"]["owner"] == "calibrate"
    assert hub._autofocus is None and not hub.sequence.active
    assert _until(bench, "done", "failed")["state"] == "done"


def test_a_set_that_cannot_start_gives_the_camera_back(bench, monkeypatch):
    hub = _hub(bench)
    real = hub.focuser.lock

    def broken(owner):
        if owner == "calibrate":
            raise RuntimeError("no answer")
        real(owner)

    monkeypatch.setattr(hub.focuser, "lock", broken)
    assert _refused(bench, "darks") == (500, "internal_error")
    assert not hub.calibrate.active and hub.camera_owner() == "idle"
    monkeypatch.setattr(hub.focuser, "lock", real)
    _ok(bench, "darks")
    assert _until(bench, "done", "failed")["state"] == "done"


def test_everything_else_is_refused_meanwhile(bench):
    _ok(bench, "flats")
    _until(bench, "waiting")
    calls = [
        ("post", "/api/calibrate/darks", None),
        ("post", "/api/camera/live", {}),
        ("post", "/api/camera/capture", {}),
        ("put", "/api/camera/settings", {"gain": 10}),
        ("post", "/api/autofocus/start", {}),
        ("post", "/api/sequence/start", {}),
        ("post", "/api/filterwheel/select", {"name": "LP"}),
        ("post", "/api/focuser/move", {"position": 4000}),
        ("post", "/api/mount/goto", {"ra_hours": 1.0, "dec_deg": 10.0}),
        ("post", "/api/mount/park", {}),
    ]
    for method, path, body in calls:
        response = getattr(bench, method)(path, json=body, headers=AUTH)
        assert response.status_code == 409, (path, response.text)
        assert response.json()["error"]["owner"] == "calibrate", path
    assert _get(bench)["step"] == "turn"


# -- stop and disconnect -------------------------------------------------------------------


def _free(client, state: str) -> dict:
    ended = _until(client, state)
    camera = status(client)["camera"]
    assert (camera["owner"], camera["state"]) == ("idle", "idle")
    assert ended["step"] is None and ended["ended_utc"]
    assert not any(t.name == "argos-calibrate" and t.is_alive() for t in threading.enumerate())
    return ended


def test_stop_while_setting_the_light(bench):
    _prepare(bench, first_exposure_s=5.0)
    _ok(bench, "flats")
    wait_for(lambda: status(bench)["camera"]["state"] == "exposing")
    assert _ok(bench, "stop")["state"] == "stopped"
    assert _free(bench, "stopped")["done"] == 0


def test_stop_while_waiting_for_more_light(bench):
    _panel(bench).brightness = GOOD / 1e4
    _ok(bench, "flats")
    _until(bench, "waiting")
    assert _ok(bench, "stop")["state"] == "stopped"
    ended = _free(bench, "stopped")
    assert ended["problem"] is None and ended["folder"] is None


def test_stop_during_the_frames_keeps_them(bench):
    _prepare(bench, per_position=500)
    _ok(bench, "flats")
    wait_for(lambda: _get(bench)["done"] >= 2)
    _ok(bench, "stop")
    ended = _free(bench, "stopped")
    saved = list((Path(ended["folder"]) / "flats").iterdir())
    assert len(saved) == ended["done"] >= 2
    note = json.loads((Path(ended["folder"]) / "calibration.json").read_text())["flats"]
    assert note["state"] == "stopped" and note["frames_wanted"] == 1000


def test_stop_at_the_turn_then_start_again(bench):
    _ok(bench, "flats")
    _until(bench, "waiting")
    _ok(bench, "stop")
    assert _free(bench, "stopped")["done"] == 3
    assert _ok(bench, "flats")["run"] == 2


def test_stop_during_darks(bench):
    _prepare(bench, biases=500)
    _ok(bench, "darks")
    wait_for(lambda: _get(bench)["done"] >= 1)
    _ok(bench, "stop")
    _free(bench, "stopped")
    wait_for(lambda: status(bench)["filterwheel"]["slot"] == "IR")


def test_stop_while_the_wheel_turns(bench):
    _hub(bench)._sim_optics.wheel._slot_s = 1.0
    _ok(bench, "darks")
    wait_for(lambda: status(bench)["filterwheel"]["state"] == "moving")
    _ok(bench, "stop")
    _free(bench, "stopped")


def test_stop_during_the_focus_return_ends_at_the_runs_focus(bench):
    _write_run(bench)
    _hub(bench)._sim_optics.focuser._speed = 1_500.0  # 0.4 s
    _ok(bench, "flats")
    wait_for(lambda: status(bench)["focuser"]["position"] > 5000)
    _ok(bench, "stop")
    _free(bench, "stopped")
    assert _hub(bench).focuser.handle.get_position() == 5600


@pytest.mark.parametrize("device", ["camera", "filterwheel"])
@pytest.mark.parametrize("step", ["frames", "turn"])
def test_a_disconnect_ends_the_set(bench, device, step):
    if step == "frames":
        _prepare(bench, per_position=500)
    _ok(bench, "flats")
    wait_for(lambda: (r := _get(bench))["done"] >= 2 and (step == "frames" or r["step"] == "turn"))
    assert bench.delete(f"/api/devices/{device}", headers=AUTH).status_code == 200
    ended = _free(bench, "failed")
    assert ended["problem"] == "device" and "disconnected" in ended["message"]
    assert ended["done"] >= 2
    assert _get(bench)["available"] is (device != "camera")


def test_a_camera_error_is_tried_once_more_then_said(bench, monkeypatch):
    real, failing = SimCamera.expose, iter([True, False, True, True])

    def expose(self, *args, **kwargs):
        if next(failing, False):
            raise OSError("no answer")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(SimCamera, "expose", expose)
    _ok(bench, "flats")
    ended = _until(bench, "failed", "waiting")
    assert (ended["state"], ended["problem"]) == ("failed", "device")
    assert ended["message"] == "Camera: no answer"


# -- events --------------------------------------------------------------------------------


def test_the_event_reaches_new_and_connected_clients(bench):
    with bench.websocket_connect(f"/ws/events?token={TOKEN}") as events:
        first = receive_until(events, lambda m: m["type"] == "calibrate")
        assert first["state"] == "idle" and first["available"] is True
        _ok(bench, "flats")
        for step in ("light", "frames", "turn"):
            receive_until(events, lambda m: m["type"] == "calibrate" and m["step"] == step)
        _ok(bench, "stop")
        receive_until(events, lambda m: m["type"] == "calibrate" and m["state"] == "stopped")


# -- the simulated panel -------------------------------------------------------------------


def test_the_simulated_panel_is_off_and_changes_nothing(monkeypatch):
    camera = SimCamera(64, 48)
    assert not camera.panel.on
    before = camera.render(3, 1.0, 80)
    camera.panel.brightness = 20_000.0
    assert np.median(camera.render(3, 1.0, 80)) > 20_000
    camera.panel.brightness = 0.0
    assert np.array_equal(camera.render(3, 1.0, 80), before)
    monkeypatch.setenv("ARGOS_SIM_PANEL", "brightness=500,flicker=0.2")
    assert LightPanel.from_env() == LightPanel(brightness=500.0, flicker=0.2)
    monkeypatch.setenv("ARGOS_SIM_PANEL", "nonsense")
    assert not LightPanel.from_env().on
