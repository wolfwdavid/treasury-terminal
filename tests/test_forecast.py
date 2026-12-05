"""M3 Forecast & Risk. Uses a stub TTP (per-customer Weibull, rho=1.5, lam from mean days-to-pay) so it runs
without engine.scoring; market comes from the saved snapshot (offline)."""
from math import gamma

import numpy as np
import pandas as pd
import pytest

from engine.contracts import ASOF
from engine.data.generator import generate
from engine.data.market import load_snapshot
from engine.forecast.collections import collections
from engine.forecast.fx import fx_risk
from engine.forecast.ladder import evaluate_ladder, recommend_ladder
from engine.forecast.montecarlo import forecast_13w
from engine.forecast.twcf import billing_kernel, deterministic, load_policy, open_book, week_edges
from engine.forecast.variance import backtest


class StubTTP:
    def __init__(self, invoices, rho=1.5):
        paid = invoices.dropna(subset=["paid_date"])
        d = (paid.paid_date - paid.issue_date).dt.days
        self.rho, g = rho, gamma(1 + 1 / rho)                          # Weibull mean = lam * Gamma(1 + 1/rho)
        self.lam = (d.groupby(paid.customer_id).mean() / g).to_dict()
        self.default = d.mean() / g

    def params(self, customer_ids):
        lam = np.array([self.lam.get(c, self.default) for c in customer_ids], float)
        return lam, np.full(len(lam), self.rho)

    def sf(self, t, customer_ids):
        lam, rho = self.params(customer_ids)
        return np.exp(-(np.asarray(t, float)[None, :] / lam[:, None]) ** rho[:, None])


def stub_scores(ledger, asof=ASOF):
    ob = open_book(ledger["invoices"], asof)
    asof = pd.Timestamp(asof)
    return ob.assign(customer_name=ob.customer_id, p_ens=0.8, age_days=(asof - ob.issue_date).dt.days,
                     days_to_due=(ob.due_date - asof).dt.days)[
        ["invoice_id", "customer_id", "customer_name", "currency", "amount_usd", "issue_date", "due_date",
         "age_days", "days_to_due", "p_ens"]]


@pytest.fixture(scope="module")
def world():
    ledger = generate()
    market = load_snapshot()
    ttp = StubTTP(ledger["invoices"])
    scores = stub_scores(ledger)
    fc = forecast_13w(ledger, scores, ttp, market)
    return ledger, market, ttp, scores, fc


def test_week_grid_and_weekend_rollover():
    edges, starts = week_edges(ASOF)
    assert starts[0] == pd.Timestamp("2026-12-07") and starts[0].weekday() == 0
    assert edges[1] == 9 and edges[-1] == 93                           # Sat 12/5 .. Sun 12/13 is week 1
    ledger = generate()
    sat = pd.DataFrame({"item_id": ["X"], "category": ["tax"], "currency": ["USD"], "amount": [1e6],
                        "amount_usd": [1e6], "due_date": [pd.Timestamp("2026-12-05")]})
    base = deterministic(ledger, StubTTP(ledger["invoices"]), ASOF, {"USD": 1, "EUR": 1.08, "GBP": 1.27, "JPY": 0.0067})
    ledger2 = {**ledger, "payables": pd.concat([ledger["payables"], sat], ignore_index=True)}
    plus = deterministic(ledger2, StubTTP(ledger["invoices"]), ASOF, {"USD": 1, "EUR": 1.08, "GBP": 1.27, "JPY": 0.0067})
    assert plus["disb"][0] - base["disb"][0] == pytest.approx(1e6)


def test_billing_kernel_conserves_mass():
    edges, _ = week_edges(ASOF)
    K = billing_kernel(np.array([1e-3, 40.0]), np.array([1.5, 1.5]), edges)
    assert K.shape == (2, 13, 13)
    assert np.allclose(K[0].sum(axis=1), 1.0)                          # instant payer: all received
    assert np.all(K[1].sum(axis=1) <= 1 + 1e-12) and np.allclose(np.tril(K[1], -1), 0)   # no receipt before billing


