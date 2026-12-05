"""Agent tools: read-only views of the Snapshot plus propose_* (no execute tool exists for the agent)."""
from __future__ import annotations

import json
import re

from agent import proposals
from agent.audit import ROOT, out_dir  # noqa: F401 (ROOT re-exported)

FIXTURE = ROOT / "tests" / "fixtures" / "snapshot_fixture.json"
_CTX: dict = {}


def load_snapshot() -> dict:
    p = out_dir() / "snapshot.json"
    _CTX["snapshot"] = json.loads((p if p.exists() else FIXTURE).read_text(encoding="utf-8"))
    _CTX["snapshot_source"] = str(p if p.exists() else FIXTURE)
    return _CTX["snapshot"]


def set_snapshot(snap: dict) -> None:
    _CTX["snapshot"] = snap


def snapshot() -> dict:
    return _CTX.get("snapshot") or load_snapshot()


def policy() -> dict:
    return json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))


def _find_customer(name: str | None) -> list[str]:
    """Customer ids matching an id or a case-insensitive name fragment."""
    if not name:
        return []
    q = name.lower()
    s = snapshot()
    names = {r["customer_id"]: r["customer_name"] for r in s["scores"]}
    names.update({c["customer_id"]: c["name"] for c in s["trends"].get("customers", [])})
    words = set(re.findall(r"[a-z0-9]+", q))
    return [cid for cid, n in names.items()
            if cid.lower() in words or n.lower().split()[0] in words or (len(q) >= 4 and q in n.lower())]


# ------------------------------------------------------------------ read tools
def get_cash_position() -> dict:
    return snapshot()["kpis"]


def get_forecast(weeks: int | None = None) -> dict:
    f = snapshot()["forecast"]
    return {"weeks": [{k: w[k] for k in ("week", "week_start", "p5", "p50", "p95")} for w in f["weeks"][:weeks or None]],
            "cash_at_risk": f["cash_at_risk"], "min_week": f["min_week"], "buffer": f["buffer"], "opening_cash": f["opening_cash"]}


def get_market_rates() -> dict:
    s = snapshot()
    m = s["market"]
    return {"rates": m["rates"], "tbills": m["tbills"], "fx_pairs": m["fx_pairs"], "asof": m["asof"],
            "sources": [{k: x[k] for k in ("key", "ok", "stale", "data_date")} for x in s["sources"]]}


def get_invoice_scores(customer: str | None = None, min_amount: float | None = None, low_confidence_only: bool = False) -> dict:
    rows = snapshot()["scores"]
    if customer:
        ids = _find_customer(customer)
        rows = [r for r in rows if r["customer_id"] in ids]
    if min_amount:
        rows = [r for r in rows if r["amount_usd"] >= float(min_amount)]
    if low_confidence_only:
        rows = [r for r in rows if r["low_confidence"]]
    keep = ("invoice_id", "customer_name", "amount_usd", "due_date", "days_to_due", "p_lr", "p_beta", "p_surv",
            "grade", "p_ens", "low_confidence", "rules_fired")
    return {"n": len(rows), "rows": [{k: r.get(k) for k in keep} for r in rows[:25]]}


def get_trends(customer: str | None = None) -> dict:
    t = snapshot()["trends"]
    cs = t.get("customers", [])
    if customer:
        ids = _find_customer(customer)
        cs = [c for c in cs if c["customer_id"] in ids]
    else:  # overview: worst first, without per-invoice series (they would swamp the LLM context)
        rank = {"alarm": 0, "watch": 1}
        cs = [{k: v for k, v in c.items() if not isinstance(v, list)} for c in sorted(cs, key=lambda c: rank.get(c["status"], 2))]
    return {"customers": cs[:10], "dso_latest": (t.get("dso") or [None])[-1]}


def get_variance() -> dict:
    v = snapshot()["variance"]
    return {k: v.get(k) for k in ("wape", "bias", "waterfall", "by_category")}


def get_fx_risk() -> dict:
    return snapshot()["fx"]


def get_payables() -> dict:
    """Next Tue/Thu payment runs, invoices on HOLD (three-way-match exceptions) and the early-pay discount call."""
    p = snapshot().get("payables") or {}
    inv = p.get("invoices", [])
    held = [{"invoice_no": i["invoice_no"], "vendor": i["vendor"], "source": i["source"], "amount_usd": i["amount_usd"],
             "codes": [e["code"] for e in i["exceptions"]], "detail": "; ".join(e["detail"] for e in i["exceptions"])}
            for i in inv if i["hold"]]
    elig = [i for i in inv if i["discount"]["eligible"]]
    take = [i for i in elig if i["discount"]["take"]]
    missed = [i for i in inv if i["discount"]["pct"] and not i["discount"]["eligible"]]
    return {"runs": p.get("runs", []), "held": held, "totals": p.get("totals", {}), "discounts": {
        "eligible": len(elig), "take": len(take), "missed_window": len(missed),
        "pct": max((i["discount"]["pct"] for i in elig), default=None),
        "annualized_pct": max((i["discount"]["annualized_pct"] for i in elig), default=None),
        "hurdle_pct": p.get("hurdle_pct"), "tbill_13w_cey": p.get("tbill_13w_cey"),
        "savings_usd": round(sum(i["discount"]["saving_usd"] for i in take), 2),
        "vendors": sorted({i["vendor"] for i in elig})}}


