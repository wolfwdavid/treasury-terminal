import time

import pandas as pd
import pytest

from engine.data.generator import generate
from engine.quality import CHECKS, DIMENSIONS, gate, run_checks

T = pd.Timestamp


def _vi(**over):
    base = dict(invoice_no="A-1", vendor_id="V01", po_no="PO-1", invoice_date=T("2026-11-02"),
                received_date=T("2026-11-02"), due_date=T("2026-12-17"), amount_usd=1000.0,
                lines=[{"sku": "BF-RIB", "desc": "ribeye", "qty_lb": 100, "unit_price": 10.0}],
                po_qty_lb=100, received_qty_lb=100, warehouse_signed=True, driver_signed=True,
                source="ERP", status="open", paid_date=pd.NaT)
    return base | over


def _ledger(vi_rows=None, inv_rows=None, pos=None, cash=None, vendors=None):
    customers = pd.DataFrame([dict(customer_id="C1", name="A", currency="USD", terms_days=30, credit_limit=1e5)])
    inv = dict(invoice_id="I1", customer_id="C1", currency="USD", amount=100.0, amount_usd=100.0,
               issue_date=T("2026-10-01"), due_date=T("2026-10-31"), paid_date=T("2026-10-30"), fx_rate_at_issue=1.0)
    vendors = vendors if vendors is not None else pd.DataFrame(
        [dict(vendor_id="V01", name="B", category="beef", terms_days=45, discount_pct=0.0, discount_days=0, address="x")])
    return {"customers": customers,
            "invoices": pd.DataFrame(inv_rows or [inv]),
            "vendors": vendors,
            "vendor_invoices": pd.DataFrame(vi_rows or [_vi()]),
            "payables": pd.DataFrame([dict(item_id="P1", category="rent", currency="USD", amount=5.0, amount_usd=5.0,
                                           due_date=T("2026-12-01"))]),
            "pos_sales": pos if pos is not None else pd.DataFrame(
                [dict(date=T("2026-11-01"), store_id="S1", store_name="s", sales_usd=100.0, card_share=0.8,
                      settle_date=T("2026-11-03"))]),
            "cash_history": cash if cash is not None else pd.DataFrame(
                {"date": pd.date_range("2026-11-01", periods=3), "balance_usd": [1.0, 2.0, 3.0]})}


def _check(q, cid):
    return next(r for r in q["checks"] if r["id"] == cid)


def test_registry_covers_all_dimensions_and_unique_ids():
    assert {c.dimension for c in CHECKS} == set(DIMENSIONS)
    assert len({c.id for c in CHECKS}) == len(CHECKS) >= 25


def test_clean_ledger_passes_everything_applicable():
    q, rs = run_checks(_ledger())
    assert all(r["status"] in ("pass", "n/a") for r in q["checks"]), [r["id"] for r in q["checks"] if r["status"] not in ("pass", "n/a")]
    assert q["overall"]["score"] == 100.0 and q["overall"]["grade"] == "A"
    assert rs["vendor_invoices"].dq_score.eq(1.0).all()


def test_completeness_signatures_and_cash_gaps():
    cash = pd.DataFrame({"date": [T("2026-11-01"), T("2026-11-03")], "balance_usd": [1.0, 2.0]})
    q, rs = run_checks(_ledger(vi_rows=[_vi(driver_signed=False)], cash=cash))
    assert _check(q, "AP-C2")["status"] == "fail" and _check(q, "AP-C2")["examples"] == ["A-1/ERP"]
    assert _check(q, "CH-C1")["examples"] == ["2026-11-02"]


def test_validity_ar_paid_before_issue_is_critical():
    inv = dict(invoice_id="I1", customer_id="C1", currency="USD", amount=100.0, amount_usd=100.0,
               issue_date=T("2026-10-01"), due_date=T("2026-10-31"), paid_date=T("2026-09-01"), fx_rate_at_issue=1.0)
    q, rs = run_checks(_ledger(inv_rows=[inv]))
    assert _check(q, "AR-V2")["status"] == "fail"
    assert rs["invoices"].set_index("id").loc["I1", "critical"]


