"""
Build one sweat table from the public sweat datasets, plus a coverage summary of who and what is in it.

    python build_public_sweat_table.py --data C:\\Users\\you\\Documents\\readiness-data

The --data folder holds what was downloaded as is:
    foo_figshare/foo_fluid_balance_sweat_sodium.xlsx     (figshare 28498148, saved under a shorter name)
    physionet_qde/dehydration_estimation.csv             (PhysioNet qde 1.0.0)
A dataset that isn't there is skipped. The table and summary are written to --out (default: the --data
folder). That's other people's health data, so it's refused inside the repo, like build_public_training_table.py.
The summary holds counts, percentages and means only, never rows.
"""

import argparse
import json
import sys
from pathlib import Path

import pandas as pd
import public_sweat_datasets as S

REPO = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser(description="Build the sweat table from public sweat datasets.")
parser.add_argument("--data", required=True, type=Path, help="folder with the downloaded datasets (see above)")
parser.add_argument("--out", type=Path, help="folder for the table and summary (default: --data)")
args = parser.parse_args()

out = (args.out or args.data).resolve()
if out == REPO or REPO in out.parents:
    sys.exit("Write the table outside the repo folder. It's other people's health data and mustn't go into git.")

sources = {
    "Foo Premier League": (args.data / "foo_figshare" / "foo_fluid_balance_sweat_sodium.xlsx", S.foo_premier_league),
    "PhysioNet QDE": (args.data / "physionet_qde" / "dehydration_estimation.csv", S.physionet_qde),
}
parts = []
for name, (path, read) in sources.items():
    if not path.exists():
        print(f"{name}: skipped (not found)")
        continue
    t = read(path)
    print(f"{name}: {t['person_id'].nunique()} people, {len(t)} sessions", flush=True)
    parts.append(t)
if not parts:
    sys.exit("No datasets found. Check --data.")

table = pd.concat(parts, ignore_index=True)
out.mkdir(parents=True, exist_ok=True)
table.to_csv(out / "sweat_table_public.csv", index=False)


def pct(s: pd.Series) -> float:
    return round(float(s.notna().mean() * 100), 1)


people = table.drop_duplicates("person_id")
by = table.groupby("source")
means = ["fluid_loss_ml", "sweat_rate_l_h", "fluid_loss_pct_bw_1d", "sweat_sodium_mg_l", "sodium_mg", "duration_min"]
summary = {
    "rows": len(table),
    "people": len(people),
    "people_by_source": people["source"].value_counts().to_dict(),
    "sessions_per_person_max": int(table.groupby("person_id").size().max()),
    "people_by_country": people["country"].fillna("unknown").value_counts().to_dict(),
    "conditions_by_source": by["conditions"].first().to_dict(),
    "people_by_gender": people["gender"].fillna("unknown").value_counts().to_dict(),
    "people_by_age_band": people["age_band"].fillna("unknown").value_counts().to_dict(),
    "sessions_by_method": table["method"].value_counts().to_dict(),
    "sessions_by_sodium_method": table["sodium_method"].fillna("none").value_counts().to_dict(),
    "column_coverage_pct": {c: pct(table[c]) for c in [*S.SESSION_COLUMNS, *S.SWEAT_COLUMNS, *S.CONTEXT_COLUMNS]},
    "column_coverage_pct_by_source": {
        src: {c: pct(g[c]) for c in ["fluid_loss_ml", "sodium_mg", "sweat_sodium_mg_l"]} for src, g in by
    },
    "means_by_source": by[means].mean().round(2).to_dict("index"),
    "outside_plausible_range": {c: int(table[c].sum()) for c in S.FLAG_COLUMNS},
    # Should be positive: heavier people lose more in absolute terms.
    "corr_body_mass_vs_fluid_loss": round(float(table["body_mass_kg"].corr(table["fluid_loss_ml"])), 2),
    "labels": "none: no next-morning HRV, resting HR or wellness answers in any public sweat dataset found",
    "known_gaps": [
        "one session per person, so nothing to learn across sessions yet",
        "no Nix data from other people, and no patch-based sweat rate",
        "mostly elite male soccer players, and sex isn't reported for the QDE runners",
        "only temperate or indoor conditions, no per-session air temperature or humidity",
        "no urine volumes, so neither sweat loss is fully corrected",
        "no intensity column (speed, distance), so sweat versus intensity can't be checked",
        "dates are stand-ins, so nights can't be joined to any readiness data",
    ],
}
(out / "sweat_table_public_coverage.json").write_text(json.dumps(summary, indent=2, default=str))
print(json.dumps(summary, indent=2, default=str))
print("written", out / "sweat_table_public.csv")
