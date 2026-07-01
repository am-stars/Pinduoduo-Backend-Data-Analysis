# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

拼多多商品推广自动分析程序 — a local Windows web app that reads Pinduoduo seller-dashboard screenshots, extracts structured data via multimodal vision LLMs, compares metrics against historical baselines, renders HTML reports, and sends them to Feishu (Lark) chat groups on a schedule.

## Commands

```bash
# ── 一键开关（推荐） ─────────────────────────────────
# 双击桌面上的 "PDD Report" 快捷方式 — 自动判断启动/停止，有弹窗反馈
# 或直接双击：toggle_app.vbs

# ── 命令行管理 ───────────────────────────────────────
cd D:\拼多多数据2\pdd_report_app
.\manage_app.ps1 start     # 启动（后台运行，隐藏窗口）
.\manage_app.ps1 stop      # 停止
.\manage_app.ps1 restart   # 重启
.\manage_app.ps1 status    # 查看运行状态
.\manage_app.ps1 open      # 在浏览器打开 http://127.0.0.1:8766

# ── 前台启动（窗口可见，Ctrl+C 停止）──────────────────
.\start_app.ps1

# ── 测试 ─────────────────────────────────────────────
python -m pytest tests/ -v
python -m pytest tests/test_app_smoke.py -v
$env:PDD_REPORT_DISABLE_SCHEDULER = "1"   # 测试时禁用调度器
```

## Architecture

**Stack:** FastAPI + SQLite + APScheduler + Jinja2 + httpx (no ORM, no async DB driver)

**Root dir** (`D:\拼多多数据2\`) is the data root (`PDD_REPORT_ROOT`). It contains slot folders (`10.30/`, `16.00/`, `23.45/`) where users drop screenshots, plus `archive/`, `reports/`, and the app at `pdd_report_app/`.

### Core Data Flow

```
Screenshots in slot folder
  → snapshot_detector groups files by timestamp (needs overview + promo + detail0 + detail1)
  → model_client sends images to vision LLM → structured JSON
  → analysis_engine diffs current vs baseline, ranks product changes
  → report_renderer produces 2 HTML reports (deep + summary)
  → feishu_client uploads & sends to Feishu chat
  → screenshots archived to archive/{slot}/{YYYY-MM-DD}/{HH-MM}/
```

### Module Map

| Module | Role |
|---|---|
| `app/main.py` | FastAPI app, REST endpoints, Jinja2 setup, lifespan (DB init + scheduler start) |
| `app/config.py` | `AppConfig` dataclass; reads `PDD_REPORT_ROOT` env, derives all paths |
| `app/database.py` | SQLite schema (7 tables), `connect()` context manager, CRUD helpers, auto-seeds default slots + model profile on first run |
| `app/schemas.py` | Pydantic models for API input validation (`SlotIn`, `SlotPatch`, `ModelProfileIn`, `FeishuTargetIn`) |
| `app/runner.py` | `run_slot()` orchestrates one slot execution end-to-end; writes run log; records snapshots/artifacts to DB |
| `app/scheduler.py` | `SchedulerService` wraps APScheduler; creates cron jobs from `slots` table; runs missed today's slots on startup |
| `app/snapshot_detector.py` | Classifies screenshot files by filename patterns (`商品概况`, `推广数据`, `商品明细0/1`); groups by timestamp; finds latest complete group and historical baseline |
| `app/model_client.py` | `OpenAICompatibleVisionClient` — sends images as base64 data URLs to OpenAI-compatible `/chat/completions`; structured extraction prompt enforces JSON schema |
| `app/analysis_engine.py` | Pure functions: `diff()`, `pct()`, `compare_metric_section()`, `compare_products()`; produces `build_analysis()` dict consumed by templates |
| `app/report_renderer.py` | Jinja2 rendering of `report_deep.html` and `report_summary.html`; writes to `reports/{slot}/latest/` and `reports/{slot}/{date}/` |
| `app/feishu_client.py` | Feishu open API: tenant token auth, file upload, message send; `send_report_files()` sends text + file sequence |
| `app/credentials.py` | Resolves secrets: tries `os.environ[var]` first, falls back to literal value if not an env-var-shaped name |
| `app/services.py` | Test-connectivity helpers for model and Feishu (used by "测试连接" buttons in Web UI) |

### Database Schema (SQLite, WAL mode)

- **slots** — time slots (name, folder_path, run_time, enabled)
- **model_profiles** — LLM configs (base_url, model, api_key_env); only one enabled at a time
- **feishu_targets** — Feishu chat targets (app_id_env, app_secret_env, chat_id); only one enabled at a time
- **runs** — execution history (slot_id, status, timestamps, group keys, log_path)
- **snapshots** — per-run screenshot manifests (role: current/baseline, file_manifest_json)
- **artifacts** — generated report file paths per run (kind: deep_latest, summary_latest, etc.)
- **settings** — key-value store (unused by current code, available for extensions)

### Screenshot Requirements

A "complete group" requires exactly 4 screenshot files with matching timestamps:
- `商品概况` (overview page)
- `推广数据` (promotion data page)
- `商品明细0` (product detail page 0)
- `商品明细1` (product detail page 1)

Timestamps are parsed from the filename in two formats: `YYYYMMDDHHMMSS` or `YYYY-MM-DD_HH-MM-SS`.

### Key Design Decisions

- Secrets (API keys, Feishu credentials) are **never stored in the DB** — only environment variable names are stored; `credentials.py` resolves them at runtime
- Only one model profile and one Feishu target can be enabled at a time (enforced at the API layer, not DB constraints)
- Reports are double-written: to `reports/{slot}/latest/` (overwritten each run) and `reports/{slot}/{date}/` (historical archive)
- The scheduler runs missed today's slots on startup (catch-up) but skips if a successful run already exists for that slot today
- `analysis_engine.py` is pure computation with no I/O — all data comes from the extraction JSON produced by the vision model
