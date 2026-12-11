"""
The readiness training script, on made-up nights only.

    python -m pytest -q tests/test_train_readiness.py
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ml"))
import train_readiness as T  # noqa: E402


def made_up_table(people=8, nights=60, seed=3) -> pd.DataFrame:
    """A higher resting HR means a lower answer. HRV is never there, like the real labelled nights."""
    rng = np.random.default_rng(seed)
    rows = []
    for p in range(people):
        for n in range(nights):
            z = rng.normal(size=4)
            answer = np.clip(np.round(6 - 1.5 * z[0] + 0.5 * z[2] + rng.normal(0, 0.5)), 1, 10)
            rows.append({"person_id": f"p{p}", "source": "pmdata", "night_date": f"2026-01-{n % 28 + 1:02d}",
                         "z_hrv": np.nan, "z_rhr": z[0], "z_tst": z[1], "z_eff": z[2], "z_frag": z[3],
                         "pmdata_readiness_0_10": answer})  # fmt: skip
    table = pd.DataFrame(rows)
    table.loc[::7, "z_eff"] = np.nan  # some gaps, so the fill and the flags matter
    return table


def test_it_learns_the_pattern_and_beats_the_median():
    model, metrics = T.train(made_up_table())
    weights = dict(zip(model["columns"], model["coef"], strict=True))
    assert metrics["features_left_out"] == ["z_hrv"]
    assert weights["z_rhr"] < -1 and weights["z_eff"] > 0.2
    assert metrics["ridge"]["person_mae"] < metrics["no_change"]["person_mae"]


def test_the_saved_numbers_give_what_scikit_learn_gives():
    table = made_up_table()
    model, _ = T.train(table)
    rows, used, _ = T.labelled_nights(table)
    sk = T.make_model(model["alpha"]).fit(T.with_flags(rows, used), rows["y"])
    assert np.allclose(T.predict(model, rows), sk.predict(T.with_flags(rows, used)))


def test_too_few_people_stops_with_a_message():
    with pytest.raises(SystemExit, match="at least 3 people"):
        T.train(made_up_table(people=2))
