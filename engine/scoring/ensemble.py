"""Ensemble: inverse-Brier-weighted log-odds blend of LR, Beta, Survival, Rules; disagreement; open-book scoring."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, roc_auc_score

from engine.contracts import ASOF, BAD_DEBT_AGE_DAYS, GRACE_DAYS, Ledger
from engine.scoring import survival
from engine.scoring.beta_binom import BetaBinomScorer
from engine.scoring.features import build_features, labels
from engine.scoring.logistic import LogisticScorer
from engine.scoring.rules import RulesScorer, grade, points

MODELS = ["lr", "beta", "surv", "rules"]
HOLDOUT_DUE_DAYS = (150, 60)   # holdout = invoices due in (asof-150d, asof-60d]
LOW_CONF_TARGET = 0.15         # aim for ~15% of open AR (USD) flagged low-confidence
EPS = 1e-4


def _logit(p):
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


def _fit_all(F, y, inv, asof, dq_w=None):
    """Fit the three feature scorers on labelled rows and the TTP on data known at `asof`.
    dq_w: per-invoice data-quality training weight (0 = critical failure, excluded); None = all 1."""
    if dq_w is None or (dq_w == 1).all():
        return ([LogisticScorer().fit(F, y), BetaBinomScorer().fit(F, y), RulesScorer().fit(F, y)],
                survival.fit_ttp(inv, asof))
    keep = dq_w.reindex(F.index).fillna(1.0)
    F, y, sw = F[keep > 0], y[keep > 0], keep[keep > 0].to_numpy()
    return ([LogisticScorer().fit(F, y, sw), BetaBinomScorer().fit(F, y, sw), RulesScorer().fit(F, y, sw)],
            survival.fit_ttp(inv, asof, weights=dq_w))


def dq_weights(ledger, inv: pd.DataFrame) -> pd.Series | None:
    """Training weight per invoice from the DQ gate: critical fail -> 0, dq_score < 0.8 -> dq_score, else 1."""
    rs = (ledger.get("dq") or {}).get("invoices")
    if rs is None:
        return None
    from engine.quality import gate
    _, w, _ = gate(inv, rs, "invoices")
    return w.reindex(inv.index).fillna(0.0)


def _predict(scorers, ttp, F, inv, age):
    lr, bb, ru = scorers
    terms = (inv.due_date - inv.issue_date).dt.days.to_numpy()
    p_surv = survival.p_ontime(ttp, terms, age, inv.customer_id.to_numpy())
    return pd.DataFrame({"lr": lr.predict(F), "beta": bb.predict(F), "surv": p_surv, "rules": ru.predict(F)}, index=F.index)


def _blend(P, w):
    L = _logit(P[MODELS].to_numpy())
    return 1 / (1 + np.exp(-(L @ np.array([w[m] for m in MODELS])))), L.std(axis=1)


def _reliability(y, p, bins=10):
    b = np.minimum((p * bins).astype(int), bins - 1)
    return [{"bin": i, "p_mean": float(p[b == i].mean()), "y_rate": float(y[b == i].mean()), "n": int((b == i).sum())}
            for i in range(bins) if (b == i).any()]


def _metrics(y, p):
    return {"auc": float(roc_auc_score(y, p)), "brier": float(brier_score_loss(y, p)), "reliability": _reliability(y, p)}


def _low_conf_threshold(disagreement, usd, target=LOW_CONF_TARGET):
    """Smallest disagreement threshold whose flagged share of AR (USD) does not exceed `target`."""
    order = np.argsort(-disagreement)
    share = np.cumsum(usd[order]) / usd.sum()
    n = int(np.searchsorted(share, target, side="right"))  # rows strictly within target
    return float(disagreement[order][n]) if n < len(order) else 0.0


def score_open_book(ledger: Ledger, asof=ASOF):
    """Returns (scores DataFrame per contracts.py, metrics dict, TTP fitted as of `asof`)."""
    asof = pd.Timestamp(asof)
    inv = ledger["invoices"][ledger["invoices"].issue_date <= asof].copy()
    inv["paid_date"] = inv.paid_date.where(inv.paid_date <= asof)  # truncate to what is known at asof
    F = build_features(inv, ledger["customers"])
    F["customer_id"] = inv.customer_id

    # ---- holdout evaluation: train on labels known at the cutoff, test on invoices due in the holdout window
    cutoff = asof - pd.Timedelta(days=HOLDOUT_DUE_DAYS[0])
    y_cut, y_now = labels(inv, cutoff), labels(inv, asof)
    tr = y_cut.notna()
    ho = (inv.due_date > cutoff) & (inv.due_date <= asof - pd.Timedelta(days=HOLDOUT_DUE_DAYS[1])) & y_now.notna()
    dq_w = dq_weights(ledger, inv)
    scorers, ttp_cut = _fit_all(F[tr], y_cut[tr], inv, cutoff, dq_w)
    P = _predict(scorers, ttp_cut, F[ho], inv[ho], np.zeros(ho.sum()))
    yh = y_now[ho].to_numpy()
    first = (inv.due_date[ho] <= inv.due_date[ho].median()).to_numpy()  # weights on first half, metrics on second
    inv_brier = {m: 1 / brier_score_loss(yh[first], P[m][first]) for m in MODELS}
    w = {m: v / sum(inv_brier.values()) for m, v in inv_brier.items()}
    P["ens"], _ = _blend(P, w)
    metrics = {m: _metrics(yh[~first], P[m].to_numpy()[~first]) for m in MODELS + ["ens"]}
    metrics.update(dq_excluded=int((dq_w == 0).sum()) if dq_w is not None else 0,
                   dq_downweighted=int(((dq_w > 0) & (dq_w < 1)).sum()) if dq_w is not None else 0)
    metrics.update(weights=w, n_holdout=int((~first).sum()), n_weight_fit=int(first.sum()), n_train=int(tr.sum()),
                   lr_top_odds=scorers[0].top_odds_ratios())

    # ---- refit on everything known at asof and score the open book
    lab = y_now.notna()
    scorers, ttp = _fit_all(F[lab], y_now[lab], inv, asof, dq_w)
    age = (asof - inv.issue_date).dt.days
    open_ = inv.paid_date.isna() & (age <= BAD_DEBT_AGE_DAYS)
    o, a = inv[open_], age[open_].to_numpy()
    Fo = build_features(inv, ledger["customers"], pd.Series(asof, index=inv.index))[open_]  # score on all we know now
    S = _predict(scorers, ttp, Fo, o, a)
    cids = o.customer_id.to_numpy()
    is_overdue = (o.due_date + pd.Timedelta(days=GRACE_DAYS) < asof).to_numpy()
    p30 = ttp.cond_paid_by(a + 30, a, cids)
    # Overdue: the Weibull hazard explodes past due (p30 ~ 1 at any age), so cap it by the empirical aging curve
    dpd = (asof - o.due_date).dt.days.to_numpy()
    aging = survival.aging_curve(inv, asof)
    p30 = np.where(is_overdue, np.minimum(p30, survival.aging_p30(aging, dpd)), p30)
    p_ens, dis = _blend(S, w)
    # Overdue: on-time is impossible, so survival reports P(paid within 30d | unpaid now). p_ens stays the
    # payer-reliability blend of the three history models so it ranks every row on one scale.
    S.loc[is_overdue, "surv"] = p30[is_overdue]
    w3 = {m: w[m] / (1 - w["surv"]) if m != "surv" else 0.0 for m in MODELS}
    p3, _ = _blend(S.assign(surv=0.5), w3)
    dis3 = _logit(S[["lr", "beta", "rules"]].to_numpy()).std(axis=1)
    p_ens, dis = np.where(is_overdue, p3, p_ens), np.where(is_overdue, dis3, dis)
    lo, hi = scorers[1].interval(Fo)
    pts, fired = points(Fo)

    usd = o.amount_usd.to_numpy()
    thr = _low_conf_threshold(dis, usd)  # share <= LOW_CONF_TARGET, below policy max_low_conf_ar_share
    low = dis > thr
    names = ledger["customers"].set_index("customer_id").name
    scores = pd.DataFrame({
        "invoice_id": o.invoice_id, "customer_id": o.customer_id, "customer_name": o.customer_id.map(names),
        "currency": o.currency, "amount_usd": usd, "issue_date": o.issue_date, "due_date": o.due_date,
        "age_days": a, "days_to_due": (o.due_date - asof).dt.days,
        "p_lr": S.lr, "p_beta": S.beta, "beta_lo": lo, "beta_hi": hi, "p_surv": S.surv,
        "rules_pts": pts, "grade": grade(pts), "rules_fired": fired,
        "p_ens": p_ens, "disagreement": dis, "low_confidence": low,
        "p_paid_30d": p30, "is_overdue": is_overdue, "doubtful": dpd > survival.DOUBTFUL_DPD,
    }).sort_values("amount_usd", ascending=False).reset_index(drop=True)
    metrics.update(low_conf_threshold=thr, low_conf_ar_share=float(usd[low].sum() / usd.sum()),
                   aging_p30=dict(zip(["0-30", "31-60", "61-90", "91-120"], map(float, aging))))
    return scores, metrics, ttp


if __name__ == "__main__":
    from engine.data.generator import generate
    s, m, _ = score_open_book(generate())
    print(s.drop(columns="rules_fired").head(15).to_string())
    print(json.dumps({k: (v if not isinstance(v, dict) or "auc" not in v else {"auc": v["auc"], "brier": v["brier"]})
                      for k, v in m.items() if k != "lr_top_odds"}, indent=1, default=str))
