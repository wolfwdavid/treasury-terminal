import json
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

from engine.contracts import ASOF
from engine.data import market
from engine.ap.calendar import is_run_day
from engine.data.generator import CCY_SHARE, PO_PRICES, generate, month_index, paper_invoices, vendor_payment


@pytest.fixture(scope="module")
def ledger():
    return generate()


def _hash(ledger):
    return tuple(int(pd.util.hash_pandas_object(ledger[k].astype(str)).sum())
                 for k in ("customers", "invoices", "payables", "cash_history", "pos_sales", "vendors", "vendor_invoices")
                 ) + (ledger["opening_cash"],)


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
    cid = cust.loc[cust.name == "Halcyon Hospitality Group", "customer_id"].item()
    h = inv[(inv.customer_id == cid) & inv.paid_date.notna()]
    late = (h.paid_date - h.due_date).dt.days
    m = month_index(h.issue_date)
    assert late[m >= 19].mean() - late[m <= 12].mean() >= 6


def test_other_stories(ledger):
    inv, cust = ledger["invoices"], ledger["customers"].set_index("name")
    paid = inv[inv.paid_date.notna()].assign(late=lambda d: (d.paid_date - d.due_date).dt.days,
                                             m=lambda d: month_index(d.issue_date))
    nw = paid[paid.customer_id == cust.loc["Northwind Catering", "customer_id"]]
    assert nw[nw.m >= 19].late.mean() < nw[nw.m <= 12].late.mean() - 3
    kaito = cust.loc["Kaito Foods KK"]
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
    """idle cash ~ $7-9M once vendor AP is projected at its recent Tue/Thu run rate; history ends at opening_cash and
    never goes negative; big outflows in weeks 5-8."""
    pay, asof = ledger["payables"], pd.Timestamp(ASOF)
    week = ((pay.due_date - (asof + pd.Timedelta(days=3))).dt.days // 7 + 1).clip(lower=1)
    fwd = pay[(pay.due_date > asof) & (week <= 13)]
    vp = vendor_payment(ledger["vendor_invoices"], ledger["vendors"])
    vendor_weekly = vp.pay_usd[(vp.pay_date <= asof) & (vp.pay_date > asof - pd.Timedelta(weeks=8))].sum() / 8
    buffer = 2 * (fwd.amount_usd.sum() / 13 + vendor_weekly)
    assert 7e6 <= ledger["opening_cash"] - buffer <= 9e6
    hist = ledger["cash_history"]
    assert hist.balance_usd.iloc[-1] == pytest.approx(ledger["opening_cash"])
    assert hist.balance_usd.min() > 0
    lumps = fwd[(fwd.amount_usd >= 1.5e6) & week[fwd.index].between(5, 8)]
    assert set(lumps.category) >= {"tax", "debt"}
    assert "ap" not in set(pay.category)                       # vendor AP lives in vendor_invoices
    # open invoices already cover the next 3 weeks of payment runs at roughly the run rate
    nxt = vp.pay_usd[(ledger["vendor_invoices"].status == "open") & (vp.pay_date <= asof + pd.Timedelta(weeks=3))].sum()
    assert 0.7 <= nxt / (3 * vendor_weekly) <= 1.3


def test_pos_sales(ledger):
    pos, asof = ledger["pos_sales"], pd.Timestamp(ASOF)
    assert pos.store_id.nunique() == 6 and pos.date.max() == asof and pos.date.min() <= asof - pd.DateOffset(months=24)
    open_days = pos[pos.sales_usd > 0]
    assert open_days.groupby("store_id").sales_usd.mean().between(25_000, 45_000).all()
    dow = open_days.groupby(open_days.date.dt.weekday).sales_usd.mean()
    assert dow[5] > dow[4] > dow[0] and dow[0] == dow.min()      # Sat > Fri > Mon (lowest)
    day = pos.groupby("date").sales_usd.sum()
    assert day[pd.Timestamp("2025-11-26")] > 1.4 * day[pd.Timestamp("2025-11-19")]   # day before Thanksgiving
    assert day[pd.Timestamp("2025-12-25")] == 0                                      # closed
    lag = np.busday_count(pos.date.values.astype("datetime64[D]"), pos.settle_date.values.astype("datetime64[D]"))
    assert set(np.unique(lag)) <= {1, 2} and np.is_busday(pos.settle_date.values.astype("datetime64[D]")).all()
    assert pos.card_share.between(0.75, 0.95).all()


def test_vendor_invoices(ledger):
    vi, v, asof = ledger["vendor_invoices"], ledger["vendors"], pd.Timestamp(ASOF)
    assert set(v.terms_days) == {30, 45} and (v.discount_pct > 0).any() and set(v.category) >= {"beef", "pork", "poultry", "lamb"}
    weekly = vi.groupby("vendor_id").size() / ((asof - vi.invoice_date.min()).days / 7)
    assert weekly.between(3, 6).all()
    assert (vi.invoice_date <= asof).all() and (vi.received_date <= asof).all() and (vi.received_date >= vi.invoice_date).all()
    totals = vi.lines.map(lambda ls: round(sum(ln["qty_lb"] * ln["unit_price"] for ln in ls), 2))
    assert (totals == vi.amount_usd).all()
    paid = vi[vi.status == "paid"]
    assert paid.paid_date.map(is_run_day).all()                                  # Tue/Thu runs, no bank holidays
    assert (paid.paid_date <= paid.due_date).all() and (paid.paid_date <= asof).all() and vi.paid_date.notna().eq(vi.status == "paid").all()
    disc = paid.vendor_id.map(v.set_index("vendor_id").discount_pct) > 0
    assert (paid[disc].paid_date <= paid[disc].invoice_date + pd.Timedelta(days=10)).all()   # 2/10 discounts taken
    assert set(vi.source) == {"ERP", "PAPER"}
    changed = v[v.bank_changed_at.notna()]                                       # one bank-change fraud scenario
    assert list(changed.vendor_id) == ["V07"] and (changed.bank_changed_at == asof.normalize() - pd.Timedelta(days=3)).all()
    assert ((vi.vendor_id == "V07") & (vi.status == "open")).any()


def test_planted_ap_exceptions(ledger):
    vi = ledger["vendor_invoices"]
    paid, op = vi[vi.status == "paid"], vi[vi.status == "open"]
    clean = lambda d: (d.received_qty_lb == d.po_qty_lb) & d.warehouse_signed & d.driver_signed & d.lines.map(
        lambda ls: all(ln["unit_price"] == PO_PRICES[ln["sku"]] for ln in ls))
    assert clean(paid).all() and not paid.duplicated(["vendor_id", "invoice_no"]).any()
    bad = op[~clean(op)]
    assert len(bad) == 3
    short = bad[bad.received_qty_lb < bad.po_qty_lb].iloc[0]
    assert (short.po_qty_lb, short.received_qty_lb) == (500, 460) and short.lines[0]["qty_lb"] == 500
    priced = bad[bad.lines.map(lambda ls: any(ln["unit_price"] != PO_PRICES[ln["sku"]] for ln in ls))].iloc[0]
    ln = priced.lines[0]
    assert ln["unit_price"] == pytest.approx(PO_PRICES[ln["sku"]] * 1.06, abs=0.01)
    assert (~bad.warehouse_signed).sum() == 1
    dup = op[op.duplicated(["vendor_id", "invoice_no"], keep=False)]
    assert len(dup) == 2 and set(dup.source) == {"ERP", "PAPER"} and dup.amount_usd.nunique() == 1


def test_paper_invoice_samples(ledger):
    path = Path(__file__).resolve().parents[1] / "data" / "samples" / "paper_invoices.json"
    assert json.loads(path.read_text(encoding="utf-8"))["invoices"] == json.loads(json.dumps(paper_invoices(ledger)))
    s = paper_invoices(ledger)
    assert [x["source"] for x in s] == ["PAPER"] * 3 and all(x["status"] == "open" for x in s)
    assert [(x["po_qty_lb"] - x["received_qty_lb"], x["warehouse_signed"]) for x in s] == [(0, True), (40, True), (0, False)]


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


# ---------------------------------------------------------------- meat reference data (USDA LMR + FRED)
def test_usda_parsers_take_latest_and_strip_commas():
    beef = json.dumps({"results": [
        {"report_date": "12/03/2026", "choice_600_900_current": "1,360.10", "select_600_900_current": "350.00"},
        {"report_date": "12/04/2026", "choice_600_900_current": "363.59", "select_600_900_current": "348.69"},
        {"report_date": "12/02/2026", "choice_600_900_current": None, "select_600_900_current": "1.0"}]})  # blank -> dropped
    piece, d = market._p_usda_beef(beef)
    assert d == piece["report_date"] == "2026-12-04"
    assert (piece["beef_choice_cwt"], piece["beef_select_cwt"]) == (363.59, 348.69)
    assert piece["beef_hist"] == [{"date": "2026-12-03", "value": 1360.10}, {"date": "2026-12-04", "value": 363.59}]
    pork, d = market._p_usda_pork(json.dumps({"results": [{"report_date": "12/04/2026", "pork_carcass": "68.54"}]}))
    assert pork == {"pork_cutout_cwt": 68.54} and d == "2026-12-04"
    with pytest.raises(IndexError):  # no report in the window -> caller falls back to cache/snapshot
        market._p_usda_pork(json.dumps({"results": []}))


def test_meat_snapshot_fallback_and_json(monkeypatch, tmp_path):
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("offline")))
    monkeypatch.setattr(market, "RAW_DIR", tmp_path)
    snap = market.load_snapshot()
    m = market.fetch_all(timeout=0.5)
    assert m["meat"] == snap["meat"]
    src = {s["key"]: s for s in m["sources"]}
    assert {"usda_beef", "usda_pork", "fred_meat"} <= set(src) and not src["usda_beef"]["ok"]
    meat = m["meat"]
    assert 100 < meat["beef_choice_cwt"] < 1000 and 20 < meat["pork_cutout_cwt"] < 300
    assert meat["beef_choice_cwt"] >= meat["beef_select_cwt"]  # Choice trades over Select
    assert set(meat["fred"]) == set(market.FRED_MEAT) and all(v["value"] > 0 for v in meat["fred"].values())
    j = market.to_json(m)
    assert j["meat"]["report_date"] == meat["report_date"] and len(j["spark"]["BEEF"]) == len(meat["beef_hist"]) > 20
    assert j["trends"]["BEEF"]["dir"] in {"up", "down", "flat"}
