"""
The server's SQLite database. It keeps only what Layer 1 needs: heart rate,
resting heart rate, HRV, sleep stages and each user's settings.

Every reading keeps its UTC offset, because which night a reading belongs to
depends on the person's local clock, not on UTC.
"""

import hashlib
import os
import sqlite3
import time
from pathlib import Path

import pandas as pd

# Tests point this somewhere else. The default sits in server/, next to main.py.
REAL_DB = Path(__file__).resolve().parents[2] / "platform.db"
DB_PATH = os.environ.get("RECOVERY_DB", str(REAL_DB))

# An AI test run once wrote a made-up user into the real database. Our AI coding tool sets CLAUDECODE in
# every command it runs, so those runs can't open it at all, even when they forget RECOVERY_DB.
if os.environ.get("CLAUDECODE") and Path(DB_PATH).resolve() == REAL_DB:
    raise RuntimeError("AI coding tools must not open server/platform.db. Set RECOVERY_DB to a scratch file.")

METRICS = {"heart_rate": "count/min", "resting_heart_rate": "count/min", "hrv_sdnn": "ms"}
STAGES = ("in_bed", "awake", "core", "deep", "rem", "asleep_unspecified")

# Back to Apple's names, so rows read from here look like rows read from an export.
HK_SLEEP_NAMES = {
    "in_bed": "HKCategoryValueSleepAnalysisInBed",
    "asleep_unspecified": "HKCategoryValueSleepAnalysisAsleepUnspecified",
    "awake": "HKCategoryValueSleepAnalysisAwake",
    "core": "HKCategoryValueSleepAnalysisAsleepCore",
    "deep": "HKCategoryValueSleepAnalysisAsleepDeep",
    "rem": "HKCategoryValueSleepAnalysisAsleepREM",
}

