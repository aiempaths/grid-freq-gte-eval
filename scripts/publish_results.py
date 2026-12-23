"""Regenerate the published results and optionally commit + push them.

Steps:
  1. verify the router config's holdout_sha256 against the actual holdout file
  2. rerun the locked-holdout eval via the private engine (ENGINE_DIR, default sibling
     'geometry api' checkout) when present, normalizing path fields in the output
  3. render results/RESULTS.md
  4. path-leak guard, then git add allowlist, commit, push (skip with --no-push)

Usage:
  venv\\Scripts\\python.exe scripts\\publish_results.py            # regenerate + commit + push
  venv\\Scripts\\python.exe scripts\\publish_results.py --no-push  # regenerate only
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
HOLDOUTS_DIR = BASE_DIR / "holdouts"
RESULTS_DIR = BASE_DIR / "results"
RESULTS_DIR.mkdir(exist_ok=True)

SOURCE = "eu_grid_freq"
ENGINE_DIR = Path(os.getenv("ENGINE_DIR", str(BASE_DIR.parent / "geometry api")))

# Shareable, results-only allowlist. Engine internals are private — never add them here.
PUBLISH_PATHS = [
    ".gitignore", "README.md", "LICENSE", "requirements.txt",
    "probe.py", "build_holdout.py", "eval_external_events.py",
    "holdouts", "eval", "results", "scripts",
]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def verify_locks():
    holdout = HOLDOUTS_DIR / f"{SOURCE}_holdout.json"
    config = HOLDOUTS_DIR / f"{SOURCE}_router_config.json"
    if not (holdout.exists() and config.exists()):
        print(f"[lock] {SOURCE}: missing files, skipping")
        return True
    expected = load_json(config).get("holdout_sha256")
    actual = sha256_file(holdout)
    ok = expected == actual
    print(f"[lock] {SOURCE}: holdout sha256 {'OK' if ok else 'MISMATCH'} ({actual[:16]}...)")
    return ok


def run_evals():
    engine_eval = ENGINE_DIR / "evaluate_gte_holdout.py"
    engine_py = ENGINE_DIR / "venv" / "Scripts" / "python.exe"
    if not (engine_eval.exists() and engine_py.exists()):
        print(f"[eval] private engine not found at {ENGINE_DIR}; using committed metrics")
        return
    holdout = HOLDOUTS_DIR / f"{SOURCE}_holdout.json"
    config = HOLDOUTS_DIR / f"{SOURCE}_router_config.json"
    if not holdout.exists():
        return
    output = HOLDOUTS_DIR / f"{SOURCE}_gte_metrics.json"
    cmd = [str(engine_py), str(engine_eval), "--holdout", str(holdout),
           "--output", str(output), "--router-config", str(config)]
    print("[eval]", SOURCE)
    subprocess.run(cmd, cwd=ENGINE_DIR, check=True)
    metrics = load_json(output)
    for key in ("holdout", "router_config"):
        if key in metrics and isinstance(metrics[key], str):
            p = Path(metrics[key])
            try:
                metrics[key] = p.resolve().relative_to(BASE_DIR).as_posix()
            except ValueError:
                metrics[key] = p.name
    output.write_text(json.dumps(metrics, indent=2, sort_keys=True), encoding="utf-8")


def fmt(value, digits=3):
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_results_md():
    holdout = load_json(HOLDOUTS_DIR / f"{SOURCE}_holdout.json")
    config = load_json(HOLDOUTS_DIR / f"{SOURCE}_router_config.json")
    metrics = load_json(HOLDOUTS_DIR / f"{SOURCE}_gte_metrics.json")
    split = (holdout.get("split") or {})
    train_best = (config.get("train_best") or {})
    confusion = metrics.get("confusion_at_best_f1_threshold") or []
    conf_str = " / ".join(str(row) for row in confusion) if confusion else "n/a"
    sha = (config.get("holdout_sha256") or "")[:16] + "…"
    lines = [
        "# RESULTS — grid-frequency GTE (trust engine)",
        "",
        "Rendered by `scripts/publish_results.py`. The file is deterministic: the git commit",
        "history records when each result set was published, so no timestamp is embedded here",
        "(otherwise every run would diff and force a commit).",
        "",
        "## Locked-holdout evaluation (train-only tuning, SHA-256-locked holdout)",
        "",
        "| source | split mode | holdout windows (pos) | train best F1 (P/R) | ROC-AUC | PR-AUC | best F1 @thr | confusion [tn fp / fn tp] | holdout sha256 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    if metrics:
        lines.append(
            "| {source} | {mode} | {hw} ({hp}) | {f1} ({p}/{r}) | {auc} | {prauc} | {bf1} @ {thr} | {conf} | `{sha}` |".format(
                source=SOURCE,
                mode=(split.get("mode") or "?"),
                hw=metrics.get("holdout_windows_scored"), hp=metrics.get("positives"),
                f1=fmt(train_best.get("f1")), p=fmt(train_best.get("precision")), r=fmt(train_best.get("recall")),
                auc=fmt(metrics.get("roc_auc")), prauc=fmt(metrics.get("pr_auc_average_precision")),
                bf1=fmt(metrics.get("best_f1")), thr=fmt(metrics.get("best_f1_threshold"), 4),
                conf=conf_str, sha=sha,
            )
        )
    else:
        lines.append(f"| {SOURCE} | pending first build (`python build_holdout.py`) | - | - | - | - | - | - | - |")
    summary = [f"{SOURCE}: holdout ROC-AUC {fmt(metrics.get('roc_auc'))}, best F1 {fmt(metrics.get('best_f1'))}"] if metrics else []
    lines += [
        "",
        "## External-event validation (ENTSO-E-style band rule vs baselines)",
        "",
        "See `eval/external_events_metrics_eu_grid_freq.json` and `eval/external_events_summary.md`",
        "(produced by `eval_external_events.py` against the live engine).",
        "",
        "## Caveats",
        "",
        "- Labels are a domain proxy rule (|hz-50| > 0.05 Hz sustained >= 60 s), not operator",
        "  ground truth; `labels_confirmed: false` in the router config.",
        "- Small event counts where noted; every rate in `eval/` is printed with its denominator",
        "  and a Wilson 95% interval at the exact n; n < 10 figures are marked directional.",
        "- `allow_alert: false`: verdicts are trust / route_to_human — human-in-the-loop by design.",
        "- The engine binds to localhost only, no auth/TLS — hardening required before non-local use.",
        "",
        "## Reproduce",
        "",
        "See `README.md`. The holdout SHA-256 lock is re-verified on every publish by this script.",
        "",
    ]
    out = RESULTS_DIR / "RESULTS.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"[render] wrote {out}")
    return summary


def path_leak_guard():
    patterns = ["C:" + "\\Users\\", "C:" + "/Users/"]
    username = os.environ.get("USERNAME", "")
    if username:
        patterns.append(username)
    bad = []
    for rel in PUBLISH_PATHS:
        p = BASE_DIR / rel
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
        for f in files:
            if f.suffix == ".pyc":
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            for pat in patterns:
                if pat in text:
                    bad.append(f"{f.relative_to(BASE_DIR)} contains {pat!r}")
    if bad:
        raise SystemExit("path-leak guard: refusing to publish:\n  " + "\n  ".join(sorted(set(bad))))
    print("[guard] no local paths / username in publish set")


def git(*args, check=True):
    result = subprocess.run(["git", "-C", str(BASE_DIR), *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-push", action="store_true")
    args = parser.parse_args()

    if not verify_locks():
        raise SystemExit("holdout sha256 mismatch — refusing to publish")
    run_evals()
    summary = render_results_md()
    path_leak_guard()

    if args.no_push:
        print("[git] --no-push: results regenerated, nothing committed")
        return 0
    git("add", *PUBLISH_PATHS)
    status = git("status", "--porcelain", check=False)
    if not status.stdout.strip():
        print("[git] no changes to commit")
        return 0
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    message = "results: " + stamp + (" | " + "; ".join(summary) if summary else "")
    git("commit", "-m", message)
    git("push")
    print("[git] pushed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
