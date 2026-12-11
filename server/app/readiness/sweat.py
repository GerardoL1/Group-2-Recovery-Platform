"""A provisional sweat penalty, separate from the readiness model.

ACSM's 2% reference concerns net water deficit during exercise, not next-morning
readiness: https://pubmed.ncbi.nlm.nih.gov/17277604/
Workout sweat is gross loss without fluid intake. The slope and cap are product
choices pending check-in validation. See docs/layer3_sweat_score.md.
"""

import math

import pandas as pd

PENALTY_START_PCT_BW = 2.0
POINTS_PER_PCT_BW = 2.5
MAX_PENALTY_POINTS = 5.0


def sweat_adjustment(row: dict) -> float | None:
    """Return 0 to -5 points from yesterday's sweat, or None if unknown.

    Percentages use percentage points, so 3.0 means 3% of body weight.
    Loss up to 2% costs nothing, then each extra 1% costs 2.5 points, capped at 5.
    Sodium and the overlapping two-day total do not affect this initial rule.
    """
    has_data = row.get("has_sweat_data")
    if pd.isna(has_data) or not has_data:
        return None

    # The flag covers two days, so yesterday's fluid loss can still be unknown.
    try:
        loss = float(row.get("fluid_loss_pct_bw_1d", math.nan))
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(loss) or loss < 0:
        return None

    excess = max(0.0, loss - PENALTY_START_PCT_BW)
    penalty = min(MAX_PENALTY_POINTS, POINTS_PER_PCT_BW * excess)
    return 0.0 if penalty == 0 else -penalty
