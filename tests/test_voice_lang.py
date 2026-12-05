"""Mandarin requests route to the same deterministic planner; English is untouched."""
from agent import loop


def test_zh_routes_to_planner_intents():
    assert loop.to_planner_text("把闲置资金投资了", "zh") == "invest all our idle cash"
    assert loop.to_planner_text("我们周四付多少钱？", "zh") == "what are we paying thursday"
    assert loop.to_planner_text("数据质量怎么样？", "zh") == "how good is our data"
    assert loop.planner_handles(loop.to_planner_text("哪些客户付款变慢了", "zh"))


def test_english_unchanged_and_unknown_zh_passthrough():
    assert loop.to_planner_text("Invest all our idle cash", "en") == "Invest all our idle cash"
    assert loop.to_planner_text("你好", "zh") == "你好"
