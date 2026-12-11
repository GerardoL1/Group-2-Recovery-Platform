# Recovery Platform (Group 2)

Most gym-goers guess when they're ready for their next workout based on how they feel. Wearables collect plenty of
data, but the apps paired with them mostly show numbers without explaining them. We built a platform that answers
two questions instead: **"Is my body ready to train today?"** and **"Which specific muscles are still fatigued?"**

It uses two scores built on three layers of sensors:

| Layer | Sensor | What it gives |
|---|---|---|
| 1 | Apple Watch | A readiness score from 0 to 100 each morning, from overnight HRV, resting heart rate and sleep, with what moved it up or down |
| 2 | EMG sensor (Muscle Sensor V3 on an Arduino Uno) | A recovery score per muscle, shown as Fatigued, Recovering or Ready on a body map |
| 3 | Nix sweat patch | Fluid and sodium lost in a workout, and how much to drink back |

Everything is compared to the user's own normal, not an average person's. Each night is compared to that person's
previous 28 nights, so a resting heart rate of 60 means something different for someone who usually sits at 50 than
for someone who usually sits at 65. The app also explains itself, so instead of just a number it shows what moved
the score up or down in plain language.

This README is written so someone new to the project can install it, run it and repeat our results.

```
Apple Watch ─> iPhone Health ─> our iPhone app, a Health export, Health Auto Export or Shortcuts ─┐
EMG sensor ─> Arduino Uno ─> USB ─> the app in Chrome or Edge (or a .zip of recordings) ──────────┼─> server ─> app
Nix patch ─> Nix export (.xlsx), or numbers typed in ─────────────────────────────────────────────┘   (iPhone + web)
```

## 1. Project structure

The project is split into a Python server that does the processing and one app that runs on iPhone and in a web
browser. The server stores all the readings and runs the processing for each layer, and the app only shows the
results.

| Folder | What it is |
|---|---|
| `server/` | The backend: Python, FastAPI and an SQLite database. Stores every reading, runs each layer's processing, and serves the app's API. Details in `server/README.md` |
| `server/app/readiness/` | Layer 1 readiness score: the trained Ridge model (`ridge_readiness.json`), the sweat adjustment and the explanation text |
| `server/app/muscle_recovery/` | Layer 2 EMG processing (filtering, contraction detection, quality checks, 8 features) and the XGBoost recovery model |
| `server/app/services/` | Data import (Apple Health, Nix files, EMG .zip), nightly processing, sweat and hydration |
| `server/ml/` | Training script for the readiness model, and the original Ridge notebook it was ported from (`ridge_notebook.ipynb`) |
| `preprocessing/` | Layer 1 pipeline (raw watch readings to one row per night), the public dataset builder, a Streamlit test platform and the sample data. Details in `preprocessing/README.md` |
| `preprocessing/sample_data/` | Sample files, including `demo/` with the four files from our demo. To protect privacy, none of them hold a real person's data |
| `mobile/` | The app: TypeScript, React Native and Expo. One codebase for iPhone and web. Details in `mobile/README.md` |
| `hardware/arduino/emg_stream/` | The Arduino sketch that streams the EMG sensor over USB |
| `docs/` | Design notes for each layer (`layer1_spec.md`, `layer2_usb_testing.md`, `layer2_xgboost.md`, `layer3_spec.md`, `layer3_sweat_score.md`) |
| `.github/workflows/ci.yml` | Runs every test and code check on each push |

## 2. Requirements

We made the system flexible about how data gets in, so none of the sensors are needed just to try it. The sample
files below stand in for all three.

### Hardware

| Device | Needed for | Required? |
|---|---|---|
| A Windows, Mac or Linux computer | Running the server and the web app | Yes |
| Apple Watch and iPhone | Real Layer 1 data | No, the sample files work without them |
| Arduino Uno, USB cable, Muscle Sensor V3, two 9 V batteries, electrode pads | Live Layer 2 muscle tests | No, recordings can be uploaded as a .zip |
| Multimeter | The sensor safety check before the first test | Only with the live sensor |
| Nix sweat patch | Real Layer 3 data | No, the sample file works, or the numbers can be typed in |
| A Mac with Xcode | Building the iPhone app | Only for the iPhone build |

### Software

| Software | Version |
|---|---|
| Python | 3.13 (what CI uses) |
| Node.js | 22.13 or newer |
| Google Chrome or Microsoft Edge | Current. Needed for the live USB sensor (Web Serial). Any browser works for the rest |
| Arduino IDE | 2.x, only to upload the sketch |
| Git | Any recent version |

