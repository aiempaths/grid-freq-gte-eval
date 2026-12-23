| method | precision (fraction + Wilson 95%) | denominators | real events | P / R / F1 | AUC (footnote) |
|---|---|---|---|---|---|
| pipeline (GTE router, tuned train-only) | 4/152 Wilson95=[0.010, 0.066] | 152 flagged / 1105 windows | 12 events | P=0.026 R=0.333 F1=0.049 | AUC=0.632 (footnote) |
| fixed threshold (1-confidence > 0.7) | 0/0 | 0 flagged / 221 windows | 2 events | P=n/a R=0.000 F1=n/a | AUC=n/a (footnote) |
| raw LLM prompt | unavailable | - | - | - | - | - |

Labels: domain proxy rule (ENTSO-E-style: |hz-50| > 0.05 Hz sustained >= 60 s), labels_confirmed=false. allow_alert=false (human-in-the-loop). AUC is a footnote, never the headline. Real grid data; small event count caveat applies (holdout positives = 12). Pipeline row is the engine's own locked-holdout scoring at the tuned best-F1 threshold; threshold/LLM baselines scored every 5th window over 1105 holdout windows (denominators in the table).
