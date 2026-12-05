"""Agent loop: run(message, run_id) yields steps (max 6). One loop for every LLM provider; the rule-based
planner (LLM_PROVIDER=none, or after two LLM failures) drives the same tools and policy engine.
LLM_MODE=hybrid (default): the planner runs tools + policy and one LLM call writes the explanation; questions the
planner cannot map go to the agentic loop capped at HYBRID_FALLBACK_STEPS."""
from __future__ import annotations

import json
import re
import uuid

from agent import audit, llm, tools

MAX_STEPS = 6
HYBRID_FALLBACK_STEPS = 3
INTENTS = {"invest": r"invest|idle|ladder|t-?bill|park|yield", "collect": r"collect|overdue|dunning|chase|remind",
           "slip": r"slip|drift|late|trend", "fx": r"\bfx\b|hedge|currenc|euro|\bvar\b",
           "forecast": r"forecast|runway|buffer|cash ?flow|week",
           "pay": r"vendor|supplier|payment run|pay run|payables|early.?pay|discount|what are we paying|paying (?:on |this |next )?(?:tue|thu)",
           "sales": r"\bsales\b|\bpos\b|\bstores?\b|retail",
           "quality": r"data quality|quality of (?:our |the )?data|how good is (?:our |the )?data|can we trust|\bdq\b|data issues?"}

# Mandarin voice/text -> the planner's English intent phrase (the planner and policy stay one code path)
ZH_INTENTS = [(r"数据质量|数据.*(可信|靠谱|好不好)|质量", "how good is our data"),
              (r"闲置|投资|国库券|短期国债|理财|收益", "invest all our idle cash"),
              (r"折扣|提前付款", "should we take early-pay discounts"),
              (r"周四|星期四|付款|供应商|应付", "what are we paying thursday"),
              (r"催收|逾期|催款|追讨", "chase overdue invoices"),
              (r"客户.*(晚|迟|拖)|拖欠|付款变慢|趋势", "which customers are slipping"),
              (r"外汇|汇率|对冲", "what's our fx risk"),
              (r"销售|门店|零售", "sales forecast"),
              (r"预测|现金流|缓冲", "cash forecast")]
ZH_STYLE = ("Write the answer in Simplified Chinese (普通话). Keep every $ figure, percentage, date, proposal id and status "
            "exactly as written in the draft (e.g. \"$5.00M\", \"PENDING_APPROVAL\"); do not convert currency or units.")


def to_planner_text(message: str, lang: str) -> str:
    if lang != "zh":
        return message
    return next((en for pat, en in ZH_INTENTS if re.search(pat, message)), message)


SYSTEM = f"""You are Treasury Terminal, a cash and risk agent for the treasury team of Prime Cut Provisions, a meat retailer.
Work in steps. Each reply is one JSON object: {{"thought": str, "tool": str|null, "args_json": str, "answer": str|null}}.
To call a tool set "tool" to its name and "args_json" to a JSON object string of its arguments (use "{{}}" for none), answer null.
To finish set "tool" null and write the final answer for the treasurer in "answer" (cite numbers from tool results; USD).
Tools:
{tools.TOOL_DOCS}
Rules: you cannot execute anything; propose_* tools create proposals that a deterministic policy engine checks.
If a proposal comes back BLOCKED, read the failed checks and revise (e.g. propose_tbill_ladder() with no amount uses the
policy-sized ladder) or explain why. Never invent numbers. You have at most {MAX_STEPS} steps, so be brief."""


def _m(x) -> str:
    x = float(x)
    sign = "-" if x < 0 else ""
    return f"{sign}${abs(x) / 1e6:,.2f}M" if abs(x) >= 1e5 else f"{sign}${abs(x):,.0f}"


def _legs(p: dict) -> str:
    return " + ".join(f"{l['tenor']} {_m(l['amount'])}" for l in p["params"]["legs"])


def _status_line(p: dict) -> str:
    s = p["status"]
    if s == "PENDING_APPROVAL":
        return f"PENDING_APPROVAL ({p['approvals_required']} approver{'s' if p['approvals_required'] > 1 else ''} required)"
    return s


