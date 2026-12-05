"""C: per-customer Weibull time-to-pay with right-censoring, shrunk toward a portfolio fit. Exports the TTP for M3."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from engine.contracts import BAD_DEBT_AGE_DAYS, GRACE_DAYS, TTP
from engine.scoring.features import HALF_LIFE_DAYS

PRIOR_OBS = 5.0  # shrinkage strength toward the portfolio fit, in pseudo-invoices


def _nll(theta, t, event, w, prior=None):
    loglam, logrho = theta
    lam, rho = np.exp(loglam), np.exp(logrho)
    z = (t / lam) ** rho
    ll = np.sum(w * (event * (logrho - loglam + (rho - 1) * np.log(t / lam)) - z))
    if prior is not None:  # Gaussian prior ~ PRIOR_OBS observations' Fisher information
        ll -= 0.5 * PRIOR_OBS * ((loglam - prior[0]) ** 2 * np.exp(2 * prior[1]) + (logrho - prior[1]) ** 2)
    return -ll


def _fit(t, event, w, prior=None, x0=None):
    x0 = np.array([np.log(np.average(t, weights=w)), np.log(5.0)]) if x0 is None else x0
    return minimize(_nll, x0, args=(t, event, w, prior), method="L-BFGS-B",
                    bounds=[(np.log(0.05), np.log(20)), (np.log(0.3), np.log(60))]).x


class WeibullTTP(TTP):
    def __init__(self, by_cust: dict[str, tuple[float, float]], portfolio: tuple[float, float]):
        self.by_cust, self.portfolio = by_cust, portfolio

    def params(self, customer_ids):
        p = np.array([self.by_cust.get(c, self.portfolio) for c in customer_ids], dtype=float).reshape(-1, 2)
        return p[:, 0], p[:, 1]

    def sf(self, t, customer_ids):
        lam, rho = self.params(customer_ids)
        t = np.atleast_1d(np.asarray(t, dtype=float))
        return np.exp(-(np.maximum(t, 0)[None, :] / lam[:, None]) ** rho[:, None])

    def cond_paid_by(self, t_end, age, customer_ids):
        """P(paid by day t_end | unpaid at age), rowwise."""
        lam, rho = self.params(customer_ids)
        h = lambda t: (np.maximum(np.asarray(t, float), 0) / lam) ** rho  # cumulative hazard
        return 1 - np.exp(-(h(t_end) - h(age)))


def fit_ttp(invoices: pd.DataFrame, asof, weights: pd.Series | None = None) -> WeibullTTP:
    """Fit on what was known at `asof`: paid-by-asof are events, still-open (<=120d old) are right-censored.
    Time is measured in units of the customer's terms so the portfolio prior is comparable across Net 30/45/60."""
    asof = pd.Timestamp(asof)
    inv = invoices[invoices.issue_date < asof]
    event = inv.paid_date.notna() & (inv.paid_date <= asof)
    t = np.where(event, (inv.paid_date - inv.issue_date).dt.days, (asof - inv.issue_date).dt.days).astype(float)
    keep = event.to_numpy() | (t <= BAD_DEBT_AGE_DAYS)
    terms = (inv.due_date - inv.issue_date).dt.days.to_numpy(float)[keep]
    t, ev, cid = np.maximum(t[keep], 0.5) / terms, event.to_numpy()[keep].astype(float), inv.customer_id.to_numpy()[keep]
    w = 0.5 ** ((asof - inv.issue_date[keep]).dt.days.to_numpy() / HALF_LIFE_DAYS)  # recent behaviour dominates
    if weights is not None:  # data-quality gating: 0 = excluded, dq_score = down-weighted
        w = w * weights.reindex(inv.index[keep]).fillna(1.0).to_numpy()
        t, ev, cid, terms, w = t[w > 0], ev[w > 0], cid[w > 0], terms[w > 0], w[w > 0]
    port = _fit(t, ev, w)
    by = {}
    for c in np.unique(cid):
        m = cid == c
        loglam, logrho = _fit(t[m], ev[m], w[m], prior=port, x0=port)
        by[c] = (float(np.exp(loglam) * np.median(terms[m])), float(np.exp(logrho)))
    return WeibullTTP(by, (float(np.exp(port[0]) * np.median(terms)), float(np.exp(port[1]))))


def p_ontime(ttp: WeibullTTP, terms_days, age_days, customer_ids) -> np.ndarray:
    """Survival-conditional P(paid by terms+grace | unpaid at current age)."""
    return ttp.cond_paid_by(np.asarray(terms_days, float) + GRACE_DAYS, age_days, customer_ids)


AGING_EDGES = np.array([0, 31, 61, 91, 121])  # days-past-due buckets [lo, hi): 0-30, 31-60, 61-90, 91-120
DOUBTFUL_DPD = 60                              # beyond this an open invoice is doubtful (not forecast at ~100%)


def aging_curve(invoices: pd.DataFrame, asof, prior=(1.0, 1.0)) -> np.ndarray:
    """Empirical P(paid within next 30d | unpaid at d days past due) per AGING_EDGES bucket, Beta(prior)-smoothed.

    Uses only what is known at `asof` and only anchors d whose 30-day window has fully elapsed. Every day d in a
    bucket is pooled; counts are divided by the bucket width so the prior sees roughly one trial per invoice.
    The per-customer Weibull fits steep shapes, so its hazard explodes past due; this curve keeps aged AR honest.
    """
    asof = pd.Timestamp(asof)
    inv = invoices[invoices.issue_date <= asof]
    dpd_paid = (inv.paid_date.where(inv.paid_date <= asof) - inv.due_date).dt.days.to_numpy(float)[:, None]  # NaN = open
    room = (asof - inv.due_date).dt.days.to_numpy()[:, None] - 30
    out = []
    for lo, hi in zip(AGING_EDGES[:-1], AGING_EDGES[1:]):
        d = np.arange(lo, hi)[None, :]
        risk = (d <= room) & ~(dpd_paid <= d)                        # NaN compares False: still open = at risk
        n, k = risk.sum() / (hi - lo), (risk & (dpd_paid <= d + 30)).sum() / (hi - lo)
        out.append((k + prior[0]) / (n + prior[0] + prior[1]))
    return np.array(out)


def aging_p30(curve: np.ndarray, dpd) -> np.ndarray:
    """Look up the aging curve for each invoice's days past due (clipped to the first/last bucket)."""
    return curve[np.clip(np.searchsorted(AGING_EDGES, np.asarray(dpd), side="right") - 1, 0, len(curve) - 1)]
