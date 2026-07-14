from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .analysis_engine import fmt_money, fmt_num, fmt_pct
from .config import CONFIG
from .slot_storage import slot_paths


REPORT_DEEP_NAME = "拼多多商品推广深度分析报告.html"
REPORT_SUMMARY_NAME = "拼多多商品推广总结报告.html"


def _env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(CONFIG.app_dir / "templates")),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.filters["money"] = fmt_money
    env.filters["num"] = fmt_num
    env.filters["pct"] = fmt_pct
    return env


def render_reports(slot: dict, run_id: int, analysis: dict[str, Any], extraction_current: dict, extraction_baseline: dict | None) -> dict[str, Path]:
    slot_name = str(slot["name"])
    captured = analysis["current"].get("captured_at") or "unknown"
    safe_date = str(captured).split(" ")[0].replace(":", "-")
    paths = slot_paths(slot_name, slot.get("folder_path"))
    latest_dir = paths.reports_latest
    history_dir = paths.reports / safe_date
    latest_dir.mkdir(parents=True, exist_ok=True)
    history_dir.mkdir(parents=True, exist_ok=True)

    context = {
        "slot": slot,
        "run_id": run_id,
        "analysis": analysis,
        "current": extraction_current,
        "baseline": extraction_baseline,
        "source_note": "只使用截图主值；灰色“昨日”“前一日”“环比参考值”未参与计算；商品明细为可见行样本，非全量商品。",
    }
    env = _env()
    deep_html = env.get_template("report_deep.html").render(**context)
    summary_html = env.get_template("report_summary.html").render(**context)

    deep_latest = latest_dir / REPORT_DEEP_NAME
    summary_latest = latest_dir / REPORT_SUMMARY_NAME
    deep_history = history_dir / REPORT_DEEP_NAME
    summary_history = history_dir / REPORT_SUMMARY_NAME

    deep_latest.write_text(deep_html, encoding="utf-8")
    summary_latest.write_text(summary_html, encoding="utf-8")
    shutil.copy2(deep_latest, deep_history)
    shutil.copy2(summary_latest, summary_history)

    (history_dir / "extraction_current.json").write_text(json.dumps(extraction_current, ensure_ascii=False, indent=2), encoding="utf-8")
    if extraction_baseline:
        (history_dir / "extraction_baseline.json").write_text(json.dumps(extraction_baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    (history_dir / "metrics.json").write_text(json.dumps(analysis, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    return {
        "deep_latest": deep_latest,
        "summary_latest": summary_latest,
        "deep_history": deep_history,
        "summary_history": summary_history,
        "metrics": history_dir / "metrics.json",
    }
