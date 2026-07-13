from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    root_dir: Path
    app_dir: Path
    data_dir: Path
    database_path: Path
    archive_dir: Path
    reports_dir: Path
    logs_dir: Path
    timezone: str = "Asia/Shanghai"


def load_config() -> AppConfig:
    app_dir = Path(__file__).resolve().parent
    project_dir = app_dir.parent
    frozen = bool(getattr(sys, "frozen", False))
    documents = Path(os.environ.get("PDD_REPORT_DOCUMENTS_DIR", Path.home() / "Documents"))
    default_root = documents / "拼多多分析数据" if frozen else project_dir.parent
    root_dir = Path(os.environ.get("PDD_REPORT_ROOT", default_root)).resolve()
    local_appdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    default_data = local_appdata / "PDDReportApp" / "data" if frozen else project_dir / "data"
    data_dir = Path(os.environ.get("PDD_REPORT_DATA_DIR", default_data)).resolve()
    return AppConfig(
        root_dir=root_dir,
        app_dir=app_dir,
        data_dir=data_dir,
        database_path=data_dir / "app.db",
        archive_dir=root_dir / "archive",
        reports_dir=root_dir / "reports",
        logs_dir=Path(os.environ.get("PDD_REPORT_LOGS_DIR", data_dir.parent / "logs")).resolve(),
    )


CONFIG = load_config()
