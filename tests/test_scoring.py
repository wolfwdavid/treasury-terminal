import json

import numpy as np
import pandas as pd
import pytest

from engine.contracts import ASOF
from engine.data.generator import generate
from engine.scoring.beta_binom import BetaBinomScorer
from engine.scoring.ensemble import LOW_CONF_TARGET, score_open_book
from engine.scoring.features import FEATURES, build_features, labels

COLS = ["invoice_id", "customer_id", "customer_name", "currency", "amount_usd", "issue_date", "due_date", "age_days",
        "days_to_due", "p_lr", "p_beta", "beta_lo", "beta_hi", "p_surv", "rules_pts", "grade", "rules_fired",
        "p_ens", "disagreement", "low_confidence", "p_paid_30d", "is_overdue", "doubtful"]


@pytest.fixture(scope="module")
def ledger():
    return generate()


@pytest.fixture(scope="module")
def book(ledger):
    return score_open_book(ledger)


def test_leakage_future_rows_do_not_change_past_features(ledger):
    inv, cust = ledger["invoices"], ledger["customers"]
    d = pd.Timestamp(ASOF) - pd.Timedelta(days=200)
    base = build_features(inv, cust)
    rng = np.random.default_rng(0)
    shuf = inv.copy()
    fut_paid = shuf.paid_date > d  # payments after d: permute among themselves (all stay > d)
    shuf.loc[fut_paid, "paid_date"] = rng.permutation(shuf.loc[fut_paid, "paid_date"].to_numpy())
    fut = shuf.issue_date > d       # invoices issued after d: scramble amounts too
    shuf.loc[fut, "amount_usd"] = rng.permutation(shuf.loc[fut, "amount_usd"].to_numpy())
    past = inv.issue_date <= d
    pd.testing.assert_frame_equal(base[past], build_features(shuf, cust)[past])


def test_labels_censoring():
    inv = pd.DataFrame({"due_date": pd.to_datetime(["2026-11-01"] * 3 + ["2026-12-20"]),
                        "paid_date": pd.to_datetime(["2026-11-03", "2026-11-10", None, None])})
    y = labels(inv, ASOF)
    assert y.iloc[0] == 1 and y.iloc[1] == 0 and y.iloc[2] == 0 and np.isnan(y.iloc[3])


def test_columns_and_ranges(book):
    s, m, _ = book
    assert list(s.columns) == COLS
    assert s.amount_usd.is_monotonic_decreasing
    for c in ["p_lr", "p_beta", "p_surv", "p_ens", "p_paid_30d"]:
        assert s[c].between(0, 1).all(), c
    assert (s.beta_lo <= s.p_beta).all() and (s.p_beta <= s.beta_hi).all()
    assert set(s.grade) <= set("ABCDE")
    assert (s.is_overdue == (s.days_to_due < -3)).all()
    assert abs(sum(m["weights"].values()) - 1) < 1e-9
    json.dumps(m)  # metrics are JSON-serialisable


def test_every_model_beats_auc_065(book):
    _, m, _ = book
    for k in ["lr", "beta", "surv", "rules", "ens"]:
        assert m[k]["auc"] > 0.65, (k, m[k]["auc"])


def test_ensemble_brier_close_to_best_single(book):
    _, m, _ = book
    assert m["ens"]["brier"] <= min(m[k]["brier"] for k in ["lr", "beta", "surv", "rules"]) + 0.005


def test_thin_history_ci_is_wide(ledger):
    inv = ledger["invoices"]
    F = build_features(inv, ledger["customers"], pd.Series(pd.Timestamp(ASOF), index=inv.index))
    y = labels(inv, ASOF)
    bb = BetaBinomScorer().fit(F[y.notna()].assign(customer_id=inv.customer_id), y[y.notna()])
    thin = ledger["customers"].query("story == 'thin_history'").customer_id
    rows = F[inv.customer_id.isin(thin)].groupby(inv.customer_id).head(1)
    lo, hi = bb.interval(rows)
    assert ((hi - lo) > 0.3).all()


def test_halcyon_ranks_below_median(book):
    s, _, _ = book
    hal = s[s.customer_name == "Halcyon Hospitality Group"]
    assert len(hal) and (hal.p_ens < s.p_ens.median()).all()


def test_low_confidence_share(book):
    s, m, _ = book
    share = s.amount_usd[s.low_confidence].sum() / s.amount_usd.sum()
    policy = json.load(open("policy.json"))
    assert 0.10 <= share <= LOW_CONF_TARGET <= policy["max_low_conf_ar_share"]
    assert abs(share - m["low_conf_ar_share"]) < 1e-12


def test_ttp_sf_monotone(book, ledger):
    _, _, ttp = book
    ids = ledger["customers"].customer_id.to_numpy()
    t = np.arange(0, 181)
    S = ttp.sf(t, ids)
    assert S.shape == (len(ids), len(t))
    assert (np.diff(S, axis=1) <= 1e-12).all() and np.allclose(S[:, 0], 1)
    lam, rho = ttp.params(ids)
    assert lam.shape == rho.shape == (len(ids),) and (lam > 0).all() and (rho > 0).all()


def test_overdue_p30_capped_by_aging_curve(book):
    s, m, _ = book
    assert set(m["aging_p30"]) == {"0-30", "31-60", "61-90", "91-120"}
    assert (s.doubtful == (s.days_to_due < -60)).all() and s.doubtful.any()
    assert (s[s.is_overdue].p_paid_30d < 0.99).all()           # Weibull alone said ~1.000 for every overdue row
    assert (s[s.doubtful].p_paid_30d < 0.2).all()
