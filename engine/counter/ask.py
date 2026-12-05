"""Owner questions -> intent -> deterministic figures -> answer in en / cmn (Simplified) / yue (Traditional, Cantonese).
The optional LLM may only rephrase; any $ figure it writes must already be in the deterministic figures."""
from __future__ import annotations

import os
import re
from datetime import date

from engine.counter import money

AFFORD = ("afford", "fit", "enough", "夠唔夠", "够不够", "夠不夠", "夠唔", "够", "夠", "買得起", "买得起", "付得起", "負擔得起", "负担得起", "得起", "负担", "負擔")
RENT = ("rent", "租", "房租", "舖租", "铺租")
ORDER = ("order", "deliver", "supplier", "tray", "訂", "订", "貨", "货", "送", "盤", "盘")
WHY = ("why", "reason", "點解", "为什么", "為什麼", "为啥", "點解要")
SALES = ("sale", "sold", "sell", "today", "賣咗", "卖了", "賣", "卖", "生意", "今日", "今天", "幾多", "多少", "收")
WEEKDAY = {"en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
           "cmn": ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"],
           "yue": ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]}
_NUM = re.compile(r"\$?\s*(\d[\d,]*(?:\.\d+)?)")


_CN_DIG = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000, "萬": 10000}
_CN_NUM = re.compile(f"[{''.join(_CN_DIG)}{''.join(_CN_UNIT)}]+")


def cn_number(s: str) -> int:
    """Chinese numerals as speech recognizers write them: 一百五十 / colloquial 一百五 (=150) / 一千二 / 两百 / 十五."""
    total = section = num = 0
    last_unit, prev_unit = 0, False
    for ch in s:
        if ch in _CN_DIG:
            num, prev_unit = _CN_DIG[ch], ch not in "零〇" and prev_unit
        else:
            u = _CN_UNIT[ch]
            if u == 10000:
                total += (section + num) * u
                section = 0
            else:
                section += (num or 1) * u
            num, last_unit, prev_unit = 0, u, True
    if num and prev_unit and last_unit >= 100:  # colloquial trailing digit: 一百五 -> 150, 一千二 -> 1200
        num *= last_unit // 10
    return total + section + num


def parse_amount(q: str) -> float | None:
    m = _NUM.search(q or "")
    if m:
        return float(m.group(1).replace(",", ""))
    # several numerals ("进一批一百五的货"): measure words like 一批/一张 are small, so take the largest amount
    vals = [cn_number(m) for m in _CN_NUM.findall(q or "")]
    best = max(vals, default=0)
    return float(best) if best > 1 else None


def intent(q: str) -> str:
    ql = (q or "").lower()
    has = lambda words: any(w in ql for w in words)  # noqa: E731
    if has(AFFORD) or (has(RENT) and parse_amount(q) is not None):
        return "afford"
    if has(WHY):
        return "why"
    if has(ORDER):
        return "orders"
    if has(SALES):
        return "sales"
    return "unknown"


def usd(x: float) -> str:
    s = f"${abs(x):,.2f}".replace(".00", "")
    return "-" + s if x < 0 else s


def _day(d: str | None, lang: str) -> str:
    return f"{WEEKDAY[lang][date.fromisoformat(d).weekday()]} {d}" if d else "?"


def _sales(st, lang):
    t = money.totals(st)
    n, u = len(t["confirmed_sale_ids"]), t["unresolved_count"]
    f = {"confirmed_sales": t["confirmed_sales"], "confirmed_count": n, "unresolved_count": u}
    a = usd(t["confirmed_sales"])
    txt = {"en": f"Confirmed sales: {a} ({n} sale). {u} possible sale is unresolved with no known amount, so it is not counted. Price inquiries are never counted as sales.",
           "cmn": f"已确认的销售：{a}（{n}笔）。有{u}笔可能的交易还未确认，金额未知，所以没有计入。询价不算销售。",
           "yue": f"確認咗嘅生意：{a}（{n}單）。有{u}單可能嘅交易未確認，唔知幾多錢，所以冇計入。問價唔當係生意。"}
    return txt, f, t["confirmed_sale_ids"] + t["unresolved_ids"], [*([] if not t["confirmed_sales_missing_amount"] else ["sale_amount"])]


def _orders(st, lang):
    t = money.totals(st)
    rows = t["supplier_orders"]
    if not rows:
        none = {"en": "No supplier order has been recorded.", "cmn": "没有记录到任何订货。", "yue": "冇記錄到有訂貨。"}
        return none, {"orders": []}, [], ["supplier_order"]
    parts = {k: [] for k in WEEKDAY}
    for o in rows:
        q = f"{o['quantity']:g} {o['unit'] or ''}".strip() if o["quantity"] is not None else (o["item"] or "?")
        ok = o["confirmed"] is True
        parts["en"].append(f"{q} for {_day(o['due_date'], 'en')}: requested, delivery {'confirmed' if ok else 'NOT confirmed'}")
        parts["cmn"].append(f"{q}，{_day(o['due_date'], 'cmn')}：已下单，送货{'已确认' if ok else '未确认'}")
        parts["yue"].append(f"{q}，{_day(o['due_date'], 'yue')}：已經叫咗貨，送貨{'確認咗' if ok else '未確認'}")
    txt = {"en": "Supplier orders: " + "; ".join(parts["en"]) + ".",
           "cmn": "订货：" + "；".join(parts["cmn"]) + "。", "yue": "訂貨：" + "；".join(parts["yue"]) + "。"}
    return txt, {"orders": rows}, [o["id"] for o in rows], [o["id"] + ".delivery_confirmation" for o in rows if o["confirmed"] is not True]


