"""Deterministic policy engine. Pure functions: no LLM, no I/O."""
from __future__ import annotations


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
        soft.append({"name": "low_conf_ar_share", "ok": share <= policy["max_low_conf_ar_share"],
                     "detail": f"{share:.0%} of AR low-confidence vs max {policy['max_low_conf_ar_share']:.0%}"})
        auto_max = policy["auto_execute_below_usd"]
    elif kind == "collection":
        known = {s["invoice_id"] for s in snapshot["scores"]}
        missing = [i for i in params["invoice_ids"] if i not in known]
        hard.append({"name": "invoices_open", "ok": bool(params["invoice_ids"]) and not missing,
                     "detail": f"unknown/closed: {missing}" if missing else f"{len(params['invoice_ids'])} open invoice(s)"})
        auto_max = policy["auto_collection_max_usd"]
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
