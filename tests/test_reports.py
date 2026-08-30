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


def test_a_share_report_renders_tags_actions_and_daily_lead_order() -> None:
    payload = {
        "job": "close",
        "generated_at": "2026-08-28T16:30:00+08:00",
        "market": {"data_as_of": "2026-08-28T15:00:00+08:00", "etfs": []},
        "portfolio_summary": {},
        "holdings": [
            {
                "name": "持仓一",
                "symbol": "sh600001",
                "asset_tags": [{"id": "cpo", "name": "CPO"}],
                "relationship_type_counts": {"tag_peer": 2, "sector_peer": 1},
                "patterns": [],
            }
        ],
        "intraday_analysis": {
            "enabled": True,
            "definitions": {
                "daily_rise": "首次越过昨收",
                "rapid_rise": "5分钟阈值",
                "limit_actions": "涨停、炸板、回封状态链",
                "reversal": "反向确认",
                "similarity": "分钟收益相关",
            },
            "holding_actions": [
                {
                    "name": "持仓一",
                    "daily_rise": True,
                    "rapid_rise_count": 1,
                    "touched_limit_up": True,
                    "limit_status": "炸板后回封",
                    "limit_break_count": 1,
                    "limit_reseal_count": 1,
                }
            ],
            "holding_events": [],
        },
        "daily_curve_similarity": {
            "enabled": True,
            "as_of_date": "2026-08-28",
            "requested_cutoff": "2026-08-30",
            "methodology": "10日收益曲线",
            "holdings": [
                {
                    "name": "持仓一",
                    "matches": [
                        {
                            "related_name": "同标签标的",
                            "relation_types": ["tag_peer"],
                            "tag_ids": ["cpo"],
                            "correlation": 0.93,
                            "order": "related_leads",
                            "lead_sessions": 2,
                            "holding_segment": {
                                "start": "2026-08-10",
                                "end": "2026-08-21",
                            },
                            "related_segment": {
                                "start": "2026-08-06",
                                "end": "2026-08-19",
                            },
                        }
                    ],
                }
            ],
        },
        "sectors": [],
        "errors": [],
        "methodology": {"volume": "v", "patterns": "p", "alignment": "a", "tags": "t"},
    }

    report = render_a_share_report(payload)

    assert "| 持仓一 | CPO | 1 | 2 | 0 | 0 | 0 |" in report
    assert "| 持仓一 | 是 | 1 | 是 | 炸板后回封 | 1 | 1 |" in report
    assert "已自动回落到最近交易日" in report
    assert "同标签标的领先2日" in report
    assert "tag_peer、tag:cpo" in report


def test_a_share_report_renders_daily_sentiment_breadth() -> None:
    window = {
        "valid_count": 2,
        "above_count": 1,
        "below_count": 1,
        "equal_count": 0,
        "crossed_above_count": 1,
        "crossed_below_count": 1,
        "net_breadth_pct": 0,
    }
    group = {
        "name": "游戏",
        "available_member_count": 2,
        "configured_member_count": 2,
        "score": 0,
        "label": "中性",
        "windows": {str(value): window for value in [5, 10, 20, 30]},
    }
    payload = {
        "job": "close",
        "generated_at": "2026-08-28T16:30:00+08:00",
        "market": {"data_as_of": "2026-08-28T15:00:00+08:00", "etfs": []},
        "portfolio_summary": {},
        "holdings": [],
        "sectors": [],
        "daily_sentiment": {
            "enabled": True,
            "as_of_date": "2026-08-28",
            "requested_cutoff": "2026-08-28",
            "windows": [5, 10, 20, 30],
            "methodology": "收盘价相对均线",
            "score_methodology": "净广度等权平均",
            "market": {
                "aggregate": {**group, "name": "大盘指数ETF代理"},
                "assets": [
                    {
                        "name": "中证1000ETF",
                        "symbol": "sh512100",
                        "session_date": "2026-08-28",
                        "close": 3.2,
                        "windows": {
                            str(value): {
                                "valid": True,
                                "position": "above",
                                "crossed_above": value == 5,
                                "crossed_below": False,
                            }
                            for value in [5, 10, 20, 30]
                        },
                    }
                ],
            },
            "industry_groups": [group],
            "sector_groups": [{**group, "name": "CPO"}],
        },
        "errors": [],
        "methodology": {"volume": "v", "patterns": "p", "alignment": "a"},
    }

    report = render_a_share_report(payload)

    assert "## 每日均线情绪广度" in report
    assert "| 大盘指数ETF代理 | 2/2 |" in report
    assert "上1/下1/平0；上穿1/下破1；净+0" in report
    assert "| 中证1000ETF | sh512100 | 2026-08-28 | 3.200 | 上方/上穿 |" in report
    assert "### 行业/关注板块" in report
    assert "### 独立标签板块" in report