def get_sales_forecast() -> dict:
    """Retail POS: 13-week cash-receipt bands, backtest MAPE vs seasonal-naive, model components, slipping stores."""
    s = snapshot().get("sales") or {}
    return {k: s.get(k) for k in ("weekly", "mape", "baseline_mape", "components", "store_trends")} | {
        "pos_7d_sales": snapshot()["kpis"].get("pos_7d_sales")}


SEV_RANK = {"critical": 0, "major": 1, "minor": 2}


def get_data_quality() -> dict:
    """Data-quality checklist: overall score/grade, worst checks, what gating excluded/held, benchmark headline."""
    q = snapshot().get("quality") or {}
    if not q:
        return {"available": False}
    bad = [c for c in q.get("checks", []) if c["status"] in ("fail", "warn")]
    bad.sort(key=lambda c: (c["status"] != "fail", SEV_RANK.get(c["severity"], 3), c.get("pass_rate") or 0))
    g = q.get("gating") or {}
    return {"available": True, "overall": q["overall"], "dimensions": q.get("dimensions", []),
            "worst": [{k: c.get(k) for k in ("id", "dataset", "dimension", "severity", "status", "rule", "failed",
                                             "pass_rate", "examples", "fix_hint", "used_by")} for c in bad[:3]],
            "n_failing": len(bad),
            "gating": {"excluded": {k: v for k, v in g.get("excluded", {}).items() if v},
                       "downweighted": {k: v for k, v in g.get("downweighted", {}).items() if v},
                       "imputed": {k: v for k, v in g.get("imputed", {}).items() if v},
                       "held_ids": g.get("held_ids", {}), "policy": g.get("policy")},
            "packs": q.get("packs", []),
            "benchmark_summary": (q.get("benchmark") or {}).get("summary", ""),
            "references": q.get("references", {})}


# ------------------------------------------------------------------ propose tools
def _split_longest_first(amount: float, tenors: list[str], cap: float) -> list[dict]:
    """Amount override: everything goes to the longest allowed tenor, in legs of at most the per-leg cap."""
    tenor = max(tenors, key=lambda t: int(t.rstrip("w")))
    legs, left = [], float(amount)
    while left > 0.5:
        legs.append({"tenor": tenor, "amount": round(min(left, cap), 2)})
        left -= legs[-1]["amount"]
    return legs


def propose_tbill_ladder(amount: float | None = None, tenors: list[str] | None = None, run_id: str = "") -> dict:
    s, pol = snapshot(), policy()
    rates = s["market"]["tbills"]
    allowed = [t for t in rates if f"TBILL_{t.upper()}" in pol["allowed_instruments"]
               and int(t.rstrip("w")) <= pol["max_tenor_weeks"]]
    if amount is None:
        legs = [{"tenor": l["tenor"], "amount": l["amount"]} for l in s["ladder"]["legs"]
                if l["amount"] > 0 and (not tenors or l["tenor"] in tenors)]
        why = "recommender ladder sized from the per-week P5 path (longest tenor first)"
    else:
        legs = _split_longest_first(amount, [t for t in (tenors or allowed)], pol["max_single_action_usd"])
        why = f"requested amount ${float(amount):,.0f} allocated to the longest allowed tenor"
    for l in legs:
        l["cey"] = rates.get(l["tenor"], {}).get("cey")
    total = round(sum(l["amount"] for l in legs), 2)
    dep = pol["deposit_rate"]
    # same basis as engine.forecast.ladder: deposit act/360 -> 365, term = 7*weeks days
    pickup = sum(l["amount"] * ((l["cey"] or 0) / 100 - dep * 365 / 360) * 7 * int(l["tenor"].rstrip("w")) / 365
                 for l in legs)
    params = {"legs": legs, "total": total, "pickup_usd": round(pickup)}
    p = proposals.create("tbill_ladder", params, f"{why}; est. pickup ${pickup:,.0f} vs {dep:.2%} deposit",
                         ["kpis.idle_cash", "forecast.weeks[].p5", "market.tbills", "ladder"], s, pol, run_id)
    return _summary(p)


