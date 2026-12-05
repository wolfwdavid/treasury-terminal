"""Deterministic 13-week cash forecast building blocks (SPEC 4d).

Time axis: t = days after `asof` (continuous). Week 1 is the Mon-Sun week after asof and also absorbs the
days between asof and that Monday (weekend flows roll into week 1). Week w covers t in (edges[w-1], edges[w]].
A payment at integer day d after asof lands in the week whose interval contains d.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from engine.contracts import BAD_DEBT_AGE_DAYS, HORIZON_WEEKS

POLICY_PATH = Path(__file__).resolve().parents[2] / "policy.json"
RUN_RATE_WEEKS = 12


def load_policy(policy: dict | None = None) -> dict:
    return policy if policy is not None else json.loads(POLICY_PATH.read_text())


def week_edges(asof, weeks: int = HORIZON_WEEKS) -> tuple[np.ndarray, pd.DatetimeIndex]:
    """edges[0]=0, edges[w] = last day (offset from asof) of week w; plus the Monday each week starts."""
    asof = pd.Timestamp(asof)
    d1 = 7 - asof.weekday()                      # offset of the first Monday strictly after asof
    edges = np.concatenate([[0.0], d1 - 1 + 7.0 * np.arange(1, weeks + 1)])
    return edges, pd.date_range(asof + pd.Timedelta(days=d1), periods=weeks, freq="7D")


def bucket(days: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """0-based week index for day offsets (d in (e[w-1], e[w]]); -1 if outside the horizon."""
    w = np.searchsorted(edges, days, side="left") - 1
    return np.where((days > edges[0]) & (days <= edges[-1]), w, -1)


def weibull_sf(t, lam, rho):
    return np.exp(-(np.maximum(t, 0.0) / lam) ** rho)


def open_book(invoices: pd.DataFrame, asof, ids=None) -> pd.DataFrame:
    """Invoices open at `asof` (issued <= asof, unpaid at asof), excluding bad debt; optionally restricted to ids."""
    asof = pd.Timestamp(asof)
    inv = invoices[(invoices.issue_date <= asof) & ~(invoices.paid_date <= asof)].copy()
    inv["age"] = (asof - inv.issue_date).dt.days.astype(float)
    inv = inv[inv.age <= BAD_DEBT_AGE_DAYS]
    return inv[inv.invoice_id.isin(ids)] if ids is not None else inv


def run_rate(invoices: pd.DataFrame, asof, fx: dict) -> pd.DataFrame:
    """Per-customer weekly billing over the last 12 weeks at `fx`: customer_id, currency, rate, sd."""
    asof = pd.Timestamp(asof)
    recent = invoices[(invoices.issue_date > asof - pd.Timedelta(weeks=RUN_RATE_WEEKS)) & (invoices.issue_date <= asof)]
    wk = ((asof - recent.issue_date).dt.days // 7).clip(upper=RUN_RATE_WEEKS - 1)
    usd = recent.amount * recent.currency.map(fx)
    weekly = usd.groupby([recent.customer_id, wk]).sum().unstack(fill_value=0.0).reindex(
        columns=range(RUN_RATE_WEEKS), fill_value=0.0)
    ccy = recent.groupby("customer_id").currency.first()
    return pd.DataFrame({"customer_id": weekly.index, "currency": ccy.reindex(weekly.index).to_numpy(),
                         "rate": weekly.mean(axis=1).to_numpy(), "sd": weekly.std(axis=1, ddof=1).fillna(0).to_numpy()})


def billing_kernel(lam, rho, edges: np.ndarray, issue_ends: np.ndarray | None = None, sub: int = 7) -> np.ndarray:
    """K[..., j, w] = share of $1 billed uniformly during week j that is received in week w.

    lam/rho broadcast over leading dims. Week j's billing runs over its Mon-Sun days (edges[j]-7, edges[j]].
    """
    lam, rho = np.asarray(lam, float)[..., None, None], np.asarray(rho, float)[..., None, None]
    issue_ends = edges[1:] if issue_ends is None else issue_ends
    k = issue_ends[:, None] - 7 + (np.arange(sub) + 0.5) * 7 / sub         # [n, sub] issue times per week
    F = 1 - weibull_sf(edges[None, None, :] - k[:, :, None], lam[..., None], rho[..., None])   # [..., n, sub, n+1]
    return np.diff(F, axis=-1).mean(axis=-2)


def deterministic(ledger, ttp, asof, fx: dict, ids=None, horizon_end=None, weeks: int = HORIZON_WEEKS,
                  hazard: dict | None = None) -> dict:
    """Expected weekly flows. Returns arrays (length `weeks`) and the inputs the Monte Carlo reuses.

    fx: USD per unit for converting invoice / payable currency. horizon_end caps the last edge (backtests).
    hazard: {invoice_id: constant daily pay hazard} for doubtful invoices; they leave the Weibull and are
    collected exponentially (recovery over the horizon = 1 - exp(-h * horizon), not ~1 in week 1).
    """
    full, starts = week_edges(asof, weeks)
    edges = full if horizon_end is None else np.minimum(full, horizon_end)
    asof = pd.Timestamp(asof)

    ar = open_book(ledger["invoices"], asof, ids)
    lam, rho = ttp.params(ar.customer_id.to_numpy())
    ar_usd = (ar.amount * ar.currency.map(fx)).to_numpy()
    a = ar.age.to_numpy()[:, None]
    # P(pay in week | unpaid at age a) = [S(a+s) - S(a+e)] / S(a), in log space to stay stable deep in the tail
    logS_a = -(a / lam[:, None]) ** rho[:, None]
    cond = np.exp(-((a + edges[None, :]) / lam[:, None]) ** rho[:, None] - logS_a)
    haz = ar.invoice_id.map(hazard or {}).to_numpy(float)                       # NaN = Weibull
    cond = np.where(np.isnan(haz)[:, None], cond, np.exp(-haz[:, None] * edges[None, :]))
    ar_ccy = pd.DataFrame(-np.diff(cond, axis=1) * ar_usd[:, None]).groupby(ar.currency.to_numpy()).sum()

    rr = run_rate(ledger["invoices"], asof, fx)
    blam, brho = ttp.params(rr.customer_id.to_numpy())
    K = billing_kernel(blam, brho, edges, full[1:])                               # [c, j, w]
    new = np.einsum("c,cjw->cw", rr.rate.to_numpy(), K)
    new_ccy = pd.DataFrame(new).groupby(rr.currency.to_numpy()).sum()

    pay = ledger["payables"]
    d = (pay.due_date - asof).dt.days.to_numpy()
    pw = bucket(d, edges)
    pay = pay.assign(week=pw, usd=pay.amount * pay.currency.map(fx).fillna(1.0))[pw >= 0]
    disb_cat = pay.groupby(["category", "week"]).usd.sum().unstack(fill_value=0.0).reindex(
        columns=range(weeks), fill_value=0.0)

    receipts_ar, receipts_new = ar_ccy.sum().to_numpy(), new_ccy.sum().to_numpy()
    disb = disb_cat.sum().to_numpy() if len(disb_cat) else np.zeros(weeks)
    return {"edges": edges, "issue_ends": full[1:], "starts": starts, "ar": ar.assign(usd=ar_usd, lam=lam, rho=rho, haz=haz), "rr": rr,
            "bill_lam": blam, "bill_rho": brho, "receipts_ar": receipts_ar, "receipts_new": receipts_new,
            "receipts": receipts_ar + receipts_new, "disb": disb, "disb_cat": disb_cat}
