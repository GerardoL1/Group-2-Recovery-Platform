import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.model_selection import LeaveOneGroupOut
from xgboost import XGBRegressor

from app.muscle_recovery.model import COLUMNS, FEATURES, extract, usable, vector


def main(root):
    out = Path(__file__).parent
    manifest = pd.read_csv(root / "recordings_manifest.csv")
    surveys = pd.read_csv(root / "recovery_surveys.csv")
    rows = []
    for rec in manifest.to_dict("records"):
        r = extract(root / rec["recording_file"])
        rows.append({**rec, **r, "model_usable": usable(r)})
    df = pd.DataFrame(rows)
    df.to_csv(out / "recording_features.csv", index=False)
    keys = ["participant_id", "session_id", "muscle", "phase"]
    good = df[df.model_usable]
    agg = (
        good.groupby(keys)[FEATURES]
        .median()
        .reset_index()
        .merge(good.groupby(keys).size().rename("usable_trials").reset_index(), on=keys)
    )
    data = []
    for r in agg.to_dict("records"):
        b = agg[
            (agg.participant_id == r["participant_id"])
            & (agg.session_id == r["session_id"])
            & (agg.muscle == r["muscle"])
            & (agg.phase == "pre")
        ]
        if len(b) == 1:
            data.append({**{k: r[k] for k in keys + ["usable_trials"]}, **vector(r, b.iloc[0])})
    d = pd.DataFrame(data).merge(
        surveys[["participant_id", "session_id", "phase", "muscle_recovery", "survey_origin"]],
        on=["participant_id", "session_id", "phase"],
        validate="one_to_one",
    )
    d.to_csv(out / "training_features.csv", index=False)
    X = d[COLUMNS]
    y = d.muscle_recovery

    def model():
        return XGBRegressor(
            n_estimators=80,
            max_depth=2,
            learning_rate=0.05,
            reg_lambda=5,
            min_child_weight=2,
            n_jobs=1,
            random_state=42,
            objective="reg:squarederror",
        )

    pred = np.zeros(len(d))
    naive = np.zeros(len(d))
    for tr, te in LeaveOneGroupOut().split(X, y, d.participant_id):
        m = model()
        m.fit(X.iloc[tr], y.iloc[tr])
        pred[te] = np.clip(m.predict(X.iloc[te]), 1, 10)
        naive[te] = y.iloc[tr].mean()
    d["prediction_1_10"] = pred
    d["mean_baseline_prediction"] = naive
    d.to_csv(out / "cross_validation.csv", index=False)
    m = model()
    m.fit(X, y)
    m.save_model(out.parent / "app/muscle_recovery/recovery.json")
    report = dict(
        recordings=len(df),
        usable_recordings=int(df.model_usable.sum()),
        strict_qc_pass=int(df.qc_pass.sum()),
        observations=len(d),
        participants=int(d.participant_id.nunique()),
        real_survey_observations=int((d.survey_origin == "REAL_UPLOADED").sum()),
        mae_1_10=float(mean_absolute_error(y, pred)),
        rmse_1_10=float(np.sqrt(mean_squared_error(y, pred))),
        mean_baseline_mae=float(mean_absolute_error(y, naive)),
    )
    (out / "metrics.json").write_text(json.dumps(report, indent=2))
    print(report)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