# ------------------------------------------------------------------ rule-based planner
def rule_plan(message: str):
    """Generator: yields {thought, tool, args, answer}; receives each tool result via send()."""
    q = message.lower()
    customers = tools._find_customer(q)
    if re.search(INTENTS["quality"], q):
        yield from _plan_quality()
    elif re.search(INTENTS["invest"], q):
        kpis = yield {"thought": "Check the operating balance, buffer and idle cash.", "tool": "get_cash_position", "args": {}}
        fc = yield {"thought": "Check the 13-week P5 path against the buffer.", "tool": "get_forecast", "args": {}}
        yield {"thought": "Get live T-bill rates and source freshness.", "tool": "get_market_rates", "args": {}}
        idle = kpis["idle_cash"]
        first = yield {"thought": f"Try investing all idle cash ({_m(idle)}) as asked.", "tool": "propose_tbill_ladder",
                       "args": {"amount": idle}}
        if first["status"] != "BLOCKED":
            yield {"thought": "The requested amount passes policy.", "answer":
                   f"Proposed {_legs(first)} (total {_m(first['params']['total'])}): {_status_line(first)}. "
                   f"Est. pickup ${first['params']['pickup_usd']:,.0f} over the deposit rate. Proposal {first['proposal_id']}."}
            return
        fails = first["failed_checks"]
        second = yield {"thought": "Blocked by policy: " + "; ".join(c["name"] for c in fails) +
                        ". Revise to the recommender ladder sized from the P5 path.", "tool": "propose_tbill_ladder", "args": {}}
        buf = next((c for c in fails if c["name"] == "buffer_p5_path"), None)
        why = (f"in week {buf['week']} the P5 balance of {_m(buf['p5'])} minus {_m(buf['locked'])} locked in bills "
               f"leaves {_m(buf['p5'] - buf['locked'])}, below the {_m(buf['buffer'])} buffer"
               if buf else "; ".join(c["detail"] for c in fails))
        yield {"thought": "Explain the block and the revised ladder.", "answer":
               f"Investing all idle cash ({_m(idle)}) in {first['params']['legs'][0]['tenor']} bills is BLOCKED: {why}. "
               f"Cash-at-risk (P5 of the path minimum) is {_m(fc['cash_at_risk'])}. "
               f"Revised ladder: {_legs(second)} = {_m(second['params']['total'])}, est. pickup "
               f"${second['params']['pickup_usd']:,.0f} vs the deposit rate. Status: {_status_line(second)} "
               f"(proposal {second['proposal_id']})."}
    elif re.search(INTENTS["collect"], q):
        col = tools.snapshot().get("collections", [])
        sc = yield {"thought": "Pull payment scores for open invoices.", "tool": "get_invoice_scores", "args": {}}
        if not col:
            yield {"thought": "Nothing overdue.", "answer": f"No overdue invoices in the collections queue ({sc['n']} open scored)."}
            return
        cap = tools.policy()["auto_collection_max_usd"]
        # The queue is ranked by carry cost, so small invoices rarely make it; take small overdue ones from the scores,
        # keeping the batch total <= cap so it auto-executes (tiered autonomy).
        small, room = [], cap
        for r in sorted((r for r in tools.snapshot()["scores"] if r.get("is_overdue")), key=lambda r: -r["amount_usd"]):
            if r["amount_usd"] <= room and len(small) < 3:
                small.append(r)
                room -= r["amount_usd"]
        large = [c for c in col if c["amount_usd"] > cap][:3]
        res = []
        if small:
            res.append((yield {"thought": f"Invoices <= ${cap:,.0f} can be chased automatically.", "tool": "propose_collection",
                               "args": {"invoice_ids": [c["invoice_id"] for c in small]}}))
        if large:
            res.append((yield {"thought": "Larger overdue invoices need a human to approve the dunning email.",
                               "tool": "propose_collection", "args": {"invoice_ids": [c["invoice_id"] for c in large]}}))
        top = col[0]
        yield {"thought": "Summarise.", "answer":
               f"{len(col)} invoices in the collections queue ({sum(c['days_overdue'] > 0 for c in col)} overdue); largest carry cost is {top['customer_name']} {top['invoice_id']} "
               f"(${top['amount_usd']:,.0f}, {top['days_overdue']}d overdue, " +
               (f"P(paid within 30d) {top.get('p_paid_30d', top['p_ens']):.0%}"
                + (", doubtful: escalate to credit hold" if top.get("action") == "escalate_credit_hold" else "")
                if top["days_overdue"] > 0 else f"P(pay) {top['p_ens']:.0%}") + "). " +
               " ".join(f"Proposal {r['proposal_id']}: {r['rationale']} -> {_status_line(r)}." for r in res)}
    elif re.search(INTENTS["pay"], q):
        yield from _plan_payables(q)
    elif re.search(INTENTS["sales"], q):
        yield from _plan_sales()
    elif customers:
        tr = yield {"thought": "Look at this customer's payment drift.", "tool": "get_trends", "args": {"customer": customers[0]}}
        sc = yield {"thought": "And their open invoice scores.", "tool": "get_invoice_scores", "args": {"customer": customers[0]}}
        c = (tr["customers"] or [{}])[0]
        rows = sc["rows"]
        name = c.get("name") or (rows[0]["customer_name"] if rows else customers[0])
        parts = [f"{name}: trend status {c.get('status', 'n/a')}"]
        if c.get("slope") is not None:
            parts.append(f"days-late slope {c['slope']:+.1f} days/invoice")
        if c.get("cusum"):
            parts.append(f"CUSUM at {c['cusum'][-1]:.1f}" + (" (alarm)" if c.get("status") == "alarm" else ""))
        if c.get("lead_invoices"):
            parts.append(f"CUSUM flagged {c['lead_invoices']} invoices before the on-time rate fell below 50%")
        for r in rows[:3]:
            parts.append(f"{r['invoice_id']} ${r['amount_usd']:,.0f} P(pay) {r['p_ens']:.0%} grade {r['grade']}"
                         + (f" rules: {', '.join(r['rules_fired'])}" if r["rules_fired"] else ""))
        yield {"thought": "Explain.", "answer": "; ".join(parts) + "."}
    elif re.search(INTENTS["slip"], q):
        tr = yield {"thought": "Scan every customer's payment trend (CUSUM + Theil-Sen).", "tool": "get_trends", "args": {}}
        bad = [c for c in tr["customers"] if c["status"] in ("alarm", "watch")]
        yield {"thought": "Summarise.", "answer": ("Slipping: " + "; ".join(
            f"{c['name']} {c['status'].upper()} (days-late slope {c.get('slope') or 0:+.1f}/invoice)" for c in bad) + "."
            if bad else "No customer shows a CUSUM alarm or watch flag.")}
    elif re.search(INTENTS["fx"], q):
        fx = yield {"thought": "Pull FX exposure and VaR.", "tool": "get_fx_risk", "args": {}}
        exp = "; ".join(f"{e['ccy']} net {_m(e['net_usd'])}" for e in fx["exposure"])
        yield {"thought": "Summarise.", "answer": f"FX exposure: {exp}. {fx['horizon_days']}-day VaR95 {_m(fx['var95'])}, "
               f"VaR99 {_m(fx['var99'])}. Hedge proposals are out of scope for the agent today."}
    elif re.search(INTENTS["forecast"], q):
        fc = yield {"thought": "Pull the 13-week forecast.", "tool": "get_forecast", "args": {}}
        w = next(x for x in fc["weeks"] if x["week"] == fc["min_week"])
        yield {"thought": "Summarise.", "answer": f"Opening cash {_m(fc['opening_cash'])}. The P5 path is lowest in week "
               f"{w['week']} ({w['week_start']}) at {_m(w['p5'])} vs a {_m(fc['buffer'])} buffer; cash-at-risk "
               f"{_m(fc['cash_at_risk'])}. Week 13 P50 {_m(fc['weeks'][-1]['p50'])}."}
    else:
        k = yield {"thought": "Start from the cash position.", "tool": "get_cash_position", "args": {}}
        yield {"thought": "Summarise.", "answer": f"Operating cash {_m(k['operating_cash'])}, buffer {_m(k['buffer'])}, "
               f"idle {_m(k['idle_cash'])} at the {tools.policy()['deposit_rate']:.2%} deposit rate (the recommended "
               f"{_m(k['investable'])} ladder yields {k['blended_yield']:.2f}%). Cash-at-risk {_m(k['cash_at_risk'])}, "
               f"DSO {k['dso']:.1f}. Ask me to invest idle cash, chase overdue invoices, plan a vendor payment run, or explain a customer."}


