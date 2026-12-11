# Experimental Layer 2 XGBoost integration

## Run (Windows PowerShell)
From repository root:
```
cd server
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.in
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```
Use requirements.in if the original branch's future-version lock cannot resolve. The lock files have additions, not a full pip-compile regeneration. Tested with Python 3.13, XGBoost 3.1.3, SciPy 1.17.0. Existing preprocessing editable package is installed by requirements.in.

In a second terminal, from mobile/, run npm ci. Keep existing backend URL and USB source configuration (see original README). Only after verifying that the hardware provides **unrectified raw EMG**, run `npx expo start --web`. The app always records the raw test now, so there's no switch to set. USB capture is browser-only as in the original branch; no new Bluetooth support. Don't use the V3 envelope output with this test. Follow existing electrical isolation instructions. Raw protocol: 2 s rest, 6 s standardized contraction, 2 s rest, 1000 Hz. Link before test to workout before after/morning uploads. Results show an experimental score; legacy percentage is null in raw mode. The UI remains quads-only. No hardware or browser build was tested here.

## Training
The included model is already trained; no dataset needed to run it. To reproduce, extract the supplied recovery_mock_dataset ZIP separately, install scikit-learn (`python -m pip install scikit-learn`), then from server/ run:
```
$env:PYTHONPATH="."
python ml/train_xgboost.py C:\path\to\recovery_mock_dataset
```
Training uses the supplied preprocessing script with 2-second rest and 1-ms artifact padding (original 50 ms rejected every synthetic recording under the initial gate). Experimental gate: 9.5–10.5 s, 980–1020 Hz, <=25% flagged artifacts, <=20 missing samples, >=2 s contraction, SNR >=2.5, finite MDF and RMS. These are demo thresholds, not validated quality criteria. Full QC flags retained. 69 recordings accepted, 33 pass all QC checks under modified padding, 30 phase medians with matched baselines, six participants. 29 of 30 labels synthetic. Features: eight supplied EMG features plus eight absolute changes from same session/muscle pre-workout median. No survey inputs, phase labels, or participant identifiers in model. Missing slopes use XGBoost missing values. Live scoring uses one trial rather than median of three; this is a distribution mismatch. Model predicts subjective 1–10 recovery rating, multiplied by 10 (10–100). Leave-one-participant-out MAE 1.012, RMSE 1.371; training-fold mean baseline MAE 1.455. Quality thresholds chosen after seeing fixture data; metrics are not independent validation. Do not use for exercise clearance or injury prevention. No clinical validation.

## API
Existing POST /api/v1/users/{user_id}/muscle-tests accepts optional signal_mode=raw_emg. Same user, setup and linked workout baseline required; raw and envelope cannot mix. Response includes recovery_score and recovery_note. Results persist in existing stats JSON, no migration needed. The app always sends raw_emg now. Envelope uploads still work for older tests. GET returns saved scores. Raw features are internal stored diagnostics. Existing UI summary uses experimental label. OpenAPI regenerated; TS schema updated manually, regenerate via npm run api-types when dependencies available.

## Tests
From server: python -m pytest -q tests/test_muscle_tests.py tests/test_openapi.py (27 passed here, including raw upload, baseline match and reload). Full suite and native/mobile builds not verified. No GitHub push performed. Review changes before merging.
