"""
Trains the Layer 1 readiness model: how much better or worse than usual someone feels the day after a night.
Ported from Joshua's notebook (ridge_notebook.ipynb, next to this file) and kept to his method: median fill,
scaling, Ridge, "has this reading" flags, alpha tuned in nested folds that keep each person's nights together,
so the scores below are for people the model never saw.

Changes so the app can use it and so there are enough labels:
  - the inputs are the z-scores the server already works out each night
  - the model is saved as plain numbers instead of joblib
  - three real morning answers are used, the same ones as the design tab's Layer 1 charts. Each is put on 0 to 10
    (higher feels better) and taken against that person's own average, so different questions can be pooled.

    cd server
    python ml/train_readiness.py --table C:\\Users\\you\\Documents\\readiness-data\\training_table_public.csv

Writes ridge_readiness.json (the weights, in plain numbers the server can use without scikit-learn) and
ridge_metrics.json to --out, default the table's folder. Neither holds anyone's rows, only averages and weights.
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.readiness.scoring import READINESS_CENTER, READINESS_POINTS_PER_SD, readiness  # noqa: E402

# The placeholder's five inputs, so the two are compared on the same information.
FEATURES = ["z_hrv", "z_rhr", "z_tst", "z_eff", "z_frag"]
# Source: (column, rescale to 0-10 with higher = feels better). Mood scales, yes/no boxes and Oura's own score
# are left out on purpose, see the design tab's notes.
LABELS = {
    "pmdata": ("pmdata_readiness_0_10", lambda x: x),
    "hrv_cyclists": ("cyclist_fatigue", lambda x: (7 - x) / 6 * 10),
    "fatigue_study": ("fatigue_tired_yesterday", lambda x: (4 - x) / 4 * 10),
}
ALPHAS = [0.1, 1.0, 10.0, 100.0]
# A feature seen on fewer labelled nights than this can't get a trustworthy weight, so it's left out.
MIN_NIGHTS = 300


def make_model(alpha: float) -> Pipeline:
    return Pipeline(
        [
            ("fill", SimpleImputer(strategy="median")),
            ("scale", StandardScaler()),
            ("ridge", Ridge(alpha=alpha)),
        ]
    )


def with_flags(rows: pd.DataFrame, used: list[str]) -> pd.DataFrame:
    """The inputs plus a 0/1 "has this reading" column for each, as in Joshua's notebook."""
    X = rows[used].astype(float)
    return X.join(pd.DataFrame({f"has_{f}": rows[f].notna().astype(float) for f in used}))


def person_mae(y, pred, people) -> float:
    """Mean error per person, then averaged, so people with many nights don't drown out the rest."""
    err = pd.DataFrame({"p": np.asarray(people), "e": np.abs(np.asarray(y) - np.asarray(pred))})
    return float(err.groupby("p").e.mean().mean())


def best_alpha(X, y, people) -> float:
    folds = GroupKFold(n_splits=min(4, people.nunique()))
    scores = {}
    for alpha in ALPHAS:
        pred = np.empty(len(y))
        for tr, te in folds.split(X, y, people):
            pred[te] = make_model(alpha).fit(X.iloc[tr], y.iloc[tr]).predict(X.iloc[te])
        scores[alpha] = person_mae(y, pred, people)
    # Ties go to the larger alpha, the more cautious model.
    return min(ALPHAS, key=lambda a: (scores[a], -a))


def placeholder_change(rows: pd.DataFrame) -> np.ndarray:
    """The current app score's distance from 50, in the same points as the label (10 score points = 1 point)."""
    scores = np.array([readiness(r)["score"] for r in rows.to_dict("records")], dtype=float)
    return (scores - READINESS_CENTER) / READINESS_POINTS_PER_SD


def labelled_nights(table: pd.DataFrame) -> tuple[pd.DataFrame, list[str], dict]:
    """
    Nights with an answer that the app would also score (any z-score), with "y" = the answer against that
    person's own average. Drops features with too few nights to weigh.
    """
    parts = []
    for source, (col, rescale) in LABELS.items():
        if col not in table:
            continue
        part = table[(table["source"] == source) & table[col].notna() & table[FEATURES].notna().any(axis=1)].copy()
        part["y"] = rescale(part[col].astype(float))
        parts.append(part)
    rows = pd.concat(parts, ignore_index=True)
    rows["y"] = rows["y"] - rows.groupby("person_id")["y"].transform("mean")
    counts = {f: int(rows[f].notna().sum()) for f in FEATURES}
    used = [f for f in FEATURES if counts[f] >= MIN_NIGHTS]
    return rows, used, counts


