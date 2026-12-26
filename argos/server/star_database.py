"""Download ASTAP's D05 star database (``POST /api/astrometry/star-database``).

ASTAP and its star databases are separate downloads, and the program alone
solves nothing: this job fetches the smallest set that covers every Seestar
field (ASTAP's author gives D05 for a field of 0.6° or more; the narrowest
profile, the S50, is 0.72°).

- The archive must have the size and SHA-256 pinned here: a changed, cut or
  replaced file is refused, nothing is installed.
- Only ``d05_NNNN.1476`` members are extracted, by base name.
- Everything happens in a staging folder next to the destination, whose files
  are moved only once complete: a cancel or a failure never leaves a partial
  database that ``find_astap_db`` would then find.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Iterator

from argos import __version__
from argos.server.errors import ApiError
from argos.server.jobs import JobContext

DATABASE = "D05"
URL = (
    "https://sourceforge.net/projects/astap-program/files/star_databases/"
    "d05_star_database.zip/download"
)
SIZE = 102_151_943
#: The job's total: progress is in MB, as the observer reads it.
TOTAL_MB = round(SIZE / 1e6)
SHA256 = "39d59b73cb960fa0956c35162e70b09a8af10ef20a1e8f5cae7b77d48be5ce31"
FILES = 1476
#: The archive, its 109 MB of files, and a margin.
NEEDED_BYTES = 300_000_000
#: One of ``platesolve._ASTAP_DB_PATHS``: found with no setting, writable without a password.
DESTINATION = Path.home() / ".local" / "share" / "astap"

USER_AGENT = f"Argos/{__version__}"
_MEMBER = re.compile(r"d05_\d{4}\.1476")
_CHUNK = 256 * 1024

#: ``url -> chunks of bytes``; raises on failure. Tests replace it.
Fetch = Callable[[str], Iterator[bytes]]


def requests_fetch(url: str) -> Iterator[bytes]:
    import requests

    with requests.get(
        url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=(10, 15)
    ) as response:
        response.raise_for_status()
        yield from response.iter_content(_CHUNK)


def install(ctx: JobContext, fetch: Fetch, destination: Path) -> dict[str, Any]:
    """Download, check, extract; returns the job's result."""
    try:
        destination.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(destination).free
        if free < NEEDED_BYTES:
            raise ApiError(
                409,
                "disk_full",
                f"Not enough disk space: {free // 1_000_000} MB free, "
                f"{NEEDED_BYTES // 1_000_000} MB needed",
            )
        staging = Path(tempfile.mkdtemp(prefix=".argos-astap-", dir=destination.parent))
    except OSError as exc:
        raise ApiError(409, "write_failed", f"Cannot write in {destination}: {exc}") from exc
    try:
        archive = staging / "d05.zip"
        _download(ctx, fetch, archive)
        ctx.progress(TOTAL_MB, stage="install", message="Installing")
        _extract(ctx, archive, staging / "files", destination)
    except OSError as exc:
        raise ApiError(409, "write_failed", f"Cannot write in {destination}: {exc}") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return {"database": DATABASE, "directory": str(destination), "files": FILES}


def _download(ctx: JobContext, fetch: Fetch, archive: Path) -> None:
    digest, done = hashlib.sha256(), 0
    with open(archive, "wb") as out, closing(_guarded(fetch(URL))) as chunks:
        for chunk in chunks:
            ctx.check()
            done += len(chunk)
            if done > SIZE:
                break
            digest.update(chunk)
            out.write(chunk)
            ctx.progress(round(done / 1e6), message="Downloading D05 (MB)", stage="download")
    ctx.check()
    if done != SIZE or digest.hexdigest() != SHA256:
        raise ApiError(
            502,
            "bad_download",
            "The file received is not the expected star database: nothing was installed. "
            "Try again, or download D05 from the ASTAP site.",
        )


def _guarded(chunks: Iterator[bytes]) -> Iterator[bytes]:
    """Network failures as one message; write errors (OSError too) are not caught here."""
    try:
        yield from chunks
    except Exception as exc:
        raise ApiError(
            502,
            "download_failed",
            "The star database could not be downloaded. Check the internet connection "
            "(the Seestar's own Wi-Fi has none), then try again.",
        ) from exc


def _extract(ctx: JobContext, archive: Path, folder: Path, destination: Path) -> None:
    folder.mkdir()
    try:
        with zipfile.ZipFile(archive) as z:
            names = [n for n in z.namelist() if _MEMBER.fullmatch(n.rsplit("/", 1)[-1])]
            if len(names) != FILES:
                raise zipfile.BadZipFile(f"{len(names)} star files instead of {FILES}")
            for name in names:
                ctx.check()
                with z.open(name) as src, open(folder / name.rsplit("/", 1)[-1], "wb") as out:
                    shutil.copyfileobj(src, out)
    except zipfile.BadZipFile as exc:
        raise ApiError(502, "bad_download", f"The star database is damaged: {exc}") from exc
    for path in folder.iterdir():
        os.replace(path, destination / path.name)