def test_accuracy_line_sum_and_usda_band():
    q, _ = run_checks(_ledger(vi_rows=[_vi(amount_usd=1000.5)]))
    assert _check(q, "AP-A1")["failed"] == 1
    assert _check(q, "AP-A2")["status"] == "n/a"   # no USDA reference -> not scored
    # ribeye at $10/lb vs $370/cwt choice cutout = 2.7x: in band; $20/lb = 5.4x: out of band
    refs = {"usda_beef_choice_cwt": 370.0, "report_date": "2026-12-04"}
    rows = [_vi(), _vi(invoice_no="A-2", amount_usd=2000.0,
                       lines=[{"sku": "BF-RIB", "desc": "r", "qty_lb": 100, "unit_price": 20.0}])]
    q, _ = run_checks(_ledger(vi_rows=rows), refs)
    assert _check(q, "AP-A2")["examples"] == ["A-2/ERP"]
    assert q["references"]["usda_beef_choice_cwt"] == 370.0


def test_po_price_variance_and_meat_pack_toggle():
    q, rs = run_checks(_ledger(vi_rows=[_vi(), _vi(invoice_no="A-2", amount_usd=1250.0, lines=[
        {"sku": "BF-RIB-112A", "desc": "r", "qty_lb": 100, "unit_price": 12.50}])]), packs=["meat"])   # PO 11.85: +5.5%
    assert _check(q, "AP-K5")["examples"] == ["A-2/ERP"]          # BF-RIB (no PO price) passes
    assert _check(q, "AP-K1")["pack"] == "meat" and _check(q, "AP-K5")["pack"] == "core"
    q, _ = run_checks(_ledger(vi_rows=[_vi(received_qty_lb=92)]), packs=[])
    k1 = _check(q, "AP-K1")
    assert k1["status"] == "n/a" and k1["reason"] == "pack disabled"
    assert {p["name"]: p["enabled"] for p in q["packs"]} == {"core": True, "meat": False}
    assert {f["name"] for f in _check(q, "AP-A1")["frameworks"]} >= {"DAMA-DMBOK", "ISO/IEC 25012", "SOX / IPE"}


def test_score_is_weighted_pass_rate_not_pass_fail():
    rows = [_vi(invoice_no=f"A-{k}", amount_usd=1000.0 + k, lines=[{"sku": "BF-RIB", "desc": "r", "qty_lb": 100,
            "unit_price": (1000.0 + k) / 100}]) for k in range(200)]
    rows[0]["driver_signed"] = False                               # 1 bad record of 200 on a critical check
    q, _ = run_checks(_ledger(vi_rows=rows))
    assert _check(q, "AP-C2")["status"] == "fail" and q["overall"]["n_failed_critical"] == 1
    assert next(d for d in q["dimensions"] if d["name"] == "completeness")["score"] > 99
    assert q["overall"]["score"] >= 95 and q["overall"]["grade"] == "C" and q["overall"]["rag"] == "red"  # critical caps grade


def test_consistency_catch_weight_and_billed_vs_received():
    q, _ = run_checks(_ledger(vi_rows=[_vi(received_qty_lb=98)]))       # 2% under: normal catch weight
    assert _check(q, "AP-K1")["status"] == "pass"
    q, _ = run_checks(_ledger(vi_rows=[_vi(received_qty_lb=92)]))       # 8% short
    assert _check(q, "AP-K1")["status"] == "fail" and _check(q, "AP-K2")["status"] == "fail"


def test_timeliness_entry_lag_and_market_staleness():
    q, _ = run_checks(_ledger(vi_rows=[_vi(invoice_date=T("2026-11-20"), due_date=T("2027-01-04"))]))
    assert _check(q, "AP-T1")["failed"] == 1
    refs = {"sources": [{"key": "fred", "ok": True, "stale": True}], "report_date": "2026-11-20"}
    q, _ = run_checks(_ledger(), refs)
    assert set(_check(q, "MK-T1")["examples"]) == {"source:fred", "usda_cutout"}


def test_uniqueness_duplicate_across_erp_and_paper():
    q, rs = run_checks(_ledger(vi_rows=[_vi(), _vi(source="PAPER")]))
    assert _check(q, "AP-U1")["failed"] == 2 and _check(q, "AP-U2")["failed"] == 2
    assert rs["vendor_invoices"].critical.all()