def _plan_payables(q: str):
    ap = yield {"thought": "Pull the Tue/Thu payment-run calendar, held invoices and early-pay discounts.",
                "tool": "get_payables", "args": {}}
    runs, d = ap["runs"], ap["discounts"]
    day = next((r for r in runs if r["weekday"].lower() in q), None) if re.search(r"tue|thu", q) else None
    run = day or (runs[0] if runs else None)
    held = "; ".join(f"{h['invoice_no']} {h['vendor']} {_m(h['amount_usd'])} ({', '.join(h['codes'])})" for h in ap["held"])
    disc = (f"Early-pay discounts: {d['eligible']} invoice(s) from {', '.join(d['vendors'])} qualify; taking the {d['pct']:g}% "
            f"early-pay discount earns {d['annualized_pct']:.2f}% annualized vs the 13-week bill at {d['tbill_13w_cey']:.2f}% CEY "
            f"(hurdle {d['hurdle_pct']:.2f}%), so take them: {_m(d['savings_usd'])} saved."
            if d["eligible"] else "No early-pay discount windows are open.")
    if d["missed_window"]:
        disc += f" {d['missed_window']} discount window(s) already closed."
    only_disc = "discount" in q and not re.search(r"run|paying|tue|thu|vendor", q)
    prop = None
    if run and not only_disc:
        prop = yield {"thought": f"Propose releasing the {run['weekday']} {run['date']} run; policy excludes held invoices.",
                      "tool": "propose_payment_run", "args": {"run_date": run["date"]}}
    head = (f"{run['weekday']} {run['date']} payment run: {run['n_invoices']} invoice(s), {_m(run['total_usd'])} "
            f"after {_m(run['discounts_usd'])} in early-pay discounts. " if run else "No payment run scheduled. ")
    yield {"thought": "Summarise the run, the holds and the discount call.", "answer":
           ("" if only_disc else head) + (f"On HOLD (3-way match, not paid until cleared): {held}. " if held else "")
           + disc + (f" Proposal {prop['proposal_id']}: {_status_line(prop)}." if prop else "")}


