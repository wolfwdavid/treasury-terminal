import json

import pytest

from engine.contracts import GRACE_DAYS
from engine.data.generator import generate
from engine.trends.delta import diff, tier_alerts
from engine.trends.detect import detect_all


@pytest.fixture(scope="module")
def ledger():
    return generate()


@pytest.fixture(scope="module")
def trends(ledger):
    return detect_all(ledger, {"trends": {"DTB3": {"slope_bp_per_month": 1, "dir": "flat"}}})


def _cust(trends, cid):
    return next(c for c in trends["customers"] if c["customer_id"] == cid)


def test_halcyon_alarms_before_ontime_drop(trends):
    h = _cust(trends, "C001")
    assert h["status"] == "alarm"
    assert h["lead_invoices"] is not None and h["lead_invoices"] >= 1
    assert h["cusum"][h["alarm_idx"]] > h["threshold"]


@pytest.mark.parametrize("seed,min_lead", [(42, 4), (7, 3), (123, 3)])
def test_halcyon_lead_and_ends_late(seed, min_lead):
    tr = detect_all(generate(seed=seed), {"trends": {}})
    h = _cust(tr, "C001")
    assert h["status"] == "alarm" and h["lead_invoices"] >= min_lead
    assert sum(d <= GRACE_DAYS for d in h["days_late"][-6:]) < 3   # on-time rate < 50% over the last 6


def test_stable_customers_rarely_alarm(ledger, trends):
    story = ledger["customers"].set_index("customer_id").story
    stable = [c for c in trends["customers"] if story[c["customer_id"]] is None]
    assert len(stable) >= 20
    assert sum(c["status"] != "alarm" for c in stable) / len(stable) >= 0.9


def test_northwind_improving_and_thin_skipped(trends):
    nw = _cust(trends, "C002")
    assert nw["status"] == "improving" and nw["slope"] < 0
    ids = {c["customer_id"] for c in trends["customers"]}
    assert not {"C039", "C040"} & ids


def test_dso_series_and_json(trends):
    rows = trends["dso"]
    assert len(rows) == 52
    for r in rows:
        assert r["add"] == pytest.approx(r["dso"] - r["bpdso"], abs=0.02)
        assert 0 < r["bpdso"] <= r["dso"] < 120
    assert trends["market_trends"]["DTB3"]["dir"] == "flat"
    json.dumps(trends)  # snapshot must be serialisable


def _snap(p5=9e6, buffer=8e6, investable=0.0, scores=(), customers=(), eurusd=1.05, kpis=None, net_eur=1e6):
    return {
        "asof": "2026-12-04",
        "kpis": {"buffer": buffer, "investable": investable, **(kpis or {})},
        "forecast": {"buffer": buffer, "weeks": [
            {"week": 1, "week_start": "2026-12-07", "p5": 9e6},
            {"week": 2, "week_start": "2026-12-14", "p5": p5},
            {"week": 3, "week_start": "2026-12-21", "p5": 1e6}]},   # beyond 14 days: never FLASH
        "scores": list(scores),
        "trends": {"customers": list(customers)},
        "market": {"fx_pairs": {"EURUSD": eurusd, "GBPUSD": 1.27, "USDJPY": 150.0}},
        "fx": {"exposure": [{"ccy": "EUR", "net_usd": net_eur}]},
    }


def _score(cid, amt, p):
    return {"invoice_id": f"INV-{cid}", "customer_id": cid, "customer_name": cid, "amount_usd": amt, "p_ens": p}


def _tr(cid, status):
    return {"customer_id": cid, "name": cid, "status": status, "alarm_idx": 5, "slope": 1.2, "lead_invoices": 3}


def tiers(alerts):
    return sorted((a["tier"], a["code"]) for a in alerts)


def test_tier_rules_exact():
    assert tier_alerts(_snap()) == []
    assert tiers(tier_alerts(_snap(p5=7e6))) == [("FLASH", "BUFFER_P5")]
    s = _snap(scores=[_score("A", 300e3, 0.4), _score("B", 300e3, 0.6), _score("C", 200e3, 0.1)])
    assert tiers(tier_alerts(s)) == [("PRIORITY", "BIG_INVOICE_RISK")]
    assert tiers(tier_alerts(_snap(customers=[_tr("A", "alarm"), _tr("B", "watch")]))) == [("PRIORITY", "CUSUM")]
    assert tiers(tier_alerts(_snap(investable=500e3))) == [("ROUTINE", "INVESTABLE")]
    assert tier_alerts(_snap(investable=499e3)) == []
    assert tiers(tier_alerts(_snap(eurusd=1.03), prev=_snap(eurusd=1.05))) == [("ROUTINE", "FX_MOVE")]
    assert tier_alerts(_snap(eurusd=1.055), prev=_snap(eurusd=1.05)) == []


def test_diff_tags():
    assert diff(None, _snap()) == []
    prev = _snap(scores=[_score("A", 1e5, 0.8), _score("B", 1e5, 0.4), _score("C", 1e5, 0.5)],
                 customers=[_tr("A", "watch")], kpis={"dso": 40.0, "operating_cash": 10e6})
    cur = _snap(scores=[_score("A", 1e5, 0.4), _score("B", 1e5, 0.7), _score("C", 1e5, 0.53)],
                customers=[_tr("A", "alarm")], kpis={"dso": 44.0, "operating_cash": 10.1e6}, eurusd=1.03)
    d = diff(prev, cur)
    got = {(x["kind"], x["subject"]): x["tag"] for x in d}
    assert got == {("customer", "A"): "ESCALATED", ("customer", "B"): "IMPROVED",
                   ("kpi", "dso"): "ESCALATED", ("fx", "EURUSD"): "ESCALATED"}
    assert [x["subject"] for x in d[:2]] == ["A", "B"]          # customer cards lead, severity first
    assert (d[0]["from"], d[0]["to"]) == ("80%", "40%")


def test_diff_customer_cards():
    # open-$-weighted p: A = (0.9*1e5 + 0.3*3e5)/4e5 = 45% -> 43%: below P_MOVE, but already in alarm and slipping
    prev = _snap(scores=[_score("A", 1e5, 0.9), _score("A", 3e5, 0.3)] + [_score(c, 1e5, 0.5) for c in "BCDEF"],
                 customers=[_tr("A", "alarm"), _tr("B", "alarm"), _tr("G", "watch")])
    cur = _snap(scores=[_score("A", 1e5, 0.82), _score("A", 3e5, 0.3)] + [_score(c, (i + 1) * 1e5, 0.6)
                                                                            for i, c in enumerate("BCDEF")],
                customers=[_tr("A", "alarm"), _tr("B", "improving"), _tr("G", "alarm")])
    d = [x for x in diff(prev, cur) if x["kind"] == "customer"]
    assert len(d) == 4                                           # capped
    assert [(x["subject"], x["tag"]) for x in d[:3]] == [("A", "ESCALATED"), ("B", "IMPROVED"), ("G", "ESCALATED")]
    assert (d[0]["from"], d[0]["to"]) == ("45%", "43%") and d[2]["from"] is None   # sev 2, then by $ exposure
    assert d[3]["subject"] == "F"                                # +10pp movers ranked by $ exposure
