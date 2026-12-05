"""B: Beta-Binomial with method-of-moments portfolio prior and recency-weighted customer evidence."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import beta

K_MIN, K_MAX = 2.0, 20.0
CI = (0.05, 0.95)  # 90% credible interval


class BetaBinomScorer:
    name = "beta"

    def fit(self, X, y, sample_weight=None):
        w = pd.Series(1.0 if sample_weight is None else sample_weight, index=y.index)
        rates = (y * w).groupby(X.customer_id).sum() / w.groupby(X.customer_id).sum()  # DQ-weighted evidence
        m, v = float(rates.mean()), float(rates.var())
        k = np.clip(m * (1 - m) / v - 1, K_MIN, K_MAX) if v > 0 else K_MAX
        self.a0, self.b0 = m * k, (1 - m) * k
        return self

    def posterior(self, X):
        return self.a0 + X.bb_succ.to_numpy(), self.b0 + X.bb_fail.to_numpy()

    def predict(self, X) -> np.ndarray:
        a, b = self.posterior(X)
        return a / (a + b)

    def interval(self, X):
        """90% credible interval (lo, hi)."""
        a, b = self.posterior(X)
        return beta.ppf(CI[0], a, b), beta.ppf(CI[1], a, b)