def test_forecast_shape_and_bands(world):
    *_, fc = world
    assert len(fc["weeks"]) == 13 and fc["paths"].shape == (5000, 13)
    for w in fc["weeks"]:
        assert w["p5"] <= w["p50"] <= w["p95"]
    assert fc["cash_at_risk"] <= min(w["p5"] for w in fc["weeks"])
    assert len(fc["actuals"]) == 4


def test_mc_p50_matches_deterministic(world):
    *_, fc = world
    gross = np.cumsum([w["receipts"] + w["disbursements"] for w in fc["weeks"]])
    gap = np.array([abs(w["p50"] - w["end_det"]) for w in fc["weeks"]]) / gross
    assert gap.max() < 0.03 and fc["mc_p50_gap"] == pytest.approx(gap.max())


def test_buffer_is_two_weeks_of_gross_disbursements(world):
    *_, fc = world
    avg = np.mean([w["disbursements"] for w in fc["weeks"]])
    assert fc["buffer"] == pytest.approx(load_policy()["min_buffer_weeks"] * avg)


@pytest.mark.parametrize("seed", [41, 42, 43])
def test_ladder_never_breaches_buffer(seed):
    ledger, market = generate(seed=seed), load_snapshot()
    fc = forecast_13w(ledger, stub_scores(ledger), StubTTP(ledger["invoices"]), market, n_paths=2000)
    lad = recommend_ladder(fc, market, None)
    p5 = np.array([w["p5"] for w in fc["weeks"]])
    locked = np.array([sum(l["amount"] for l in lad["legs"] if l["weeks"] >= t) for t in range(1, 14)])
    assert np.all((p5 - locked >= lad["buffer"] - 1) | (locked == 0))   # a week already under buffer gets no locks
    assert evaluate_ladder(lad["legs"], fc)["ok"]
    assert all(l["amount"] <= load_policy()["max_single_action_usd"] for l in lad["legs"])


def test_ladder_pricing_and_pickup(world):
    ledger, market, ttp, scores, fc = world
    fc2 = forecast_13w({**ledger, "opening_cash": ledger["opening_cash"] + 2e6}, scores, ttp, market, n_paths=2000)
    lad = recommend_ladder(fc2, market, None)
    assert lad["legs"] and lad["pickup_usd"] > 0                       # CEY > deposit rate in the snapshot
    pol = load_policy()
    for l in lad["legs"]:
        assert l["price"] == pytest.approx(100 * (1 - l["bdr"] / 100 * 7 * l["weeks"] / 360))
        assert l["face"] == pytest.approx(l["amount"] / l["price"] * 100)
        r365 = pol["deposit_rate"] * 365 / 360
        assert l["pickup_usd"] == pytest.approx(l["amount"] * (l["cey"] / 100 - r365) * 7 * l["weeks"] / 365)
    assert 0 <= lad["p_breach"] <= 1


def test_invest_all_idle_cash_is_blocked(world):
    *_, fc = world
    idle = fc["opening_cash"] - fc["buffer"]
    res = evaluate_ladder([{"tenor": "TBILL_13W", "amount": idle}], fc)
    assert not res["ok"] and res["shortfall"] > 0 and 1 <= res["worst_week"] <= 13
    assert evaluate_ladder([{"tenor": "MMF", "amount": idle}], fc)["shortfall"] < res["shortfall"]


def test_variance_waterfall_sums(world):
    ledger, _, ttp, *_ = world
    v = backtest(ledger, ttp, ASOF, 4)
    wf = {x["label"]: x["value"] for x in v["waterfall"]}
    assert abs(sum(x["value"] for x in v["waterfall"][:-1]) - v["waterfall"][-1]["value"]) < 1
    assert wf["Actual receipts"] == pytest.approx(sum(w["actual"] for w in v["weeks"]))
    assert len(v["weeks"]) == 4 and v["wape"] >= 0
    assert all(abs(c["variance"]) < 1 for c in v["by_category"] if c["category"].startswith("Paid:"))


