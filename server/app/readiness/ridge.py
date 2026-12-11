"""
The trained readiness model: Joshua's Ridge regression, trained by server/ml/train_readiness.py.
It predicts the morning "ready to train" answer (1 to 10) from last night's z-scores, shown as 10 to 100.
The weights live in ridge_readiness.json, so retraining means replacing that file and nothing else.
"""

import json
from functools import lru_cache
from pathlib import Path

import pandas as pd

from app.core.json_values import r1
from app.readiness.model import ReadinessResult
from app.readiness.scoring import LOW_BELOW, READY_FROM, _add_up, _confidence, readiness
from app.readiness.usual import METRICS

WEIGHTS = Path(__file__).with_name("ridge_readiness.json")


@lru_cache(maxsize=1)
def load_weights() -> dict:
    return json.loads(WEIGHTS.read_text(encoding="utf-8"))


def predict(weights: dict, features: dict) -> tuple[float, dict[str, float]]:
    """
    The 1 to 10 prediction before clipping, and how far each column moved it from an average night.
    Same sum as predict() in the training script: fill gaps, scale, weigh.
    """
    moved = {}
    for col, fill, mean, scale, coef in zip(
        weights["columns"], weights["fill"], weights["mean"], weights["scale"], weights["coef"], strict=True
    ):
        name = col.removeprefix("has_")
        present = features.get(name) is not None and pd.notna(features.get(name))
        x = float(present) if col.startswith("has_") else (float(features[name]) if present else fill)
        moved[col] = coef * (x - mean) / scale
    return weights["intercept"] + sum(moved.values()), moved


class RidgeModel:
    def __init__(self) -> None:
        self.weights = load_weights()
        self.version = self.weights["version"]
        n = self.weights["trained_on"]
        self.method = (
            f"Trained Ridge regression (from {n['people']} people, {n['nights']} nights of public data): "
            "predicts your morning ready-to-train answer from last night's readings against your usual, "
            "shown out of 100."
        )

    def score(self, features: dict) -> ReadinessResult:
        # Same nights get a score as with the placeholder: at least one z-score, else the same no-score status.
        base = readiness(features)
        n = base["z_count"]
        if base["score"] is None:
            return ReadinessResult(None, base["status"], None, model_version=self.version, placeholder=False)

        answer, moved = predict(self.weights, features)
        score = int(round(min(100, max(0, 10 * answer))))
        # An average night scores 10 x the intercept. Each reading's points say how far it moved the score from there.
        raw = []
        for key, col, label, _unit, zcol, _up in METRICS:
            # Only readings the night has, as with the placeholder. A gap's small effect is shared out by _add_up.
            if zcol in moved and features.get(zcol) is not None and pd.notna(features.get(zcol)):
                points = 10 * (moved[zcol] + moved.get(f"has_{zcol}", 0.0))
                raw.append((key, label, r1(features.get(col)), points))
        contributions = _add_up(raw, score - 10 * self.weights["intercept"])
        confidence, reason = _confidence(features, n)
        return ReadinessResult(
            score=score,
            status="low" if score < LOW_BELOW else "moderate" if score < READY_FROM else "ready",
            confidence=confidence,
            confidence_reason=reason,
            contributions=contributions,
            model_version=self.version,
            placeholder=False,
            z_count=n,
        )