The main libraries, all installed by the steps below:

- **Server:** FastAPI 0.143, Uvicorn 0.54, Pydantic 2.14, pandas 3.0, NumPy 2.5, SciPy 1.18, scikit-learn 1.10, XGBoost 3.1
- **App:** Expo SDK 57, React Native 0.86, React 19.2, TypeScript 6.0

Every Python version is pinned in `server/requirements.txt` and `preprocessing/requirements.txt`, and the app's in
`mobile/package-lock.json`, so everyone gets the same versions.

## 3. Installation and setup

The commands are for Windows Command Prompt. On Mac or Linux, use `python3` and `source .venv/bin/activate`.

```bash
git clone https://github.com/GerardoL1/Wearable-Integration-.git
cd Wearable-Integration-
```

**Server:**

```bash
cd server
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

**App:**

```bash
cd mobile
npm install
```

**EMG sensor (only for live muscle tests):**

1. Wire the Muscle Sensor V3: **SIG to A0** and **GND to GND** on the Arduino. The sensor's +Vs and -Vs go to its
   own two 9 V batteries.
2. Open `hardware\arduino\emg_stream\emg_stream.ino` in the Arduino IDE, pick **Arduino Uno** and its COM port,
   and click **Upload**. It reads A0 1,000 times a second and sends it at 230,400 baud. Close the Serial Monitor
   afterwards, since only one program can use the port.
3. Safety check: with the pads on, measure SIG to GND with a multimeter while flexing as hard as you can. It must
   stay under 5 V. If not, turn the gain knob down. Run the laptop on battery, unplugged from the wall, for every
   test.

The full steps are in `docs/layer2_usb_testing.md`.

**iPhone app (optional, needs a Mac):** see `mobile/README.md`. Everything else in this guide works in the browser.

## 4. How to run

The server and the app run side by side, so open two Command Prompt windows.

**Window 1, the server:**

```bash
cd server
.venv\Scripts\activate
uvicorn main:app --host 0.0.0.0 --port 8000
```

Check it at `http://localhost:8000/health` (shows `{"ok":true}`). `http://localhost:8000/docs` lists every endpoint.

**Window 2, the app:**

```bash
cd mobile
npx expo start --web
```

Open `http://localhost:8081`.

**Settings** (environment variables, set before starting the server):

| Variable | Default | What it does |
|---|---|---|
| `RECOVERY_DB` | `server/platform.db` | Which database file to use. Point it at a new file for a clean start |
| `READINESS_MODEL` | the trained Ridge model | Set to `placeholder` for the simple equal-weight formula instead |

### Inputs and what you get back

| Input | Where in the app | Output |
|---|---|---|
| Apple Health export (`.zip`) | Setup or Profile, Import Apple Health export | Today: the readiness score, Low / Moderate / Ready, what moved it, and the last night against your usual. Trends over 14, 28 and 90 nights |
| Nix file (`.xlsx`), or numbers typed in | Train, add sweat data | The workout with fluid and sodium lost, % of body weight, how much to drink back, and a sweat line on Today |
| EMG test, live over USB or a `.zip` of recordings | Muscles, Start a muscle test | A recovery score for that muscle, compared with its before test, and the body map |

A muscle test takes 10 seconds: rest for 2, hold for 6, then relax for 2. You do one before a workout, right after
it, and the next morning, on the quads, biceps, triceps, chest or back, on either side of the body. The tests can
stream live from the Arduino, or be uploaded later as a .zip.

## 5. Testing and reproducing our results

### Run the tests

