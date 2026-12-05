"""Collections priority (SPEC 4i, CRITIQUE c6/c11): carry = amt * P(late) * E[days late | late] * EFFR/360,
P(late) = 1 - p_ens before due+grace, 1 once past it (and always for doubtful, >60 dpd)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import GRACE_DAYS


def expected_days_late(scores: pd.DataFrame, ttp) -> np.ndarray:
    """E[pay - due | paid after max(due + grace, today)] under each customer's Weibull time-to-pay."""
    lam, rho = ttp.params(scores.customer_id.to_numpy())
    terms = (pd.to_datetime(scores.due_date) - pd.to_datetime(scores.issue_date)).dt.days.to_numpy(float)
    m = np.maximum(terms + GRACE_DAYS, scores.age_days.to_numpy(float))[:, None]
    x = np.arange(0.0, 366.0)[None, :]
    lam, rho = lam[:, None], np.broadcast_to(np.asarray(rho, float), lam.shape)[:, None]
    surv = np.exp(-((m + x) / lam) ** rho + (m / lam) ** rho)           # S(m+x)/S(m)
    return (m[:, 0] - terms) + np.trapezoid(surv, x[0], axis=1)


def collections(scores: pd.DataFrame, market, top: int = 10, ttp=None) -> list[dict]:
    effr = market["rates"]["EFFR"] / 100
    s = scores.copy()
    s["days_overdue"] = (-s.days_to_due).clip(lower=0)
    # shortcut: without a TTP model, use days already overdue (+grace) as the expected lateness; pass ttp when available
    late = expected_days_late(s, ttp) if ttp is not None else s.days_overdue + GRACE_DAYS
    s["exp_days_late"] = late
    s["doubtful"] = s["doubtful"].astype(bool) if "doubtful" in s else False
    s["p_late"] = np.where((s.days_overdue > GRACE_DAYS) | s.doubtful, 1.0, 1 - s.p_ens)  # past due+grace: certain
    s["carry_cost"] = s.amount_usd * s.p_late * s.exp_days_late * effr / 360
    s = s.sort_values("carry_cost", ascending=False).head(top)
    return [{"invoice_id": r.invoice_id, "customer_name": r.customer_name, "amount_usd": float(r.amount_usd),
             "p_ens": float(r.p_ens), "p_paid_30d": float(getattr(r, "p_paid_30d", r.p_ens)), "p_late": float(r.p_late), "days_overdue": int(r.days_overdue), "exp_days_late": float(r.exp_days_late),
             "carry_cost": float(r.carry_cost), "action": "escalate_credit_hold" if r.doubtful else "draft_dunning_email"} for r in s.itertuples()]
