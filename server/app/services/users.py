"""Looking up a user: their settings and saved nights. Also exporting and deleting everything about them."""

import io
import json
import zipfile

import numpy as np
import pandas as pd
from fastapi import HTTPException

from app.core import db
from app.services import processing

# Every table that holds a person's rows, keyed by user_id. users goes last, since the rest belong to it.
# A new table with personal data must be added here, or delete leaves it behind and export misses it.
USER_TABLES = (
    "samples",
    "sleep_stages",
    "nights",
    "runs",
    "readiness_snapshots",
    "checkins",
    "explanation_feedback",
    "workouts",
    "sweat_sessions",
    "sweat_minutes",
    "muscle_tests",
    "users",
)
# The raw EMG stream is kept by test id instead of user_id.
_MUSCLE_SAMPLES = "SELECT * FROM muscle_test_samples WHERE test_id IN (SELECT id FROM muscle_tests WHERE user_id = ?)"


def delete_user_data(conn, user_id: str) -> None:
    """Removes every row about the person. The raw EMG samples go first, while their tests still point to them."""
    conn.execute(
        "DELETE FROM muscle_test_samples WHERE test_id IN (SELECT id FROM muscle_tests WHERE user_id = ?)",
        (user_id,),
    )
    for table in USER_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))


def export_user_zip(conn, user_id: str) -> bytes:
    """
    One CSV per table, in a zip. The EMG stream is stored packed, so it's unpacked to one row per sample.
    shortcut: the whole zip is built in memory, fine for months of one person's data, stream it if exports get huge.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for table in USER_TABLES:
            frame = pd.read_sql_query(f"SELECT * FROM {table} WHERE user_id = ?", conn, params=(user_id,))
            z.writestr(f"{table}.csv", frame.to_csv(index=False))
        rows = conn.execute(_MUSCLE_SAMPLES, (user_id,)).fetchall()
        emg = pd.DataFrame(
            [
                (r["test_id"], t, a)
                for r in rows
                for t, a in zip(np.frombuffer(r["time_us"], "<i8"), np.frombuffer(r["adc"], "<u2"))
            ],
            columns=["test_id", "time_us", "adc"],
        )
        z.writestr("muscle_test_samples.csv", emg.to_csv(index=False))
    return buf.getvalue()


def require_user(conn, user_id: str):
    user = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    if user is None:
        raise HTTPException(404, f"No data for '{user_id}' yet. Sync from the iPhone or import a Health export.")
    return user


def night_rows(user_id: str) -> pd.DataFrame:
    with db.connect() as conn:
        return processing.load_nights(conn, user_id)


def read_settings(user_id: str) -> dict:
    with db.connect() as conn:
        user = require_user(conn, user_id)
    return {
        "timezone": user["timezone"],
        "update_time": user["update_time"],
        "age": user["age"],
        "training": user["training"],
        "training_days": json.loads(user["training_days"]) if user["training_days"] else [],
        "units": user["units"] or "imperial",
        "weight_kg": user["weight_kg"],
        "name": user["name"],
    }
