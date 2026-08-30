from __future__ import annotations

import logging
from collections.abc import Callable

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from ashare_pulse.config import AppConfig, ConfigError
from ashare_pulse.jobs import JobResult, PulseJobs

logger = logging.getLogger(__name__)


def _parse_time(value: str) -> tuple[int, int]:
    try:
        hour_text, minute_text = value.split(":", maxsplit=1)
        hour, minute = int(hour_text), int(minute_text)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ConfigError(f"调度时间格式必须为 HH:MM，收到: {value}") from exc
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ConfigError(f"调度时间超出范围: {value}")
    return hour, minute


def _run_and_log(callback: Callable[[], JobResult]) -> None:
    result = callback()
    logger.info(
        "job=%s status=%s report=%s message=%s",
        result.job_name,
        result.status,
        result.report_path,
        result.message,
    )


def build_scheduler(config: AppConfig, jobs: PulseJobs | None = None) -> BlockingScheduler:
    job_runner = jobs or PulseJobs(config)
    schedule_settings = config.settings.get("scheduler", {})
    grace = int(schedule_settings.get("misfire_grace_seconds", 3600))
    scheduler = BlockingScheduler(
        timezone=config.timezone,
        executors={"default": ThreadPoolExecutor(max_workers=1)},
    )

    definitions: list[tuple[str, Callable[[], JobResult]]] = [
        ("morning", job_runner.run_morning),
        ("intraday", lambda: job_runner.run_review("intraday")),
        ("close", lambda: job_runner.run_review("close")),
        ("taxonomy_audit", job_runner.run_taxonomy_audit),
    ]
    for name, callback in definitions:
        item = schedule_settings.get(name, {})
        hour, minute = _parse_time(str(item.get("time")))
        days = str(item.get("days", "mon-fri"))
        scheduler.add_job(
            _run_and_log,
            CronTrigger(
                day_of_week=days,
                hour=hour,
                minute=minute,
                timezone=config.timezone,
            ),
            kwargs={"callback": callback},
            id=name,
            name=name,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=grace,
        )
    return scheduler


def run_scheduler(config: AppConfig) -> None:
    scheduler = build_scheduler(config)
    for job in scheduler.get_jobs():
        logger.info("scheduled job=%s trigger=%s", job.id, job.trigger)
    scheduler.start()
