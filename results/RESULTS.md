# RESULTS — grid-frequency GTE (trust engine)

Rendered by `scripts/publish_results.py`. The file is deterministic: the git commit
history records when each result set was published, so no timestamp is embedded here
(otherwise every run would diff and force a commit).

## Locked-holdout evaluation (train-only tuning, SHA-256-locked holdout)

| source | split mode | holdout windows (pos) | train best F1 (P/R) | ROC-AUC | PR-AUC | best F1 @thr | confusion [tn fp / fn tp] | holdout sha256 |
|---|---|---|---|---|---|---|---|---|
| eu_grid_freq | locked_temporal_last_fraction_holdout | 1105 (12) | 0.136 (0.092/0.258) | 0.632 | 0.018 | 0.049 @ 0.3812 | [945, 148] / [8, 4] | `82b2da6e5b22602b…` |

## External-event validation (ENTSO-E-style band rule vs baselines)

See `eval/external_events_metrics_eu_grid_freq.json` and `eval/external_events_summary.md`
(produced by `eval_external_events.py` against the live engine).

## Caveats

- Labels are a domain proxy rule (|hz-50| > 0.05 Hz sustained >= 60 s), not operator
  ground truth; `labels_confirmed: false` in the router config.
- Small event counts where noted; every rate in `eval/` is printed with its denominator
  and a Wilson 95% interval at the exact n; n < 10 figures are marked directional.
- `allow_alert: false`: verdicts are trust / route_to_human — human-in-the-loop by design.
- The engine binds to localhost only, no auth/TLS — hardening required before non-local use.

## Reproduce

See `README.md`. The holdout SHA-256 lock is re-verified on every publish by this script.
