"""A: standardized logistic regression on the as-of features."""
from __future__ import annotations

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from engine.scoring.features import FEATURES


class LogisticScorer:
    name = "lr"

    def fit(self, X, y, sample_weight=None):
        self.model = make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=1000)).fit(
            X[FEATURES], y, logisticregression__sample_weight=sample_weight)
        return self

    def predict(self, X) -> np.ndarray:
        return self.model.predict_proba(X[FEATURES])[:, 1]

    def top_odds_ratios(self, k=3) -> list[dict]:
        """Odds ratio per +1 SD for the k largest coefficients."""
        coef = self.model[-1].coef_[0]
        order = np.argsort(-np.abs(coef))[:k]
        return [{"feature": FEATURES[i], "odds_ratio": float(np.exp(coef[i]))} for i in order]
