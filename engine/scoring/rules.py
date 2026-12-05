"""D: transparent points scorecard, Platt-scaled to a probability."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

GRADES = [(85, "A"), (70, "B"), (55, "C"), (40, "D")]


def points(X: pd.DataFrame) -> tuple[np.ndarray, list[list[str]]]:
    rules = [  # (name, penalty array)
        ("avg_days_late_6m", -np.minimum(3 * X.mean_days_late_6m, 30)),  # 3 pts/day; 6m window so drift shows; early payers earn points
        ("invoice_60d_late", -20.0 * (X.max_days_late_12m > 60)),
        ("disputed", -15.0 * (X.disputed > 0)),  # as of issue; final dispute flag would leak
        ("utilization_gt_80pct", -10.0 * (X.utilization > 0.8)),
        ("lateness_rising", -10.0 * (X.theilsen_slope_last8 > 1)),
        ("2plus_overdue", -5.0 * (X.n_open_overdue >= 2)),
        ("tenure_gt_2y", 5.0 * (X.tenure_days > 730)),
    ]
    pts = 100.0 + sum(np.asarray(v, float) for _, v in rules)
    fired = [[n for n, v in rules if np.asarray(v)[i] != 0] for i in range(len(X))]
    return pts, fired


def grade(pts) -> list[str]:
    return [next((g for cut, g in GRADES if p >= cut), "E") for p in pts]


class RulesScorer:
    name = "rules"

    def fit(self, X, y, sample_weight=None):
        self.platt = LogisticRegression().fit(points(X)[0].reshape(-1, 1), y, sample_weight=sample_weight)
        return self

    def predict(self, X) -> np.ndarray:
        return self.platt.predict_proba(points(X)[0].reshape(-1, 1))[:, 1]
