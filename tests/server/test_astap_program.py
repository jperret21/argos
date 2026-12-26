"""The ASTAP install: the program (and D05 when missing), or a clear refusal."""

from __future__ import annotations

import hashlib
import io
import os
import zipfile

import pytest

from argos.core.imaging import platesolve
from argos.server import astap_program, star_database
from tests.server.conftest import AUTH, wait_for

STARS = ("d05_0101.1476", "d05_0201.1476")


def _zip(names) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name in names:
            z.writestr(name, b"#!/bin/sh\n")
    return buffer.getvalue()


@pytest.fixture
def bare(client, tmp_path, monkeypatch):
    """A computer with neither ASTAP nor a star database, and both downloads pinned."""
    hub = client.app.state.hub
    folder = tmp_path / "share" / "astap"
    hub.star_database_dir = folder
    monkeypatch.setattr(platesolve.shutil, "which", lambda name: None)
    monkeypatch.setattr(platesolve, "_ASTAP_PATHS", (str(folder / "astap_cli"),))
    monkeypatch.setattr(platesolve, "_ASTAP_DB_PATHS", (str(folder),))
    program, stars = _zip(["astap_cli"]), _zip(STARS)
    build = astap_program.Build("t", "u:astap", len(program), hashlib.sha256(program).hexdigest())
    monkeypatch.setattr(astap_program, "build_for_this_computer", lambda: build)
    monkeypatch.setattr(star_database, "SIZE", len(stars))
    monkeypatch.setattr(star_database, "SHA256", hashlib.sha256(stars).hexdigest())
    monkeypatch.setattr(star_database, "FILES", len(STARS))
    client.files = {"u:astap": program, star_database.URL: stars}
    hub.star_database_fetch = lambda url: iter([client.files[url]])
    client.folder = folder
    return client


def _run(client) -> dict:
    response = client.post("/api/astrometry/astap/install", headers=AUTH)
    assert response.status_code == 202, response.text
    url = f"/api/jobs/{response.json()['job_id']}"
    return wait_for(
        lambda: (j := client.get(url, headers=AUTH).json())["state"] in ("done", "failed") and j
    )


def _state(client) -> dict:
    return client.get("/api/astrometry/astap", headers=AUTH).json()


def test_the_program_goes_where_detection_looks_last():
    assert platesolve._ASTAP_PATHS[-1] == str(star_database.DESTINATION / astap_program.PROGRAM)


def test_one_press_installs_the_program_and_the_star_database(bare):
    before = _state(bare)
    assert (before["astap"], before["installable"], before["database_found"]) == (None, True, False)
    job = _run(bare)
    assert job["state"] == "done", job
    program = bare.folder / "astap_cli"
    assert os.access(program, os.X_OK)
    after = _state(bare)
    assert (after["astap"], after["installable"]) == (str(program), False)
    assert after["database_found"] and after["database_dir"] == str(bare.folder)
    assert [p.name for p in bare.folder.parent.iterdir()] == ["astap"]  # staging removed


def test_a_star_database_already_there_is_not_downloaded_again(bare):
    bare.folder.mkdir(parents=True)
    (bare.folder / "d50_0101.1476").write_bytes(b"stars")
    del bare.files[star_database.URL]
    job = _run(bare)
    assert job["state"] == "done" and job["result"]["database"] is None, job


def test_an_unexpected_program_is_never_placed(bare):
    bare.files["u:astap"] = b"X" + bare.files["u:astap"][1:]
    job = _run(bare)
    assert (job["state"], job["error"]["code"]) == ("failed", "bad_download")
    assert list(bare.folder.iterdir()) == []


def test_the_program_stays_when_the_star_database_fails(bare):
    bare.files[star_database.URL] = b"cut"
    job = _run(bare)
    assert (job["state"], job["error"]["code"]) == ("failed", "bad_download")
    after = _state(bare)
    assert after["astap"] and not after["database_found"]


def test_a_computer_without_a_build_is_told_where_to_go(bare, monkeypatch):
    monkeypatch.setattr(astap_program, "build_for_this_computer", lambda: None)
    assert _state(bare)["installable"] is False
    assert "hnsky.org" in _state(bare)["message"]
    assert _run(bare)["error"]["code"] == "unsupported_platform"