def propose_collection(invoice_ids: list[str], run_id: str = "") -> dict:
    s, pol = snapshot(), policy()
    rows = {r["invoice_id"]: r for r in s["scores"]}
    picked = [rows[i] for i in invoice_ids if i in rows]
    total = round(sum(r["amount_usd"] for r in picked), 2)
    lines = "\n".join(f"- {r['invoice_id']}: ${r['amount_usd']:,.0f} due {r['due_date']}" for r in picked)
    email = (f"Subject: Payment reminder\n\nHello,\n\nOur records show the following invoice(s) open:\n{lines}\n\n"
             "Please confirm the expected payment date or let us know of any issue.\n\nAccounts Receivable")
    params = {"invoice_ids": list(invoice_ids), "total": total, "email": email}
    p = proposals.create("collection", params, f"dunning email for {len(picked)} invoice(s), ${total:,.0f}",
                         [f"scores[{i}]" for i in invoice_ids], s, pol, run_id)
    return _summary(p)


def propose_payment_run(run_date: str | None = None, run_id: str = "") -> dict:
    """Release one Tue/Thu vendor payment run: every scheduled invoice on that date except those on HOLD."""
    s, pol = snapshot(), policy()
    pay = s.get("payables") or {}
    run_date = run_date or (pay.get("runs") or [{}])[0].get("date")
    rows = [i for i in pay.get("invoices", []) if i["pay_date"] == run_date]
    paid = [i for i in rows if not i["hold"]]
    cash = lambda i: i["payable_usd"] - (i["discount"]["saving_usd"] if i["discount"]["take"] else 0)  # noqa: E731
    total = round(sum(cash(i) for i in paid), 2)
    saving = round(sum(i["discount"]["saving_usd"] for i in paid if i["discount"]["take"]), 2)
    # invoice_no + source: a re-keyed PAPER duplicate shares the ERP original's number
    params = {"run_date": run_date, "invoices": [[i["invoice_no"], i["source"]] for i in paid], "total": total,
              "discounts_usd": saving, "held_excluded": [[i["invoice_no"], i["source"]] for i in rows if i["hold"]]}
    p = proposals.create("payment_run", params, f"vendor payment run {run_date}: {len(paid)} invoice(s), ${total:,.0f}"
                         f" net of ${saving:,.0f} early-pay discounts; {len(params['held_excluded'])} held invoice(s) excluded",
                         ["payables.runs", "payables.invoices", "forecast.weeks[].p5"], s, pol, run_id)
    return _summary(p)


def _summary(p: dict) -> dict:
    return {"proposal_id": p["id"], "status": p["status"], "approvals_required": p["approvals_required"],
            "params": p["params"], "rationale": p["rationale"],
            "failed_checks": [c for c in p["policy"]["checks"] if not c["ok"]],
            "checks": [{"name": c["name"], "ok": c["ok"], "detail": c["detail"]} for c in p["policy"]["checks"]]}


TOOLS = {f.__name__: f for f in (get_cash_position, get_forecast, get_market_rates, get_invoice_scores, get_trends,
                                  get_variance, get_fx_risk, get_payables, get_sales_forecast, get_data_quality, propose_tbill_ladder,
                                  propose_collection, propose_payment_run)}
PROPOSE = {"propose_tbill_ladder", "propose_collection", "propose_payment_run"}

TOOL_DOCS = """get_cash_position() -> KPIs: operating_cash, buffer, idle_cash, investable, blended_yield, cash_at_risk, dso
get_forecast(weeks?) -> 13-week P5/P50/P95 cash path, buffer, cash_at_risk
get_market_rates() -> SOFR/EFFR, T-bill BDR/CEY by tenor, FX pairs, source freshness
get_invoice_scores(customer?, min_amount?, low_confidence_only?) -> open invoice payment scores (max 25 rows)
get_trends(customer?) -> per-customer CUSUM/slope payment drift, latest DSO
get_variance() -> forecast vs actual waterfall, WAPE, bias
get_fx_risk() -> FX exposure by currency, VaR95/99
get_payables() -> next Tue/Thu vendor payment runs, invoices on HOLD (3-way-match exceptions), early-pay discount vs T-bill
get_sales_forecast() -> retail POS 13-week cash receipts, backtest MAPE, day-of-week/holiday effects, slipping stores
get_data_quality() -> data-quality checklist score/grade (8 dimensions), worst failing checks, records excluded/held by gating, benchmark
propose_tbill_ladder(amount?, tenors?) -> T-bill ladder proposal checked by policy. Omit amount to use the recommender ladder.
propose_collection(invoice_ids) -> dunning-email proposal checked by policy
propose_payment_run(run_date?) -> release a Tue/Thu vendor payment run (HOLD invoices excluded), checked by policy"""


def call(name: str, args: dict, run_id: str = "") -> dict:
    if name not in TOOLS:
        return {"error": f"unknown tool {name}; available: {sorted(TOOLS)}"}
    if name in PROPOSE:
        args = {**args, "run_id": run_id}
    try:
        return TOOLS[name](**args)
    except TypeError as e:
        return {"error": f"bad arguments for {name}: {e}"}
