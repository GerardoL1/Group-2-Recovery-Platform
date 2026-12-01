"""
Public sweat datasets turned into rows like the server's sweat_sessions, one per person per session, with the
nightly sweat columns the training table joins on (daily_sweat_table in server/app/services/sweat.py).

The datasets never go in the repo. build_public_sweat_table.py reads them from a folder outside it.

    Foo (Premier League)  body mass + absorbent patches, 31 men, England, sweat sodium      figshare 28498148
    PhysioNet QDE         body mass on a precision scale, 10 runners, Germany, no drinking   PhysioNet qde 1.0.0

Neither study gives real dates or more than one session per person, so sessions get stand-in dates.
Each keeps its own published definition of sweat loss, written in fluid_loss_basis, because neither
recorded urine. Our own formula (mass change + drinks - urine) needs all four parts.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from public_datasets import read_xlsx_rows

from layer3 import config as C3

# What the server stores per session (sweat_sessions) and per night (training_table.SWEAT_COLUMNS). Tests check both.
SESSION_COLUMNS = ["duration_min", "fluid_loss_ml", "sweat_rate_l_h", "sodium_mg", "sodium_rate_mg_h",
                   "electrolytes_mg", "workout_type", "sweat_detected", "unit_system"]  # fmt: skip
SWEAT_COLUMNS = ["fluid_loss_pct_bw_1d", "sodium_mg_1d", "fluid_loss_pct_bw_2d", "sodium_mg_2d", "has_sweat_data"]
CONTEXT_COLUMNS = ["conditions", "fluid_intake_ml", "body_mass_pre_kg", "body_mass_post_kg", "sweat_sodium_mg_l"]
PERSON_COLUMNS = ["age", "age_band", "gender", "body_mass_kg", "bmi_band", "country"]
SOURCE_COLUMNS = ["source", "method", "sodium_method", "device", "fluid_loss_basis", "dates"]

# Plausible ranges from the literature. Values outside are kept, with a flag.
RANGES = {"sweat_rate_l_h": (0.2, 3.5), "sweat_sodium_mg_l": (200, 2000), "fluid_loss_pct_bw_1d": (0, 6)}
FLAG_COLUMNS = [f"flag_{c}" for c in RANGES]

# Stand-in dates: the studies number their sessions but don't date them. Weekday and season mean nothing.
DAY_ZERO = date(2000, 1, 1)
NA_MG_PER_MMOL = 22.99
# Everything converts to our stored units (kg, ml, mg, degrees C) through here, so each factor lives once.
TO_METRIC = {
    "lb": C3.UNIT_FACTORS["body_weight"]["lb"],
    "fl_oz": C3.OZ_TO_ML,
    "l": 1000.0,
    "kg_water": 1000.0,  # a kilogram of body mass lost counts as a litre of sweat
    "na_mmol": NA_MG_PER_MMOL,
}


def to_metric(values, unit: str):
    """lb to kg, fl oz to ml, L to ml, sodium mmol to mg, F to C. Text and blanks become NaN, never 0."""
    v = pd.to_numeric(values, errors="coerce")
    if unit == "F":
        return (v - 32) * 5 / 9
    return v * TO_METRIC[unit]


def _band(age) -> str | None:
    return None if pd.isna(age) else ("<30" if age < 30 else ">=30")


def add_nightly(t: pd.DataFrame) -> pd.DataFrame:
    """
    The server's nightly columns, per session row. A session on night N counts toward N's 1-day window and
    N and N+1's 2-day window. Only sessions with sweat count, and sodium is only summed when every one has it,
    so a partial total can't look complete. Body mass is the person's pre-session mass.
    """
    t = t.copy()
    nights = pd.to_datetime(t["night_date"]).dt.date
    windows = ((1, "fluid_loss_pct_bw_1d", "sodium_mg_1d"), (2, "fluid_loss_pct_bw_2d", "sodium_mg_2d"))
    for i in t.index:
        for days, pct_col, na_col in windows:
            start = nights[i] - timedelta(days=days - 1)
            w = t[(t["person_id"] == t.at[i, "person_id"]) & nights.between(start, nights[i]) & t["sweat_detected"]]
            mass = t.at[i, "body_mass_kg"]
            t.at[i, pct_col] = w["fluid_loss_ml"].sum() / (mass * 1000) * 100 if len(w) and mass > 0 else np.nan
            t.at[i, na_col] = w["sodium_mg"].sum() if len(w) and w["sodium_mg"].notna().all() else np.nan
            if days == 2:
                t.at[i, "has_sweat_data"] = bool(len(w))
    return t


def _finish(t: pd.DataFrame) -> pd.DataFrame:
    """Server-style derived columns, range flags and a fixed column order. Missing stays NaN."""
    t = t.copy()
    hours = t["duration_min"] / 60
    t["sweat_rate_l_h"] = t.get("sweat_rate_l_h", t["fluid_loss_ml"] / 1000 / hours)
    t["sodium_rate_mg_h"] = t["sodium_mg"] / hours
    t["sweat_sodium_mg_l"] = to_metric(t["sweat_sodium_mmol_l"], "na_mmol")
    t["sweat_detected"] = t["fluid_loss_ml"] > 0
    t["unit_system"] = "metric"
    t["age_band"] = t["age"].map(_band)
    bmi = t["body_mass_kg"] / (t["height_cm"] / 100) ** 2
    t["bmi_band"] = bmi.map(lambda b: None if pd.isna(b) else f"{b:.0f}")
    t = add_nightly(t)
    for col, (lo, hi) in RANGES.items():
        v = pd.to_numeric(t[col], errors="coerce")
        t[f"flag_{col}"] = v.notna() & ~v.between(lo, hi)
    keep = ["person_id", "session_date", "night_date", *SESSION_COLUMNS, *SWEAT_COLUMNS, *CONTEXT_COLUMNS,
            *PERSON_COLUMNS, *FLAG_COLUMNS, *SOURCE_COLUMNS]  # fmt: skip
    return t.reindex(columns=keep)


def _stand_in(session_number: pd.Series) -> pd.Series:
    """Session 1 on day zero, session 2 the day after. A daytime session leads into that same night."""
    return session_number.map(lambda n: (DAY_ZERO + timedelta(days=int(n) - 1)).isoformat())


# Foo et al. 2025, Premier League pre-season (figshare 28498148, CC BY 4.0) -----------------------------------------

# Sheet number in the workbook -> session. Different players in each, so nobody has two sessions.
FOO_SHEETS = {2: 1, 3: 2}
# Our field -> the header as written in either session's sheet (lower case). Session 2 renamed a few.
FOO_FIELDS = {
    "pre": ["pre-training weight (kg)"],
    "post": ["post-training weight (kg)"],
    "drunk_l": ["fluid intake"],
    "sweat_l": ["sweat loss (l)", "total sweat loss (l)"],
    "rate": ["sweat rate (l/hr)"],
    "na_mmol_l": ["corrected whole body sodium concentration (mmol/l)"],
    "na_mmol": ["total sweat na+ loss (mmol)"],
    "age": ["age"],
    "height": ["height (cm)"],
}


def _sheet(path: Path, number: int) -> list[dict[str, str | None]]:
    """
    One sheet of an .xlsx through read_xlsx_rows, which only opens sheet1.
    shortcut: repacks the sheet as sheet1 in memory, swap for a sheet argument on read_xlsx_rows if it gets one.
    """
    z = zipfile.ZipFile(path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        out.writestr("xl/worksheets/sheet1.xml", z.read(f"xl/worksheets/sheet{number}.xml"))
        if "xl/sharedStrings.xml" in z.namelist():
            out.writestr("xl/sharedStrings.xml", z.read("xl/sharedStrings.xml"))
    return read_xlsx_rows(buf)


def foo_premier_league(path: Path) -> pd.DataFrame:
    """
    The study's one workbook. Sweat loss is the study's own: body mass change plus fluid drunk (no urine in
    the file). Sodium is the corrected whole-body value from arm, thigh and back patches. Duration comes from
    sweat loss over sweat rate. Weather is only given as the study's range, so it stays text.
    """
    parts = []
    for number, session in FOO_SHEETS.items():
        rows = _sheet(path, number)
        head = {(v or "").strip().lower(): k for k, v in rows[0].items()}
        col = {field: next((head[n] for n in names if n in head), None) for field, names in FOO_FIELDS.items()}
        players = [r for r in rows[1:] if (r.get("A") or "").startswith("Participant")]
        d = pd.DataFrame({f: [r.get(c) if c else None for r in players] for f, c in col.items()})
        d = d.apply(pd.to_numeric, errors="coerce")
        d["person_id"] = [f"foo_{r['A'].split()[-1]}" for r in players]
        d["session_number"] = session
        parts.append(d)
    d = pd.concat(parts, ignore_index=True)
    t = pd.DataFrame({"person_id": d["person_id"], "session_number": d["session_number"]})
    t["session_date"] = _stand_in(t["session_number"])
    t["night_date"] = t["session_date"]
    t["fluid_loss_ml"] = to_metric(d["sweat_l"], "l")
    t["sweat_rate_l_h"] = d["rate"]
    t["duration_min"] = (d["sweat_l"] / d["rate"] * 60).round(1)
    t["sodium_mg"] = to_metric(d["na_mmol"], "na_mmol")
    t["sweat_sodium_mmol_l"] = d["na_mmol_l"]
    t["fluid_intake_ml"] = to_metric(d["drunk_l"], "l")
    t["body_mass_pre_kg"] = d["pre"]
    t["body_mass_post_kg"] = d["post"]
    t["body_mass_kg"] = d["pre"]
    t["age"] = d["age"]
    t["height_cm"] = d["height"]
    t["workout_type"] = "Soccer"
    t["conditions"] = "temperate, 19-23 C, 45-67% RH (study range)"
    t["gender"] = "MALE"  # Premier League squads are men's teams. The file has no sex column.
    t["country"] = "GB"
    t["source"] = "foo_premier_league"
    t["method"] = "body_mass"
    t["sodium_method"] = "absorbent_patch"
    t["device"] = "scale + absorbent patches (arm, thigh, back)"
    t["fluid_loss_basis"] = "mass change + fluid drunk, urine not recorded"
    t["dates"] = "stand-in (session numbers only)"
    return _finish(t)


# PhysioNet QDE (Ring et al., FAU Erlangen-Nuremberg, ODC-By 1.0) ----------------------------------------------------

QDE_INTERVAL_MIN = 15  # eight 15-minute treadmill intervals, each followed by an 8-minute measuring break


def physionet_qde(path: Path) -> pd.DataFrame:
    """
    dehydration_estimation.csv: one row per person per interval (0 is before the run). Fluid loss is our own
    sum, mass before minus mass after on their precision scale. Nobody drank, but urine isn't reported, so it's
    left out of the sum and fluid_loss_basis says so. The study treats the same change as the water lost.
    There's no sodium. Duration is running time only, the breaks between intervals aren't counted.
    """
    q = pd.read_csv(path, encoding="utf-8-sig")
    weight = "weight measured using Kern DE 150K2D [kg]"
    rows = []
    for pid, g in q.groupby("id", sort=True):
        g = g.sort_values("running interval")
        w = pd.to_numeric(g[weight], errors="coerce")
        first, last = g["running interval"].iloc[0], g["running interval"].iloc[-1]
        rows.append(
            {
                "person_id": f"qde_{pid}",
                "session_number": 1,
                "body_mass_pre_kg": w.iloc[0] if first == 0 else np.nan,
                "body_mass_post_kg": w.iloc[-1],
                "duration_min": float((last - first) * QDE_INTERVAL_MIN),
                "age": pd.to_numeric(g["age [years]"], errors="coerce").dropna().head(1).squeeze(),
                "height_cm": pd.to_numeric(g["height [cm]"], errors="coerce").dropna().head(1).squeeze(),
            }
        )
    t = pd.DataFrame(rows)
    for c in ("age", "height_cm"):  # an empty squeeze() leaves a Series behind
        t[c] = pd.to_numeric(t[c], errors="coerce")
    t["session_date"] = _stand_in(t["session_number"])
    t["night_date"] = t["session_date"]
    t["fluid_loss_ml"] = to_metric(t["body_mass_pre_kg"] - t["body_mass_post_kg"], "kg_water")
    t["fluid_intake_ml"] = 0.0  # none allowed, by design
    t["body_mass_kg"] = t["body_mass_pre_kg"]
    t["sodium_mg"] = np.nan
    t["sweat_sodium_mmol_l"] = np.nan
    t["workout_type"] = "Run"
    t["conditions"] = "indoor lab, not reported"
    t["country"] = "DE"
    t["source"] = "physionet_qde"
    t["method"] = "body_mass"
    t["device"] = "precision scale (Kern DE 150K2D)"
    t["fluid_loss_basis"] = "mass change, no drinking, urine not reported"
    t["dates"] = "stand-in (single session)"
    return _finish(t)
