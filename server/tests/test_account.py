"""
Export my data and Delete my data.

    python -m pytest -q tests/test_account.py
"""

import io
import zipfile

import main
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from app.core import db
from app.services import import_jobs
from app.services.users import USER_TABLES

client = TestClient(main.app)
ALEX = "/api/v1/users/demo-alex"


def muscle_test(test_id: str) -> dict:
    """A 35-second made-up recording, enough for the server to store it with its raw samples."""
    t = np.arange(0, 35, 0.001)
    adc = np.where((t >= 5) & (t < 35), 360, 60)
    return {
        "id": test_id,
        "when": "before",
        "muscle": "quads",
        "side": "left",
        "recorded_at": "2026-09-30T18:05",
        "load": "Body weight",
        "position": "Wall sit, knees at 90°",
        "patch_spot": "Left quads, marked spot",
        "device": "Muscle Sensor V3",
        "time_us": (t * 1e6).astype(int).tolist(),
        "adc": adc.tolist(),
    }


def rows_for(user_id: str) -> dict:
    with db.connect() as conn:
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id = ?", (user_id,)).fetchone()[0]
                  for t in USER_TABLES}  # fmt: skip
        counts["muscle_test_samples"] = conn.execute(
            "SELECT COUNT(*) FROM muscle_test_samples WHERE test_id LIKE 'acct-%'"
        ).fetchone()[0]
    return counts


def test_export_has_every_table_and_delete_removes_only_that_person():
    assert client.post("/api/v1/demo-users/alex").status_code == 200
    assert client.post(f"{ALEX}/muscle-tests", json=muscle_test("acct-1")).status_code == 200
    assert client.patch("/api/v1/users/acct_keep/settings", json={"name": "Keep"}).status_code == 200

    r = client.get(f"{ALEX}/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert set(z.namelist()) == {f"{t}.csv" for t in (*USER_TABLES, "muscle_test_samples")}
    assert len(pd.read_csv(z.open("samples.csv"))) > 0
    emg = pd.read_csv(z.open("muscle_test_samples.csv"))
    assert len(emg) == 35_000 and emg["adc"].max() == 360

    assert client.delete(ALEX).json() == {"user_id": "demo-alex", "deleted": True}
    assert not any(rows_for("demo-alex").values())
    assert client.get(f"{ALEX}/settings").status_code == 404
    assert client.get("/api/v1/users/acct_keep/settings").json()["name"] == "Keep"
    # Nothing left to delete or export.
    assert client.delete(ALEX).status_code == 404
    assert client.get(f"{ALEX}/export").status_code == 404

    client.post("/api/v1/demo-users/alex")  # back as it was, for anything after this


def test_delete_waits_for_a_running_import(monkeypatch):
    assert client.patch("/api/v1/users/acct_busy/settings", json={"name": "Busy"}).status_code == 200
    monkeypatch.setattr(import_jobs, "IMPORT_STATUS", {"state": "running", "user_id": "acct_busy"})
    assert client.delete("/api/v1/users/acct_busy").status_code == 409
    assert client.get("/api/v1/users/acct_busy/settings").status_code == 200