# Real UTC offsets run from -12:00 to +14:00.
MIN_OFFSET_MIN, MAX_OFFSET_MIN = -12 * 60, 14 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id          TEXT PRIMARY KEY,
    timezone         TEXT,                          -- IANA name, e.g. America/Chicago
    update_time      TEXT NOT NULL DEFAULT '08:00', -- local time last night gets processed
    age              INTEGER,
    training         TEXT,
    training_days    TEXT,                          -- JSON list of weekdays
    units            TEXT,
    weight_kg        REAL,                          -- for sweat loss as a share of body weight
    name             TEXT,                          -- for Today's greeting
    data_changed_ms  INTEGER,                       -- when new readings last arrived
    changed_from_ms  INTEGER,                       -- local time of the earliest reading added since the last run
    clock_local      TEXT                           -- demo users only: a fixed local clock
);
CREATE TABLE IF NOT EXISTS samples (
    id             TEXT NOT NULL,     -- HealthKit UUID, or a stable hash when there is none
    user_id        TEXT NOT NULL,
    metric         TEXT NOT NULL,     -- heart_rate, resting_heart_rate, hrv_sdnn
    value          REAL NOT NULL,
    start_ms       INTEGER NOT NULL,  -- UTC milliseconds
    end_ms         INTEGER NOT NULL,
    tz_offset_min  INTEGER NOT NULL,  -- local time = UTC + this
    source         TEXT,
    -- Per user: the same phone can sync under two tester names, with the same HealthKit UUIDs.
    PRIMARY KEY (user_id, id)
);
CREATE TABLE IF NOT EXISTS sleep_stages (
    id            TEXT NOT NULL,
    user_id       TEXT NOT NULL,
    stage         TEXT NOT NULL,      -- in_bed, awake, core, deep, rem, asleep_unspecified
    start_ms      INTEGER NOT NULL,
    end_ms        INTEGER NOT NULL,
    start_tz_min  INTEGER NOT NULL,   -- two offsets since a night can cross a clock change
    end_tz_min    INTEGER NOT NULL,
    source        TEXT,
    PRIMARY KEY (user_id, id)
);
-- Morning check-in answers. These are the labels the readiness model is trained on.
-- "Was this helpful?" on Why this score, one answer per night. A new answer replaces the old one.
CREATE TABLE IF NOT EXISTS explanation_feedback (
    user_id         TEXT NOT NULL,
    night_date      TEXT NOT NULL,
    helpful         INTEGER NOT NULL,  -- 1 yes, 0 no
    answered_at_ms  INTEGER NOT NULL,
    PRIMARY KEY (user_id, night_date)
);
-- The check-in on day D belongs to the night of D-1, the night just slept.
CREATE TABLE IF NOT EXISTS checkins (
    user_id         TEXT NOT NULL,
    night_date      TEXT NOT NULL,
    answered_at_ms  INTEGER NOT NULL,
    tz_offset_min   INTEGER NOT NULL,
    survey_version  TEXT NOT NULL,
    answers         TEXT NOT NULL,     -- JSON, see app/schemas/checkins.py
    PRIMARY KEY (user_id, night_date)
);
-- Workouts, from the app or later from Apple Health and the patch. The after-workout check-in rates them,
-- and effort times minutes is the training load. Patch and sweat sessions link here by id.
CREATE TABLE IF NOT EXISTS workouts (
    user_id         TEXT NOT NULL,
    id              TEXT NOT NULL,     -- made by the sender, so sending the same workout twice is safe
    start_ms        INTEGER NOT NULL,
    end_ms          INTEGER NOT NULL,
    start_tz_min    INTEGER NOT NULL,
    end_tz_min      INTEGER NOT NULL,
    source          TEXT NOT NULL,     -- manual, apple_health, patch
    type            TEXT NOT NULL,
    effort          INTEGER,           -- 1 to 10, from the after-workout check-in
    satisfaction    INTEGER,           -- 1 to 10
    rated_at_ms     INTEGER,
    PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_samples_user ON samples(user_id, start_ms);
CREATE INDEX IF NOT EXISTS idx_sleep_user ON sleep_stages(user_id, start_ms);
"""


# How long a request waits for another one's write to finish before giving up. SQLite's own
# default of 5 s made busy mornings (many phones syncing at once) fail with "database is locked".
LOCK_WAIT_SECONDS = 30


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=LOCK_WAIT_SECONDS)
    conn.row_factory = sqlite3.Row
    # Safe with WAL (set in init_db), and much faster for the many small writes syncs make.
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db():
    with connect() as conn:
        # WAL lets people read while someone else is writing, instead of everyone queueing on one lock.
        # It's stored in the database file, so setting it once here is enough.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        # Databases made before a column existed get it added here.
        have = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
        if "clock_local" not in have:
            conn.execute("ALTER TABLE users ADD COLUMN clock_local TEXT")
        if "changed_from_ms" not in have:
            conn.execute("ALTER TABLE users ADD COLUMN changed_from_ms INTEGER")
        if "weight_kg" not in have:
            conn.execute("ALTER TABLE users ADD COLUMN weight_kg REAL")
        if "name" not in have:
            conn.execute("ALTER TABLE users ADD COLUMN name TEXT")
        # Early databases keyed readings by id alone. Rebuild those tables keyed by (user_id, id).
        for table in ("samples", "sleep_stages"):
            key = [
                r["name"] for r in sorted(conn.execute(f"PRAGMA table_info({table})"), key=lambda r: r["pk"]) if r["pk"]
            ]
            if key == ["id"]:
                conn.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
                conn.executescript(SCHEMA)
                conn.execute(f"INSERT OR IGNORE INTO {table} SELECT * FROM {table}_old")
                conn.execute(f"DROP TABLE {table}_old")
                conn.executescript(SCHEMA)  # the index went with the old table, so make it again


def stable_id(*parts) -> str:
    """Exports, Health Auto Export and Shortcuts have no HealthKit UUIDs, so build a repeatable one."""
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()


def sample_id(user_id, metric, start_ms, end_ms, value, source) -> str:
    return stable_id(user_id, metric, start_ms, end_ms, round(float(value), 3), source)


def sleep_id(user_id, stage, start_ms, end_ms, source) -> str:
    return stable_id(user_id, "sleep", stage, start_ms, end_ms, source)


# Readings must fall between these. A wrong clock (year 1, year 9999) would otherwise reach the
# date maths and break that person's processing for good. Nothing on an Apple Watch predates 2000.
EARLIEST_MS = 946_684_800_000  # 2000-01-01 UTC
FUTURE_SLACK_MS = 24 * 3600 * 1000  # a day ahead, the same as the pipeline allows


def valid_time(ms) -> bool:
    return isinstance(ms, int) and EARLIEST_MS <= ms <= int(time.time() * 1000) + FUTURE_SLACK_MS


def valid_offset(minutes) -> bool:
    return isinstance(minutes, int) and MIN_OFFSET_MIN <= minutes <= MAX_OFFSET_MIN


def _earliest_new(conn: sqlite3.Connection, table: str, user_id: str, rows, start_at: int, tz_at: int) -> int | None:
    """Local time (ms) of the earliest row that isn't stored yet, or None when every row is a repeat."""
    ids = [r[0] for r in rows]
    stored: set[str] = set()
    for i in range(0, len(ids), 500):  # SQLite limits how many values one query can take
        part = ids[i : i + 500]
        marks = ",".join("?" * len(part))
        stored.update(
            r[0]
            for r in conn.execute(f"SELECT id FROM {table} WHERE user_id = ? AND id IN ({marks})", (user_id, *part))
        )
    times = [r[start_at] + r[tz_at] * 60_000 for r in rows if r[0] not in stored]
    return min(times) if times else None


def add_readings(conn: sqlite3.Connection, user_id: str, samples=(), stages=()) -> int:
    """
    Save readings and return how many were new. Repeats are ignored, so sending
    the same data twice is safe.

    samples: (id, metric, value, start_ms, end_ms, tz_offset_min, source)
    stages:  (id, stage, start_ms, end_ms, start_tz_min, end_tz_min, source)
    """
    conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
    # Processing needs to know how far back the new readings reach, to redo every night they touch.
    earliest = [
        t
        for t in (
            _earliest_new(conn, "samples", user_id, samples, 3, 5),
            _earliest_new(conn, "sleep_stages", user_id, stages, 2, 4),
        )
        if t is not None
    ]
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO samples VALUES (?,?,?,?,?,?,?,?)", [(s[0], user_id, *s[1:]) for s in samples]
    )
    conn.executemany(
        "INSERT OR IGNORE INTO sleep_stages VALUES (?,?,?,?,?,?,?,?)", [(s[0], user_id, *s[1:]) for s in stages]
    )
    added = conn.total_changes - before
    if added:
        # Step 2 uses this to reprocess only when something actually changed.
        # Always moves forward, even twice in one millisecond, so a run that started in between sees the change.
        conn.execute(
            "UPDATE users SET data_changed_ms = MAX(?, COALESCE(data_changed_ms, 0) + 1) WHERE user_id = ?",
            (int(time.time() * 1000), user_id),
        )
        if earliest:
            conn.execute(
                "UPDATE users SET changed_from_ms = MIN(COALESCE(changed_from_ms, ?), ?) WHERE user_id = ?",
                (min(earliest), min(earliest), user_id),
            )
    return added


