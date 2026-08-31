import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import pytest

from ashare_pulse.config import AppConfig
from ashare_pulse.jobs import PulseJobs


class FixedClockJobs(PulseJobs):
    def __init__(self, config: AppConfig, now: datetime) -> None:
        super().__init__(config)
        self.now = now

    def _now(self) -> datetime:
        return self.now


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        config_dir=tmp_path / "config",
        data_dir=tmp_path / "data",
        timezone="Asia/Shanghai",
        settings={},
    )


def _job_row(database_path: Path) -> tuple[str, str | None, str]:
    with duckdb.connect(str(database_path), read_only=True) as connection:
        status, report_path, metadata_json = connection.execute(
            "SELECT status, report_path, metadata_json FROM job_runs"
        ).fetchone()
    return status, report_path, metadata_json


def test_morning_skips_when_previous_us_natural_date_did_not_open(
    tmp_path: Path,
    monkeypatch,
) -> None:
    def unexpected_provider(*_args, **_kwargs):
        raise AssertionError("休市日不应访问行情或新闻接口")

    monkeypatch.setattr("ashare_pulse.jobs.GoogleNewsRSSProvider", unexpected_provider)
    monkeypatch.setattr("ashare_pulse.jobs.TencentUSQuoteProvider", unexpected_provider)
    config = _config(tmp_path)
    jobs = FixedClockJobs(
        config,
        datetime(2026, 8, 31, 9, tzinfo=ZoneInfo("Asia/Shanghai")),
    )

    result = jobs.run_morning()

    assert result.status == "skipped"
    assert result.report_path is None
    assert result.message == "2026-08-30 美股未开市，09:00 隔夜复盘已跳过"
    status, report_path, metadata_json = _job_row(config.database_path)
    assert status == "skipped"
    assert report_path is None
    assert json.loads(metadata_json)["target_session_date"] == "2026-08-30"
    assert not config.reports_dir.exists()
    status_payload = json.loads(
        (config.data_dir / "job-status" / "2026-08-31" / "morning.json").read_text()
    )
    assert status_payload["status"] == "skipped"
    assert status_payload["message"] == result.message


def test_a_share_review_skips_when_today_did_not_open(
    tmp_path: Path,
    monkeypatch,
) -> None:
    def unexpected_provider(*_args, **_kwargs):
        raise AssertionError("休市日不应访问A股行情接口")

    monkeypatch.setattr("ashare_pulse.jobs.TencentQuoteProvider", unexpected_provider)
    config = _config(tmp_path)
    jobs = FixedClockJobs(
        config,
        datetime(2026, 8, 30, 14, tzinfo=ZoneInfo("Asia/Shanghai")),
    )

    result = jobs.run_review("intraday")

    assert result.status == "skipped"
    assert result.report_path is None
    assert result.message == "2026-08-30 A股未开市，intraday 复盘已跳过"
    status, report_path, metadata_json = _job_row(config.database_path)
    assert status == "skipped"
    assert report_path is None
    assert json.loads(metadata_json)["calendar"] == "XSHG"
    assert not config.reports_dir.exists()
    status_payload = json.loads(
        (config.data_dir / "job-status" / "2026-08-30" / "intraday.json").read_text()
    )
    assert status_payload["status"] == "skipped"


@pytest.mark.parametrize(
    ("job_name", "calendar_symbol"),
    [("morning", "get_us_overnight_session"), ("intraday", "is_a_share_session")],
)
def test_calendar_failure_marks_job_failed(
    tmp_path: Path,
    monkeypatch,
    job_name: str,
    calendar_symbol: str,
) -> None:
    def broken_calendar(*_args, **_kwargs):
        raise RuntimeError("交易日历不可用")

    monkeypatch.setattr(f"ashare_pulse.jobs.{calendar_symbol}", broken_calendar)
    config = _config(tmp_path)
    jobs = FixedClockJobs(
        config,
        datetime(2026, 9, 1, 9, tzinfo=ZoneInfo("Asia/Shanghai")),
    )

    with pytest.raises(RuntimeError, match="交易日历不可用"):
        if job_name == "morning":
            jobs.run_morning()
        else:
            jobs.run_review("intraday")

    with duckdb.connect(str(config.database_path), read_only=True) as connection:
        status, error = connection.execute("SELECT status, error FROM job_runs").fetchone()
    assert status == "failed"
    assert error == "交易日历不可用"
    mirrored = json.loads(
        (config.data_dir / "job-status" / "2026-09-01" / f"{job_name}.json").read_text()
    )
    assert mirrored["status"] == "failed"
    assert mirrored["error"] == "交易日历不可用"
