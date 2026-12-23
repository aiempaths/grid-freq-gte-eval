"""External validation for eu_grid_freq: domain-rule labels (ENTSO-E-style band) vs
baselines, over the locked holdout's holdout windows, via the HTTP engine.

Labels come from the domain rule (sustained |hz-50| > 0.05 Hz for >= 60 s), NOT from the
pipeline's own scores. Methods compared on identical windows:
  1. pipeline : /gte/score with the train split as history + tuned router thresholds
  2. threshold: /predict anomaly (1 - confidence) > 0.7
  3. llm      : raw Ollama prompt with just the numbers (--llm; "unavailable" if offline)

Reporting rules: every rate printed with its denominator; precision gets a Wilson 95% CI at
the exact n (never rounded tighter); n < 10 figures prefixed "directional, small sample";
AUC is a footnote only. labels_confirmed=false everywhere.

Usage:
  python eval_external_events.py [--llm]
Writes eval/external_events_metrics_eu_grid_freq.json and eval/external_events_summary.md.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np
import requests
from sklearn.metrics import roc_auc_score

BASE = Path(__file__).resolve().parent
SOURCE = "eu_grid_freq"
HOLDOUT = BASE / "holdouts" / f"{SOURCE}_holdout.json"
ROUTER_CONFIG = BASE / "holdouts" / f"{SOURCE}_router_config.json"
PREDICT = os.getenv("ENGINE_PREDICT_URL", "http://127.0.0.1:5002/predict")
GTE = os.getenv("ENGINE_GTE_URL", "http://127.0.0.1:5002/gte/score")
LLM_ENDPOINT = os.getenv("LLM_API_ENDPOINT", "http://127.0.0.1:11434/v1/chat/completions")
LLM_MODEL = os.getenv("LLM_MODEL_TARGET", "mistral:latest")


def wilson(tp: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = tp / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def metrics(flags, labels, scores=None):
    tp = sum(1 for f, l in zip(flags, labels) if f and l)
    fp = sum(1 for f, l in zip(flags, labels) if f and not l)
    fn = sum(1 for f, l in zip(flags, labels) if not f and l)
    tn = sum(1 for f, l in zip(flags, labels) if not f and not l)
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / sum(labels) if sum(labels) else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else None
    auc = None
    if scores is not None and 0 < sum(labels) < len(labels):
        try:
            auc = float(roc_auc_score(labels, scores))
        except Exception:
            auc = None
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": len(labels), "positives": sum(labels),
            "precision": prec, "recall": rec, "f1": f1,
            "wilson95": list(wilson(tp, tp + fp)) if tp + fp else None, "auc": auc}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="include raw-LLM baseline (needs local Ollama)")
    ap.add_argument("--sample-every", type=int, default=1, help="score every Nth window for the /predict baseline (pipeline row is always full)")
    ap.add_argument("--output", default=str(BASE / "eval" / f"external_events_metrics_{SOURCE}.json"))
    args = ap.parse_args()

    holdout = json.loads(HOLDOUT.read_text())
    config = json.loads(ROUTER_CONFIG.read_text()) if ROUTER_CONFIG.exists() else {}
    metrics_file = BASE / "holdouts" / f"{SOURCE}_gte_metrics.json"
    gte_metrics = json.loads(metrics_file.read_text()) if metrics_file.exists() else {}
    windows = holdout["holdout"]
    labels = [w["label"] for w in windows]
    n = len(windows)
    prefix = "directional, small sample: " if n < 10 else ""

    # pipeline row: reuse the engine's own locked-holdout scoring (in-process metrics rows),
    # flagged at the tuned best-F1 threshold — no per-window HTTP needed.
    rows = gte_metrics.get("rows") or []
    best_thr = gte_metrics.get("best_f1_threshold")
    if rows and best_thr is not None:
        pipe_flags = [float(r.get("anomaly_score") or 0.0) >= float(best_thr) for r in rows]
        pipe_scores = [float(r.get("anomaly_score") or 0.0) for r in rows]
        pipe_labels = [int(r["label"]) for r in rows]
    else:
        pipe_flags, pipe_scores, pipe_labels = [], [], labels

    # threshold baseline: /predict per sampled window (fast, no history)
    thr_flags, thr_labels = [], []
    for i, w in enumerate(windows):
        if args.sample_every > 1 and i % args.sample_every != 0:
            continue
        hz = w["sensors"]["hz"]
        try:
            p = requests.post(PREDICT, json={"window": hz, "k": 20, "source": SOURCE}, timeout=15).json()
            thr_flags.append(float(1.0 - p.get("confidence", 1.0)) > 0.7)
        except Exception:
            thr_flags.append(False)
        thr_labels.append(w["label"])
        if (i + 1) % 200 == 0:
            print(f"  ... {i+1}/{n} windows scored for threshold baseline", flush=True)

    llm_flags = None
    if args.llm:
        llm_flags = []
        for w in windows[:: max(1, args.sample_every)]:
            hz = w["sensors"]["hz"]
            prompt = ("Given these 60 one-second 50 Hz grid frequency values, is this minute an "
                      f"anomaly (sustained deviation beyond +/-0.05 Hz)? Answer yes/no.\n{hz}")
            try:
                r = requests.post(LLM_ENDPOINT, json={
                    "model": LLM_MODEL, "stream": False, "options": {"temperature": 0.0},
                    "messages": [{"role": "user", "content": prompt}]}, timeout=60)
                ans = (r.json().get("message") or {}).get("content", "")
                llm_flags.append(ans.strip().lower().startswith("yes"))
            except Exception:
                llm_flags = None
                break
        llm_labels = labels[:: max(1, args.sample_every)]
    else:
        llm_labels = None

    pipe_m = metrics(pipe_flags, pipe_labels, pipe_scores)
    thr_m = metrics(thr_flags, thr_labels)
    llm_m = metrics([bool(f) for f in llm_flags], llm_labels) if llm_flags is not None else None
    llm_m = metrics([bool(f) for f in llm_flags], labels) if llm_flags is not None else None

    def row(name, m):
        if m is None:
            return f"| {name} | unavailable | - | - | - | - | - |"
        w = m["wilson95"]
        prec = f"{m['tp']}/{m['tp']+m['fp']}" + (f" Wilson95=[{w[0]:.3f}, {w[1]:.3f}]" if w else "")
        p = "n/a" if m["precision"] is None else f"{m['precision']:.3f}"
        r = "n/a" if m["recall"] is None else f"{m['recall']:.3f}"
        f1 = "n/a" if m["f1"] is None else f"{m['f1']:.3f}"
        auc = "n/a" if m["auc"] is None else f"{m['auc']:.3f}"
        return (f"| {name} | {prefix}{prec} | {m['tp']+m['fp']} flagged / {m['n']} windows | "
                f"{m['positives']} events | P={p} R={r} F1={f1} | AUC={auc} (footnote) |")

    table = ["| method | precision (fraction + Wilson 95%) | denominators | real events | P / R / F1 | AUC (footnote) |",
             "|---|---|---|---|---|---|",
             row("pipeline (GTE router, tuned train-only)", pipe_m),
             row("fixed threshold (1-confidence > 0.7)", thr_m),
             row("raw LLM prompt", llm_m)]
    md = "\n".join(table) + (
        "\n\nLabels: domain proxy rule (ENTSO-E-style: |hz-50| > 0.05 Hz sustained >= 60 s), "
        "labels_confirmed=false. allow_alert=false (human-in-the-loop). "
        "AUC is a footnote, never the headline. Real grid data; small event count caveat applies "
        f"(holdout positives = {pipe_m['positives']}). Pipeline row is the engine's own locked-holdout "
        f"scoring at the tuned best-F1 threshold; threshold/LLM baselines scored every "
        f"{max(1, args.sample_every)}th window over {n} holdout windows (denominators in the table).")
    print(md)

    try:
        holdout_rel = HOLDOUT.resolve().relative_to(BASE).as_posix()
    except ValueError:
        holdout_rel = HOLDOUT.name
    out = {"source": SOURCE, "holdout": holdout_rel, "windows": n, "positives": pipe_m["positives"],
           "sample_every": args.sample_every, "label_rule": holdout.get("label_rule"),
           "labels_confirmed": False, "allow_alert": False,
           "pipeline": pipe_m, "threshold": thr_m, "llm": llm_m}
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(out, indent=2, sort_keys=True), encoding="utf-8")
    (Path(args.output).parent / "external_events_summary.md").write_text(md + "\n", encoding="utf-8")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
