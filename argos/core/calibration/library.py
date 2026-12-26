"""The library of masters: storing, listing and matching. Qt-free.

``<library>/<camera>/<kind>/<id>/master.fit`` with its ``manifest.json``. A master is written in
a hidden folder that takes its name once complete, so a reader never sees half of one, and an
existing master is never replaced: the next one of the same name gets ``-2``, ``-3``…
Other folders of the library, such as the raw sets ARGOS takes, are ignored.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits

from argos.core.calibration.master import (
    KINDS,
    SCHEMA,
    CalibrationError,
    Kind,
    Master,
    Settings,
    differences,
)

MASTER = "master.fit"
MANIFEST = "manifest.json"
#: Beyond these a master is still used, with a warning. The focus tolerance is a guess, to be
#: measured on real flats.
TEMPERATURE_TOLERANCE_C = 2.0
FOCUS_TOLERANCE_STEPS = 10.0


@dataclass(frozen=True)
class Entry:
    """A master of the library, its pixels not read."""

    folder: Path
    manifest: dict[str, Any]
    settings: Settings

    @property
    def id(self) -> str:
        return self.folder.name

    @property
    def kind(self) -> str:
        return str(self.manifest["kind"])


@dataclass(frozen=True)
class Match:
    """The master to use, or ``None``."""

    entry: Entry | None
    warnings: list[str] = field(default_factory=list)
    #: The other masters of this kind that cannot be used, and why.
    refused: list[tuple[Entry, list[str]]] = field(default_factory=list)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")


def _name(manifest: dict[str, Any]) -> str:
    """Such as ``dark_20261228_g80_10s_22C`` or ``flat_20261228_g80_1.5s_IR_22C``."""
    taken, temperatures = manifest["taken_utc"], manifest["temp_c"]
    day = datetime.fromisoformat(taken).strftime("%Y%m%d") if taken else "undated"
    parts = [manifest["kind"], day, f"g{manifest['gain']}", f"{manifest['exposure_s']:g}s"]
    if manifest["kind"] == "flat":
        parts.append(_slug(manifest["filter"]) or "nofilter")
    if temperatures:
        parts.append(f"{sum(temperatures) / 2:.0f}C")
    return "_".join(parts)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _sync(path: Path) -> None:
    with path.open("rb+") as file:
        os.fsync(file.fileno())


def _header(manifest: dict[str, Any]) -> fits.Header:
    """What another program needs. Nothing is copied from the frames, which name the observer."""
    camera, temperatures = manifest["camera"], manifest["temp_c"]
    header = fits.Header()
    header["IMAGETYP"] = f"Master {manifest['kind'].capitalize()}"
    header["TELESCOP"], header["INSTRUME"] = camera["telescope"], camera["sensor"]
    if camera["bayer"]:
        header["BAYERPAT"] = camera["bayer"]
    header["FILTER"] = manifest["filter"]
    header["EXPTIME"] = (manifest["exposure_s"], "[s] exposure of each frame")
    header["GAIN"], header["OFFSET"] = manifest["gain"], manifest["offset"]
    if temperatures:
        header["CCD-TEMP"] = (round(sum(temperatures) / 2, 2), "[degC] middle of the range")
    header["NCOMBINE"] = (manifest["frames"], "frames averaged")
    header["SOFTWARE"] = manifest["software"]
    return header


def store(library: Path, master: Master) -> Entry:
    """Write *master* as a new entry. Its manifest gets its ``id`` and ``sha256``."""
    camera = master.manifest["camera"]
    parent = Path(library)
    parent = parent / (_slug(f"{camera['telescope']} {camera['sensor']}") or "unknown")
    parent = parent / master.kind
    parent.mkdir(parents=True, exist_ok=True)
    hidden = parent / f".{uuid.uuid4().hex}.tmp"
    hidden.mkdir()
    try:
        path = hidden / MASTER
        fits.PrimaryHDU(np.asarray(master.data, np.float32), _header(master.manifest)).writeto(path)
        _sync(path)
        sha256 = _sha256(path)
        name = _name(master.manifest)
        n = 1
        while True:
            target = parent / (name if n == 1 else f"{name}-{n}")
            n += 1
            if target.exists():
                continue
            manifest = {**master.manifest, "id": target.name, "sha256": sha256}
            text = json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False)
            (hidden / MANIFEST).write_text(text, encoding="utf-8")
            _sync(hidden / MANIFEST)
            try:
                os.rename(hidden, target)  # refuses to replace a folder that holds files
            except OSError:
                if target.exists():  # another writer took the name first
                    continue
                raise
            break
    except BaseException:
        shutil.rmtree(hidden, ignore_errors=True)
        raise
    master.manifest = manifest
    return Entry(target, manifest, master.settings)


def entries(library: Path) -> tuple[list[Entry], list[dict[str, str]]]:
    """The masters, by path, and the folders that cannot be used with the reason."""
    found, problems = [], []
    for path in sorted(Path(library).glob(f"*/*/*/{MANIFEST}")):
        folder = path.parent
        relative = folder.relative_to(library)
        if any(part.startswith(".") for part in relative.parts):
            continue
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if manifest["schema"] != SCHEMA:
                raise CalibrationError(f"unknown manifest version {manifest['schema']}")
            entry = Entry(folder, manifest, Settings.of_manifest(manifest))
            if entry.kind not in KINDS or manifest["id"] != folder.name:
                raise CalibrationError("the manifest is not that of this folder")
            _newest(entry)
            if not (folder / MASTER).is_file():
                raise CalibrationError(f"{MASTER} is missing")
        except CalibrationError as exc:
            problems.append({"folder": relative.as_posix(), "reason": str(exc)})
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            reason = f"the manifest cannot be read ({type(exc).__name__})"
            problems.append({"folder": relative.as_posix(), "reason": reason})
        else:
            found.append(entry)
    return found, problems


def load(entry: Entry) -> Master:
    """The master with its pixels, checked against the manifest."""
    path = entry.folder / MASTER
    try:
        if _sha256(path) != entry.manifest["sha256"]:
            raise CalibrationError(f"{entry.id}: {MASTER} changed since it was made")
        data = np.asarray(fits.getdata(path)).astype(np.float32)
    except (OSError, KeyError) as exc:
        raise CalibrationError(f"{entry.id}: cannot be read ({type(exc).__name__})") from exc
    if data.shape != entry.settings.shape:
        raise CalibrationError(f"{entry.id}: {MASTER} has not the size its manifest says")
    return Master(data, dict(entry.manifest))


def _apart(a: tuple[float, float] | None, b: tuple[float, float] | None) -> float | None:
    """Distance between two temperature ranges, 0 when they meet."""
    return None if a is None or b is None else max(0.0, a[0] - b[1], b[0] - a[1])


def _newest(entry: Entry) -> tuple[float, float]:
    """Sorts the newest first: when the frames were taken, then when the master was made."""
    taken, made = entry.manifest["taken_utc"], entry.manifest["created_utc"]
    ages = (datetime.fromisoformat(t) if t else datetime.min for t in (taken, made))
    first, second = (-(t - datetime.min).total_seconds() for t in ages)
    return first, second


def match(
    masters: list[Entry],
    kind: Kind,
    wanted: Settings,
    *,
    focus_tolerance: float = FOCUS_TOLERANCE_STEPS,
) -> Match:
    """The master of *kind* for frames of the *wanted* settings.

    Camera, gain and offset must be equal, and the exposure of a dark, and the filter of a flat
    (:func:`~argos.core.calibration.master.differences`): a turned master is refused, never
    turned. A flat at the right focus comes before one that is not; then the nearest in
    temperature wins, then the newest.
    """
    refused: list[tuple[Entry, list[str]]] = []
    usable: list[tuple[Any, Entry, list[str]]] = []
    for entry in masters:
        if entry.kind != kind:
            continue
        found = differences(kind, entry.settings, wanted)
        if found:
            refused.append((entry, found))
            continue
        warnings = []
        apart = _apart(entry.settings.temp_c, wanted.temp_c)
        if apart is None:
            warnings.append("Sensor temperature unknown: not compared.")
        elif apart > TEMPERATURE_TOLERANCE_C:
            warnings.append(f"Sensor temperature {apart:.1f} degC away.")
        moved = False
        if kind == "flat":
            have, want = entry.settings.focus_step, wanted.focus_step
            moved = have is None or want is None or abs(have - want) > focus_tolerance
            if have is None or want is None:
                warnings.append("Focus position unknown: not compared.")
            elif moved:
                warnings.append(f"Focus moved {abs(have - want):.0f} steps.")
        rank = (moved, float("inf") if apart is None else apart, _newest(entry))
        usable.append((rank, entry, warnings))
    if not usable:
        return Match(None, refused=refused)
    _, entry, warnings = min(usable, key=lambda row: row[0])
    return Match(entry, warnings, refused)
