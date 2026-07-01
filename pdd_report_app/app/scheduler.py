from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from . import database as db
from .config import CONFIG
from .runner import run_slot


def run_slot_if_configured(slot_id: int) -> None:
    if not db.fetch_one("SELECT id FROM model_profiles WHERE enabled=1 ORDER BY id LIMIT 1"):
        return
    run_slot(slot_id, False)


class SchedulerService:
    def __init__(self) -> None:
        self.scheduler = BackgroundScheduler(timezone=ZoneInfo(CONFIG.timezone))
        self.started = False

    def start(self) -> None:
        if self.started:
            return
        self.scheduler.start()
        self.started = True
        self.refresh()
        self.run_missed_today()

    def stop(self) -> None:
        if self.started:
            self.scheduler.shutdown(wait=False)
            self.started = False

    def refresh(self) -> None:
        if not self.started:
            return
        for job in self.scheduler.get_jobs():
            if job.id.startswith("slot-"):
                self.scheduler.remove_job(job.id)
        slots = db.fetch_all("SELECT * FROM slots WHERE enabled=1")
        for slot in slots:
            hour, minute = [int(part) for part in str(slot["run_time"]).split(":")]
            self.scheduler.add_job(
                run_slot_if_configured,
                trigger="cron",
                hour=hour,
                minute=minute,
                id=f"slot-{slot['id']}",
                replace_existing=True,
                args=[int(slot["id"])],
                misfire_grace_time=3600,
                coalesce=True,
                max_instances=1,
            )

    def run_missed_today(self) -> None:
        if not db.fetch_one("SELECT id FROM model_profiles WHERE enabled=1 ORDER BY id LIMIT 1"):
            return
        now = datetime.now(ZoneInfo(CONFIG.timezone))
        slots = db.fetch_all("SELECT * FROM slots WHERE enabled=1")
        for slot in slots:
            hour, minute = [int(part) for part in str(slot["run_time"]).split(":")]
            scheduled = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if scheduled > now:
                continue
            today_prefix = now.strftime("%Y-%m-%d")
            existing = db.fetch_one(
                """
                SELECT id FROM runs
                WHERE slot_id=? AND started_at LIKE ? AND status IN ('success', 'success_with_warning', 'running')
                ORDER BY id DESC LIMIT 1
                """,
                (slot["id"], f"{today_prefix}%"),
            )
            if existing:
                continue
            self.scheduler.add_job(
                run_slot_if_configured,
                trigger="date",
                run_date=now,
                id=f"slot-{slot['id']}-startup-catchup",
                replace_existing=True,
                args=[int(slot["id"])],
            )


scheduler_service = SchedulerService()
