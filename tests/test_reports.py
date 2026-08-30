from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ashare_pulse.reports import ReportWriter, render_a_share_report


def test_report_writer_can_archive_by_market_session_date(tmp_path: Path) -> None:
    generated_at = datetime(2026, 8, 30, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    markdown_path, json_path = ReportWriter(tmp_path).write(
        slug="1630-close",
        generated_at=generated_at,
        markdown="# report",
        payload={"generated_at": generated_at.isoformat()},
        output_date=date(2026, 8, 28),
    )

    assert markdown_path.parent.name == "2026-08-28"
    assert json_path.exists()


def test_a_share_report_marks_stale_market_snapshot() -> None:
    payload = {
        "job": "close",
        "generated_at": "2026-08-30T09:00:00+08:00",
        "market": {
            "data_as_of": "2026-08-28T16:15:00+08:00",
            "is_stale": True,
            "etfs": [],
        },
        "portfolio_summary": {},
        "holdings": [],
        "sectors": [],
        "errors": [],
        "methodology": {"volume": "v", "patterns": "p", "alignment": "a"},
    }

    report = render_a_share_report(payload)

    assert "SOP版本：unversioned" in report
    assert "行情时间：2026-08-28T16:15:00+08:00" in report
    assert "运行时间与行情交易日不同" in report


def test_a_share_report_renders_weekly_sector_metrics() -> None:
    payload = {
        "job": "close",
        "generated_at": "2026-08-28T16:30:00+08:00",
        "market": {"data_as_of": "2026-08-28T16:15:00+08:00", "etfs": []},
        "portfolio_summary": {},
        "holdings": [],
        "sectors": [],
        "weekly_daily_review": {
            "enabled": True,
            "session_date": "2026-08-28",
            "summary": {},
            "holdings": [],
            "sectors": [
                {
                    "name": "半导体",
                    "member_count": 12,
                    "median_return_5d_pct": 1.2,
                    "median_return_20d_pct": 3.4,
                    "median_volume_ratio_20d": 0.9,
                    "etf_median_return_5d_pct": 0.8,
                }
            ],
            "methodology": "test",
        },
        "errors": [],
        "methodology": {"volume": "v", "patterns": "p", "alignment": "a"},
    }

    report = render_a_share_report(payload)

    assert "### 关注板块周度表现" in report
    assert "| 半导体 | 12 | +1.20% | +3.40% | 0.90x | +0.80% |" in report