def _local(ms: pd.Series, offset_min: pd.Series) -> pd.Series:
    return pd.to_datetime(ms, unit="ms") + pd.to_timedelta(offset_min, unit="min")


def load_records(
    conn: sqlite3.Connection, user_id: str, since_ms: int | None = None, sleep_only: bool = False
) -> pd.DataFrame:
    """
    A user's readings in the same shape as preprocessing's load_export(), so the
    tested pipeline runs on database rows without any changes.
    since_ms keeps only readings that end after it. sleep_only is for quick looks at recent sleep.
    """
    since = since_ms if since_ms is not None else -(2**62)
    q = pd.read_sql_query(
        "SELECT metric, value, start_ms, end_ms, tz_offset_min AS start_tz, "
        "tz_offset_min AS end_tz, source FROM samples WHERE user_id = ? AND end_ms >= ?"
        + (" AND 0" if sleep_only else ""),
        conn,
        params=(user_id, since),
    )
    q["kind"] = "quantity"
    q["stage"] = None
    q["unit"] = q["metric"].map(METRICS)
    q["raw_value"] = q["value"].astype(str)

    s = pd.read_sql_query(
        "SELECT stage, start_ms, end_ms, start_tz_min AS start_tz, end_tz_min AS end_tz, "
        "source FROM sleep_stages WHERE user_id = ? AND end_ms >= ?",
        conn,
        params=(user_id, since),
    )
    s["kind"] = "sleep"
    s["metric"] = "sleep_analysis"
    s["value"] = float("nan")
    s["unit"] = None
    s["raw_value"] = s["stage"].map(HK_SLEEP_NAMES)

    df = pd.concat([q, s], ignore_index=True) if len(s) else q
    df["source"] = df["source"].fillna("")
    df["value"] = df["value"].astype(float)
    df["stage"] = df["stage"].where(df["kind"] == "sleep")  # NaN for non-sleep rows, like load_export
    for side in ("start", "end"):
        df[f"{side}_utc"] = pd.to_datetime(df[f"{side}_ms"], unit="ms", utc=True)
        df[f"{side}_local"] = _local(df[f"{side}_ms"], df[f"{side}_tz"])
    cols = [
        "kind",
        "metric",
        "raw_value",
        "unit",
        "source",
        "start_utc",
        "end_utc",
        "start_local",
        "end_local",
        "value",
        "stage",
    ]
    # Stable order so every run sees the rows the same way.
    df = df.sort_values(["start_utc", "end_utc", "metric", "source"], kind="stable")
    return df[cols].reset_index(drop=True)
