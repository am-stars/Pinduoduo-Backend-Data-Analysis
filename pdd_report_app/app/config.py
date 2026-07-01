from __future__ import annotations

import os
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
    root_dir = Path(os.environ.get("PDD_REPORT_ROOT", project_dir.parent)).resolve()
    data_dir = project_dir / "data"
    return AppConfig(
        root_dir=root_dir,
        app_dir=app_dir,
        data_dir=data_dir,
        database_path=data_dir / "app.db",
        archive_dir=root_dir / "archive",
        reports_dir=root_dir / "reports",
        logs_dir=data_dir / "logs",
    )


CONFIG = load_config()