def _afford(st, q, lang):
    a = money.affordability(st, parse_amount(q))
    ids = a["excluded_ids"] + money.totals(st)["confirmed_sale_ids"] + a.get("obligation_ids", [])
    if "opening_cash" in a["missing"]:
        txt = {"en": "How much cash did you start with today? I need the opening cash before I can answer, and I will not assume it is zero.",
               "cmn": "今天开始时手上有多少现金？我需要知道开店现金才能回答，不会当作零。",
               "yue": "今日開舖手上有幾多現金？要知道開舖現金先答到你，我唔會當佢係零。"}
        return txt, a, ids, a["missing"]
    if a["missing"]:
        txt = {"en": "Tell me the order amount (for example $150) and I can check it against rent.",
               "cmn": "请告诉我订货金额（例如 $150），我再帮你对照房租计算。",
               "yue": "話我知張單幾多錢（例如 $150），我幫你計下夠唔夠交租。"}
        return txt, a, ids, a["missing"]
    p, d = a["projected"], a["rent_due_date"]
    calc = f"{usd(a['opening_cash'])} + {usd(a['confirmed_sales'])} − {usd(a['obligations_due'])} − {usd(a['order_amount'])} = {usd(p)}"
    u = a["excluded_unresolved_count"]
    if p < 0:
        head = {"en": f"No. After rent and the {usd(a['order_amount'])} order you would be at {usd(p)}, a {usd(a['shortfall'])} shortfall.",
                "cmn": f"不够。交完房租和 {usd(a['order_amount'])} 的订货后，余额是 {usd(p)}，差 {usd(a['shortfall'])}。",
                "yue": f"唔夠。交埋租同 {usd(a['order_amount'])} 張單之後，得返 {usd(p)}，差 {usd(a['shortfall'])}。"}
    else:
        head = {"en": f"Yes. After rent and the {usd(a['order_amount'])} order you would have {usd(p)} left.",
                "cmn": f"够。交完房租和 {usd(a['order_amount'])} 的订货后，还剩 {usd(p)}。",
                "yue": f"夠。交埋租同 {usd(a['order_amount'])} 張單之後，仲有 {usd(p)}。"}
    tail = {"en": f" Opening cash + confirmed sales − bills due by {_day(d, 'en')} − order: {calc}. Excluded: {u} unclear possible sale (not confirmed, amount unknown).",
            "cmn": f" 开店现金 + 已确认销售 − {_day(d, 'cmn')}前到期的账单 − 订货：{calc}。未计入：{u}笔未确认的可能交易（金额未知）。",
            "yue": f" 開舖現金 + 確認咗嘅生意 − {_day(d, 'yue')}或之前要交嘅數 − 張單：{calc}。冇計：{u}單未確認嘅交易（唔知幾多錢）。"}
    return {k: head[k] + tail[k] for k in head}, a, ids, []


def _why(st, lang):
    txt = {"en": "No reason was recorded for that choice in the counter history.",
           "cmn": "柜台记录里没有记下这个选择的原因。", "yue": "櫃台記錄入面冇記低點解咁揀。"}
    return txt, {}, [], ["recorded_reason"]


def _unknown(st, lang):
    txt = {"en": "I can answer: today's sales, what was ordered and whether delivery is confirmed, and whether an order fits before rent.",
           "cmn": "我可以回答：今天的销售、订了什么货和是否确认送货、以及交房租前买不买得起一张订单。",
           "yue": "我可以答：今日做咗幾多生意、訂咗乜貨同送貨確認咗未、同埋交租之前買唔買得起張單。"}
    return txt, {}, [], []


def _figure_strings(figs) -> set[str]:
    out = set()
    def walk(v):
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, (int, float)):
            out.add(f"{abs(v):g}")
        elif isinstance(v, dict):
            [walk(x) for x in v.values()]
        elif isinstance(v, list):
            [walk(x) for x in v]
    walk(figs)
    return out


def figures_ok(text: str, figs: dict) -> bool:
    """Every $ amount in text must be a deterministic figure."""
    allowed = _figure_strings(figs)
    return all(f"{float(m.replace(',', '')):g}" in allowed for m in re.findall(r"\$\s*(\d[\d,]*(?:\.\d+)?)", text))


def _llm_phrase(template: str, figs: dict, lang: str) -> str:
    from agent import llm
    # opt-in: gemma4:e4b kept every $ figure yet misattributed them (e.g. "order of $500 + $20") in live checks
    if llm.provider() == "none" or os.getenv("COUNTER_LLM_PHRASE") != "1":
        return template
    try:
        out = llm.complete_json(
            "You rephrase a shop assistant's answer for a small-shop owner. Language: "
            + {"en": "English", "cmn": "Mandarin, Simplified Chinese", "yue": "Cantonese, Traditional Chinese"}[lang]
            + ". Keep every number and $ amount exactly. Add no new facts. Return JSON {\"answer\": str}.",
            [{"role": "user", "content": template}],
            {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]})
        text = str(out.get("answer") or "")
        return text if text and figures_ok(text, figs) else template
    except Exception:
        return template


def ask(st: dict, question: str, lang: str = "en") -> dict:
    lang = lang if lang in ("en", "cmn", "yue") else "en"
    it = intent(question)
    txt, figs, ids, missing = {"sales": lambda: _sales(st, lang), "orders": lambda: _orders(st, lang),
                               "afford": lambda: _afford(st, question, lang), "why": lambda: _why(st, lang),
                               "unknown": lambda: _unknown(st, lang)}[it]()
    return {"intent": it, "answer": _llm_phrase(txt[lang], figs, lang), "answer_en": txt["en"], "template": txt[lang],
            "figures": figs, "supporting_event_ids": list(dict.fromkeys(ids)), "missing": missing}
