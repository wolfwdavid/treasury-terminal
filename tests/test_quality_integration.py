"""Data-quality checklist wired into the pipeline, models, AP holds, policy and the agent."""
import copy
import json

import numpy as np
import pandas as pd
import pytest

from agent import loop, proposals, tools
from agent.policy import check_data_quality
from engine.ap.schedule import build_ap_schedule
from engine.data.generator import PO_PRICES, generate
from engine.forecast.montecarlo import _dq_critical
from engine.forecast.sales import implausible_days
from engine.pipeline import quality_block
from engine.scoring.ensemble import dq_weights, score_open_book

FIX = json.loads(tools.FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ledger_q():
    L = generate()
    q, rs = quality_block(L, {})
    L["dq"] = rs
    return L, json.loads(json.dumps(q, default=str))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_OUT_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.delenv("LLM_MODE", raising=False)
    proposals.STATE["killed"] = False
    yield
    tools._CTX.clear()


def test_quality_block_contract_and_holds(ledger_q):
    _, q = ledger_q
    assert {"overall", "dimensions", "datasets", "checks", "gating", "benchmark", "references"} <= set(q)
    assert q["benchmark"]["rows"] and q["benchmark"]["summary"]          # loaded from out/ or data/snapshots/
    # planted short ship + unsigned receipt are DQ holds; the duplicate is left to the 3-way match (no double hold)
    assert set(q["gating"]["held_ids"]["vendor_invoices"]) == {"CLV-11620/PAPER", "BRP-36696/PAPER"}


def test_ap_schedule_merges_dq_holds_without_double_counting(ledger_q):
    L, _ = ledger_q
    args = (L["vendors"], L["vendor_invoices"], "2026-12-04", 0.005, 4.3)
    base = build_ap_schedule(*args, po_prices=PO_PRICES)
    open_ = L["vendor_invoices"][L["vendor_invoices"].status == "open"].iloc[0]
    rid = f"{open_.invoice_no}/{open_.source}"
    dq = {**_dq_critical(L, "vendor_invoices"), rid: ["AP-V1"]}
    s = build_ap_schedule(*args, po_prices=PO_PRICES, dq_hold=dq)
    row = s[(s.invoice_no == open_.invoice_no) & (s.source == open_.source)].iloc[0]
    assert row.hold and row.cash_usd == 0 and [e["code"] for e in row.exceptions] == ["DATA_QUALITY"]
    # already-held invoices keep their 3-way exceptions only, and are counted once
    assert s.hold.sum() == base.hold.sum() + 1
    held = s[s.hold & (s.invoice_no != open_.invoice_no)]
    assert not any(e["code"] == "DATA_QUALITY" for ex in held.exceptions for e in ex)


def test_scoring_excludes_critical_and_weights_flagged(ledger_q):
    L, _ = ledger_q
    inv = L["invoices"]
    rs = L["dq"]["invoices"].copy()
    rs.loc[rs.id == inv.invoice_id.iloc[0], ["dq_score", "critical"]] = [0.0, True]
    rs.loc[rs.id == inv.invoice_id.iloc[1], ["dq_score", "critical"]] = [0.5, False]
    w = dq_weights({"dq": {"invoices": rs}}, inv)
    assert w.iloc[0] == 0.0 and w.iloc[1] == 0.5 and (w.iloc[2:] <= 1).all()
    # gating every invoice of one customer to weight 0 changes the fitted models
    bad = inv.customer_id == inv.customer_id.iloc[0]
    rs2 = rs.set_index("id")
    rs2.loc[inv.invoice_id[bad], ["dq_score", "critical"]] = [0.0, True]
    base, m0, _ = score_open_book({k: v for k, v in L.items() if k != "dq"})
    gated, m1, _ = score_open_book({**L, "dq": {"invoices": rs2.reset_index()}})
    assert m1["dq_excluded"] == int(bad.sum()) and m0["dq_excluded"] == 0
    assert not np.allclose(base.p_lr, gated.p_lr)


def test_pos_implausible_days_keep_holidays():
    ids = ["S1:2025-12-25", "S2:2025-03-11", "S3:2025-03-12"]
    rs = pd.DataFrame({"id": ids, "dq_score": [0.75, 0.75, 0.4], "critical": [False, False, True],
                       "failed_check_ids": [["POS-P1"]] * 3})
    d = implausible_days(rs)
    assert list(d.strftime("%Y-%m-%d")) == ["2025-03-11", "2025-03-12"]   # Christmas spike is real signal
    assert implausible_days(None).empty


def _snap_with(q):
    s = copy.deepcopy(FIX)
    s["quality"] = copy.deepcopy(q)
    return s


def test_policy_data_quality_check(ledger_q):
    _, q = ledger_q
    pol = tools.policy()
    assert pol["min_dq_score"] == 80
    snap = _snap_with(q)
    # planted vendor exceptions are held, not fatal: the ladder still passes
    assert check_data_quality("tbill_ladder", {}, snap, pol)["ok"]
    low = _snap_with(q)
    low["quality"]["overall"]["score"] = 70.0
    assert not check_data_quality("tbill_ladder", {}, low, pol)["ok"]
    crit = _snap_with(q)
    next(c for c in crit["quality"]["checks"] if c["dataset"] == "invoices" and c["severity"] == "critical")["status"] = "fail"
    c = check_data_quality("tbill_ladder", {}, crit, pol)
    assert not c["ok"] and "(invoices)" in c["detail"]
    run = check_data_quality("payment_run", {"invoices": [["CLV-11620", "PAPER"]]}, snap, pol)
    assert not run["ok"] and "CLV-11620/PAPER" in run["detail"]
    assert check_data_quality("payment_run", {"invoices": [["X-1", "ERP"]]}, snap, pol)["ok"]
    assert check_data_quality("tbill_ladder", {}, FIX, pol)["ok"]   # snapshot without a quality block


def test_ladder_story_holds_with_quality_and_low_score_recommends_only(ledger_q):
    _, q = ledger_q
    tools.set_snapshot(_snap_with(q))
    first, second = [s["result"] for s in loop.run("Invest all idle cash", "t1") if s["tool"] == "propose_tbill_ladder"]
    assert first["status"] == "BLOCKED" and second["status"] == "PENDING_APPROVAL"
    low = _snap_with(q)
    low["quality"]["overall"]["score"] = 50.0
    tools.set_snapshot(low)
    assert tools.propose_tbill_ladder()["status"] == "RECOMMEND_ONLY"


def test_agent_answers_how_good_is_our_data(ledger_q):
    _, q = ledger_q
    tools.set_snapshot(_snap_with(q))
    steps = list(loop.run("How good is our data?", "t1"))
    assert [s["tool"] for s in steps if s["tool"]] == ["get_data_quality"]
    ans = steps[-1]["answer"]
    assert f"{q['overall']['score']:.1f}/100" in ans and "grade" in ans and "excluded" in ans and "Benchmark" in ans
    assert loop.planner_handles("can we trust the numbers?")
    assert len(tools.get_data_quality()["worst"]) == 3
