"""
Muscle tests uploaded as a .zip of recordings, for tests recorded away from the app. Each recording is a CSV
from the Arduino (sample_index, elapsed_us, adc_value). Usually a zip holds one, but when it holds more the app
lists them and the person picks one. Only the CSVs are read, nothing in the zip is ever run.
"""

import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

import numpy as np
import pandas as pd
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.muscle_tests import MuscleTestUpload
from app.services import muscle_tests

MAX_UNZIPPED_BYTES = 20 * 1024 * 1024  # one 10 s recording is about 170 KB
MAX_RECORDINGS = 50
REST_S, RELAX_S = 2, 2
# Column names we accept, ours first, then the ones the Layer 2 loader knows.
TIME_US = ("elapsed_us", "t_us", "time_us")
TIME_MS = ("t_ms", "elapsed_ms")
ADC = ("adc_value", "raw_adc", "adc", "value", "emg")

ERR_NOT_ZIP = "This isn't a .zip file. Choose the zip with the recording in it."
ERR_NO_CSV = "No recording was found in the zip. It should have a .csv from the sensor in it."
ERR_TOO_BIG = "This zip unpacks to more than 20 MB, too big for muscle test recordings."
ERR_PICK = "This zip has more than one recording. Pick the one to save."


@dataclass
class Recording:
    name: str
    recorded_at: str  # the file's time in the zip, local, like "2026-11-07T09:22"
    time_us: np.ndarray
    adc: np.ndarray

    @property
    def seconds(self) -> float:
        return float(self.time_us[-1] - self.time_us[0]) / 1e6


def _column(df: pd.DataFrame, names: tuple[str, ...]) -> str | None:
    return next((n for n in names if n in df.columns), None)


def _read_csv(name: str, raw: bytes) -> tuple[np.ndarray, np.ndarray]:
    bad = HTTPException(400, f"{name} isn't a sensor recording. It needs elapsed_us and adc_value columns.")
    try:
        df = pd.read_csv(io.BytesIO(raw))
    except (ValueError, UnicodeDecodeError, pd.errors.ParserError):
        raise bad from None
    df.columns = [str(c).strip().lower() for c in df.columns]
    t_col, ms_col, adc_col = _column(df, TIME_US), _column(df, TIME_MS), _column(df, ADC)
    if adc_col is None or (t_col is None and ms_col is None):
        raise bad
    t = pd.to_numeric(df[t_col] if t_col else df[ms_col] * 1000, errors="coerce").to_numpy(float)
    adc = pd.to_numeric(df[adc_col], errors="coerce").to_numpy(float)
    ok = ~(np.isnan(t) | np.isnan(adc))
    t, adc = t[ok], adc[ok]
    if len(t) < 100:
        raise HTTPException(400, f"{name} has too few readings to be a muscle test.")
    if adc.min() < 0 or adc.max() > 1023 or not np.all(adc == np.round(adc)):
        raise HTTPException(400, f"{name} has readings outside the sensor's 0 to 1023 range.")
    return t.round().astype(np.int64), adc.astype(np.int64)


def read(data: bytes) -> list[Recording]:
    """Every recording in the zip, oldest first. Checks sizes from the zip's own listing before reading."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(400, ERR_NOT_ZIP) from None
    entries = [
        i
        for i in zf.infolist()
        if not i.is_dir()
        and i.filename.lower().endswith(".csv")
        and not i.filename.startswith("__MACOSX/")
        and not PurePosixPath(i.filename).name.startswith("._")
    ]
    if not entries:
        raise HTTPException(400, ERR_NO_CSV)
    if len(entries) > MAX_RECORDINGS or sum(i.file_size for i in entries) > MAX_UNZIPPED_BYTES:
        raise HTTPException(400, ERR_TOO_BIG)
    out = []
    for i in entries:
        name = PurePosixPath(i.filename).name
        t, adc = _read_csv(name, zf.read(i))
        y, mo, d, h, mi, _ = i.date_time
        out.append(Recording(name, f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}", t, adc))
    return sorted(out, key=lambda r: (r.recorded_at, r.name))


def preview(data: bytes) -> list[dict]:
    """What's in the zip, so the app can show it and ask which one when there's more than one."""
    return [
        {"name": r.name, "recorded_at": r.recorded_at, "seconds": round(r.seconds, 2), "samples": len(r.adc)}
        for r in read(data)
    ]


def save(user_id: str, data: bytes, recording: str | None, test_json: str, hold_seconds: float) -> dict:
    """Saves one recording as a muscle test, the same way as a test recorded live in the app."""
    found = read(data)
    if recording:
        found = [r for r in found if r.name == recording]
        if not found:
            raise HTTPException(400, f"{recording} isn't in this zip.")
    elif len(found) > 1:
        raise HTTPException(400, ERR_PICK)
    r = found[0]
    expected = REST_S + hold_seconds + RELAX_S
    if abs(r.seconds - expected) > 0.5:
        raise HTTPException(
            400,
            f"This recording is {r.seconds:.1f} seconds long. A {hold_seconds:g}-second hold needs about "
            f"{expected:g} seconds ({REST_S} rest, {hold_seconds:g} hold, {RELAX_S} relax).",
        )
    try:
        meta = json.loads(test_json)
        body = MuscleTestUpload.model_validate({**meta, "time_us": r.time_us.tolist(), "adc": r.adc.tolist()})
    except (ValueError, TypeError, ValidationError):
        raise HTTPException(422, "The test details sent with the zip weren't valid.") from None
    return muscle_tests.save_upload(user_id, body)
