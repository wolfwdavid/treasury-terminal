"""Deterministic policy engine. Pure functions: no LLM, no I/O."""
from __future__ import annotations

from datetime import date, timedelta

from engine.ap.calendar import is_run_day


def _m(x: float) -> str:
    return f"{'-' if x < 0 else ''}${abs(x) / 1e6:,.2f}M"


def _weeks(tenor: str) -> int:
    return int(str(tenor).lower().rstrip("w"))


def check_buffer(legs: list[dict], snapshot: dict) -> dict:
    """Per-week P5 balance minus cash locked in bills not yet matured must stay >= buffer.
    A leg of k weeks is locked in weeks 1..k (matches the recommender's L_k = min_{t<=k} F_t)."""
    buffer = snapshot["forecast"].get("buffer", snapshot["kpis"]["buffer"])
    worst = None
    breaches = 0
    for w in snapshot["forecast"]["weeks"]:
        locked = sum(l["amount"] for l in legs if _weeks(l["tenor"]) >= w["week"])
        margin = w["p5"] - locked - buffer
        breaches += margin < 0
        if worst is None or margin < worst[0]:
            worst = (margin, w, locked)
    margin, w, locked = worst
    detail = (f"worst week {w['week']} ({w['week_start']}): P5 {_m(w['p5'])} - locked {_m(locked)} = "
              f"{_m(w['p5'] - locked)} vs buffer {_m(buffer)}")
    if breaches:
        detail += f"; breaches buffer in {breaches} of {len(snapshot['forecast']['weeks'])} weeks"
    return {"name": "buffer_p5_path", "ok": breaches == 0, "detail": detail,
            "week": w["week"], "p5": w["p5"], "locked": locked, "buffer": buffer, "margin": margin}


def check_payment_run(params: dict, snapshot: dict) -> list[dict]:
    """Tue/Thu bank day only, no HOLD invoice, every invoice open and scheduled, and the run's week keeps P5 >= buffer
    (the run is already in the forecast's disbursements, so this checks the balance after paying it)."""
    d = params.get("run_date") or ""
    inv = {(i["invoice_no"], i["source"]): i for i in (snapshot.get("payables") or {}).get("invoices", [])}
    nos = [tuple(k) for k in params.get("invoices", [])]
    held = ["/".join(k) for k in nos if inv.get(k, {}).get("hold")]
    unknown = ["/".join(k) for k in nos if k not in inv]
    try:
        run_ok = is_run_day(d)
    except ValueError:
        run_ok = False
    checks = [{"name": "run_day_tue_thu", "ok": run_ok,
               "detail": f"{d} is a Tue/Thu bank day" if run_ok else f"{d or 'no date'} is not a Tue/Thu bank day"},
              {"name": "no_hold_invoices", "ok": not held,
               "detail": f"on HOLD: {held}" if held else "no invoice with a 3-way-match exception"},
              {"name": "invoices_open", "ok": bool(nos) and not unknown,
               "detail": f"unknown/closed: {unknown}" if unknown else f"{len(nos)} open invoice(s)"}]
    buffer = snapshot["forecast"].get("buffer", snapshot["kpis"]["buffer"])
    wk = next((w for w in snapshot["forecast"]["weeks"] if run_ok and date.fromisoformat(w["week_start"])
               <= date.fromisoformat(d) < date.fromisoformat(w["week_start"]) + timedelta(days=7)), None)
    checks.append({"name": "buffer_p5_path", "ok": bool(wk) and wk["p5"] >= buffer,
                   "detail": (f"week {wk['week']} P5 {_m(wk['p5'])} after the run vs buffer {_m(buffer)}" if wk
                              else "run date outside the 13-week forecast")})
    return checks


# Datasets each proposal's numbers come from. vendor_invoices is not a ladder dependency: its critical failures are
# HELD out of the forecast's cash-out by the gate, so a planted exception cannot make the forecast untrustworthy.
DQ_DEPENDS = {"tbill_ladder": ("invoices", "customers", "pos_sales", "payables", "cash_history", "market"),
              "payment_run": ("vendor_invoices", "vendors")}