def test_integrity_fk_and_bank_change_hold():
    inv = dict(invoice_id="I1", customer_id="C999", currency="USD", amount=100.0, amount_usd=100.0,
               issue_date=T("2026-10-01"), due_date=T("2026-10-31"), paid_date=pd.NaT, fx_rate_at_issue=1.0)
    q, _ = run_checks(_ledger(inv_rows=[inv], vi_rows=[_vi(po_no=None)]))
    assert _check(q, "AR-I1")["status"] == "fail" and _check(q, "AP-I2")["status"] == "fail"
    assert _check(q, "AP-I3")["status"] == "n/a"
    vendors = pd.DataFrame([dict(vendor_id="V01", name="B", category="beef", terms_days=45, discount_pct=0.0,
                                 discount_days=0, address="x", bank_changed_at=T("2026-11-30"))])
    q, _ = run_checks(_ledger(vendors=vendors))
    assert _check(q, "AP-I3")["status"] == "fail"


def test_plausibility_pos_outlier_and_market_ranges():
    days = pd.date_range("2026-01-05", periods=10, freq="7D")   # all Mondays
    sales = [100.0 + i for i in range(10)]
    sales[4] = 10_000.0
    pos = pd.DataFrame({"date": days, "store_id": "S1", "store_name": "s", "sales_usd": sales, "card_share": 0.8,
                        "settle_date": days + pd.Timedelta(days=1)})
    q, _ = run_checks(_ledger(pos=pos), {"rates": {"SOFR": 3.9, "EFFR": 45.0}, "fx_spot": {"EUR": 1.05}})
    assert _check(q, "POS-P1")["examples"] == ["S1:2026-02-02"]
    assert _check(q, "MK-P1")["examples"] == ["rate:EFFR"]


def test_dq_score_and_gate():
    rows = [_vi(), _vi(invoice_no="A-2", driver_signed=False, invoice_date=T("2026-11-03"), received_date=T("2026-11-03"), due_date=T("2026-12-18")),               # critical -> excluded
            _vi(invoice_no="A-3", invoice_date=T("2026-10-20"), due_date=T("2026-12-04"))]  # minor (entry lag)
    L = _ledger(vi_rows=rows)
    q, rs = run_checks(L)
    s = rs["vendor_invoices"].set_index("id")
    assert s.loc["A-2/ERP", "dq_score"] == pytest.approx(0.4)
    assert s.loc["A-3/ERP", "dq_score"] == pytest.approx(0.9)
    kept, w, excluded = gate(L["vendor_invoices"], rs["vendor_invoices"])
    assert excluded == ["A-2/ERP"] and list(kept.invoice_no) == ["A-1", "A-3"]
    assert (w == 1.0).all()
    assert q["gating"]["excluded"]["vendor_invoices"] == 1


def test_gate_downweights_low_scores():
    df = pd.DataFrame({"x": [1, 2, 3]}, index=["a", "b", "c"])
    rs = pd.DataFrame({"id": ["a", "b"], "dq_score": [0.65, 0.9], "critical": [False, False]})
    kept, w, excluded = gate(df, rs)
    assert excluded == [] and w.tolist() == [0.65, 1.0, 1.0]


def test_generated_ledger_fast_and_catches_planted_issues():
    L = generate()
    t = time.perf_counter()
    q, rs = run_checks(L, {"usda_beef_choice_cwt": 370.0, "usda_pork_cutout_cwt": 95.0, "report_date": "2026-12-04"})
    assert time.perf_counter() - t < 2.0
    failed = {r["id"] for r in q["checks"] if r["status"] == "fail"}
    assert {"AP-C2", "AP-K1", "AP-U1"} <= failed
    assert _check(q, "AP-A2")["status"] == "pass"        # documented bands hold for the clean price list
    assert 0 <= q["overall"]["score"] <= 100 and q["overall"]["n_checks"] == len(CHECKS)
    assert {d["name"] for d in q["datasets"]} >= {"invoices", "vendor_invoices", "pos_sales", "cash_history"}
