from pathlib import Path

from ashare_pulse.config import AppConfig
from ashare_pulse.jobs import JobResult
from ashare_pulse.scheduler import build_scheduler


class StubJobs:
    def run_morning(self) -> JobResult:
        return JobResult("morning-run", "morning", "success")

    def run_review(self, phase: str) -> JobResult:
        return JobResult(f"{phase}-run", phase, "success")

    def run_taxonomy_audit(self) -> JobResult:
        return JobResult("audit-run", "taxonomy_audit", "success")


def test_scheduler_includes_daily_taxonomy_audit_at_1630(tmp_path: Path) -> None:
    config = AppConfig(
        config_dir=tmp_path,
        data_dir=tmp_path / "data",
        timezone="Asia/Shanghai",
        settings={
            "scheduler": {
                "morning": {"time": "09:00", "days": "mon-sun"},
                "intraday": {"time": "14:00", "days": "mon-fri"},
                "close": {"time": "16:30", "days": "mon-fri"},
                "taxonomy_audit": {"time": "16:30", "days": "mon-sun"},
            }
        },
    )

    scheduler = build_scheduler(config, StubJobs())
    jobs = {job.id: job for job in scheduler.get_jobs()}

    assert set(jobs) == {"morning", "intraday", "close", "taxonomy_audit"}
    assert "day_of_week='mon-sun'" in str(jobs["taxonomy_audit"].trigger)
    assert "hour='16'" in str(jobs["taxonomy_audit"].trigger)
    assert "minute='30'" in str(jobs["taxonomy_audit"].trigger)
