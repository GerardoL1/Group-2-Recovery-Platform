# Provisional sweat score adjustment

`app.readiness.sweat.sweat_adjustment(row)` is a standalone function. Integration
into the model and explanations is left to the caller.

For a known one-day fluid loss `x`, in percent of body weight:

```text
adjustment = -min(5, 2.5 * max(0, x - 2))
```

| One-day sweat loss | Adjustment |
| --- | --- |
| 0% through 2% | 0 |
| 2.4% | -1 |
| 3% | -2.5 |
| 3.2% | -3 |
| 4% or higher | -5 |

The function returns unrounded points. A possible explanation is "Yesterday's
recorded sweat loss -3". The rule never awards points for sweating less.

`has_sweat_data` must be true and the one-day fluid loss must be known, finite,
and nonnegative. Otherwise the result is `None`. In particular, NaN stays unknown.
An explicit zero with the flag true returns `0.0`. The flag covers two days in
`daily_sweat_table()`, so it can be true while one-day fluid loss is still unknown.

## Evidence and limits

[Sawka et al., ACSM position stand, Exercise and Fluid Replacement (2007)](https://pubmed.ncbi.nlm.nih.gov/17277604/),
doi:10.1249/mss.0b013e31802ca597, recommends avoiding exercise water deficits
exceeding 2% of body weight to limit performance impairment. This motivates the
2% reference. It does not establish a readiness score conversion.

[McDermott et al., NATA position statement (2017)](https://pmc.ncbi.nlm.nih.gov/articles/PMC5634236/),
doi:10.4085/1062-6050-52.9.02, also recommends limiting exercise body-mass loss to
under 2% and tailoring fluid and sodium replacement to individual losses and
recovery time.

The input is gross workout sweat, not net water deficit. Drinking and food can
replace losses before morning. Neither source validates next-morning score
points. The 2.5-point slope and 5-point cap are provisional product choices that
keep this signal small, not measured effects on readiness.

Sodium is unused because sweat sodium alone does not reveal replacement or a
remaining deficit. The two-day total is unused because it includes the one-day
total and there is no basis here for assuming losses persist for 48 hours.
Missing one-day fluid loss is never replaced with the two-day total.

## Public-table check

The requested `C:\Users\gerar\Documents\readiness-data\sweat_table_public.csv`
was absent on the implementation machine. Its statistics are pending access to
that file. No synthetic examples are reported as public-table findings.

When available, apply the function to each CSV row without filling NaNs. Report
total rows and unique athletes, evaluable rows, unknown rows, negative adjustments
as a count and percentage of both total and evaluable rows, affected athletes,
the minimum and median negative adjustment, and the number reaching -5. Check
the Foo Premier League and PhysioNet QDE subsets separately if the table identifies
their source. These describe rule behavior, not predictive accuracy.

Keep the CSV and any row-level outputs in `Documents\readiness-data`. Only
aggregate statistics belong in the PR.

## Later fitting

`services.training_table.build()` already joins sweat with morning labels. With
paired Nix and check-in records, map `checkin_ready_to_train` to a fixed readiness
point scale as an initial target. Compare a model with no sweat adjustment against
one with the positive part of one-day loss above 2%. Account for sleep and training
load, and examine
`checkin_rehydrated` and hydration answers when assessing the association. Morning
answers used as outcomes must not become inputs to that morning's prediction.

Fit the sweat slope under a nonpositive constraint, with missingness kept
explicit. Tune the threshold or older-day and sodium terms only if data support
them. Use athlete-held-out and forward-time validation to limit person leakage
and time leakage. Evaluate calibration and prediction error on held-out check-ins.
Keep the -5 cap until validation supports a change, and version fitted weights.
