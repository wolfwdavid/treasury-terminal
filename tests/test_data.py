import time
from datetime import date, timedelta

import httpx
import pandas as pd
import pytest

from engine.contracts import ASOF
from engine.data import market
from engine.data.generator import CCY_SHARE, generate, month_index


@pytest.fixture(scope="module")
def ledger():
    return generate()


def _hash(ledger):
    return tuple(int(pd.util.hash_pandas_object(ledger[k].astype(str)).sum())
                 for k in ("customers", "invoices", "payables", "cash_history")) + (ledger["opening_cash"],)


def test_size_and_currency_mix(ledger):
    inv = ledger["invoices"]
    assert 3000 <= len(inv) <= 4000
    mix = inv.currency.value_counts(normalize=True)
    for ccy, share in CCY_SHARE.items():
        assert abs(mix[ccy] - share) <= 0.03, (ccy, mix[ccy])


def test_deterministic_and_fast(ledger):
    t = time.time()
    again = generate(seed=42)
    assert time.time() - t < 3
    assert _hash(again) == _hash(ledger)
    assert _hash(generate(seed=7)) != _hash(ledger)


def test_halcyon_drift(ledger):
    inv, cust = ledger["invoices"], ledger["customers"]
    cid = cust.loc[cust.name == "Halcyon Retail", "customer_id"].item()
    h = inv[(inv.customer_id == cid) & inv.paid_date.notna()]
    late = (h.paid_date - h.due_date).dt.days
    m = month_index(h.issue_date)
    assert late[m >= 19].mean() - late[m <= 12].mean() >= 6


def test_other_stories(ledger):
    inv, cust = ledger["invoices"], ledger["customers"].set_index("name")
    paid = inv[inv.paid_date.notna()].assign(late=lambda d: (d.paid_date - d.due_date).dt.days,
                                             m=lambda d: month_index(d.issue_date))
    nw = paid[paid.customer_id == cust.loc["Northwind Logistics", "customer_id"]]
    assert nw[nw.m >= 19].late.mean() < nw[nw.m <= 12].late.mean() - 3
    kaito = cust.loc["Kaito Trading KK"]
    assert kaito.currency == "JPY" and kaito.sigma_late >= 2.9 * cust.sigma_late.median()
    counts = inv.customer_id.value_counts()
    thin = cust[cust.story == "thin_history"].customer_id
    assert len(thin) == 2 and (counts.reindex(thin, fill_value=0) < 4).all()


def test_open_invoices_and_asof(ledger):
    inv, asof = ledger["invoices"], pd.Timestamp(ASOF)
    assert (inv.issue_date <= asof).all()
    assert (inv.paid_date.dropna() <= asof).all()
    assert inv.paid_date.isna().sum() > 0
    assert (~inv.disputed_at_issue).all()
    assert ((inv.amount * inv.fx_rate_at_issue - inv.amount_usd).abs() < 0.01).all()


def test_cash_story(ledger):
    """idle cash ~ $7-9M; history ends at opening_cash and never goes negative; big outflows in weeks 5-8."""
    pay, asof = ledger["payables"], pd.Timestamp(ASOF)
    week = ((pay.due_date - (asof + pd.Timedelta(days=3))).dt.days // 7 + 1).clip(lower=1)
    fwd = pay[(pay.due_date > asof) & (week <= 13)]
    buffer = 2 * fwd.amount_usd.sum() / 13
    assert 7e6 <= ledger["opening_cash"] - buffer <= 9e6
    hist = ledger["cash_history"]
    assert hist.balance_usd.iloc[-1] == pytest.approx(ledger["opening_cash"])
    assert hist.balance_usd.min() > 0
    lumps = fwd[(fwd.amount_usd >= 1.5e6) & week[fwd.index].between(5, 8)]
    assert set(lumps.category) >= {"tax", "debt"}


# ---------------------------------------------------------------- market
def test_network_failure_falls_back_to_snapshot(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise httpx.ConnectError("network disabled in test")

    monkeypatch.setattr(httpx.Client, "send", boom)
    monkeypatch.setattr(market, "RAW_DIR", tmp_path)  # empty cache -> must use the committed snapshot
    snap = market.load_snapshot()

    m = market.fetch_all(timeout=0.5)
    assert all(not s["ok"] for s in m["sources"])
    assert m["tbills"] == snap["tbills"] and m["rates"] == snap["rates"]
    assert len(m["fx_hist"]) > 200 and {"DTB3", "DTB4WK", "DFF"} <= set(m["rate_hist"].columns)

    # staleness is judged by data age, not fetch failure: a month later every source is stale
    monkeypatch.setattr(market, "_today", lambda: date.fromisoformat(snap["asof"]) + timedelta(days=30))
    assert all(s["stale"] for s in market.fetch_all(timeout=0.5)["sources"])


def test_to_json_shape():
    j = market.to_json(market.load_snapshot())
    assert len(j["spark"]["DTB3"]) == 60 and len(j["spark"]["EURUSD"]) == 60 and 0 < len(j["spark"]["SOFR"]) <= 30
    assert j["trends"]["DTB3"]["dir"] in {"up", "down", "flat"}
    assert 0.5 < j["fx_pairs"]["EURUSD"] < 2 and j["fx_pairs"]["USDJPY"] > 50  # inverted correctly


def test_live_tbills():
    m = market.fetch_all()
    src = {s["key"]: s for s in m["sources"]}
    if not src["tbills"]["ok"]:
        pytest.skip("Treasury unreachable")
    for k in ("4w", "13w", "26w"):
        assert 0 < m["tbills"][k]["cey"] < 15
