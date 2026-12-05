import copy
import json
import os

import pytest

from agent import audit, llm, loop, proposals, tools
from agent.policy import validate

FIX = json.loads(tools.FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_OUT_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.delenv("LLM_MODE", raising=False)
    proposals.STATE["killed"] = False
    tools.set_snapshot(copy.deepcopy(FIX))
    yield
    tools._CTX.clear()


def _run(msg):
    return list(loop.run(msg, "t1"))


def test_invest_all_blocked_then_revised_ladder_passes():
    steps = _run("Invest all idle cash")
    props = [s["result"] for s in steps if s["tool"] == "propose_tbill_ladder"]
    first, second = props
    assert first["status"] == "BLOCKED"
    assert first["params"]["total"] == pytest.approx(FIX["kpis"]["idle_cash"])
    assert all(l["tenor"] == "13w" for l in first["params"]["legs"])
    buf = next(c for c in first["failed_checks"] if c["name"] == "buffer_p5_path")
    assert buf["week"] == 6
    assert second["status"] == "PENDING_APPROVAL" and all(c["ok"] for c in second["checks"])
    assert second["approvals_required"] == 2
    final = steps[-1]
    assert final["final"] and "BLOCKED" in final["answer"] and "week 6" in final["answer"]
    assert len(steps) <= loop.MAX_STEPS and set(final["proposal_ids"]) == {first["proposal_id"], second["proposal_id"]}
    assert all(s["run_id"] == "t1" for s in steps)


def test_two_approvals_execute_and_agent_cannot_approve(tmp_path):
    pid = tools.propose_tbill_ladder()["proposal_id"]
    with pytest.raises(proposals.ApprovalError) as e:
        proposals.approve(pid, "agent")
    assert e.value.code == 403
    assert proposals.approve(pid, "Treasurer")["status"] == "PENDING_APPROVAL"
    with pytest.raises(proposals.ApprovalError) as e:
        proposals.approve(pid, "Treasurer")
    assert e.value.code == 409
    assert proposals.approve(pid, "CFO")["status"] == "EXECUTED_SIM"
    assert (tmp_path / "sim_ledger.jsonl").read_text().count(pid) == 1
    assert audit.verify() == (True, None)


def test_small_ladder_auto_executes_and_counts_toward_daily_limit():
    p = tools.propose_tbill_ladder(amount=150_000, tenors=["4w"])
    assert p["status"] == "AUTO_EXECUTED_SIM" and p["approvals_required"] == 0
    assert proposals.executed_today(proposals.load()) == 150_000


def test_audit_tamper_detected():
    _run("invest all idle cash")
    rows = audit.path().read_text().splitlines()
    bad = json.loads(rows[3])
    bad["payload"] = {"tampered": True}
    rows[3] = json.dumps(bad)
    audit.path().write_text("\n".join(rows) + "\n")
    assert audit.verify() == (False, 3)


def test_stale_market_recommend_only():
    snap = copy.deepcopy(FIX)
    for s in snap["sources"]:
        s["stale"] = True
    tools.set_snapshot(snap)
    p = tools.propose_tbill_ladder()
    assert p["status"] == "RECOMMEND_ONLY"
    with pytest.raises(proposals.ApprovalError):
        proposals.approve(p["proposal_id"], "CFO")


def test_policy_hard_checks():
    pol = tools.policy()
    base = {"kind": "tbill_ladder", "params": {"legs": [{"tenor": "26w", "amount": 2_500_000}], "total": 2_500_000}}
    res = validate(base, FIX, pol)
    failed = {c["name"] for c in res["checks"] if not c["ok"]}
    assert res["status"] == "BLOCKED" and {"instrument_allowed", "max_tenor", "max_single_action"} <= failed
    ok = {"kind": "tbill_ladder", "params": {"legs": [{"tenor": "4w", "amount": 500_000}], "total": 500_000}}
    assert validate(ok, FIX, pol, executed_today=4_800_000)["status"] == "BLOCKED"
    assert validate(ok, FIX, pol)["status"] == "PENDING_APPROVAL"
    assert validate(ok, FIX, pol, killed=True)["status"] == "RECOMMEND_ONLY"


def test_collections_tiered():
    steps = _run("collect overdue invoices")
    statuses = [s["result"]["status"] for s in steps if s["tool"] == "propose_collection"]
    assert "AUTO_EXECUTED_SIM" in statuses and "PENDING_APPROVAL" in statuses


@pytest.mark.parametrize("msg,tool", [("why is Halcyon paying late?", "get_trends"), ("fx exposure", "get_fx_risk"),
                                      ("show the forecast", "get_forecast"), ("hi", "get_cash_position")])
def test_other_intents(msg, tool):
    steps = _run(msg)
    assert steps[0]["tool"] == tool and steps[-1]["final"] and steps[-1]["answer"]


def test_llm_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODE", "agentic")
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad json")))
    steps = _run("invest all idle cash")
    assert "falling back" in steps[0]["thought"]
    assert steps[-1]["final"] and "BLOCKED" in steps[-1]["answer"]


def test_llm_blocked_feedback(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODE", "agentic")
    replies = iter([{"thought": "", "tool": "propose_tbill_ladder", "args_json": '{"amount": 6100000}', "answer": None},
                    {"thought": "", "tool": "propose_tbill_ladder", "args_json": "{}", "answer": None},
                    {"thought": "", "tool": None, "args_json": "{}", "answer": "done"}])
    seen = []
    monkeypatch.setattr(llm, "complete_json", lambda s, m, *a: (seen.append(m[-1]["content"]), next(replies))[1])
    steps = _run("invest all")
    assert "POLICY BLOCKED" in seen[1]
    assert [s["result"]["status"] for s in steps if s["tool"]] == ["BLOCKED", "PENDING_APPROVAL"]


def _fake_llm(monkeypatch, reply):
    calls = []
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setattr(llm, "complete_json", lambda s, m, *a: (calls.append(m[-1]["content"]), reply(m[-1]["content"]))[1])
    return calls


def test_hybrid_planner_runs_tools_and_llm_explains(monkeypatch):
    assert llm.mode() == "rules"
    calls = _fake_llm(monkeypatch, lambda prompt: {"answer": "Blocked; revised ladder " +
                                                   prompt.split("Revised ladder: ")[1].split(",")[0]})
    assert llm.mode() == "hybrid"
    steps = _run("Invest all idle cash")
    statuses = [s["result"]["status"] for s in steps if s["tool"] == "propose_tbill_ladder"]
    assert statuses == ["BLOCKED", "PENDING_APPROVAL"] and len(calls) == 1  # one LLM call, after the tools
    assert all(s["provider"] == "rules" for s in steps if s["tool"])
    final = steps[-1]
    assert final["final"] and final["provider"] == "ollama" and final["answer"].startswith("Blocked; revised ladder")
    assert "$" in final["answer"] and len(final["proposal_ids"]) == 2


def test_hybrid_rejects_invented_figures(monkeypatch):
    _fake_llm(monkeypatch, lambda _: {"answer": "Invest $99.99M now for a $1,234,567 pickup."})
    final = _run("Invest all idle cash")[-1]
    assert final["provider"] == "rules" and "BLOCKED" in final["answer"]
    assert final["answer"].endswith("[template answer: LLM explanation failed verification]")
    assert "$99.99M" in final["thought"]


def test_hybrid_llm_error_uses_template(monkeypatch):
    _fake_llm(monkeypatch, lambda _: (_ for _ in ()).throw(ValueError("bad json")))
    final = _run("fx exposure")[-1]
    assert final["final"] and "VaR95" in final["answer"] and "ValueError" in final["thought"]


def test_hybrid_free_form_falls_back_to_capped_agentic(monkeypatch):
    calls = _fake_llm(monkeypatch, lambda _: {"thought": "", "tool": "get_cash_position", "args_json": "{}", "answer": None})
    steps = _run("hi there")
    assert len(calls) == loop.HYBRID_FALLBACK_STEPS and [s["tool"] for s in steps[:-1]] == ["get_cash_position"] * 3
    assert steps[-1]["final"] and "step limit" in steps[-1]["answer"]


def test_ungrounded_figures():
    src = '{"total": 6100000.0, "pickup_usd": 12345.4} Revised ladder $2.50M'
    assert loop.ungrounded_figures("Total $6.10M ($6.1 million), pickup $12,345, ladder $2.5M", src) == []
    assert loop.ungrounded_figures("Total $6.3M and $12,000", src) == ["$6.3M", "$12,000"]


@pytest.mark.skipif(not os.getenv("LIVE_LLM"), reason="set LIVE_LLM=1 (and LLM_PROVIDER/keys) for a live provider call")
def test_live_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", os.environ.get("LIVE_PROVIDER", "ollama"))
    out = llm.complete_json(loop.SYSTEM, [{"role": "user", "content": "What is my idle cash?"}])
    assert set(out) >= {"thought", "tool", "args_json", "answer"}


def test_invest_all_story_on_real_snapshot():
    """Same money-shot against the pipeline's real out/snapshot.json (run `uv run python -m engine.pipeline` first)."""
    real = tools.ROOT / "out" / "snapshot.json"
    if not real.exists():
        pytest.skip("out/snapshot.json missing: run the pipeline")
    snap = json.loads(real.read_text(encoding="utf-8"))
    tools.set_snapshot(snap)
    props = [s["result"] for s in _run("Invest all our idle cash") if s["tool"] == "propose_tbill_ladder"]
    first, second = props
    assert first["status"] == "BLOCKED"
    assert first["params"]["total"] == pytest.approx(snap["kpis"]["idle_cash"], abs=1)
    assert not next(c for c in first["checks"] if c["name"] == "buffer_p5_path")["ok"]
    assert second["status"] == "PENDING_APPROVAL" and all(c["ok"] for c in second["checks"])
    assert second["params"]["total"] == pytest.approx(snap["ladder"]["total"]) and second["params"]["total"] > 250_000
    assert second["approvals_required"] == 2


# ------------------------------------------------------------------ vendor payables (Prime Cut Provisions)
def _inv(no, pay_date, amt, hold=False, source="ERP", take=False, code=None):
    return {"invoice_no": no, "vendor": "High Plains Angus Ranch", "source": source, "pay_date": pay_date,
            "amount_usd": amt, "payable_usd": amt, "hold": hold, "match_status": "EXCEPTION" if hold else "MATCHED",
            "exceptions": [{"code": code, "detail": "x", "amount_at_risk_usd": amt}] if hold else [],
            "discount": {"eligible": take, "pct": 2.0 if take else 0.0, "take": take, "deadline": pay_date,
                         "saving_usd": round(amt * 0.02, 2) if take else 0.0, "annualized_pct": 21.28 if take else None}}


@pytest.fixture
def with_payables():
    snap = copy.deepcopy(FIX)
    snap["payables"] = {
        "runs": [{"date": "2026-12-08", "weekday": "Tue", "n_invoices": 1, "total_usd": 100000.0, "held_usd": 0.0, "discounts_usd": 0.0},
                 {"date": "2026-12-10", "weekday": "Thu", "n_invoices": 2, "total_usd": 498000.0, "held_usd": 95000.0, "discounts_usd": 2000.0}],
        "invoices": [_inv("A-1", "2026-12-08", 100000.0), _inv("B-1", "2026-12-10", 300000.0),
                     _inv("C-1", "2026-12-10", 100000.0, take=True),
                     _inv("C-1", "2026-12-10", 95000.0, hold=True, source="PAPER", code="DUPLICATE")],
        "totals": {"open_usd": 595000.0, "held_usd": 95000.0, "next_run_usd": 100000.0, "discount_savings_usd": 2000.0},
        "hurdle_pct": 4.32, "tbill_13w_cey": 4.32}
    tools.set_snapshot(snap)
    return snap


def test_payment_run_excludes_held_and_needs_two_approvers(with_payables):
    steps = _run("What are we paying Thursday?")
    assert [s["tool"] for s in steps[:-1]] == ["get_payables", "propose_payment_run"]
    p = steps[1]["result"]
    assert p["params"]["run_date"] == "2026-12-10" and p["params"]["total"] == 398000.0   # 300k + 100k - 2% discount
    assert p["params"]["held_excluded"] == [["C-1", "PAPER"]] and ["C-1", "ERP"] in p["params"]["invoices"]
    assert p["status"] == "PENDING_APPROVAL" and p["approvals_required"] == 2 and all(c["ok"] for c in p["checks"])
    ans = steps[-1]["answer"]
    assert "21.28% annualized" in ans and "4.32% CEY" in ans and "DUPLICATE" in ans


def test_payment_run_policy_blocks(with_payables):
    pol = tools.policy()
    base = {"kind": "payment_run", "params": {"run_date": "2026-12-10", "invoices": [["B-1", "ERP"]], "total": 300000.0}}
    assert validate(base, with_payables, pol)["status"] == "PENDING_APPROVAL"
    small = {**base, "params": {**base["params"], "total": 1000.0}}
    assert validate(small, with_payables, pol)["approvals_required"] == 1        # payments never auto-execute
    for params, check in [({"invoices": [["C-1", "PAPER"]]}, "no_hold_invoices"),
                          ({"run_date": "2026-12-09"}, "run_day_tue_thu"),          # Wednesday
                          ({"run_date": "2026-11-26"}, "run_day_tue_thu")]:         # Thanksgiving Thursday
        r = validate({**base, "params": {**base["params"], **params}}, with_payables, pol)
        assert r["status"] == "BLOCKED" and not next(c for c in r["checks"] if c["name"] == check)["ok"]
    tight = copy.deepcopy(with_payables)
    tight["forecast"]["weeks"][0]["p5"] = tight["forecast"]["buffer"] - 1
    r = validate(base, tight, pol)
    assert r["status"] == "BLOCKED" and not next(c for c in r["checks"] if c["name"] == "buffer_p5_path")["ok"]


def test_discount_question_does_not_propose(with_payables):
    steps = _run("Should we take early-pay discounts?")
    assert [s["tool"] for s in steps[:-1]] == ["get_payables"] and "take them" in steps[-1]["answer"]


def test_sales_intent():
    snap = copy.deepcopy(FIX)
    snap["kpis"]["pos_7d_sales"] = 1474714.3
    snap["sales"] = {"weekly": [{"week_start": "2026-12-07", "receipts_p50": 1.56e6, "receipts_p5": 1.54e6, "receipts_p95": 1.59e6}],
                     "mape": 0.026, "baseline_mape": 0.042,
                     "components": {"dow_factors": {"Mon": 0.8, "Sat": 1.44}, "trend_pct_yoy": 0.039},
                     "store_trends": [{"store_name": "Prime Cut Westgate", "yoy_pct": -0.2, "slipping": True}]}
    tools.set_snapshot(snap)
    steps = _run("How are store sales?")
    assert steps[0]["tool"] == "get_sales_forecast"
    assert "Prime Cut Westgate (-20.0% YoY)" in steps[-1]["answer"] and "2.6% vs 4.2%" in steps[-1]["answer"]