def check_data_quality(kind: str, params: dict, snapshot: dict, policy: dict) -> dict:
    """Soft check: overall DQ score >= policy min_dq_score and no critical check failing in a dataset the proposal
    depends on. A payment run depends on its own invoices: one held for a critical DQ failure fails the check."""
    q = snapshot.get("quality")
    if not q:
        return {"name": "data_quality", "ok": True, "detail": "no data-quality block in this snapshot"}
    score, floor = q["overall"]["score"], policy.get("min_dq_score", 80)
    deps = DQ_DEPENDS.get(kind, ())
    bad = [f"{c['id']} ({c['dataset']})" for c in q.get("checks", [])
           if c["severity"] == "critical" and c["status"] == "fail" and c["dataset"] in deps
           and not (kind == "payment_run" and c["dataset"] == "vendor_invoices")]
    if kind == "payment_run":
        held = set((q.get("gating") or {}).get("held_ids", {}).get("vendor_invoices", []))
        bad += [f"{'/'.join(k)} held for data quality" for k in map(tuple, params.get("invoices", [])) if "/".join(k) in held]
    ok = score >= floor and not bad
    detail = f"data quality {score:.1f} ({q['overall']['grade']}) vs min {floor}"
    return {"name": "data_quality", "ok": ok, "detail": detail + (f"; critical: {', '.join(bad)}" if bad else
                                                                  "; no critical failure in the datasets this uses")}


def _stale(snapshot: dict, policy: dict) -> list[str]:
    return [s["label"] for s in snapshot.get("sources", []) if s.get("stale")]


def validate(proposal: dict, snapshot: dict, policy: dict, executed_today: float = 0.0, killed: bool = False) -> dict:
    """Return {passed, checks, status, approvals_required}. executed_today = USD already executed today by the agent."""
    hard, soft = [], []
    kind = proposal["kind"]
    params = proposal["params"]
    total = float(params.get("total", 0))

    if kind == "tbill_ladder":
        legs = params["legs"]
        allowed = set(policy["allowed_instruments"])
        bad = [l["tenor"] for l in legs if f"TBILL_{l['tenor'].upper()}" not in allowed]
        hard.append({"name": "instrument_allowed", "ok": not bad,
                     "detail": f"not allowed: {bad}" if bad else "all legs are allowlisted T-bills"})
        long_ = [l["tenor"] for l in legs if _weeks(l["tenor"]) > policy["max_tenor_weeks"]]
        hard.append({"name": "max_tenor", "ok": not long_,
                     "detail": f"tenor > {policy['max_tenor_weeks']}w: {long_}" if long_ else f"all tenors <= {policy['max_tenor_weeks']}w"})
        big = [l for l in legs if l["amount"] > policy["max_single_action_usd"]]
        hard.append({"name": "max_single_action", "ok": not big,
                     "detail": (f"{len(big)} leg(s) above {_m(policy['max_single_action_usd'])} per leg" if big
                                else f"every leg <= {_m(policy['max_single_action_usd'])}")})
        hard.append(check_buffer(legs, snapshot))
        day = executed_today + total
        hard.append({"name": "daily_limit", "ok": day <= policy["daily_agent_limit_usd"],
                     "detail": f"{_m(executed_today)} executed today + {_m(total)} = {_m(day)} vs limit {_m(policy['daily_agent_limit_usd'])}"})
        stale = _stale(snapshot, policy)
        soft.append({"name": "market_data_fresh", "ok": not stale,
                     "detail": f"stale: {', '.join(stale)}" if stale else "all sources fresh"})
        share = snapshot["kpis"].get("low_conf_ar_share", 0)
        soft.append(check_data_quality(kind, params, snapshot, policy))
        soft.append({"name": "low_conf_ar_share", "ok": share <= policy["max_low_conf_ar_share"],
                     "detail": f"{share:.0%} of AR low-confidence vs max {policy['max_low_conf_ar_share']:.0%}"})
        auto_max = policy["auto_execute_below_usd"]
    elif kind == "collection":
        known = {s["invoice_id"] for s in snapshot["scores"]}
        missing = [i for i in params["invoice_ids"] if i not in known]
        hard.append({"name": "invoices_open", "ok": bool(params["invoice_ids"]) and not missing,
                     "detail": f"unknown/closed: {missing}" if missing else f"{len(params['invoice_ids'])} open invoice(s)"})
        auto_max = policy["auto_collection_max_usd"]
    elif kind == "payment_run":
        hard += check_payment_run(params, snapshot)
        soft.append(check_data_quality(kind, params, snapshot, policy))
        auto_max = 0  # paying vendors always needs a human
    else:
        hard.append({"name": "kind_supported", "ok": False, "detail": f"unsupported proposal kind {kind}"})
        auto_max = 0

    if killed:
        soft.append({"name": "kill_switch", "ok": False, "detail": "kill switch engaged: proposals are read-only"})

    checks = hard + soft
    approvals = 2 if total > policy["two_approver_above_usd"] else 1
    if not all(c["ok"] for c in hard):
        status = "BLOCKED"
    elif not all(c["ok"] for c in soft):
        status = "RECOMMEND_ONLY"
    elif total <= auto_max:
        status, approvals = "AUTO_EXECUTED_SIM", 0
    else:
        status = "PENDING_APPROVAL"
    return {"passed": all(c["ok"] for c in checks), "checks": checks, "status": status, "approvals_required": approvals}
