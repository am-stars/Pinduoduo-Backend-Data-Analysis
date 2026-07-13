from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from . import database as db
from .config import CONFIG
from .runner import run_slot


def _scheduled_iso(run_time: str) -> str:
    now = datetime.now(ZoneInfo(CONFIG.timezone))
    hour, minute = map(int, run_time.split(":"))
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0).replace(tzinfo=None).isoformat()


def run_slot_if_configured(
    slot_id: int,
    run_time: str,
    trigger_source: str = "scheduled",
    scheduled_for: str | None = None,
) -> None:
    slot = db.fetch_one("SELECT enabled FROM slots WHERE id=?", (slot_id,))
    if not slot or not slot["enabled"]:
        return
    if not db.fetch_one("SELECT id FROM model_profiles WHERE enabled=1 AND is_default=1 LIMIT 1"):
        override = db.fetch_one(
            """
            SELECT mp.id FROM slots s JOIN model_profiles mp ON mp.id=s.model_profile_id
            WHERE s.id=? AND mp.enabled=1
            """,
            (slot_id,),
        )
        if not override:
            return
    run_slot(slot_id, trigger_source=trigger_source, scheduled_for=scheduled_for or _scheduled_iso(run_time))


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
        schedules = db.fetch_all(
            """
            SELECT ss.slot_id, ss.run_time
            FROM slot_schedules ss JOIN slots s ON s.id=ss.slot_id
            WHERE s.enabled=1 ORDER BY ss.slot_id, ss.run_time
            """
        )
        for item in schedules:
            hour, minute = map(int, item["run_time"].split(":"))
            self.scheduler.add_job(
                run_slot_if_configured,
                trigger="cron",
                hour=hour,
                minute=minute,
                id=f"slot-{item['slot_id']}-time-{hour:02d}{minute:02d}",
                replace_existing=True,
                args=[int(item["slot_id"]), item["run_time"]],
                misfire_grace_time=3600,
                coalesce=True,
                max_instances=1,
            )

    def run_missed_today(self) -> None:
        now = datetime.now(ZoneInfo(CONFIG.timezone))
        slots = db.fetch_all("SELECT id FROM slots WHERE enabled=1")
        for slot in slots:
            run_times = [
                row["run_time"]
                for row in db.fetch_all(
                    "SELECT run_time FROM slot_schedules WHERE slot_id=? ORDER BY run_time",
                    (slot["id"],),
                )
            ]
            missed = []
            for run_time in run_times:
                hour, minute = map(int, run_time.split(":"))
                scheduled = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if scheduled <= now:
                    missed.append((scheduled, run_time))
            if not missed:
                continue
            scheduled, run_time = missed[-1]
            scheduled_naive = scheduled.replace(tzinfo=None).isoformat()
            existing = db.fetch_one(
                """
                SELECT id FROM runs
                WHERE slot_id=? AND started_at>=?
                  AND status IN ('success', 'success_with_warning', 'running')
                ORDER BY id DESC LIMIT 1
                """,
                (slot["id"], scheduled_naive),
            )
            if existing:
                continue
            self.scheduler.add_job(
                run_slot_if_configured,
                trigger="date",
                run_date=now,
                id=f"slot-{slot['id']}-startup-catchup",
                replace_existing=True,
                args=[int(slot["id"]), run_time, "catchup", scheduled_naive],
            )

    def next_run_for_slot(self, slot_id: int) -> str | None:
        slot = db.fetch_one("SELECT enabled FROM slots WHERE id=?", (slot_id,))
        if not slot or not slot["enabled"]:
            return None
        now = datetime.now(ZoneInfo(CONFIG.timezone))
        candidates = []
        for row in db.fetch_all(
            "SELECT run_time FROM slot_schedules WHERE slot_id=? ORDER BY run_time", (slot_id,)
        ):
            hour, minute = map(int, row["run_time"].split(":"))
            candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate <= now:
                candidate += timedelta(days=1)
            candidates.append(candidate)
        if not candidates:
            return None
        return min(candidates).isoformat(timespec="minutes")

    def status(self) -> dict:
        enabled = db.fetch_one("SELECT COUNT(*) AS count FROM slots WHERE enabled=1")
        scheduled = db.fetch_one(
            """
            SELECT COUNT(*) AS count FROM slot_schedules ss
            JOIN slots s ON s.id=ss.slot_id WHERE s.enabled=1
            """
        )
        next_runs = [
            self.next_run_for_slot(row["id"])
            for row in db.fetch_all("SELECT id FROM slots WHERE enabled=1")
        ]
        next_runs = [value for value in next_runs if value]
        return {
            "started": self.started,
            "enabled_slots": enabled["count"] if enabled else 0,
            "schedule_count": scheduled["count"] if scheduled else 0,
            "next_run": min(next_runs) if next_runs else None,
            "timezone": CONFIG.timezone,
        }


scheduler_service = SchedulerService()
