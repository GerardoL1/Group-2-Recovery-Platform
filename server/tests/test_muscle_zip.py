"""Muscle tests uploaded as a .zip of Arduino recordings, picked and saved like a live test."""

import io
import json
import zipfile

import main
import numpy as np
from fastapi.testclient import TestClient
from scipy.signal import butter, sosfilt

from app.core import db

client = TestClient(main.app)


def recording(scale=50, seconds=10, seed=12, adc_offset=512) -> bytes:
    """A 2 s rest, 6 s hold, 2 s relax raw EMG recording, as the Arduino writes it."""
    n = seconds * 1000
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    noise = sosfilt(butter(4, [30, 180], fs=1000, btype="bandpass", output="sos"), rng.normal(size=n))
    x = adc_offset + rng.normal(0, 2, n) + noise * scale * ((t >= 2000) & (t < 8000))
    rows = [f"{i},{i * 1000 + 80},{int(round(v))}" for i, v in enumerate(x)]
    return ("sample_index,elapsed_us,adc_value\n" + "\n".join(rows) + "\n").encode()


def make_zip(files: dict[str, bytes], when=(2026, 11, 7, 9, 22, 0)) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for k, (name, data) in enumerate(files.items()):
            zf.writestr(zipfile.ZipInfo(name, (*when[:4], when[4] + k, 0)), data)
    return buf.getvalue()


def person(name):
    with db.connect() as conn:
        conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (name,))
    return f"/api/v1/users/{name}/muscle-tests"


def details(test_id, when="before", muscle="biceps", **kw):
    return json.dumps(
        {
            "id": test_id,
            "when": when,
            "muscle": muscle,
            "side": "right",
            "recorded_at": "2026-11-07T09:22",
            "load": "Body weight",
            "position": "Same position each test",
            "patch_spot": f"Right {muscle}, marked spot",
            "device": "Verified raw EMG output",
            "signal_mode": "raw_emg",
            **kw,
        }
    )


def save(url, data, test, **form):
    return client.post(f"{url}/zip", files={"file": ("rec.zip", data)}, data={"test": test, **form})


def test_one_recording_saves_like_a_live_test_and_nothing_else_is_read():
    url = person("zip_one")
    data = make_zip({"rec/biceps.csv": recording(), "rec/run_me.py": b"raise SystemExit"})
    p = client.post(f"{url}/zip/preview", files={"file": ("rec.zip", data)})
    assert p.status_code == 200, p.text
    assert p.json() == [{"name": "biceps.csv", "recorded_at": "2026-11-07T09:22", "seconds": 10.0, "samples": 10000}]
    r = save(url, data, details("zip-1"))
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["muscle"] == "biceps" and t["side"] == "right" and t["signal_mode"] == "raw_emg"
    assert t["quality_ok"] and 10 <= t["recovery_score"] <= 100
    assert [x["id"] for x in client.get(url).json()] == ["zip-1"]


def test_several_recordings_are_listed_oldest_first_and_one_has_to_be_picked():
    url = person("zip_many")
    data = make_zip({"pre.csv": recording(seed=1), "post.csv": recording(seed=2, scale=65)})
    names = [x["name"] for x in client.post(f"{url}/zip/preview", files={"file": ("r.zip", data)}).json()]
    assert names == ["pre.csv", "post.csv"]
    r = save(url, data, details("zip-2"))
    assert r.status_code == 400 and "Pick the one" in r.json()["detail"]
    assert save(url, data, details("zip-2"), recording="missing.csv").status_code == 400
    r = save(url, data, details("zip-2"), recording="post.csv")
    assert r.status_code == 200, r.text


def test_an_after_test_from_a_zip_must_match_its_before_test():
    url = person("zip_match")
    data = make_zip({"a.csv": recording()})
    assert save(url, data, details("zip-before")).status_code == 200
    wrong = details("zip-after", when="after", muscle="quads", before_test_id="zip-before")
    r = save(url, data, wrong)
    assert r.status_code == 400 and "must match" in r.json()["detail"]
    right = details("zip-after", when="after", before_test_id="zip-before")
    assert save(url, data, right).status_code == 200


def test_bad_zips_get_a_plain_400():
    url = person("zip_bad")
    preview = lambda data: client.post(f"{url}/zip/preview", files={"file": ("r.zip", data)})  # noqa: E731
    assert "isn't a .zip" in preview(b"not a zip").json()["detail"]
    assert "No recording" in preview(make_zip({"notes.txt": b"hi"})).json()["detail"]
    assert "0 to 1023" in preview(make_zip({"a.csv": b"elapsed_us,adc_value\n" + b"0,-0.5\n" * 200})).json()["detail"]
    assert "elapsed_us" in preview(make_zip({"a.csv": b"time_s,emg_simulated\n0.0,0.1\n"})).json()["detail"]
    # A 10 s recording can't hold an 8 s hold with 2 s either side
    r = save(url, make_zip({"a.csv": recording()}), details("zip-3"), hold_seconds="8")
    assert r.status_code == 400 and "10.0 seconds" in r.json()["detail"]
    r = save(url, make_zip({"a.csv": recording()}), "{not json")
    assert r.status_code == 422
