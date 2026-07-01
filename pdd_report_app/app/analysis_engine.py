from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def diff(current: Any, baseline: Any) -> float | None:
    cur = number(current)
    base = number(baseline)
    if cur is None or base is None:
        return None
    return cur - base


def pct(current: Any, baseline: Any) -> float | None:
    cur = number(current)
    base = number(baseline)
    if cur is None or base in (None, 0):
        return None
    return (cur - base) / base * 100


def fmt_money(value: Any) -> str:
    val = number(value)
    return "-" if val is None else f"¥{val:,.2f}"


def fmt_num(value: Any) -> str:
    val = number(value)
    if val is None:
        return "-"
    if abs(val - int(val)) < 0.000001:
        return f"{int(val):,}"
    return f"{val:,.2f}"


def fmt_pct(value: Any) -> str:
    val = number(value)
    return "-" if val is None else f"{val:.2f}%"


OVERVIEW_LABELS = {
    "visitors": "商品访客数",
    "views": "商品浏览量",
    "visited_products": "被访问商品数",
    "amount": "成交金额",
    "orders": "成交订单数",
    "buyers": "成交买家数",
    "conversion_rate": "成交转化率",
}

PROMO_LABELS = {
    "active_campaigns": "推广中计划",
    "paused_campaigns": "手动暂停",
    "cost": "成交花费",
    "transaction_amount": "交易额",
    "roi": "实际投产比",
    "net_transaction_amount": "净交易额",
    "net_roi": "净实际投产比",
    "net_orders": "净成交笔数",
    "net_cost_per_order": "每笔净成交花费",
    "net_amount_share": "净交易额占比",
    "net_order_share": "净成交笔数占比",
    "exempt_orders": "平台豁免成交笔数",
    "exempt_amount": "平台豁免交易额",
}

MONEY_KEYS = {"amount", "cost", "transaction_amount", "net_transaction_amount", "net_cost_per_order", "exempt_amount"}
RATE_KEYS = {"conversion_rate", "net_amount_share", "net_order_share"}


def _format_metric_value(key: str, value: Any) -> str:
    if key in MONEY_KEYS:
        return fmt_money(value)
    if key in RATE_KEYS:
        return fmt_pct(value)
    return fmt_num(value)


def compare_metric_section(labels: dict[str, str], current: dict, baseline: dict | None) -> list[dict]:
    rows: list[dict] = []
    baseline = baseline or {}
    for key, label in labels.items():
        cur = current.get(key)
        base = baseline.get(key)
        change = diff(cur, base) if baseline else None
        change_pct = pct(cur, base) if baseline else None
        rows.append(
            {
                "key": key,
                "label": label,
                "current": cur,
                "baseline": base,
                "current_display": _format_metric_value(key, cur),
                "baseline_display": _format_metric_value(key, base) if baseline else "-",
                "diff": change,
                "diff_display": "-" if change is None else _format_metric_value(key, change),
                "pct": change_pct,
                "pct_display": "-" if change_pct is None else f"{change_pct:+.2f}%",
                "direction": "up" if change and change > 0 else "down" if change and change < 0 else "flat",
            }
        )
    return rows


def product_key(product: dict) -> str:
    return str(product.get("id") or product.get("name") or "")


def index_products(products: list[dict]) -> dict[str, dict]:
    return {product_key(item): item for item in products if product_key(item)}