```bash
cd server
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

```bash
cd preprocessing
python -m pytest -q
python agent_testing/run_layer1_tests.py
```

```bash
cd mobile
npx tsc --noEmit
npx expo lint
npm test
```

Code checks, from the repo root: `server\.venv\Scripts\ruff format --check .`, `server\.venv\Scripts\ruff check .`
and `server\.venv\Scripts\mypy`. GitHub Actions runs all of these on every push, under the repo's **Actions** tab.

### Repeat our demo

We made four sample files for our demo, in `preprocessing/sample_data/demo/`. To protect privacy, we didn't put
anyone's real health data on GitHub, so these files are generated instead. They follow a 21-year-old who goes to the gym often, then does a long warm run on Wednesday
10 Dec 2026.

| File | What it is |
|---|---|
| `demo-apple-health-export.zip` | 43 nights of Apple Watch data, ending the night after the run |
| `demo-nix-hard-run.xlsx` | The run: 6:10 to 7:40 pm, 1,908 ml of sweat and 1,677 mg of sodium |
| `demo-emg-before.zip` | Left quads before the run |
| `demo-emg-after.zip` | Left quads 15 minutes after the run |

1. Start the server with a fresh database (`set RECOVERY_DB=demo.db`) and the app, as in step 4.
2. On the first screen, open **Test build**, type a tester name and click **Use this tester**.
3. **Setup:** import `demo-apple-health-export.zip`, and enter a weight of **160 lb**.
4. **Muscles, Start a muscle test:** Quads, Left, Continue, then **Upload a recording instead** and pick
   `demo-emg-before.zip`. The time fills in from the zip. Save.
5. **Train:** add sweat data with `demo-nix-hard-run.xlsx`. It becomes the 6:10 to 7:40 pm run.
6. Open that workout and choose **Add muscle tests**. Upload `demo-emg-after.zip` and save.

Expected results:

- **Muscles:** left quads recovery about 80 before the run and about 49 after.
- **Train:** the run shows the fluid and sodium lost (2.6% of body weight) and how much to drink back.
- **Today** (on 11 Dec 2026): **44, Moderate**, "Your HRV is below your usual. A normal session is fine. Leave the
  hardest work for another day.", with yesterday's sweat loss taking 2 points off.

The demo files are dated for the 11 Dec 2026 demo. Run on a later date, the app still imports them, but Today counts
from the real date, so the score shown can differ.

There are also three built-in demo people (**Sam**, **Alex** and **Jordan**) under Test build, which load mock data
with the clock fixed at 1 Oct 2026.

### Rebuild the training dataset and the readiness model

Since we couldn't collect hundreds of nights of our own data in one semester, we built a training dataset of 377
people and 18,070 nights from six public research datasets, and ran every one through our own Layer 1 logic. It
can be rebuilt, but the datasets aren't in this repo. They're other people's health data, so each one has to be
downloaded from its source: PMData,
LifeSnaps, the Zenodo fatigue study, the Finnish wearable study, the UC Irvine student study and the HRV-guided
cycling study. Where to get each one, and the folder layout, is at the top of
`preprocessing/build_public_training_table.py`.

```bash
cd preprocessing
python build_public_training_table.py --data C:\path\to\readiness-data --finnish <Finnish zip> --uci <UC Irvine zip>
```

```bash
cd server
python ml/train_readiness.py --table C:\path\to\readiness-data\training_table_public.csv
```

The second command writes `ridge_readiness.json`, the same file the server uses. The training script follows the
method in our original notebook, `server/ml/ridge_notebook.ipynb`, which we kept for reference. Both scripts refuse to write inside
the repo, so no health data ends up in git.

## 6. Known issues and limitations

- Given the size of our team and the time we had, we weren't able to get as many real testers as we wanted. The
  readiness model is trained on public datasets, and the EMG model still needs more real testers, so neither can
  guarantee a certain level of accuracy on new people yet.
- **The EMG sensor.** This was our biggest hardware limitation. The Muscle Sensor V3 doesn't give a raw EMG signal,
  so we could see how hard a muscle was working but not deeper fatigue measures. A raw EMG sensor, like the MyoWare
  2.0 or BioAmp EXG Pill, would have given us much better data to work with.
- **EMG recordings must be 10 seconds.** The model only accepts the 2 s rest, 6 s hold, 2 s relax test. The hold
  length on the upload screen is a check, not a different test.
- **Explanations use template text for now.** The code was built so an LLM can be swapped in easily, but we chose not
  to connect a free LLM API, because its terms allow user data to be used for training, and we didn't want people's
  health data shared that way.
- **Built for testing, not public release.** There's no login (the tester name is trusted as typed), the Test build section and
  demo people are for testing, the server allows requests from any website, and it uses plain `http`.
- **The live sensor needs Chrome or Edge** (Web Serial). Other browsers can still upload a .zip.
- **The iPhone app needs a Mac to build.** Without one, data can still come in through a Health export, the Health
  Auto Export app (a paid feature) or Apple Shortcuts.
- **Run one server process.** Import progress lives in memory, so don't start the server with `--workers`.
- **Never commit real health data.** `.zip`, `.xlsx` and `.db` files are ignored by git, except the sample files
  in `preprocessing/sample_data/`.
