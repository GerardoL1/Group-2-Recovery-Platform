import math
import sys

import numpy as np
import pandas as pd
import pytest

from app.readiness.sweat import sweat_adjustment


@pytest.mark.parametrize(
    ("loss", "expected"),
    [
        (0.0, 0.0),
        (0.8, 0.0),
        (2.0, 0.0),
        (2.2, -0.5),
        (2.5, -1.25),
        (3.0, -2.5),
        (3.2, -3.0),
        (4.0, -5.0),
        (20.0, -5.0),
        (sys.float_info.max, -5.0),
    ],
)
def test_known_daily_loss(loss, expected):
    result = sweat_adjustment({"has_sweat_data": True, "fluid_loss_pct_bw_1d": loss})
    assert isinstance(result, float)
    assert result == pytest.approx(expected)


def test_threshold_and_cap_boundaries():
    def adjustment(loss):
        return sweat_adjustment({"has_sweat_data": True, "fluid_loss_pct_bw_1d": loss})

    assert adjustment(math.nextafter(2.0, 0.0)) == 0.0
    assert adjustment(math.nextafter(2.0, math.inf)) < 0.0
    assert adjustment(math.nextafter(4.0, 0.0)) > -5.0
    assert adjustment(math.nextafter(4.0, math.inf)) == -5.0


@pytest.mark.parametrize("flag", [False, np.bool_(False), None, math.nan, pd.NA])
def test_absent_or_unknown_sweat_flag(flag):
    assert sweat_adjustment({"has_sweat_data": flag, "fluid_loss_pct_bw_1d": 4.0}) is None


def test_missing_sweat_flag():
    assert sweat_adjustment({"fluid_loss_pct_bw_1d": 4.0}) is None


@pytest.mark.parametrize("loss", [None, math.nan, pd.NA, math.inf, -math.inf, -1.0, "unknown"])
def test_unknown_or_invalid_daily_loss_is_not_zero(loss):
    row = {
        "has_sweat_data": True,
        "fluid_loss_pct_bw_1d": loss,
        "fluid_loss_pct_bw_2d": 5.0,
        "sodium_mg_1d": 3000.0,
        "sodium_mg_2d": 6000.0,
    }
    assert sweat_adjustment(row) is None


def test_missing_daily_loss_does_not_use_two_day_loss():
    assert sweat_adjustment({"has_sweat_data": True, "fluid_loss_pct_bw_2d": 5.0}) is None


@pytest.mark.parametrize("flag", [True, np.bool_(True)])
def test_measured_zero_is_unchanged(flag):
    assert sweat_adjustment({"has_sweat_data": flag, "fluid_loss_pct_bw_1d": 0.0}) == 0.0


@pytest.mark.parametrize("other", [math.nan, 0.0, 100000.0])
def test_sodium_and_overlapping_two_day_totals_do_not_add_penalties(other):
    row = {
        "has_sweat_data": True,
        "fluid_loss_pct_bw_1d": 3.2,
        "fluid_loss_pct_bw_2d": other,
        "sodium_mg_1d": other,
        "sodium_mg_2d": other,
    }
    assert sweat_adjustment(row) == pytest.approx(-3.0)


def test_penalty_is_monotonic_and_bounded():
    results = [
        sweat_adjustment({"has_sweat_data": True, "fluid_loss_pct_bw_1d": loss}) for loss in np.linspace(0.0, 12.0, 241)
    ]
    assert all(isinstance(result, float) and math.isfinite(result) and -5.0 <= result <= 0.0 for result in results)
    assert results == sorted(results, reverse=True)


def test_dataframe_records_preserve_unknown_and_measured_zero():
    table = pd.DataFrame(
        {
            "has_sweat_data": [True, True, False, True],
            "fluid_loss_pct_bw_1d": [2.6, math.nan, 3.0, 0.0],
            "fluid_loss_pct_bw_2d": [5.0, 5.0, math.nan, 5.0],
        }
    )
    results = [sweat_adjustment(row) for row in table.to_dict("records")]
    assert results[0] == pytest.approx(-1.5)
    assert results[1:] == [None, None, 0.0]


def test_input_row_is_unchanged():
    row = {"has_sweat_data": True, "fluid_loss_pct_bw_1d": 3.2, "sodium_mg_1d": 3000.0}
    original = row.copy()
    sweat_adjustment(row)
    assert row == original