def compare_products(current_products: list[dict], baseline_products: list[dict]) -> tuple[list[dict], list[dict]]:
    current_index = index_products(current_products)
    baseline_index = index_products(baseline_products)
    all_keys = sorted(set(current_index) | set(baseline_index))
    declines: list[dict] = []
    growth: list[dict] = []
    for key in all_keys:
        cur = current_index.get(key)
        base = baseline_index.get(key)
        current_amount = cur.get("amount") if cur else None
        baseline_amount = base.get("amount") if base else None
        amount_diff = diff(current_amount, baseline_amount)
        orders_diff = diff(cur.get("orders") if cur else None, base.get("orders") if base else None)
        visitors_diff = diff(cur.get("visitors") if cur else None, base.get("visitors") if base else None)
        row = {
            "id": key,
            "name": (cur or base or {}).get("name") or "-",
            "current": cur,
            "baseline": base,
            "amount_diff": amount_diff,
            "amount_pct": pct(current_amount, baseline_amount),
            "orders_diff": orders_diff,
            "visitors_diff": visitors_diff,
        }
        if base and not cur:
            row["tag"] = "跌出可见样本"
            row["diagnosis"] = "历史可见但本次未在可见行出现，需补全分页或导出数据核查。"
            declines.append(row)
        elif cur and not base:
            row["tag"] = "新进可见样本"
            row["diagnosis"] = "本次新进入可见样本，若有成交可作为补位商品观察。"
            growth.append(row)
        elif amount_diff is not None and amount_diff < 0:
            row["tag"] = "成交金额下降"
            if visitors_diff and visitors_diff > 0:
                row["diagnosis"] = "访客增长但成交金额下降，优先检查详情承接、价格和优惠。"
            else:
                row["diagnosis"] = "成交金额下降，优先检查流量入口、库存、券价和竞品。"
            declines.append(row)
        elif amount_diff is not None and amount_diff > 0:
            row["tag"] = "成交增长"
            row["diagnosis"] = "成交金额增长，可观察是否具备继续放量条件。"
            growth.append(row)
    declines.sort(key=lambda row: number(row.get("amount_diff")) or -999999)
    growth.sort(key=lambda row: number(row.get("amount_diff")) or 0, reverse=True)
    return declines[:12], growth[:12]


def build_analysis(current: dict, baseline: dict | None) -> dict:
    baseline = baseline or {}
    overview_rows = compare_metric_section(OVERVIEW_LABELS, current.get("overview") or {}, baseline.get("overview") if baseline else None)
    promo_rows = compare_metric_section(PROMO_LABELS, current.get("promo") or {}, baseline.get("promo") if baseline else None)
    declines, growth = compare_products(current.get("products") or [], baseline.get("products") or [])
    overview = current.get("overview") or {}
    baseline_overview = baseline.get("overview") or {}
    amount_pct = pct(overview.get("amount"), baseline_overview.get("amount"))
    orders_pct = pct(overview.get("orders"), baseline_overview.get("orders"))
    avg_order_current = None
    avg_order_baseline = None
    if number(overview.get("amount")) is not None and number(overview.get("orders")):
        avg_order_current = number(overview.get("amount")) / number(overview.get("orders"))
    if number(baseline_overview.get("amount")) is not None and number(baseline_overview.get("orders")):
        avg_order_baseline = number(baseline_overview.get("amount")) / number(baseline_overview.get("orders"))
    avg_order_pct = pct(avg_order_current, avg_order_baseline)
    if baseline:
        one_liner = (
            f"本次成交金额变化 {amount_pct:+.2f}%，订单变化 {orders_pct:+.2f}%，"
            f"单均成交金额变化 {avg_order_pct:+.2f}%。"
            if amount_pct is not None and orders_pct is not None and avg_order_pct is not None
            else "本次已完成同一时段对比，部分指标缺失，需查看明细。"
        )
    else:
        one_liner = "当前时段暂无历史基准，本次报告作为后续自动对比的首个基线。"
    return {
        "current": current,
        "baseline": baseline or None,
        "overview_rows": overview_rows,
        "promo_rows": promo_rows,
        "declines": declines,
        "growth": growth,
        "one_liner": one_liner,
        "derived": {
            "avg_order_current": avg_order_current,
            "avg_order_baseline": avg_order_baseline,
            "avg_order_pct": avg_order_pct,
            "amount_pct": amount_pct,
            "orders_pct": orders_pct,
        },
    }

