"""
Checks for public_sweat_datasets.py on small made-up rows, so no real dataset is needed.
"""

import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import public_sweat_datasets as S
import pytest

REPO = Path(__file__).resolve().parents[2]


def test_columns_match_what_the_server_stores():
    sweat = (REPO / "server" / "app" / "services" / "sweat.py").read_text()
    table = sweat[sweat.index("CREATE TABLE IF NOT EXISTS sweat_sessions") :]
    table = table[: table.index(");")]
    assert all(re.search(rf"^\s+{c}\s", table, re.M) for c in S.SESSION_COLUMNS)
    training = (REPO / "server" / "app" / "services" / "training_table.py").read_text()
    line = next(x for x in training.splitlines() if x.startswith("SWEAT_COLUMNS"))
    assert re.findall(r'"([a-z_0-9]+)"', line) == S.SWEAT_COLUMNS


def test_units_convert_once_and_blanks_stay_missing():
    assert S.to_metric(pd.Series([10.0]), "lb").iloc[0] == pytest.approx(4.536, abs=0.001)
    assert S.to_metric(pd.Series([1.0]), "fl_oz").iloc[0] == pytest.approx(29.57, abs=0.01)
    assert S.to_metric(pd.Series([40.0]), "na_mmol").iloc[0] == pytest.approx(919.6)
    assert S.to_metric(pd.Series([212.0]), "F").iloc[0] == pytest.approx(100.0)
    assert S.to_metric(pd.Series(["", "--"]), "l").isna().all()


def write_xlsx(path, sheets):
    """An .xlsx with the given sheets ({number: rows}), every cell stored as plain text."""
    letters = lambda i: "" if i < 0 else letters(i // 26 - 1) + chr(65 + i % 26)  # noqa: E731
    with zipfile.ZipFile(path, "w") as z:
        for number, rows in sheets.items():
            body = "".join(
                f'<row r="{r + 1}">'
                + "".join(f'<c r="{letters(c)}{r + 1}" t="str"><v>{v}</v></c>' for c, v in enumerate(row) if v != "")
                + "</row>"
                for r, row in enumerate(rows)
            )
            z.writestr(
                f"xl/worksheets/sheet{number}.xml",
                f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{body}'
                "</sheetData></worksheet>",
            )


def test_foo_sessions_keep_the_studys_sweat_loss_and_convert_sodium(tmp_path):
    s1 = ["Name", "Age", "Height (cm)", "Pre-training weight (kg)", "Post-training weight (kg)", "Fluid intake",
          "Sweat Loss (L)", "Sweat rate (L/hr)", "Corrected Whole Body Sodium Concentration (mmol/L)",
          "Total sweat Na+ loss (mmol)", "Total Distance (m)"]  # fmt: skip
    s2 = [h.replace("Fluid intake", "Fluid Intake").replace("Sweat Loss (L)", "Total Sweat Loss (L)") for h in s1]
    write_xlsx(
        tmp_path / "foo.xlsx",
        {
            1: [["Name"]],
            2: [s1, ["Participant 1", "24", "180", "80", "79", "1", "2", "1.5", "50", "100", "6000"], ["", "", ""]],
            3: [s2, ["Participant 15", "30", "190", "90", "89", "0.5", "1.5", "1.0", "40", "60", ""]],
        },
    )
    t = S.foo_premier_league(tmp_path / "foo.xlsx")
    assert list(t["person_id"]) == ["foo_1", "foo_15"]
    a, b = t.iloc[0], t.iloc[1]
    assert a["fluid_loss_ml"] == 2000 and a["duration_min"] == 80.0 and a["fluid_intake_ml"] == 1000
    assert a["sodium_mg"] == pytest.approx(2299.0) and a["sweat_sodium_mg_l"] == pytest.approx(1149.5)
    assert a["fluid_loss_pct_bw_1d"] == pytest.approx(2.5) and a["sodium_mg_1d"] == pytest.approx(2299.0)
    assert b["session_date"] == "2000-01-02" and b["fluid_loss_basis"].endswith("urine not recorded")
    assert a["age_band"] == "<30" and b["age_band"] == ">=30" and a["bmi_band"] == "25"
    assert not t[S.FLAG_COLUMNS].any().any()


def test_qde_loss_is_the_scale_drop_and_has_no_sodium(tmp_path):
    w = "weight measured using Kern DE 150K2D [kg]"
    rows = [
        {"id": 1, "age [years]": 29, "height [cm]": 190, "running speed [km/h]": 8, "running interval": i,
         w: 80 - 0.2 * i, "sweat chloride [mmol/l]": None if i == 0 else 30 + i}
        for i in range(9)
    ]  # fmt: skip
    pd.DataFrame(rows).to_csv(tmp_path / "qde.csv", index=False)
    t = S.physionet_qde(tmp_path / "qde.csv")
    r = t.iloc[0]
    assert r["person_id"] == "qde_1" and r["duration_min"] == 120
    assert r["fluid_loss_ml"] == pytest.approx(1600) and r["sweat_rate_l_h"] == pytest.approx(0.8)
    assert "urine_ml" not in t.columns and "sweat_chloride_mmol_l" not in t.columns
    assert np.isnan(r["sodium_mg"]) and np.isnan(r["sodium_mg_1d"]) and r["has_sweat_data"]


def test_nightly_windows_follow_the_server_and_never_sum_partial_sodium():
    t = pd.DataFrame(
        {
            "person_id": ["p", "p", "q"],
            "night_date": ["2000-01-01", "2000-01-02", "2000-01-02"],
            "fluid_loss_ml": [1000.0, 500.0, 0.0],
            "sodium_mg": [800.0, np.nan, np.nan],
            "sweat_detected": [True, True, False],
            "body_mass_kg": [100.0, 100.0, 70.0],
        }
    )
    n = S.add_nightly(t)
    assert n["fluid_loss_pct_bw_1d"].tolist()[:2] == [1.0, 0.5]
    assert n["fluid_loss_pct_bw_2d"].iloc[1] == 1.5
    assert n["sodium_mg_1d"].iloc[0] == 800 and np.isnan(n["sodium_mg_2d"].iloc[1])
    # No sweat picked up means no data, not a zero.
    assert np.isnan(n["fluid_loss_pct_bw_1d"].iloc[2]) and not n["has_sweat_data"].iloc[2]