def _plan_quality():
    dq = yield {"thought": "Pull the data-quality checklist, gating and benchmark.", "tool": "get_data_quality", "args": {}}
    if not dq.get("available"):
        yield {"thought": "No checklist.", "answer": "No data-quality checklist in this snapshot; rerun the pipeline."}
        return
    o, g = dq["overall"], dq["gating"]
    worst = "; ".join(f"{c['id']} \"{c['rule'].rstrip('.')}\" {c['status'].upper()} ({c['severity']}, {c['dataset']}, "
                      f"{c['failed']} record(s), e.g. {', '.join(c['examples'][:2])})" for c in dq["worst"])
    held = sum(len(v) for v in g["held_ids"].values())
    fmt = lambda d: ", ".join(f"{k} {v}" for k, v in d.items()) or "none"  # noqa: E731
    gating = (f"Gating excluded {sum(g['excluded'].values())} record(s) from model training ({fmt(g['excluded'])}), "
              f"held {held} for payment, down-weighted {sum(g['downweighted'].values())} ({fmt(g['downweighted'])}) "
              f"and imputed {sum(g.get('imputed', {}).values())} store-day(s) in the POS series "
              f"({fmt(g.get('imputed', {}))}).")
    packs = ", ".join(f"{p['name']} ({p['n_checks']} checks)" for p in dq.get("packs", []) if p["enabled"])
    yield {"thought": "Summarise.", "answer":
           f"Data quality {o['score']:.1f}/100, grade {o['grade']} (severity-weighted pass rate): {o['n_checks']} checks, "
           f"{o['n_failed_critical']} critical check(s) failing. Packs enabled: {packs or 'core'}. "
           f"Worst: {worst or 'none'}. {gating} "
           + (f"Benchmark: {dq['benchmark_summary']}" if dq["benchmark_summary"] else "")}


def _plan_sales():
    sf = yield {"thought": "Pull the retail POS forecast and store trends.", "tool": "get_sales_forecast", "args": {}}
    wk = sf["weekly"] or []
    nxt = wk[0] if wk else None
    slip = [t for t in sf["store_trends"] or [] if t["slipping"]]
    dow = sf["components"]["dow_factors"]
    peak = max(dow, key=dow.get)
    yield {"thought": "Summarise.", "answer":
           f"Retail sales last 7 days {_m(sf['pos_7d_sales'])}. " +
           (f"Next week's POS cash receipts (week of {nxt['week_start']}) P50 {_m(nxt['receipts_p50'])} "
            f"(P5 {_m(nxt['receipts_p5'])}, P95 {_m(nxt['receipts_p95'])}); 13-week total P50 "
            f"{_m(sum(w['receipts_p50'] for w in wk))}. " if nxt else "") +
           f"Backtest MAPE {sf['mape']:.1%} vs {sf['baseline_mape']:.1%} seasonal-naive. Busiest day {peak} "
           f"({dow[peak]:.2f}x average); trend {sf['components']['trend_pct_yoy']:+.1%} YoY. " +
           ("Slipping stores: " + ", ".join(f"{t['store_name']} ({t['yoy_pct']:+.1%} YoY)" if t["yoy_pct"] is not None
                                            else t["store_name"] for t in slip) + "."
            if slip else "No store is slipping vs last year.")}


