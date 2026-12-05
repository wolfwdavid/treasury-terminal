"""Leakage-safe as-of features: each row sees only its customer's invoices paid strictly before the row's reference date."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import GRACE_DAYS

FEATURES = ["log_amount", "amt_vs_cust_median", "terms_days", "tenure_days", "n_prior", "prior_ontime_rate_smoothed",
            "mean_days_late", "std_days_late", "ewma_days_late_a03", "theilsen_slope_last8", "utilization",
            "n_open_overdue", "non_usd", "disputed", "due_in_qtr_end"]
HALF_LIFE_DAYS = 90   # recency weight w = 0.5^(age/90); 90 beat the spec 180 on holdout Brier for beta and survival


def _theil_sen(y: np.ndarray) -> float:
    """Median pairwise slope per invoice index (0 with < 3 points)."""
    if len(y) < 3:
        return 0.0
    i, j = np.triu_indices(len(y), 1)
    return float(np.median((y[j] - y[i]) / (j - i)))


def labels(invoices: pd.DataFrame, asof) -> pd.Series:
    """On-time label as known at `asof`: 1 paid by due+grace, 0 paid late or open past due+grace, NaN otherwise."""
    asof = pd.Timestamp(asof)
    deadline = invoices.due_date + pd.Timedelta(days=GRACE_DAYS)
    paid = invoices.paid_date.where(invoices.paid_date <= asof)
    y = pd.Series(np.nan, index=invoices.index)
    y[paid.notna()] = (paid <= deadline)[paid.notna()].astype(float)
    y[paid.isna() & (deadline < asof)] = 0.0
    return y


def build_features(invoices: pd.DataFrame, customers: pd.DataFrame, ref_dates: pd.Series | None = None) -> pd.DataFrame:
    """One row per invoice (same index). ref_dates defaults to issue_date. Extra columns feed Beta and Rules."""
    ref = invoices.issue_date if ref_dates is None else ref_dates
    cust = customers.set_index("customer_id")
    out = []
    for cid, g in invoices.groupby("customer_id", sort=False):
        g = g.sort_values("issue_date")
        paid = g.paid_date.to_numpy("datetime64[D]")
        issue = g.issue_date.to_numpy("datetime64[D]")
        due = g.due_date.to_numpy("datetime64[D]")
        late = (paid - due).astype(float)             # NaN for open
        amt = g.amount_usd.to_numpy()
        limit, tenure = cust.at[cid, "credit_limit"], cust.at[cid, "tenure_start"]
        for idx, r in zip(g.index, ref.loc[g.index].to_numpy("datetime64[D]")):
            done = paid < r                               # NaT compares False
            o = np.argsort(paid[done])
            dl, dd = late[done][o], due[done][o]
            n = len(dl)
            ontime = dl <= GRACE_DAYS
            age = (r - dd).astype(float)
            w = 0.5 ** (age / HALF_LIFE_DAYS)
            outstanding = (issue < r) & ~done
            overdue = outstanding & (due + GRACE_DAYS < r)
            w_od = 0.5 ** ((r - due[overdue]).astype(float) / HALF_LIFE_DAYS)
            recent = age <= 365
            prior_amt = amt[issue < r]
            out.append({
                "idx": idx,
                "amt_vs_cust_median": amt[g.index.get_loc(idx)] / np.median(prior_amt) if len(prior_amt) else 1.0,
                "tenure_days": float((r - np.datetime64(tenure, "D")).astype(float)),
                "n_prior": n,
                "prior_ontime_rate_smoothed": (ontime.sum() + 1) / (n + 2),  # Laplace
                "mean_days_late": dl.mean() if n else 0.0,
                "std_days_late": dl.std() if n > 1 else 0.0,
                "ewma_days_late_a03": float((0.3 * 0.7 ** np.arange(n)[::-1] * dl).sum()),  # EWMA from 0, alpha .3
                "theilsen_slope_last8": _theil_sen(dl[-8:]),
                "utilization": amt[outstanding].sum() / limit,
                "n_open_overdue": int(overdue.sum()),
                "mean_days_late_12m": dl[recent].mean() if recent.any() else 0.0,
                "max_days_late_12m": dl[recent].max() if recent.any() else 0.0,
                "mean_days_late_6m": dl[age <= 182].mean() if (age <= 182).any() else 0.0,
                # recency-weighted successes/failures; open overdue invoices count as known failures
                "bb_succ": float((w * ontime).sum()),
                "bb_fail": float((w * ~ontime).sum() + w_od.sum()),
            })
    f = pd.DataFrame(out).set_index("idx").loc[invoices.index]
    f["log_amount"] = np.log(invoices.amount_usd)
    f["terms_days"] = (invoices.due_date - invoices.issue_date).dt.days
    f["non_usd"] = (invoices.currency != "USD").astype(float)
    f["disputed"] = invoices.disputed_at_issue.astype(float)  # final `disputed` is post-issue information
    f["due_in_qtr_end"] = invoices.due_date.dt.is_quarter_end | (invoices.due_date.dt.month % 3 == 0) & (invoices.due_date.dt.day >= 20)
    f["due_in_qtr_end"] = f.due_in_qtr_end.astype(float)
    return f.astype(float)
