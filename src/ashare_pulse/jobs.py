from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ashare_pulse.admin.personal import PersonalConfigStore
from ashare_pulse.analysis.a_share_review import AShareReviewAnalyzer
from ashare_pulse.analysis.taxonomy_audit import audit_taxonomy_and_graph
from ashare_pulse.analysis.us_overnight import USOvernightAnalyzer
from ashare_pulse.calendar import is_a_share_session
from ashare_pulse.config import AppConfig, load_config
from ashare_pulse.providers.akshare import AkshareProvider
from ashare_pulse.providers.news import GoogleNewsRSSProvider
from ashare_pulse.providers.tencent import TencentQuoteProvider
from ashare_pulse.providers.tencent_history import TencentDailyHistoryProvider
from ashare_pulse.providers.tencent_minute import TencentMinuteProvider
from ashare_pulse.providers.tencent_us import TencentUSQuoteProvider
from ashare_pulse.reports import (
    ReportWriter,
    render_a_share_report,
    render_taxonomy_audit_report,
    render_us_report,
)
from ashare_pulse.storage import PulseRepository
from ashare_pulse.tag_sync import read_generated_catalog


@dataclass(frozen=True, slots=True)
class JobResult:
    run_id: str
    job_name: str
    status: str
    report_path: Path | None = None
    message: str | None = None


class PulseJobs:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.timezone = ZoneInfo(config.timezone)
        self.writer = ReportWriter(config.reports_dir)

    def _now(self) -> datetime:
        return datetime.now(self.timezone)

    def run_morning(self) -> JobResult:
        job_name = "morning"
        run_id = str(uuid.uuid4())
        started_at = self._now()
        with PulseRepository(self.config.database_path) as repository:
            repository.start_job(run_id, job_name, started_at)
            try:
                with GoogleNewsRSSProvider() as news, TencentUSQuoteProvider() as market_data:
                    analyzer = USOvernightAnalyzer(market_data, news, self.config.settings)
                    payload, metrics = analyzer.run(started_at)
                markdown = render_us_report(payload)
                report_path, _ = self.writer.write(
                    slug="0900-us-overnight",
                    generated_at=started_at,
                    markdown=markdown,
                    payload=payload,
                )
                repository.save_us_metrics(run_id, started_at, metrics)
                repository.finish_job(
                    run_id,
                    finished_at=self._now(),
                    status="success",
                    report_path=str(report_path),
                    metadata={"warning_count": len(payload.get("errors", []))},
                )
                return JobResult(run_id, job_name, "success", report_path)
            except Exception as exc:
                repository.finish_job(
                    run_id,
                    finished_at=self._now(),
                    status="failed",
                    error=str(exc),
                )
                raise

    def run_review(self, phase: str, *, force: bool = False) -> JobResult:
        if phase not in {"intraday", "close"}:
            raise ValueError(f"未知复盘阶段: {phase}")
        run_id = str(uuid.uuid4())
        started_at = self._now()
        with PulseRepository(self.config.database_path) as repository:
            repository.start_job(run_id, phase, started_at)
            if not force and not is_a_share_session(started_at.date()):
                message = f"{started_at.date().isoformat()} 不是A股交易日，任务已跳过"
                repository.finish_job(
                    run_id,
                    finished_at=self._now(),
                    status="skipped",
                    metadata={"reason": message},
                )
                return JobResult(run_id, phase, "skipped", message=message)
            try:
                batch_size = int(
                    self.config.settings.get("a_share", {}).get("quote_batch_size", 60)
                )
                with (
                    TencentQuoteProvider(
                        timezone=self.config.timezone, batch_size=batch_size
                    ) as quote_provider,
                    TencentDailyHistoryProvider() as daily_history,
                    TencentMinuteProvider(timezone=self.config.timezone) as minute_data,
                ):
                    analyzer = AShareReviewAnalyzer(
                        self.config,
                        quote_provider,
                        AkshareProvider(),
                        daily_history,
                        minute_data,
                    )
                    payload, quotes = analyzer.run(phase, started_at)
                markdown = render_a_share_report(payload)
                slug = "1400-intraday" if phase == "intraday" else "1630-close"
                market_data_as_of = payload.get("market", {}).get("data_as_of")
                output_date = started_at.date()
                if market_data_as_of:
                    try:
                        output_date = date.fromisoformat(str(market_data_as_of)[:10])
                    except ValueError:
                        pass
                report_path, _ = self.writer.write(
                    slug=slug,
                    generated_at=started_at,
                    markdown=markdown,
                    payload=payload,
                    output_date=output_date,
                )
                repository.save_quotes(run_id, phase, started_at, quotes)
                repository.finish_job(
                    run_id,
                    finished_at=self._now(),
                    status="success",
                    report_path=str(report_path),
                    metadata={"warning_count": len(payload.get("errors", []))},
                )
                return JobResult(run_id, phase, "success", report_path)
            except Exception as exc:
                repository.finish_job(
                    run_id,
                    finished_at=self._now(),
                    status="failed",
                    error=str(exc),
                )
                raise

    def run_taxonomy_audit(self) -> JobResult:
        job_name = "taxonomy_audit"
        run_id = str(uuid.uuid4())
        started_at = self._now()
        config = load_config(self.config.config_dir)
        with PulseRepository(config.database_path) as repository:
            repository.start_job(run_id, job_name, started_at)
            try:
                store = PersonalConfigStore(config.config_dir)
                payload = audit_taxonomy_and_graph(
                    config,
                    generated_catalog=read_generated_catalog(config.config_dir),
                    watchlist=store.list_watchlist(),
                    generated_at=started_at,
                )
                markdown = render_taxonomy_audit_report(payload)
                report_path, _ = ReportWriter(config.reports_dir).write(
                    slug="1630-taxonomy-audit",
                    generated_at=started_at,
                    markdown=markdown,
                    payload=payload,
                    output_date=started_at.date(),
                )
                summary = payload.get("audit_summary", {})
                repository.finish_job(
                    run_id,
                    finished_at=self._now(),
                    status="success",
                    report_path=str(report_path),
                    metadata={
                        "audit_status": summary.get("status"),
                        "critical_count": summary.get("critical_count", 0),
                        "warning_count": summary.get("warning_count", 0),
                        "focus_needs_update_count": summary.get("focus_needs_update_count", 0),
                    },
                )
                return JobResult(run_id, job_name, "success", report_path)
            except Exception as exc:
                repository.finish_job(
                    run_id,
                    finished_at=self._now(),
                    status="failed",
                    error=str(exc),
                )
                raise
