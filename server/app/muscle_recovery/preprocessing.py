#!/usr/bin/env python3
"""
emg_preprocess.py

Preprocess raw Arduino EMG recordings for the fatigue/recovery project.

Input: one CSV per recording with columns  seq, t_ms, raw_adc
       or the capture script's  sample_index, elapsed_us, adc_value
       (10-bit Arduino ADC values 0-1023, sampled at ~1000 Hz)

Pipeline (follows the EMG Collection and Preprocessing Plan):
  1. Load the recording, check sequence numbers for dropped samples,
     estimate the real sampling rate, and fill gaps (filled samples are flagged).
  2. Remove the DC offset (raw values center around 512).
  3. Band-pass 20-450 Hz, 4th-order Butterworth, zero-phase (forward-backward).
  4. Notch 60 Hz (and harmonics) only if line noise shows up in the spectrum.
  5. Flag artifacts: clipping, motion/cable spikes, flat lines, filled gaps.
  6. Find contraction windows (envelope > resting mean + 3 SD).
  7. Amplitude: 200 ms moving-RMS envelope, normalized to peak (or a given MVC).
  8. Frequency: 1 s windows of the filtered, unrectified signal ->
     median and mean frequency per window, plus the median-frequency slope.
  9. Extract features, run the data-quality checks, and save outputs.

Outputs (in --out-dir):
  <name>_processed.csv   per sample: time, raw, filtered, envelope, flags
  <name>_windows.csv     per 1 s window: median/mean frequency, usable flag
  features.csv           one row per recording (appended), with % change and
                         z-score vs. the same subject's baseline recordings
  <name>_qc.png          diagnostic plot (with --plot)

Usage:
  python emg_preprocess.py rec01.csv --subject S01 --label pre --plot
  python emg_preprocess.py data/*.csv --subject S01 --label post
  python emg_preprocess.py --demo          # synthetic recording to test the pipeline

Requires: numpy, scipy, pandas (matplotlib only for --plot)
"""

from __future__ import annotations

import argparse
import sys
import warnings as _warnings
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import signal, stats


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
@dataclass
class Config:
    fs_target: float = 1000.0
    band: tuple = (20.0, 450.0)  # band-pass edges, Hz
    filter_order: int = 4
    line_freq: float = 60.0
    line_ratio_thresh: float = 5.0  # PSD peak / neighborhood ratio that counts as line noise
    notch_q: float = 10.0  # ~6 Hz wide; narrower notches leave residual hum
    max_fill_gap: int = 20  # warn if any gap is longer than this (samples)
    adc_min: int = 0
    adc_max: int = 1023
    motion_band: tuple = (1.0, 15.0)  # cable/motion artifacts live below the EMG band
    motion_z: float = 8.0  # robust z-score threshold for motion
    motion_min_counts: float = 60.0  # ...and absolute size in ADC counts (tune on real data)
    flat_window_s: float = 0.1
    flat_std_counts: float = 0.3  # rolling std below this = flat line / loose electrode
    artifact_pad_s: float = 0.05  # widen each artifact flag by this much
    rms_window_s: float = 0.2
    onset_sd: float = 3.0  # contraction = envelope > rest mean + 3 SD
    min_contraction_s: float = 0.5
    merge_gap_s: float = 0.2
    rest_seconds: float | None = None  # use first N s as rest; default = quietest 1 s
    spec_window_s: float = 1.0
    min_slope_windows: int = 3
    qc_line_ratio_max: float = 10.0  # QC fails if the 60 Hz peak is still this tall after filtering
    qc_snr_min: float = 5.0
    qc_rest_rms_max: float = 10.0  # ADC counts; tune once the sensor is characterized
    qc_low_band_frac_min: float = 0.5  # share of 20-450 Hz power that falls in 20-150 Hz
    qc_artifact_frac_max: float = 0.05
    qc_fs_tol: float = 0.02
    timing_tol: float = 0.2  # a sample is irregular if >20% off the period
    qc_irregular_frac_max: float = 0.01  # QC fails if more than 1% of samples are irregular


FEATURES = ["rms", "mav", "peak_rms", "mdf_hz", "mnf_hz", "mdf_slope_hz_per_s", "wl_per_s", "zc_per_s"]


