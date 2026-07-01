from __future__ import annotations

from app.analysis_engine import build_analysis, pct


def test_pct() -> None:
    assert round(pct(90, 100), 2) == -10.0
    assert pct(100, 0) is None
    assert pct(None, 100) is None


def test_build_analysis_product_decline_and_growth() -> None:
    baseline = {
        "captured_at": "2026-06-30 10:30:15",
        "overview": {"amount": 1000, "orders": 20},
        "promo": {"net_orders": 5},
        "products": [
            {"id": "a", "name": "A", "visitors": 10, "amount": 200, "orders": 4},
            {"id": "b", "name": "B", "visitors": 8, "amount": 100, "orders": 2},
        ],
    }
    current = {
        "captured_at": "2026-07-01 10:30:15",
        "overview": {"amount": 900, "orders": 20},
        "promo": {"net_orders": 8},
        "products": [
            {"id": "a", "name": "A", "visitors": 12, "amount": 120, "orders": 2},
            {"id": "c", "name": "C", "visitors": 5, "amount": 80, "orders": 1},
        ],
    }
    analysis = build_analysis(current, baseline)
    decline_ids = {item["id"] for item in analysis["declines"]}
    growth_ids = {item["id"] for item in analysis["growth"]}
    assert "a" in decline_ids
    assert "b" in decline_ids
    assert "c" in growth_ids
    assert round(analysis["derived"]["amount_pct"], 2) == -10.0

