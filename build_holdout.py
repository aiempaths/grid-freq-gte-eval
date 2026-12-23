"""Build a SHA-256-locked holdout for eu_grid_freq (Continental European 50 Hz grid
frequency, 1-second resolution, Energy-Charts DE-Freiburg feed).

Label rule (domain proxy, NOT ground truth; labels_confirmed=false):
  normal: |hz - 50| <= 0.05 Hz
  event : |hz - 50| > 0.05 Hz sustained for >= 60 s  (ENTSO-E-style band, 1 sample = 1 s)
A window is labeled anomaly if it contains any sample belonging to a >= 60 s excursion.

Window: 60 samples (1 minute), step 30 (50% overlap). Split: temporal, last 30% = holdout.

Usage:
  python build_holdout.py            # reads ${VAULT_DATA_DIR}/raw/eu_grid_freq (default sibling vault)
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent
VAULT_DATA_DIR = Path(os.getenv("VAULT_DATA_DIR", str(BASE_DIR.parent / "private_audit_vault" / "data")))
VAULT_RAW = VAULT_DATA_DIR / "raw" / "eu_grid_freq"

SOURCE = "eu_grid_freq"
WINDOW = 60
STEP = 30
BAND_HZ = 0.05
MIN_RUN_S = 60
HOLDOUT_FRACTION = 0.30


def load_series() -> list[tuple[str, float]]:
    """Concatenate all snapshot files' series_tail into one deduped (timestamp, hz) series."""
    points: dict[str, float] = {}
    for path in sorted(VAULT_RAW.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        for pt in payload.get("series_tail") or []:
            ts, hz = pt.get("timestamp"), pt.get("hz")
            if ts is not None and hz is not None:
                points[str(ts)] = float(hz)
        latest = payload.get("latest") or {}
        if latest.get("timestamp") and latest.get("hz") is not None:
            points[str(latest["timestamp"])] = float(latest["hz"])
    return sorted(points.items())


def event_samples(series: list[tuple[str, float]]) -> set[str]:
    """Timestamps belonging to a sustained (|hz-50| > band) run of >= MIN_RUN_S samples."""
    event: set[str] = set()
    run = 0
    run_ts: list[str] = []
    for ts, hz in series:
        if abs(hz - 50.0) > BAND_HZ:
            run += 1
            run_ts.append(ts)
        else:
            if run >= MIN_RUN_S:
                event.update(run_ts)
            run = 0
            run_ts = []
    if run >= MIN_RUN_S:
        event.update(run_ts)
    return event


def build(args) -> int:
    series = load_series()
    if len(series) < WINDOW:
        raise SystemExit(f"series too short: {len(series)} samples")
    events = event_samples(series)
    times = [t for t, _ in series]
    values = [v for _, v in series]
    arr = np.asarray(values, dtype=float)

    windows = []
    for start in range(0, len(values) - WINDOW + 1, STEP):
        w = arr[start : start + WINDOW]
        if not np.isfinite(w).all():
            continue
        label = int(any(times[i] in events for i in range(start, start + WINDOW)))
        windows.append({
            "window_id": f"{SOURCE}:{start:06d}",
            "start_index": start,
            "end_index": start + WINDOW,
            "timestamp_start": times[start],
            "timestamp_end": times[min(len(times) - 1, start + WINDOW - 1)],
            "label": label,
            "outcome_label": "anomaly" if label else "normal",
            "sensors": {"hz": [float(x) for x in w]},
        })
    if not windows:
        raise SystemExit("no windows built")

    cut = int(len(windows) * (1.0 - HOLDOUT_FRACTION))
    train, holdout = windows[:cut], windows[cut:]
    payload = {
        "source": SOURCE,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "label_rule": {
            "type": "domain_proxy_labels_not_operator_ground_truth",
            "mode": "entso_e_band_sustained_excursion",
            "rule": json.dumps({"nominal_hz": 50.0, "band_hz": BAND_HZ, "min_run_s": MIN_RUN_S}),
            "window": WINDOW,
            "step": STEP,
            "labels_confirmed": False,
        },
        "split": {
            "mode": "locked_temporal_last_fraction_holdout",
            "holdout_fraction": HOLDOUT_FRACTION,
            "train_windows": len(train),
            "holdout_windows": len(holdout),
            "train_positives": sum(w["label"] for w in train),
            "holdout_positives": sum(w["label"] for w in holdout),
        },
        "train": train,
        "holdout": holdout,
    }
    out_dir = Path(args.output) if args.output else BASE_DIR / "holdouts"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{SOURCE}_holdout.json"
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({
        "output": str(out), "source": SOURCE, "series_samples": len(series),
        "windows": len(windows), "event_samples": len(events),
        "train_windows": len(train), "train_positives": payload["split"]["train_positives"],
        "holdout_windows": len(holdout), "holdout_positives": payload["split"]["holdout_positives"],
    }, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Build locked eu_grid_freq holdout from raw series")
    ap.add_argument("--output", default=None, help="output dir (default holdouts/)")
    return build(ap.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