# --------------------------------------------------------------------------- #
# 1. Load and check the recording
# --------------------------------------------------------------------------- #
# Column names accepted for each field. The capture script (save_emg_10s.py)
# writes sample_index, elapsed_us, adc_value; the plan's format is seq, t_ms, raw_adc.
COLUMN_ALIASES = {
    "seq": ("seq", "sample_index", "index"),
    "t_us": ("elapsed_us", "t_us"),
    "t_ms": ("t_ms", "elapsed_ms"),
    "raw_adc": ("raw_adc", "adc_value", "value", "emg"),
}


def load_recording(path, cfg: Config, fs_override=None) -> dict:
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    rename = {}
    for field, names in COLUMN_ALIASES.items():
        hit = next((n for n in names if n in df.columns), None)
        if hit:
            rename[hit] = field
    df = df.rename(columns=rename)
    has_us = "t_us" in df.columns
    if has_us:
        df["t_ms"] = df["t_us"] / 1000.0
    missing = {"seq", "t_ms", "raw_adc"} - set(df.columns)
    if missing:
        raise ValueError(
            f"missing columns {sorted(missing)} (expected seq, t_ms, raw_adc or sample_index, elapsed_us, adc_value)"
        )
    df = df.dropna(subset=["seq", "t_ms", "raw_adc"])
    if len(df) < 2 * cfg.fs_target:
        raise ValueError(f"only {len(df)} samples; need at least ~2 s of data")

    seq = df["seq"].to_numpy(np.int64)
    t_ms = df["t_ms"].to_numpy(float)
    raw = df["raw_adc"].to_numpy(float)
    warns = []

    # Unwrap a 16-bit sequence counter if the Arduino uses one (65535 -> 0).
    d = np.diff(seq)
    if np.any(d < -30000):
        seq = seq + np.concatenate([[0], np.cumsum(np.where(d < -30000, 65536, 0))])
        warns.append("sequence counter wrapped; unwrapped as 16-bit")

    # Sort, and drop duplicate packets (can happen over Bluetooth).
    n_in = len(seq)
    seq_u, idx = np.unique(seq, return_index=True)
    n_dup = n_in - len(seq_u)
    t_ms, raw = t_ms[idx], raw[idx]
    if n_dup:
        warns.append(f"{n_dup} duplicate/out-of-order packets removed")

    gaps = np.diff(seq_u) - 1
    n_dropped = int(gaps.sum())
    n_gaps = int((gaps > 0).sum())
    max_gap = int(gaps.max()) if len(gaps) else 0
    if n_dropped:
        warns.append(f"{n_dropped} dropped samples in {n_gaps} gap(s), longest {max_gap}")
    if max_gap > cfg.max_fill_gap:
        warns.append(f"gap of {max_gap} samples was interpolated; those samples are flagged and excluded from features")

    # Real sampling rate = samples elapsed / time elapsed (counts dropped samples too).
    span_s = (t_ms[-1] - t_ms[0]) / 1000.0
    fs_est = (seq_u[-1] - seq_u[0]) / span_s if span_s > 0 else np.nan
    if fs_override:
        fs = float(fs_override)
    elif np.isfinite(fs_est) and abs(fs_est - cfg.fs_target) / cfg.fs_target <= 0.005:
        fs = cfg.fs_target
    elif np.isfinite(fs_est):
        fs = float(fs_est)
        warns.append(f"sampling rate is {fs_est:.1f} Hz, not {cfg.fs_target:.0f} Hz; using the measured rate")
    else:
        fs = cfg.fs_target
        warns.append("could not estimate sampling rate from t_ms; assuming target")

    # Sample-spacing check. Needs microsecond timestamps (ms timestamps can't
    # resolve jitter at 1000 Hz). Uneven spacing distorts the frequency features.
    jitter_us, irregular_frac = np.nan, np.nan
    if has_us:
        consecutive = np.diff(seq_u) == 1
        dt_us = np.diff(t_ms)[consecutive] * 1000.0
        if len(dt_us):
            period = 1e6 / fs
            jitter_us = float(np.std(dt_us))
            irregular_frac = float(np.mean(np.abs(dt_us - period) > cfg.timing_tol * period))
            if irregular_frac > cfg.qc_irregular_frac_max:
                warns.append(
                    f"{100 * irregular_frac:.1f}% of samples are more than "
                    f"{100 * cfg.timing_tol:.0f}% off the {period:.0f} us period "
                    f"(jitter SD {jitter_us:.0f} us); the serial link may be "
                    f"falling behind"
                )

    # Put samples on a regular grid; fill missing ones by linear interpolation.
    full = np.arange(seq_u[0], seq_u[-1] + 1)
    raw_full = np.interp(full, seq_u, raw)
    filled = ~np.isin(full, seq_u)

    return dict(
        seq=full,
        raw=raw_full,
        filled=filled,
        t=(full - full[0]) / fs,
        fs=fs,
        fs_est=fs_est,
        n_dropped=n_dropped,
        n_gaps=n_gaps,
        max_gap=max_gap,
        n_duplicates=n_dup,
        warnings=warns,
        jitter_us=jitter_us,
        irregular_frac=irregular_frac,
    )


