"""Smoke client for the private engine's /predict endpoint.

Usage:
  pip install -r requirements.txt
  export ENGINE_PREDICT_URL=http://127.0.0.1:5002/predict   # default http://localhost:5002/predict
  python probe.py
"""
import os

import numpy as np
import requests

URL = os.getenv("ENGINE_PREDICT_URL", "http://localhost:5002/predict")
rng = np.random.default_rng(0)


def call(w, k=20):
    r = requests.post(URL, json={"window": [float(x) for x in w], "k": k}, timeout=15)
    r.raise_for_status()
    return r.json()


if __name__ == "__main__":
    base = rng.normal(50.0, 0.02, 60)  # 60 one-second grid-frequency samples
    a, b = call(base), call(base)
    print("keys:", sorted(a))
    print("deterministic:", a == b)
    print("k=5 differs from k=20:", call(base, 5) != a)
    print("flat 50.00 Hz window:", call(np.full(60, 50.0)))
    print("excursion +0.12 Hz:", call(np.concatenate([np.full(30, 50.0), np.full(30, 50.12)])))
    for _ in range(5):
        call(rng.normal(50.0, 0.05, 60))
    print("state changed after 5 other calls:", call(base) != a)