def planner_handles(message: str) -> bool:
    """True when rule_plan maps the question to a specific intent (not the generic cash-position fallback)."""
    q = message.lower()
    return bool(tools._find_customer(q)) or any(re.search(p, q) for p in INTENTS.values())


# ------------------------------------------------------------------ hybrid explainer
EXPLAIN_SYSTEM = """You are Treasury Terminal, explaining results to a corporate treasurer.
You get the question, the policy results, and a verified draft answer. Rewrite the draft as a short, clear explanation
(at most 90 words, plain prose). Cite the key numbers exactly as written in the draft or tool results; never invent,
round differently, or compute new dollar figures. Keep proposal ids and statuses. Reply as JSON {"answer": str}."""
EXPLAIN_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"],
                  "additionalProperties": False}
_USD = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(k|m|b|thousand|million|billion)?\b", re.I)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}


def _usd_figures(text: str) -> list[tuple[str, float, float]]:
    """[(as written, value, rounding tolerance)] for every $ figure in text."""
    out = []
    for m in _USD.finditer(text):
        digits, unit = m.group(1).replace(",", ""), _SCALE.get((m.group(2) or "").lower(), 1.0)
        dec = len(digits.split(".")[1]) if "." in digits else 0
        out.append((m.group(0).strip(), float(digits) * unit, 0.5 * 10 ** -dec * unit + 0.01))
    return out