def test_fx_var(world):
    ledger, market, _, scores, _ = world
    r = fx_risk(ledger, scores, market)
    assert r["var99"] > r["var95"] > 0
    assert {e["ccy"] for e in r["exposure"]} == {"EUR", "GBP", "JPY"}
    # horizon match: AP counted only if due in (asof, asof+match_days], a subset of the 13w window
    pay, t0 = ledger["payables"], pd.Timestamp(ASOF)
    eur_ap = pay[(pay.currency == "EUR") & (pay.due_date > t0) & (pay.due_date <= t0 + pd.Timedelta(days=r["match_days"]))]
    eur = next(e for e in r["exposure"] if e["ccy"] == "EUR")
    assert eur["ap_usd"] == pytest.approx(eur_ap.amount.sum() * market["fx_spot"]["EUR"])
    assert all(e["ap_usd"] <= e["ap_13w_usd"] + 1e-6 and e["net_usd"] == e["ar_usd"] - e["ap_usd"] for e in r["exposure"])
    for e in r["exposure"]:
        assert e["net_usd"] == pytest.approx(e["ar_usd"] - e["ap_usd"]) and e["vol_ann"] > 0


def test_collections_carry(world):
    _, market, ttp, scores, _ = world
    rows = collections(scores, market, top=10, ttp=ttp)
    assert len(rows) == 10
    assert [r["carry_cost"] for r in rows] == sorted((r["carry_cost"] for r in rows), reverse=True)
    r = rows[0]
    assert r["carry_cost"] == pytest.approx(r["amount_usd"] * r["p_late"] * r["exp_days_late"]
                                            * market["rates"]["EFFR"] / 100 / 360)
    for x in rows:  # overdue past grace: certain to be late; otherwise 1 - P(on-time)
        assert x["p_late"] == (1.0 if x["days_overdue"] > 3 else pytest.approx(1 - x["p_ens"]))
    assert all(x["exp_days_late"] >= x["days_overdue"] for x in rows)
    # doubtful rows carry the aging-capped P(paid 30d), so the agent never quotes p_ens for a 60+ dpd invoice
    assert all(x["p_paid_30d"] < 0.2 for x in rows if x["action"] == "escalate_credit_hold")


def test_doubtful_hazard_spreads_recovery(world):
    ledger, market, ttp, scores, fc = world
    inv, h = scores.invoice_id.iloc[0], 0.002
    det = deterministic(ledger, ttp, ASOF, market["fx_spot"], ids=[inv], hazard={inv: h})
    assert det["receipts_ar"].sum() == pytest.approx(det["ar"].usd.iloc[0] * (1 - np.exp(-h * det["edges"][-1])))
    old = scores.days_to_due < -30
    fc2 = forecast_13w(ledger, scores.assign(doubtful=False, p_paid_30d=0.05), ttp, market, n_paths=2000)
    assert old.any() and fc2["weeks"][0]["receipts"] < fc["weeks"][0]["receipts"] and fc2["mc_p50_gap"] < 0.03


def test_vendor_ap_and_pos_in_forecast(world):
    """Disbursements = payables + vendor Tue/Thu runs (held excluded); receipts = wholesale AR + retail POS."""
    ledger, market, *_ , fc = world
    sched = fc["ap_schedule"]
    assert sched.hold.sum() == 4 and (sched.loc[sched.hold, "cash_usd"] == 0).all()
    assert all(pd.Timestamp(d).weekday() in (1, 3) for d in sched.pay_date)
    for w in fc["weeks"]:
        assert w["disbursements"] == pytest.approx(w["disb_vendor"] + w["disb_other"])
        assert w["receipts"] == pytest.approx(w["receipts_ar"] + w["receipts_pos"])
        assert w["disb_vendor"] >= w["disb_vendor_open"] >= 0 and w["receipts_pos"] > 0
    open_total = sum(w["disb_vendor_open"] for w in fc["weeks"])
    assert open_total == pytest.approx(sched.cash_usd.sum(), rel=1e-9)          # whole open book lands in 13 weeks
    assert sum(w["held_usd"] for w in fc["weeks"]) == pytest.approx(sched.loc[sched.hold, "amount_usd"].sum())
    assert fc["pos"]["paths_weekly"].shape == (5000, 13)
