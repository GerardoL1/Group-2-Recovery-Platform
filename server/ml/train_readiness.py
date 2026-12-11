"""
Trains the Layer 1 readiness model, predicting the morning "ready to train" answer (1 to 10).
Ported from Joshua's notebook (branch Layer1/Layer3-Model-Training) and kept to his method: median fill,
scaling, Ridge, "has this reading" flags, alpha tuned in nested folds that keep each person's nights together,
so the scores below are for people the model never saw. Two changes so the app can use it: the inputs are the
z-scores the server already works out each night, and the model is saved as plain numbers instead of joblib.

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
from app.readiness.scoring import readiness  # noqa: E402

# The placeholder's five inputs, so the two are compared on the same information.
FEATURES = ["z_hrv", "z_rhr", "z_tst", "z_eff", "z_frag"]
LABEL = "checkin_ready_to_train"
ALPHAS = [0.1, 1.0, 10.0, 100.0]
# A feature seen on fewer labelled nights than this can't get a trustworthy weight, so it's left out.
MIN_SHARE = 0.2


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
            pred[te] = np.clip(make_model(alpha).fit(X.iloc[tr], y.iloc[tr]).predict(X.iloc[te]), 1, 10)
        scores[alpha] = person_mae(y, pred, people)
    # Ties go to the larger alpha, the more cautious model.
    return min(ALPHAS, key=lambda a: (scores[a], -a))


def placeholder_1_10(rows: pd.DataFrame) -> np.ndarray:
    """The current app score (0 to 100) on the label's 1 to 10 scale."""
    scores = [readiness(r)["score"] for r in rows.to_dict("records")]
    return np.clip(np.array(scores, dtype=float) / 10, 1, 10)


def labelled_nights(table: pd.DataFrame) -> tuple[pd.DataFrame, list[str], dict]:
    """Nights with an answer that the app would also score (any z-score). Drops features with too little data."""
    rows = table[table[LABEL].notna() & table[FEATURES].notna().any(axis=1)].reset_index(drop=True)
    share = {f: round(float(rows[f].notna().mean()), 3) for f in FEATURES}
    used = [f for f in FEATURES if share[f] >= MIN_SHARE]
    return rows, used, share


def train(table: pd.DataFrame) -> tuple[dict, dict]:
    rows, used, share = labelled_nights(table)
    people = rows.person_id.astype(str)
    if people.nunique() < 3:
        raise SystemExit("Need labelled nights from at least 3 people to test on people the model never saw.")
    X, y = with_flags(rows, used), rows[LABEL].astype(float)

    ridge, median, placeholder = (np.empty(len(y)) for _ in range(3))
    alphas = []
    for tr, te in GroupKFold(n_splits=min(5, people.nunique())).split(X, y, people):
        alpha = best_alpha(X.iloc[tr].reset_index(drop=True), y.iloc[tr].reset_index(drop=True),
                           people.iloc[tr].reset_index(drop=True))  # fmt: skip
        alphas.append(alpha)
        ridge[te] = np.clip(make_model(alpha).fit(X.iloc[tr], y.iloc[tr]).predict(X.iloc[te]), 1, 10)
        median[te] = float(y.iloc[tr].median())
    placeholder[:] = placeholder_1_10(rows)

    alpha = best_alpha(X, y, people)
    final = make_model(alpha).fit(X, y)
    fill, scaler, fit = (final.named_steps[k] for k in ("fill", "scale", "ridge"))
    model = {
        "version": f"ridge-{date.today().isoformat()}",
        "label": LABEL,
        "features": used,
        "columns": list(X.columns),
        "fill": [float(v) for v in fill.statistics_],
        "mean": [float(v) for v in scaler.mean_],
        "scale": [float(v) for v in scaler.scale_],
        "coef": [float(v) for v in fit.coef_],
        "intercept": float(fit.intercept_),
        "alpha": alpha,
        "trained_on": {"people": int(people.nunique()), "nights": len(rows)},
    }
    # The server will use these plain numbers, so check they give exactly what scikit-learn gives.
    assert np.allclose(predict(model, rows), final.predict(X))

    def scores(pred) -> dict:
        return {
            "person_mae": round(person_mae(y, pred, people), 3),
            "mae": round(float(np.abs(y - pred).mean()), 3),
            "within_1": round(float((np.abs(y - pred) <= 1).mean()), 3),
        }

    metrics = {
        "checked_on": "people held out of training (nested person folds), on the 1 to 10 answer",
        "people": int(people.nunique()),
        "nights": len(rows),
        "feature_share_on_labelled_nights": share,
        "features_left_out": [f for f in FEATURES if f not in used],
        "fold_alphas": alphas,
        "ridge": scores(ridge),
        "always_the_median": scores(median),
        "placeholder_formula": scores(placeholder),
        "answers": {str(i): int((y.round() == i).sum()) for i in range(1, 11)},
        "weights_per_sd": dict(zip(X.columns, (round(float(c), 3) for c in fit.coef_), strict=True)),
    }
    return model, metrics


def predict(model: dict, rows: pd.DataFrame) -> np.ndarray:
    """The 1 to 10 prediction (before clipping) from the saved numbers. The server will do the same sum."""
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