def train(table: pd.DataFrame) -> tuple[dict, dict]:
    rows, used, counts = labelled_nights(table)
    people = rows.person_id.astype(str)
    if people.nunique() < 3:
        raise SystemExit("Need labelled nights from at least 3 people to test on people the model never saw.")
    X, y = with_flags(rows, used), rows["y"]

    ridge = np.empty(len(y))
    alphas = []
    for tr, te in GroupKFold(n_splits=min(5, people.nunique())).split(X, y, people):
        alpha = best_alpha(X.iloc[tr].reset_index(drop=True), y.iloc[tr].reset_index(drop=True),
                           people.iloc[tr].reset_index(drop=True))  # fmt: skip
        alphas.append(alpha)
        ridge[te] = make_model(alpha).fit(X.iloc[tr], y.iloc[tr]).predict(X.iloc[te])
    no_change, placeholder = np.zeros(len(y)), placeholder_change(rows)

    alpha = best_alpha(X, y, people)
    final = make_model(alpha).fit(X, y)
    fill, scaler, fit = (final.named_steps[k] for k in ("fill", "scale", "ridge"))
    model = {
        "version": f"ridge-{date.today().isoformat()}",
        "label": "morning answer vs the person's usual, 0-10 points: " + ", ".join(c for c, _ in LABELS.values()),
        "features": used,
        "columns": list(X.columns),
        "fill": [float(v) for v in fill.statistics_],
        "mean": [float(v) for v in scaler.mean_],
        "scale": [float(v) for v in scaler.scale_],
        "coef": [float(v) for v in fit.coef_],
        "intercept": float(fit.intercept_),
        # The app shows score_center + points_per_unit x the predicted change. The weights are learned, but the
        # predicted changes are small, so points_per_unit is set to spread scores as much as the placeholder does
        # on the same nights. It's a display scale only: it can't change which way a reading pushes or how much
        # it counts next to the others.
        "score_center": READINESS_CENTER,
        "points_per_unit": round(
            READINESS_POINTS_PER_SD * float(np.std(placeholder)) / float(np.std(final.predict(X))), 3
        ),
        "alpha": alpha,
        "trained_on": {"people": int(people.nunique()), "nights": len(rows)},
    }
    # The server will use these plain numbers, so check they give exactly what scikit-learn gives.
    assert np.allclose(predict(model, rows), final.predict(X))

    def scores(pred) -> dict:
        corr = float(np.corrcoef(y, pred)[0, 1]) if np.std(pred) > 0 else 0.0
        return {
            "person_mae": round(person_mae(y, pred, people), 3),
            "within_1": round(float((np.abs(y - pred) <= 1).mean()), 3),
            "correlation": round(corr, 3),
        }

    metrics = {
        "checked_on": "people held out of training (nested person folds), on the change from their usual answer",
        "people": int(people.nunique()),
        "nights": len(rows),
        "nights_by_source": rows["source"].value_counts().to_dict(),
        "feature_nights": counts,
        "features_left_out": [f for f in FEATURES if f not in used],
        "fold_alphas": alphas,
        "display_points_per_unit": model["points_per_unit"],
        "ridge": scores(ridge),
        "no_change": scores(no_change),
        "placeholder_formula": scores(placeholder),
        "weights_per_sd": dict(zip(X.columns, (round(float(c), 3) for c in fit.coef_), strict=True)),
    }
    return model, metrics


def predict(model: dict, rows: pd.DataFrame) -> np.ndarray:
    """The predicted change from usual, from the saved numbers. The server does the same sum."""
    X = with_flags(rows, model["features"])[model["columns"]]
    x = np.where(X.isna(), np.array(model["fill"]), X.to_numpy())
    z = (x - np.array(model["mean"])) / np.array(model["scale"])
    return z @ np.array(model["coef"]) + model["intercept"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", type=Path, required=True, help="training_table_public.csv")
    parser.add_argument("--out", type=Path, help="folder for the outputs (default: the table's folder)")
    args = parser.parse_args()
    model, metrics = train(pd.read_csv(args.table, low_memory=False))
    out = args.out or args.table.parent
    out.mkdir(parents=True, exist_ok=True)
    (out / "ridge_readiness.json").write_text(json.dumps(model, indent=2) + "\n", encoding="utf-8")
    (out / "ridge_metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
