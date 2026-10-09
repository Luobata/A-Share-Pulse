import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from ashare_pulse.admin.archive import ReviewArchive
from ashare_pulse.job_status import JobStatusStore


def _report(
    reports_dir: Path,
    day: str,
    slug: str,
    *,
    markdown: str | None = None,
    payload: dict[str, object] | None = None,
) -> None:
    output = reports_dir / day
    output.mkdir(parents=True, exist_ok=True)
    if markdown is not None:
        (output / f"{slug}.md").write_text(markdown, encoding="utf-8")
    if payload is not None:
        (output / f"{slug}.json").write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )


def test_archive_groups_nodes_and_builds_safe_combined_report(tmp_path: Path) -> None:
    reports_dir = tmp_path / "reports"
    _report(
        reports_dir,
        "2026-08-28",
        "0900-us-overnight",
        markdown="# 隔夜\n\n<script>alert('x')</script>",
        payload={"generated_at": "2026-08-28T09:00:00+08:00", "errors": []},
    )
    _report(
        reports_dir,
        "2026-08-28",
        "1630-close",
        markdown=(
            "# 收盘\n\n| 项目 | 结果 |\n|---|---|\n| 大盘 | 偏强 |\n\n"
            "<!-- ashare-pulse:sentiment-history-chart -->"
        ),
        payload={
            "generated_at": "2026-08-28T16:30:00+08:00",
            "errors": ["测试提示"],
            "holdings": [{"symbol": "sh600001"}],
            "market": {"change_pct_median": 1.25},
            "daily_sentiment": {
                "market": {
                    "aggregate": {
                        "score": 25,
                        "emotion_score": 62.5,
                        "emotion_label": "偏强",
                    }
                },
                "history": {
                    "session_count": 2,
                    "dates": ["2026-08-27", "2026-08-28"],
                    "groups": [],
                },
            },
        },
    )
    _report(
        reports_dir,
        "2026-08-28",
        "1630-taxonomy-audit",
        markdown="# 标签与图谱巡检\n\n需要人工更新。",
        payload={
            "generated_at": "2026-08-28T16:31:00+08:00",
            "errors": [],
            "audit_summary": {
                "status": "needs_update",
                "critical_count": 1,
                "warning_count": 1,
            },
        },
    )
    job_status_dir = tmp_path / "job-status"
    started_at = datetime(2026, 8, 28, 14, tzinfo=ZoneInfo("Asia/Shanghai"))
    JobStatusStore(job_status_dir, timezone="Asia/Shanghai").write(
        run_id="skip-intraday",
        job_name="intraday",
        started_at=started_at,
        finished_at=started_at,
        status="skipped",
        message="2026-08-28 A股未开市，intraday 复盘已跳过",
    )
    archive = ReviewArchive(reports_dir, job_status_dir=job_status_dir)

    days = archive.list_days()
    assert len(days) == 1
    assert days[0]["report_count"] == 3
    assert days[0]["accounted_count"] == 4
    assert days[0]["skipped_count"] == 1
    assert days[0]["completion_pct"] == 100
    assert days[0]["warning_count"] == 3
    assert days[0]["market_change_pct"] == 1.25
    assert days[0]["sentiment_score"] == 62.5
    assert days[0]["sentiment_label"] == "偏强"
    assert days[0]["sentiment_scale_label"] == "旧版均线广度"

    detail = archive.get_day("2026-08-28")
    assert detail is not None
    morning_html = detail["nodes"][0]["markdown_html"]
    assert "<script>" not in morning_html
    assert "&lt;script&gt;" in morning_html
    assert "<table>" in detail["nodes"][2]["markdown_html"]
    assert "data-sentiment-history-slot" in detail["nodes"][2]["markdown_html"]
    assert detail["nodes"][2]["sentiment_history"]["session_count"] == 2
    assert detail["nodes"][1]["status"] == "skipped"
    assert detail["nodes"][1]["accounted"] is True
    assert "A股未开市" in detail["nodes"][1]["run_message"]
    assert detail["nodes"][3]["status"] == "warning"
    assert detail["nodes"][3]["audit_status"] == "needs_update"

    combined = archive.combined_markdown("2026-08-28")
    assert "09:00 · 隔夜与开盘前" in combined
    assert "16:30 · 收盘复盘" in combined
    assert "16:30 · 标签与图谱巡检" in combined
    assert "14:00 · 盘中粗复盘" not in combined


def test_archive_continuous_score_null_stays_missing_and_identifies_model(tmp_path: Path) -> None:
    _report(
        tmp_path,
        "2026-10-09",
        "1400-intraday",
        payload={
            "daily_sentiment": {
                "score_model": "ma_distance_volatility_v2",
                "score_range": [1, 100],
                "market": {"aggregate": {"emotion_score": None, "score": -100}},
            }
        },
    )
    day = ReviewArchive(tmp_path).get_day("2026-10-09")
    assert day["sentiment_score"] is None
    assert day["sentiment_scale_label"] == "1–100 连续分"


def test_archive_rejects_invalid_or_missing_dates(tmp_path: Path) -> None:
    archive = ReviewArchive(tmp_path / "reports")

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        archive.get_day("../../config")
    with pytest.raises(FileNotFoundError):
        archive.combined_markdown("2026-08-28")


def test_archive_lists_skip_only_day_from_job_audit(tmp_path: Path) -> None:
    job_status_dir = tmp_path / "job-status"
    started_at = datetime(2026, 8, 31, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
    JobStatusStore(job_status_dir, timezone="Asia/Shanghai").write(
        run_id="skip-morning",
        job_name="morning",
        started_at=started_at,
        finished_at=started_at,
        status="skipped",
        message="2026-08-30 美股未开市，09:00 隔夜复盘已跳过",
    )

    archive = ReviewArchive(
        tmp_path / "reports",
        job_status_dir=job_status_dir,
    )

    days = archive.list_days()
    assert [item["date"] for item in days] == ["2026-08-31"]
    assert days[0]["report_count"] == 0
    assert days[0]["accounted_count"] == 1
    assert days[0]["nodes"][0]["status"] == "skipped"