def ungrounded_figures(text: str, sources: str) -> list[str]:
    """$ figures in text that match no number in sources (raw tool JSON + the template's own $ figures)."""
    known = [abs(float(x)) for x in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", re.sub(r"(?<=\d),(?=\d{3})", "", sources))]
    known += [v for _, v, _ in _usd_figures(sources)]
    return [s for s, v, tol in _usd_figures(text) if not any(abs(v - k) <= tol for k in known)]


def _explain(message: str, steps: list[dict], template: str, lang: str = "en") -> tuple[str, str, str]:
    """One LLM call -> (thought, answer, provider). Falls back to the template if the call fails or invents figures."""
    prov = llm.provider()
    system = EXPLAIN_SYSTEM + ("\n" + ZH_STYLE if lang == "zh" else "")
    # Raw tool JSON costs ~25s of local prefill; the template already carries the figures, so send policy outcomes only.
    facts = "\n".join(
        f"{s['tool']} -> {r['proposal_id']} {r['status']}: " + ("; ".join(f"FAILED {c['name']} ({c['detail']})"
                                                                for c in r.get("failed_checks", [])) or "all checks pass")
        for s in steps if isinstance(r := s["result"], dict) and "proposal_id" in r) or "(read-only tools, no proposals)"
    try:
        out = llm.complete_json(system, [{"role": "user", "content":
                                f"Question: {message}\nTools called: {', '.join(s['tool'] for s in steps)}\n"
                                f"Policy results:\n{facts}\nVerified draft answer:\n{template}"}],
                                EXPLAIN_SCHEMA)
        text = str(out.get("answer") or "").strip()
        why = "empty answer" if not text else ""
    except Exception as e:
        text, why = "", f"{type(e).__name__}: {str(e)[:120]}"
    if text and not why:
        bad = ungrounded_figures(text, "\n".join(json.dumps(s["result"], default=str) for s in steps) + "\n" + template)
        if not bad:
            return "Explanation written by the LLM from the tool results; every $ figure checked against them.", text, prov
        why = "figures not in tool results: " + ", ".join(bad[:5])
    audit.append("agent", "tool_result", {"explainer": "template", "reason": why})
    return (f"LLM explanation rejected ({why}); using the deterministic template answer.",
            template + " [template answer: LLM explanation failed verification]", "rules")


# ------------------------------------------------------------------ loop
def _compact(result) -> str:
    s = json.dumps(result, default=str)
    return s if len(s) <= 4000 else s[:4000] + "...(truncated)"


def _tool_step(run_id, i, provider, thought, tool, args, proposal_ids):
    audit.append("agent", "tool_call", {"run_id": run_id, "tool": tool, "args": args})
    result = tools.call(tool, args, run_id)
    audit.append("agent", "tool_result", {"run_id": run_id, "tool": tool, "result": _compact(result)[:1000]})
    if isinstance(result, dict) and "proposal_id" in result:
        proposal_ids.append(result["proposal_id"])
    step = {"run_id": run_id, "step": i, "provider": provider, "thought": thought, "tool": tool, "args": args,
            "result": result, "answer": None, "final": False}
    return step, result


def _final(run_id, i, provider, thought, answer, proposal_ids):
    audit.append("agent", "tool_result", {"run_id": run_id, "answer": answer})
    return {"run_id": run_id, "step": i, "provider": provider, "thought": thought, "tool": None, "args": {},
            "result": None, "answer": answer, "final": True, "proposal_ids": list(proposal_ids)}


def _run_rules(message, run_id, start, proposal_ids, explain=False, lang="en", original=None):
    plan = rule_plan(message)
    s = next(plan)
    done = []
    for i in range(start, start + MAX_STEPS):
        if s.get("answer") is not None:
            thought, answer, prov = s["thought"], s["answer"], "rules"
            if explain:  # planner steps are already streamed; show the UI the LLM is now writing
                yield {"run_id": run_id, "step": i, "provider": llm.provider(), "thought":
                       f"Planner done; {llm.model()} is writing the explanation from these results.",
                       "tool": None, "args": {}, "result": None, "answer": None, "final": False}
                thought, answer, prov = _explain(original or message, done, answer, lang)
                i += 1
            yield _final(run_id, i, prov, thought, answer, proposal_ids)
            return
        step, result = _tool_step(run_id, i, "rules", s["thought"], s["tool"], s["args"], proposal_ids)
        done.append(step)
        yield step
        s = plan.send(result)


def run(message: str, run_id: str | None = None, lang: str = "en"):
    run_id = run_id or uuid.uuid4().hex[:8]
    prov = llm.provider()
    audit.append("user", "prompt", {"run_id": run_id, "message": message, "provider": prov, "lang": lang})
    proposal_ids: list[str] = []
    original, message = message, to_planner_text(message, lang)
    if prov == "none":
        yield from _run_rules(message, run_id, 0, proposal_ids)
        return
    hybrid = llm.mode() == "hybrid"
    if hybrid and planner_handles(message):
        yield from _run_rules(message, run_id, 0, proposal_ids, explain=True, lang=lang, original=original)
        return
    if lang == "zh":
        message = original + "\n(" + ZH_STYLE + ")"
    max_steps = HYBRID_FALLBACK_STEPS if hybrid else MAX_STEPS
    msgs = [{"role": "user", "content": message}]
    for i in range(max_steps):
        if i == max_steps - 1:
            msgs[-1]["content"] += "\nThis is your last step: set tool to null and give the final answer now."
        out, err = None, None
        for _ in range(2):
            try:
                out = llm.complete_json(SYSTEM, msgs)
                break
            except Exception as e:  # transport error or unparseable JSON
                err = e
        if out is None:
            yield {"run_id": run_id, "step": i, "provider": prov, "thought":
                   f"LLM call failed twice ({type(err).__name__}: {str(err)[:160]}); falling back to the rule-based planner.",
                   "tool": None, "args": {}, "result": None, "answer": None, "final": False}
            yield from _run_rules(message, run_id, i + 1, proposal_ids)
            return
        msgs.append({"role": "assistant", "content": json.dumps(out)})
        tool, answer, thought = out.get("tool"), out.get("answer"), out.get("thought", "")
        if not tool or tool == "null":
            if answer:
                yield _final(run_id, i, prov, thought, answer, proposal_ids)
                return
            msgs.append({"role": "user", "content": "Give either a tool call or a final answer."})
            continue
        try:
            args = json.loads(out.get("args_json") or "{}")
            args = args if isinstance(args, dict) else {}
        except json.JSONDecodeError:
            args = {}
        step, result = _tool_step(run_id, i, prov, thought, tool, args, proposal_ids)
        yield step
        note = ""
        if isinstance(result, dict) and result.get("status") == "BLOCKED":
            note = ("\nPOLICY BLOCKED this proposal. Failed checks: " +
                    "; ".join(f"{c['name']}: {c['detail']}" for c in result["failed_checks"]) +
                    "\nRevise the proposal (or call propose_tbill_ladder() with no amount) and explain the block.")
        msgs.append({"role": "user", "content": f"TOOL_RESULT {tool}: {_compact(result)}{note}"})
    yield _final(run_id, max_steps, prov, "Step limit reached.",
                 "I reached the step limit before finishing; see the trace above for what I found.", proposal_ids)
