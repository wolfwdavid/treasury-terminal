import pandas as pd
import pytest

from engine.data.generator import generate
from engine.quality.bench import _pos_day_weight, benchmark
from engine.quality.corrupt import corrupt
from engine.quality.score import run_checks


@pytest.fixture(scope="module")
def ledger():
    return generate()


def test_corrupt_rate_truth_and_no_mutation(ledger):
    before = ledger["invoices"].copy()
    D, truth = corrupt(ledger, 10, seed=1)
    pd.testing.assert_frame_equal(ledger["invoices"], before)              # input untouched
    for ds in ["invoices", "pos_sales", "vendor_invoices"]:
        assert (truth.dataset == ds).sum() == round(len(ledger[ds]) * 0.10)
    D2, truth2 = corrupt(ledger, 10, seed=1)
    pd.testing.assert_frame_equal(truth, truth2)                           # deterministic
    assert corrupt(ledger, 0)[1].empty
    # every injected AR id is present in the dirty table (duplicates appear twice)
    dup = truth[(truth.dataset == "invoices") & (truth.kind == "duplicate")].id
    assert (D["invoices"].invoice_id.value_counts()[dup] == 2).all()


def test_checklist_catches_structural_errors(ledger):
    D, truth = corrupt(ledger, 10, seed=3)
    _, rs = run_checks(D)
    flagged = {ds: set(df.id[df.failed_check_ids.str.len() > 0]) for ds, df in rs.items()}
    must = truth[truth.kind.isin(["duplicate", "negative", "fk_typo", "missing_due", "unit_lb_kg", "paper_dup"])]
    assert all(i in flagged[ds] for ds, i in zip(must.dataset, must.id))


def test_pos_day_weight_is_worst_store_row():
    rs = pd.DataFrame({"id": ["S1:2026-01-01", "S2:2026-01-01", "S1:2026-01-02", "S2:2026-01-02", "S1:2026-01-03"],
                       "dq_score": [1.0, 0.75, 1.0, 0.4, 1.0], "critical": [False, False, False, True, False]})
    w = _pos_day_weight(rs, pd.date_range("2026-01-01", periods=4))
    assert w.tolist() == [0.75, 0.0, 1.0, 1.0]


def test_benchmark_gating_helps_and_is_fast(ledger):
    import time
    t = time.perf_counter()
    res = benchmark(ledger, pcts=(0, 20))
    assert time.perf_counter() - t < 60
    r = {(x["corruption_pct"], x["model"], x["metric"]): x for x in res["rows"]}
    assert r[0, "ar_ontime_lr", "AUC"]["no_gating"] == r[0, "ar_ontime_lr", "AUC"]["with_gating"]
    assert r[20, "ar_ontime_lr", "AUC"]["with_gating"] > r[20, "ar_ontime_lr", "AUC"]["no_gating"]
    pos, dw = r[20, "pos_sales", "MAPE"], r[20, "pos_sales_downweight_only", "MAPE"]
    assert pos["with_gating"] < pos["no_gating"] and pos["with_gating"] < dw["with_gating"]   # policy imputes POS
    assert f"{pos['no_gating']:.1%} -> {pos['with_gating']:.1%}" in res["summary"]
    overall = next(x for x in res["recall"] if x["corruption_pct"] == 20 and x["dataset"] == "all")
    assert overall["recall"] > 0.8
    assert "20%" in res["summary"]