# --------------------------------------------------------------------------- #
# 2-4. Filtering
# --------------------------------------------------------------------------- #
def bandpass(x, fs, cfg: Config):
    hi = min(cfg.band[1], 0.95 * fs / 2)
    sos = signal.butter(cfg.filter_order, [cfg.band[0], hi], btype="bandpass", fs=fs, output="sos")
    return signal.sosfiltfilt(sos, x)  # forward-backward: no time shift


def line_noise_ratio(x, fs, f0):
    """Height of the PSD at f0 relative to the nearby spectrum (1 = no spike)."""
    f, p = signal.welch(x, fs=fs, nperseg=int(min(len(x), 2 * fs)))
    peak = np.abs(f - f0) <= 1.0
    near = (np.abs(f - f0) >= 3.0) & (np.abs(f - f0) <= 10.0)
    if not peak.any() or not near.any():
        return np.nan
    return float(p[peak].max() / (np.median(p[near]) + 1e-12))


def line_noise_ratio_any(x, fs, f0):
    """Line noise hides under contraction power, so check the whole recording AND
    its quietest quarter (concatenated 1 s chunks), and report the worse one."""
    n = int(fs)
    chunks = [x[i : i + n] for i in range(0, len(x) - n + 1, n)]
    whole = line_noise_ratio(x, fs, f0)
    if len(chunks) < 4:
        return whole
    rms = np.array([np.sqrt(np.mean(c**2)) for c in chunks])
    quiet = np.concatenate([chunks[i] for i in np.argsort(rms)[: max(2, len(chunks) // 4)]])
    return float(np.nanmax([whole, line_noise_ratio(quiet, fs, f0)]))


def apply_notch(x, fs, cfg: Config, mode="auto"):
    """Notch 60 Hz and harmonics. mode: auto (only if a spike is present), on, off."""
    if mode == "off":
        return x, []
    notched = []
    for k in (1, 2, 3):
        f0 = k * cfg.line_freq
        if f0 >= min(cfg.band[1], 0.95 * fs / 2):
            break
        r = line_noise_ratio_any(x, fs, f0)
        if (mode == "on" and k == 1) or (np.isfinite(r) and r > cfg.line_ratio_thresh):
            b, a = signal.iirnotch(f0, cfg.notch_q, fs=fs)
            x = signal.filtfilt(b, a, x)
            notched.append(f0)
    return x, notched


# --------------------------------------------------------------------------- #
# 5. Artifact flags
# --------------------------------------------------------------------------- #
def dilate(mask, n):
    if n <= 0 or not mask.any():
        return mask
    return np.convolve(mask.astype(float), np.ones(2 * n + 1), mode="same") > 0


def flag_artifacts(raw, filled, fs, cfg: Config) -> dict:
    pad = int(round(cfg.artifact_pad_s * fs))

    clip = (raw <= cfg.adc_min) | (raw >= cfg.adc_max)

    # Motion / cable tugs: large swings in the 1-15 Hz band, where real EMG has little power.
    sos = signal.butter(2, cfg.motion_band, btype="bandpass", fs=fs, output="sos")
    lf = signal.sosfiltfilt(sos, raw - raw.mean())
    sigma = 1.4826 * np.median(np.abs(lf - np.median(lf))) + 1e-9
    motion = (np.abs(lf) > cfg.motion_z * sigma) & (np.abs(lf) > cfg.motion_min_counts)

    # Flat line: the raw value barely changes for a while (loose electrode).
    w = max(3, int(round(cfg.flat_window_s * fs)))
    roll_std = pd.Series(raw).rolling(w, center=True, min_periods=w).std().to_numpy()
    flat = np.nan_to_num(roll_std, nan=np.inf) < cfg.flat_std_counts

    clip, motion, flat = dilate(clip, pad), dilate(motion, pad), dilate(flat, pad)
    return dict(clip=clip, motion=motion, flat=flat, filled=filled, artifact=clip | motion | flat | filled)


# --------------------------------------------------------------------------- #
# 6-7. Envelope and contraction windows
# --------------------------------------------------------------------------- #
def moving_rms(x, n):
    return np.sqrt(np.convolve(x**2, np.ones(n) / n, mode="same"))


def mask_to_segments(mask):
    m = np.concatenate([[0], mask.astype(np.int8), [0]])
    d = np.diff(m)
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))  # [start, end)


def segments_to_mask(segs, n):
    mask = np.zeros(n, bool)
    for s, e in segs:
        mask[s:e] = True
    return mask


def rest_window(env, artifact, fs, cfg: Config):
    """Return (start, end) of the resting segment used for the baseline threshold."""
    n = len(env)
    if cfg.rest_seconds:
        return 0, min(n, int(cfg.rest_seconds * fs))
    win = int(fs)  # quietest clean 1 s window
    edge = int(0.25 * fs)  # skip filter edge effects
    best = None
    for s in range(edge, n - win - edge + 1, max(1, win // 4)):
        if artifact[s : s + win].mean() > 0.1:
            continue
        mu = env[s : s + win].mean()
        if best is None or mu < best[0]:
            best = (mu, s)
    if best is None:
        return 0, n
    return best[1], best[1] + win


def find_contractions(env, thr, fs, cfg: Config):
    segs = mask_to_segments(env > thr)
    merged: list[tuple[int, int]] = []
    for s, e in segs:
        if merged and s - merged[-1][1] <= int(cfg.merge_gap_s * fs):
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return [(s, e) for s, e in merged if e - s >= int(cfg.min_contraction_s * fs)]


# --------------------------------------------------------------------------- #
# 8. Frequency analysis
# --------------------------------------------------------------------------- #
def median_mean_freq(f, p):
    total = p.sum()
    if total <= 0:
        return np.nan, np.nan
    mdf = float(np.interp(total / 2, np.cumsum(p), f))
    mnf = float((f * p).sum() / total)
    return mdf, mnf


def spectral_windows(x, fs, segs, artifact, cfg: Config):
    """1 s windows of the filtered (unrectified) signal, laid out inside each
    contraction. If there are no contractions, cover the whole recording."""
    n = int(round(cfg.spec_window_s * fs))
    lo, hi = cfg.band[0], min(cfg.band[1], 0.95 * fs / 2)
    regions = segs if segs else [(0, len(x))]
    rows, psd_sum, f_ref = [], None, None
    for cid, (s0, e0) in enumerate(regions):
        for s in range(s0, e0 - n + 1, n):
            seg = x[s : s + n]
            f, p = signal.welch(seg, fs=fs, nperseg=min(n, int(fs / 2)))
            band = (f >= lo) & (f <= hi)
            mdf, mnf = median_mean_freq(f[band], p[band])
            art = float(artifact[s : s + n].mean())
            usable = art < 0.1
            if usable:
                psd_sum = p if psd_sum is None else psd_sum + p
                f_ref = f
            rows.append(
                dict(
                    contraction_id=cid if segs else -1,
                    t_start_s=s / fs,
                    t_mid_s=(s + n / 2) / fs,
                    mdf_hz=mdf,
                    mnf_hz=mnf,
                    artifact_frac=art,
                    usable=usable,
                )
            )
    return pd.DataFrame(rows), f_ref, psd_sum


def mdf_slope(win: pd.DataFrame, cfg: Config):
    """Median-frequency slope over the longest sustained hold."""
    if win.empty:
        return np.nan, np.nan, 0
    use = win[win.usable & (win.contraction_id >= 0)]
    if use.empty:
        return np.nan, np.nan, 0
    longest = use.groupby("contraction_id").size().idxmax()
    w = use[use.contraction_id == longest]
    if len(w) < cfg.min_slope_windows:
        return np.nan, np.nan, len(w)
    fit = stats.linregress(w.t_mid_s, w.mdf_hz)
    start_mdf = fit.intercept + fit.slope * w.t_mid_s.iloc[0]
    pct = 100 * fit.slope / start_mdf if start_mdf else np.nan
    return float(fit.slope), float(pct), len(w)


# --------------------------------------------------------------------------- #
# Baseline comparison (percent change and z-score vs. the subject's baseline)
# --------------------------------------------------------------------------- #
def compare_to_baseline(row: dict, history: pd.DataFrame, baseline_label: str) -> dict:
    out: dict[str, float] = {}
    if history is None or history.empty or not row.get("subject"):
        return out
    if row.get("label") == baseline_label or "label" not in history:
        return out
    base = history[
        (history["subject"].astype(str) == str(row["subject"])) & (history["label"].astype(str) == baseline_label)
    ]
    if "qc_pass" in base:
        passed = base[base["qc_pass"].astype(str).str.lower() == "true"]
        base = passed if len(passed) else base
    if base.empty:
        return out
    out["baseline_n"] = len(base)
    for feat in FEATURES:
        vals = pd.to_numeric(base.get(feat), errors="coerce").dropna()
        v = row.get(feat, np.nan)
        if vals.empty or not np.isfinite(v):
            continue
        mu = vals.mean()
        out[f"{feat}_pct"] = 100 * (v - mu) / abs(mu) if mu else np.nan
        sd = vals.std(ddof=1) if len(vals) >= 2 else np.nan
        out[f"{feat}_z"] = (v - mu) / sd if np.isfinite(sd) and sd > 0 else np.nan
    return out


# --------------------------------------------------------------------------- #
# Full pipeline for one recording
# --------------------------------------------------------------------------- #
def process_recording(path, cfg: Config, args) -> tuple[dict, dict]:
    name = Path(path).stem
    rec = load_recording(path, cfg, args.fs)
    fs, raw, t = rec["fs"], rec["raw"], rec["t"]
    warns = list(rec["warnings"])

    # 2. DC offset   3. band-pass   4. notch (only if needed)
    x = raw - raw.mean()
    x_bp = bandpass(x, fs, cfg)
    line_before = line_noise_ratio_any(x_bp, fs, cfg.line_freq)
    xf, notched = apply_notch(x_bp, fs, cfg, args.notch)
    line_after = line_noise_ratio_any(xf, fs, cfg.line_freq)

    # 5. Artifacts
    flags = flag_artifacts(raw, rec["filled"], fs, cfg)
    artifact = flags["artifact"]

    # 7. Envelope (200 ms moving RMS)   6. Contraction windows
    env = moving_rms(xf, max(1, int(round(cfg.rms_window_s * fs))))
    r0, r1 = rest_window(env, artifact, fs, cfg)
    rest_clean = ~artifact[r0:r1]
    rest_env = env[r0:r1][rest_clean] if rest_clean.any() else env[r0:r1]
    thr = rest_env.mean() + cfg.onset_sd * rest_env.std()
    segs = find_contractions(env, thr, fs, cfg)
    in_c = segments_to_mask(segs, len(xf))
    if not segs:
        warns.append("no contractions detected; features use the whole clean recording")

    rest_x = xf[r0:r1][rest_clean] if rest_clean.any() else xf[r0:r1]
    rest_rms = float(np.sqrt(np.mean(rest_x**2)))

    # 8. Frequency windows
    win, f_psd, psd = spectral_windows(xf, fs, segs, artifact, cfg)
    slope, slope_pct, n_slope = mdf_slope(win, cfg)
    usable_win = win[win.usable] if not win.empty else win

    # 9. Features (contraction samples only, artifacts excluded)
    clean = (in_c if segs else np.ones(len(xf), bool)) & ~artifact
    if clean.sum() < fs * 0.5:
        warns.append("less than 0.5 s of clean signal; features are unreliable")
    xc = xf[clean] if clean.any() else np.array([np.nan])
    dur = max(clean.sum() / fs, 1e-9)
    pair = clean[:-1] & clean[1:]
    dx = np.abs(np.diff(xf))
    zc = (xf[:-1] * xf[1:] < 0) & (dx >= rest_rms) & pair  # ignore tiny noise crossings
    peak_rms = float(env[clean].max()) if clean.any() else np.nan
    norm_ref = args.mvc_rms or peak_rms
    rms = float(np.sqrt(np.nanmean(xc**2)))

    low_frac = np.nan
    if psd is not None:
        band_all = (f_psd >= cfg.band[0]) & (f_psd <= min(cfg.band[1], 0.95 * fs / 2))
        band_low = (f_psd >= cfg.band[0]) & (f_psd <= 150)
        low_frac = float(psd[band_low].sum() / psd[band_all].sum())

    feats = dict(
        rms=rms,
        mav=float(np.nanmean(np.abs(xc))),
        peak_rms=peak_rms,
        mdf_hz=float(usable_win.mdf_hz.mean()) if len(usable_win) else np.nan,
        mnf_hz=float(usable_win.mnf_hz.mean()) if len(usable_win) else np.nan,
        mdf_slope_hz_per_s=slope,
        mdf_slope_pct_per_s=slope_pct,
        wl_per_s=float(dx[pair].sum() / dur),
        zc_per_s=float(zc.sum() / dur),
    )

    # Data-quality checks
    snr = rms / rest_rms if rest_rms > 0 else np.inf
    art_frac = float(artifact.mean())
    qc = {
        "no_dropped_samples": rec["n_dropped"] == 0,
        "sampling_rate_ok": bool(
            np.isfinite(rec["fs_est"]) and abs(rec["fs_est"] - cfg.fs_target) / cfg.fs_target <= cfg.qc_fs_tol
        ),
        "timing_regular": bool(
            not np.isfinite(rec["irregular_frac"]) or rec["irregular_frac"] <= cfg.qc_irregular_frac_max
        ),
        "rest_quiet": rest_rms <= cfg.qc_rest_rms_max,
        "contraction_snr_ok": bool(segs) and snr >= cfg.qc_snr_min,
        "power_mostly_20_150hz": bool(np.isfinite(low_frac) and low_frac >= cfg.qc_low_band_frac_min),
        "no_60hz_spike": bool(np.isfinite(line_after) and line_after < cfg.qc_line_ratio_max),
        "artifacts_low": art_frac <= cfg.qc_artifact_frac_max,
    }
    failed = [k for k, ok in qc.items() if not ok]

    row = dict(
        file=Path(path).name,
        subject=args.subject or "",
        label=args.label or "",
        processed_at=datetime.now().isoformat(timespec="seconds"),
        fs_hz=fs,
        fs_measured_hz=rec["fs_est"],
        duration_s=len(xf) / fs,
        dropped_samples=rec["n_dropped"],
        timing_jitter_us=rec["jitter_us"],
        irregular_sample_pct=100 * rec["irregular_frac"],
        n_contractions=len(segs),
        contraction_s=float(in_c.sum() / fs),
        artifact_pct=100 * art_frac,
        notch_hz=";".join(f"{f:g}" for f in notched),
        line_ratio_before=line_before,
        line_ratio_after=line_after,
        rest_rms=rest_rms,
        contraction_threshold=float(thr),
        snr=float(snr),
        power_20_150_frac=low_frac,
        slope_windows=n_slope,
        **feats,
        qc_pass=not failed,
        qc_failed=";".join(failed),
    )

    # Save per-sample and per-window outputs
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        dict(
            t_s=t,
            seq=rec["seq"],
            raw_adc=raw,
            filtered=xf,
            envelope_rms=env,
            envelope_norm=env / norm_ref if norm_ref else np.nan,
            in_contraction=in_c,
            artifact=artifact,
            clip=flags["clip"],
            motion=flags["motion"],
            flat=flags["flat"],
            filled=flags["filled"],
        )
    ).to_csv(out / f"{name}_processed.csv", index=False, float_format="%.4f")
    win.to_csv(out / f"{name}_windows.csv", index=False, float_format="%.4f")

    detail = dict(
        name=name,
        t=t,
        raw=raw,
        xf=xf,
        env=env,
        thr=thr,
        segs=segs,
        artifact=artifact,
        win=win,
        f_psd=f_psd,
        psd=psd,
        fs=fs,
        rest=(r0, r1),
        warnings=warns,
        rec=rec,
        notched=notched,
    )
    return row, detail


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #
def print_report(row, detail, comp):
    rec = detail["rec"]
    print(f"\n=== {row['file']} ===")
    print(
        f"  {len(detail['xf']):,} samples | {row['duration_s']:.1f} s | "
        f"fs {row['fs_hz']:.1f} Hz (measured {row['fs_measured_hz']:.1f}) | "
        f"dropped {rec['n_dropped']} in {rec['n_gaps']} gap(s)"
    )
    if np.isfinite(rec["jitter_us"]):
        print(
            f"  timing: jitter SD {rec['jitter_us']:.0f} us | {100 * rec['irregular_frac']:.2f}% of samples off-period"
        )
    notch = f"{row['notch_hz']} Hz" if row["notch_hz"] else "not needed"
    print(f"  notch: {notch} | 60 Hz ratio {row['line_ratio_before']:.1f} -> {row['line_ratio_after']:.1f}")
    print(
        f"  contractions: {row['n_contractions']} ({row['contraction_s']:.1f} s) | "
        f"artifacts {row['artifact_pct']:.1f}% | rest RMS {row['rest_rms']:.2f} | "
        f"SNR {row['snr']:.1f}x"
    )
    print(
        f"  RMS {row['rms']:.1f} | MAV {row['mav']:.1f} | peak RMS {row['peak_rms']:.1f} | "
        f"WL {row['wl_per_s']:.0f}/s | ZC {row['zc_per_s']:.0f}/s"
    )
    print(
        f"  MDF {row['mdf_hz']:.1f} Hz | MNF {row['mnf_hz']:.1f} Hz | MDF slope "
        f"{row['mdf_slope_hz_per_s']:.2f} Hz/s ({row['mdf_slope_pct_per_s']:.2f} %/s, "
        f"{row['slope_windows']} windows)"
    )
    print(f"  QC: {'PASS' if row['qc_pass'] else 'FAIL -> ' + row['qc_failed']}")
    for w in detail["warnings"]:
        print(f"  ! {w}")
    if comp:
        parts = []
        for f in FEATURES:
            if f"{f}_pct" in comp and np.isfinite(comp[f"{f}_pct"]):
                z = comp.get(f"{f}_z", np.nan)
                parts.append(f"{f} {comp[f'{f}_pct']:+.1f}%" + (f" (z {z:+.2f})" if np.isfinite(z) else ""))
        print(f"  vs baseline (n={comp['baseline_n']}): " + ", ".join(parts))


def save_plot(detail, out_dir):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    t, fs = detail["t"], detail["fs"]
    fig, ax = plt.subplots(4, 1, figsize=(12, 11))
    ax[0].plot(t, detail["raw"], lw=0.5, color="0.4")
    ax[0].set_title("Raw ADC")
    ax[0].set_ylabel("counts")

    ax[1].plot(t, detail["xf"], lw=0.4, color="tab:blue", label="filtered")
    ax[1].plot(t, detail["env"], lw=1.2, color="tab:orange", label="200 ms RMS")
    ax[1].axhline(detail["thr"], ls="--", color="k", lw=0.8, label="onset threshold")
    for s, e in detail["segs"]:
        ax[1].axvspan(s / fs, e / fs, color="tab:green", alpha=0.12)
    for s, e in mask_to_segments(detail["artifact"]):
        ax[1].axvspan(s / fs, e / fs, color="tab:red", alpha=0.25)
    r0, r1 = detail["rest"]
    ax[1].axvspan(r0 / fs, r1 / fs, color="tab:purple", alpha=0.12)
    ax[1].set_title("Filtered EMG (green = contraction, red = artifact, purple = rest window)")
    ax[1].legend(loc="upper right", fontsize=8)

    if detail["psd"] is not None:
        ax[2].semilogy(detail["f_psd"], detail["psd"])
        ax[2].axvspan(20, 150, color="tab:green", alpha=0.1)
        ax[2].axvline(60, ls=":", color="r")
    ax[2].set_title("Power spectrum of usable windows")
    ax[2].set_xlabel("Hz")

    win = detail["win"]
    if not win.empty:
        u = win[win.usable]
        ax[3].plot(u.t_mid_s, u.mdf_hz, "o-", label="median freq")
        ax[3].plot(u.t_mid_s, u.mnf_hz, "s--", alpha=0.6, label="mean freq")
        ax[3].legend(fontsize=8)
    ax[3].set_title("Frequency per 1 s window")
    ax[3].set_xlabel("time (s)")
    ax[3].set_ylabel("Hz")

    fig.tight_layout()
    path = Path(out_dir) / f"{detail['name']}_qc.png"
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------- #
# Synthetic recording for testing the pipeline (never use it to evaluate the model)
# --------------------------------------------------------------------------- #
def make_demo_recording(path, fs=1000, seed=0):
    rng = np.random.default_rng(seed)
    parts = [rng.normal(0, 2.0, 3 * fs)]  # 3 s rest
    chunk, n_chunks = fs // 2, 40  # 20 s fixed-load hold
    for k in range(n_chunks):
        frac = k / (n_chunks - 1)
        hi = 250 - 110 * frac  # spectrum shifts lower -> MDF falls
        amp = 70 * (1 + 0.5 * frac)  # amplitude rises at the same load
        sos = signal.butter(4, [20, hi], btype="bandpass", fs=fs, output="sos")
        w = signal.sosfilt(sos, rng.normal(0, 1, chunk + 200))[200:]
        parts.append(w / w.std() * amp)
    parts.append(rng.normal(0, 2.0, 3 * fs))  # 3 s rest
    x = np.concatenate(parts)
    n = len(x)
    t = np.arange(n) / fs
    x += 3 * np.sin(2 * np.pi * 60 * t)  # power-line hum
    x += 10 * np.sin(2 * np.pi * 0.2 * t)  # baseline drift
    s, L = int(24.5 * fs), int(0.2 * fs)  # cable tug during rest
    x[s : s + L] += 150 * np.sin(np.pi * np.arange(L) / L)
    raw = np.clip(np.round(512 + x), 0, 1023).astype(int)
    keep = np.ones(n, bool)
    keep[10_000:10_005] = False  # 5 dropped packets
    pd.DataFrame(dict(seq=np.arange(n)[keep], t_ms=np.round(t * 1000).astype(int)[keep], raw_adc=raw[keep])).to_csv(
        path, index=False
    )
    return path


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv=None):
    p = argparse.ArgumentParser(description="Preprocess raw Arduino EMG recordings.")
    p.add_argument("inputs", nargs="*", help="CSV files with columns seq, t_ms, raw_adc")
    p.add_argument("--out-dir", default="processed", help="output folder (default: processed)")
    p.add_argument("--subject", default="", help="subject ID, e.g. S01")
    p.add_argument("--label", default="", help="session label, e.g. pre, post, day1")
    p.add_argument(
        "--baseline-label", default="pre", help="label of the baseline recordings to compare against (default: pre)"
    )
    p.add_argument("--fs", type=float, help="force a sampling rate instead of measuring it")
    p.add_argument("--rest-seconds", type=float, help="use the first N seconds as rest (default: quietest 1 s)")
    p.add_argument(
        "--notch",
        choices=["auto", "on", "off"],
        default="auto",
        help="60 Hz notch: auto applies it only if a spike is present",
    )
    p.add_argument("--mvc-rms", type=float, help="RMS of a max contraction to normalize the envelope (default: peak)")
    p.add_argument("--plot", action="store_true", help="save a diagnostic plot per recording")
    p.add_argument("--demo", action="store_true", help="generate and process a synthetic recording")
    args = p.parse_args(argv)

    cfg = Config(rest_seconds=args.rest_seconds)
    inputs = list(args.inputs)
    if args.demo:
        Path(args.out_dir).mkdir(parents=True, exist_ok=True)
        inputs.append(str(make_demo_recording(Path(args.out_dir) / "demo_recording.csv")))
        args.subject = args.subject or "DEMO"
        args.label = args.label or "demo"
    if not inputs:
        p.error("give one or more CSV files, or use --demo")

    feat_path = Path(args.out_dir) / "features.csv"
    history = pd.read_csv(feat_path) if feat_path.exists() else pd.DataFrame()
    n_ok = 0
    for path in inputs:
        try:
            with _warnings.catch_warnings():
                _warnings.simplefilter("ignore", RuntimeWarning)
                row, detail = process_recording(path, cfg, args)
        except Exception as e:  # keep going through a batch
            print(f"\n=== {Path(path).name} ===\n  ERROR: {e}", file=sys.stderr)
            continue
        comp = compare_to_baseline(row, history, args.baseline_label)
        row.update(comp)
        print_report(row, detail, comp)
        if args.plot:
            print(f"  plot: {save_plot(detail, args.out_dir)}")
        history = pd.concat([history, pd.DataFrame([row])], ignore_index=True)
        n_ok += 1

    if n_ok:
        history.to_csv(feat_path, index=False, float_format="%.5g")
        print(f"\nSaved {n_ok} recording(s). Features: {feat_path}")
    return 0 if n_ok else 1


if __name__ == "__main__":
    sys.exit(main())
