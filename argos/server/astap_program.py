"""Install the ASTAP command-line program (``POST /api/astrometry/astap/install``).

ARGOS does not ship ASTAP (Han Kleijn, MPL 2.0): this job fetches the author's own
build from the ASTAP project on SourceForge, only when the observer asks.

- The builds are the project's *archived* versions: the "current" file is replaced at
  each ASTAP release, which would break the pinned size and SHA-256.
- The program goes next to the star database, in a folder ``find_astap`` searches last:
  an ASTAP the observer installed is always preferred.
- With no star database found, the same job then installs D05: ASTAP alone solves nothing.
"""

from __future__ import annotations

import os
import platform
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from argos.server import star_database
from argos.server.errors import ApiError
from argos.server.jobs import JobContext

PROGRAM = "astap_cli"
_FILES = "https://sourceforge.net/projects/astap-program/files/"


@dataclass(frozen=True)
class Build:
    version: str
    url: str
    size: int
    sha256: str


BUILDS: dict[tuple[str, str], Build] = {
    ("Darwin", "arm64"): Build(
        "2026.09.01",
        _FILES + "macOS%20installer/older/"
        "astap_command-line_version_macOS_M1%20v2026.09.01.zip/download",
        1_308_120,
        "6a59b61c3b9fac987ab5b8241cbd4bffacc05816f58097f52ad1e6bd733cbc45",
    ),
    ("Linux", "x86_64"): Build(
        "2025.07.16",
        _FILES + "linux_installer/older/"
        "astap_command-line_version_Linux_amd64%20v2025.07.16.zip/download",
        312_070,
        "9427d610de7bcb2912ea8a50d5dcab2a45c3795bc375276a20547d24fc0adcae",
    ),
}


def build_for_this_computer() -> Build | None:
    return BUILDS.get((platform.system(), platform.machine()))


def install(
    ctx: JobContext, fetch: star_database.Fetch, destination: Path, *, with_database: bool
) -> dict[str, Any]:
    """Download, check and place the program, then D05 if asked; returns the job's result."""
    build = build_for_this_computer()
    if build is None:
        raise ApiError(
            409,
            "unsupported_platform",
            "There is no ASTAP build to install for this computer: "
            "install it from hnsky.org/astap.htm",
        )
    try:
        destination.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".argos-astap-", dir=destination.parent))
    except OSError as exc:
        raise ApiError(409, "write_failed", f"Cannot write in {destination}: {exc}") from exc
    program = destination / PROGRAM
    try:
        archive = staging / "astap.zip"
        star_database.download(
            ctx, fetch, archive, build.url, build.size, build.sha256, what="ASTAP"
        )
        _extract(archive, staging / PROGRAM)
        ctx.check()
        os.replace(staging / PROGRAM, program)
    except OSError as exc:
        raise ApiError(409, "write_failed", f"Cannot write in {destination}: {exc}") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    database = star_database.install(ctx, fetch, destination) if with_database else None
    return {"astap": str(program), "version": build.version, "database": database}


def _extract(archive: Path, program: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as z, z.open(PROGRAM) as src, open(program, "wb") as out:
            shutil.copyfileobj(src, out)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ApiError(502, "bad_download", f"The ASTAP download is damaged: {exc}") from exc
    program.chmod(0o755)
