import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_OUT_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    with TestClient(app) as client:
        client.post("/api/counter/reset")
        yield client


def ask(c, q, lang="en"):
    return c.post("/api/counter/ask", json={"question": q, "lang": lang}).json()


def test_fixture_totals(c):
    st = c.get("/api/counter/state").json()
    assert st["shop"]["label"] == "SYNTHETIC DEMO SHOP" and st["opening_cash"] == 500
    t = st["totals"]
    assert t["confirmed_sales"] == 20 and t["unresolved_count"] == 1
    assert t["supplier_orders"][0]["quantity"] == 6 and t["supplier_orders"][0]["confirmed"] is None
    assert all(e["source"]["label"] == "STAGED" for e in st["events"])


def test_price_inquiry_never_counts(c):
    c.post("/api/counter/events", json={"type": "price_inquiry", "amount": 99, "review_state": "confirmed",
                                        "dedupe_key": "clip/x"})
    assert c.get("/api/counter/state").json()["totals"]["confirmed_sales"] == 20


def test_replay_is_idempotent(c):
    ev = {"type": "sale", "item": "rose", "amount": 5, "review_state": "confirmed", "dedupe_key": "clip/rose",
          "source": {"kind": "staged_clip", "ref": "clip/rose", "label": "STAGED"}}
    first = c.post("/api/counter/events", json=ev).json()
    second = c.post("/api/counter/events", json=ev).json()
    assert not first["duplicate"] and second["duplicate"] and second["event"]["id"] == first["event"]["id"]
    assert second["state"]["totals"]["confirmed_sales"] == 25
    # replaying a fixture clip keeps the walkthrough total at $20
    c.post("/api/counter/reset")
    r = c.post("/api/counter/events", json={"type": "sale", "amount": 20, "dedupe_key": "staged/clip_1"}).json()
    assert r["duplicate"] and r["state"]["totals"]["confirmed_sales"] == 20


def test_correction_keeps_original(c):
    r = c.post("/api/counter/events/ev_fx1/correct", json={"amount": 25}).json()
    evs = {e["id"]: e for e in r["state"]["events"]}
    assert evs["ev_fx1"]["amount"] == 20 and r["event"]["corrects"] == "ev_fx1"
    assert r["state"]["totals"]["confirmed_sales"] == 25


def test_affordability_shortfall(c):
    a = ask(c, "Can I afford a $150 order before rent?")
    f = a["figures"]
    assert a["intent"] == "afford" and f["projected"] == -30 and f["shortfall"] == 30
    assert "-$30" in a["answer"] and "Excluded: 1 unclear" in a["answer"]
    assert "ev_fx3" in a["supporting_event_ids"] and not a["missing"]


def test_missing_opening_cash_asks(c):
    c.post("/api/counter/opening_cash", json={"amount": None})
    a = ask(c, "Can I afford a $150 order before rent?")
    assert a["missing"] == ["opening_cash"] and a["figures"]["projected"] is None
    assert "opening cash" in a["answer"] and "$" not in a["answer"]


def test_chinese_answers_same_figures(c):
    en = ask(c, "Can I afford a $150 order before rent?")
    yue = ask(c, "我想訂$150嘅貨，交租之前夠唔夠錢？", "yue")
    cmn = ask(c, "我要订$150的货，交房租前够不够？", "cmn")
    for a in (yue, cmn):
        assert a["intent"] == "afford" and a["figures"] == en["figures"]
        assert "-$30" in a["answer"] and "$150" in a["answer"]
    assert "唔夠" in yue["answer"] and "不够" in cmn["answer"]
    assert ask(c, "今日賣咗幾多？", "yue")["figures"]["confirmed_sales"] == 20
    assert ask(c, "今天卖了多少？", "cmn")["figures"]["confirmed_sales"] == 20
    orders = ask(c, "訂咗啲咩貨？送貨確認咗未？", "yue")
    assert orders["intent"] == "orders" and "未確認" in orders["answer"]


def test_llm_figure_guard():
    from engine.counter.ask import figures_ok
    figs = {"projected": -30.0, "order_amount": 150.0}
    assert figures_ok("short by $30 after the $150 order", figs)
    assert not figures_ok("you will have $70 left", figs)


def test_llm_phrasing_is_opt_in(monkeypatch):
    from engine.counter import ask as counter_ask
    from engine.counter.fixtures import fixture
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.delenv("COUNTER_LLM_PHRASE", raising=False)
    a = counter_ask.ask(fixture(), "Can I afford a $150 order before rent?", "cmn")
    assert a["answer"] == a["template"] and a["figures"]["projected"] == -30


def test_chinese_numerals_and_mandarin_afford_phrasing():
    from engine.counter.ask import cn_number, intent, parse_amount
    cases = {"一百五十": 150, "一百五": 150, "两百": 200, "一千二": 1200, "三十": 30, "十五": 15, "一百零五": 105, "五": 5}
    assert {k: cn_number(k) for k in cases} == cases
    assert parse_amount("我买得起一百五十块的货吗？") == 150
    assert parse_amount("今天卖了多少") is None  # no number: never invent one
    assert intent("进一批一百五的货付得起房租吗") == "afford"
    assert parse_amount("进一批一百五的货付得起房租吗") == 150  # 一批 (one batch) is not the amount
