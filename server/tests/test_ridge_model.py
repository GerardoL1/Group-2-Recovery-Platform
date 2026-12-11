"""
The trained Ridge readiness model behind the same interface as the placeholder.

    python -m pytest -q tests/test_ridge_model.py
"""

import sys
from datetime import date
from pathlib import Path

import main
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.readiness.features import build_features
from app.readiness.model import get_model
from app.readiness.ridge import RidgeModel, load_weights
from app.readiness.scoring import PlaceholderModel
from app.services import sweat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ml"))
import train_readiness as T  # noqa: E402

client = TestClient(main.app)
NIGHT = {"z_hrv": None, "z_rhr": 0.4, "z_tst": -1.0, "z_eff": 0.8, "z_frag": None, "usable_sleep": 1,
         "rhr_night_bpm": 55.0, "tst_min": 400.0, "sleep_efficiency_pct": 91.0}  # fmt: skip


def test_the_server_adds_up_the_same_as_the_training_script():
    weights = load_weights()
    result = RidgeModel().score(NIGHT)
    change = T.predict(weights, pd.DataFrame([NIGHT]))[0]
    assert result.score == round(weights["score_center"] + weights["points_per_unit"] * change)
    assert result.placeholder is False and result.model_version == weights["version"]


def test_points_add_up_from_an_average_night_and_resting_hr_counts_down():
    model = RidgeModel()
    result = model.score(NIGHT)
    assert sum(c.points for c in result.contributions) == pytest.approx(result.score - model.average_night(), abs=0.05)
    assert {c.input for c in result.contributions} == {"rhr", "sleep", "efficiency"}
    higher_rhr = model.score({**NIGHT, "z_rhr": 2.0})
    assert higher_rhr.score < result.score


def test_no_z_scores_means_no_score_like_the_placeholder():
    night = {**NIGHT, "z_rhr": None, "z_tst": None, "z_eff": None}
    ridge, placeholder = RidgeModel().score(night), PlaceholderModel().score(night)
    assert ridge.score is None and ridge.status == placeholder.status == "building_baseline"


def test_the_setting_picks_the_model(monkeypatch):
    monkeypatch.delenv("READINESS_MODEL", raising=False)
    assert isinstance(get_model(), RidgeModel)  # the trained model is the default
    monkeypatch.setenv("READINESS_MODEL", "placeholder")
    assert isinstance(get_model(), PlaceholderModel)
    monkeypatch.setenv("READINESS_MODEL", "nope")
    with pytest.raises(ValueError):
        get_model()


HEAVY_SWEAT = {"fluid_loss_pct_bw_1d": 3.2, "sodium_mg_1d": 2500.0, "fluid_loss_pct_bw_2d": 3.2,
               "sodium_mg_2d": 2500.0, "has_sweat_data": True}  # fmt: skip


def test_a_heavy_sweat_day_takes_off_points_and_says_so():
    model = RidgeModel()
    dry, sweaty = model.score(NIGHT), model.score({**NIGHT, **HEAVY_SWEAT})
    assert sweaty.score == dry.score - 3  # Joshua's rule: 3.2% of body weight costs 3 points
    line = sweaty.contributions[-1]
    assert (line.input, line.label, line.value, line.points) == ("sweat", "Yesterday's sweat loss", 3.2, -3.0)
    assert sum(c.points for c in sweaty.contributions) == pytest.approx(sweaty.score - model.average_night(), abs=0.05)


def test_no_or_light_sweat_changes_nothing():
    model = RidgeModel()
    light = {**HEAVY_SWEAT, "fluid_loss_pct_bw_1d": 1.5}
    for night in ({**NIGHT, "has_sweat_data": False}, {**NIGHT, **light}):
        result = model.score(night)
        assert result.score == model.score(NIGHT).score
        assert "sweat" not in {c.input for c in result.contributions}


def test_the_nights_sweat_joins_its_inputs():
    nights = pd.DataFrame([{"night_date": date(2026, 9, 29)}, {"night_date": date(2026, 9, 30)}])
    by_night = {"2026-09-30": HEAVY_SWEAT, "2026-09-29": {"has_sweat_data": False}}
    assert build_features(nights, by_night)["fluid_loss_pct_bw_1d"] == 3.2
    assert "fluid_loss_pct_bw_1d" not in build_features(nights.iloc[:1], by_night)
    assert "has_sweat_data" not in build_features(nights)


def test_today_shows_the_sweat_line(monkeypatch):
    monkeypatch.setenv("READINESS_MODEL", "ridge")
    assert client.post("/api/v1/demo-users/sam").status_code == 200
    monkeypatch.setattr(sweat, "nightly", lambda conn, user_id: {"2026-09-30": HEAVY_SWEAT})
    today = client.get("/api/v1/users/demo-sam/today").json()
    assert today["night_date"] == "2026-09-30"
    assert today["readiness"]["contributions"][-1]["input"] == "sweat"
    monkeypatch.delenv("READINESS_MODEL")
    client.post("/api/v1/demo-users/sam")


def test_today_uses_the_trained_model_when_switched_on(monkeypatch):
    monkeypatch.setenv("READINESS_MODEL", "ridge")
    assert client.post("/api/v1/demo-users/jordan").status_code == 200
    today = client.get("/api/v1/users/demo-jordan/today").json()
    assert today["readiness"]["placeholder"] is False
    assert today["readiness"]["model_version"].startswith("ridge-")
    assert "Ridge" in today["readiness_method"]
    monkeypatch.delenv("READINESS_MODEL")
    client.post("/api/v1/demo-users/jordan")  # a fresh load for the tests after this
