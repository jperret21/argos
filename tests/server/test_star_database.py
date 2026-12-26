"""The ASTAP star database download: complete, or nothing installed."""

from __future__ import annotations

import hashlib
import io
import threading
import zipfile

import pytest

from argos.core.imaging import platesolve
from argos.server import star_database
from tests.server.conftest import AUTH, wait_for


def _archive(names) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name in names:
            z.writestr(name, b"stars")
    return buffer.getvalue()


STARS = ("d05_0101.1476", "d05_0201.1476")


@pytest.fixture
def db(client, tmp_path, monkeypatch):
    """The hub with a small pinned archive; ``serve`` sets what the network answers."""
    hub = client.app.state.hub
    hub.star_database_dir = tmp_path / "share" / "astap"

    def pin(data: bytes, files: int = len(STARS)) -> None:
        monkeypatch.setattr(star_database, "SIZE", len(data))
        monkeypatch.setattr(star_database, "SHA256", hashlib.sha256(data).hexdigest())
        monkeypatch.setattr(star_database, "FILES", files)

    def serve(data: bytes) -> None:
        hub.star_database_fetch = lambda url: iter([data[:20], data[20:]])

    data = _archive([*STARS, "../evil.1476", "readme.txt"])
    pin(data)
    serve(data)
    client.db_dir, client.pin, client.serve, client.data = hub.star_database_dir, pin, serve, data
    return client


def _run(client, during=None) -> dict:
    response = client.post("/api/astrometry/star-database", headers=AUTH)
    assert response.status_code == 202, response.text
    url = f"/api/jobs/{response.json()['job_id']}"
    if during:
        during(url)
    return wait_for(
        lambda: (j := client.get(url, headers=AUTH).json())["state"]
        in ("done", "failed", "cancelled")
        and j
    )


def _nothing_installed(client) -> bool:
    left = [p for p in client.db_dir.parent.rglob("*") if p != client.db_dir]
    return left == []


def test_the_destination_is_a_folder_astap_detection_searches():
    assert str(star_database.DESTINATION) in platesolve._ASTAP_DB_PATHS


def test_installs_only_the_star_files(db):
    job = _run(db)
    assert job["state"] == "done", job
    assert job["result"] == {"database": "D05", "directory": str(db.db_dir), "files": 2}
    assert sorted(p.name for p in db.db_dir.iterdir()) == sorted(STARS)
    assert [p.name for p in db.db_dir.parent.iterdir()] == ["astap"]  # staging removed
    assert db.get("/api/config", headers=AUTH).json()["revision"] == 0


@pytest.mark.parametrize("change", ["cut", "altered", "longer"])
def test_an_unexpected_file_installs_nothing(db, change):
    data = db.data
    db.serve({"cut": data[:-5], "altered": b"X" + data[1:], "longer": data + b"x"}[change])
    job = _run(db)
    assert (job["state"], job["error"]["code"]) == ("failed", "bad_download")
    assert _nothing_installed(db)


def test_an_archive_with_missing_star_files_installs_nothing(db):
    db.pin(db.data, files=3)
    job = _run(db)
    assert (job["state"], job["error"]["code"]) == ("failed", "bad_download")
    assert _nothing_installed(db)


def test_no_internet_says_so(db):
    def fetch(url):
        yield b"abc"
        raise OSError("network is unreachable")

    db.app.state.hub.star_database_fetch = fetch
    job = _run(db)
    assert (job["state"], job["error"]["code"]) == ("failed", "download_failed")
    assert "internet connection" in job["error"]["message"]
    assert _nothing_installed(db)


def test_a_full_disk_is_refused_before_the_download(db, monkeypatch):
    monkeypatch.setattr(star_database, "NEEDED_BYTES", 10**18)
    job = _run(db)
    assert (job["state"], job["error"]["code"]) == ("failed", "disk_full")
    assert _nothing_installed(db)


def test_cancel_installs_nothing_and_a_second_download_is_busy(db):
    gate, started = threading.Event(), threading.Event()

    def fetch(url):
        yield db.data[:20]
        started.set()
        gate.wait(10)
        yield db.data[20:]

    db.app.state.hub.star_database_fetch = fetch

    def during(url):
        assert started.wait(5)
        assert db.post("/api/astrometry/star-database", headers=AUTH).status_code == 409
        db.delete(url, headers=AUTH)
        gate.set()

    assert _run(db, during)["state"] == "cancelled"
    assert _nothing_installed(db)
