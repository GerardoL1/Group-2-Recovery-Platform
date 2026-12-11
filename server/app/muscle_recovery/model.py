from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
import pandas as pd
from xgboost import XGBRegressor

from .preprocessing import FEATURES, Config, process_recording

COLUMNS = list(FEATURES) + [f"{f}_delta" for f in FEATURES]


def extract(path):
    with TemporaryDirectory() as tmp:
        row, _ = process_recording(
            path,
            Config(rest_seconds=2, artifact_pad_s=0.001),
            SimpleNamespace(fs=None, notch="auto", mvc_rms=None, subject="", label="", out_dir=tmp),
        )
        return row


def extract_stream(time_us, adc):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "stream.csv"
        t = np.asarray(time_us, dtype=np.int64)
        pd.DataFrame(
            dict(sample_index=np.rint((t - t[0]) / 1000).astype(int), elapsed_us=t - t[0], adc_value=adc)
        ).to_csv(path, index=False)
        return extract(path)


def usable(r):
    return (
        9.5 <= r["duration_s"] <= 10.5
        and 980 <= r["fs_measured_hz"] <= 1020
        and r["artifact_pct"] <= 25
        and r["dropped_samples"] <= 20
        and r["contraction_s"] >= 2
        and r["snr"] >= 2.5
        and np.isfinite(r["mdf_hz"])
        and np.isfinite(r["rms"])
    )


def vector(r, b):
    return {**{f: r[f] for f in FEATURES}, **{f"{f}_delta": r[f] - b[f] for f in FEATURES}}


@lru_cache(maxsize=1)
def load_model():
    m = XGBRegressor(n_jobs=1)
    m.load_model(Path(__file__).with_name("recovery.json"))
    return m


def predict(r, b):
    features = pd.DataFrame([vector(r, b)], columns=COLUMNS)
    model = load_model()
    prediction = model.get_booster().predict(
        __import__("xgboost").DMatrix(features.to_numpy(), feature_names=list(COLUMNS))
    )[0]
    return round(float(np.clip(prediction, 1, 10)) * 10, 1)
