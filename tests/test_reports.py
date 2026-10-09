from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ashare_pulse.reports import (
    ReportWriter,
    render_a_share_report,
    render_taxonomy_audit_report,
    render_us_report,
)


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


def test_us_report_displays_target_market_session() -> None:
    report = render_us_report(
        {
            "generated_at": "2026-09-01T09:00:00+08:00",
            "market_session": {"target_session_date": "2026-08-31"},
            "benchmarks": [],
            "groups": [],
            "news": [],
            "errors": [],
        }
    )

    assert "目标美股交易日：2026-08-31" in report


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


def test_taxonomy_audit_report_renders_findings_and_read_only_boundary() -> None:
    payload = {
        "generated_at": "2026-08-30T16:30:00+08:00",
        "sop_version": "1.5.0",
        "audit_summary": {
            "status": "needs_update",
            "critical_count": 0,
            "warning_count": 1,
            "focus_count": 1,
            "focus_needs_update_count": 1,
            "source_count": 1,
            "source_degraded_count": 1,
        },
        "catalog": {
            "generated_at": "2026-08-30T16:00:00+08:00",
            "age_days": 0,
            "tag_count": 10,
            "effective_enabled_tag_count": 12,
            "relationship_enabled_tag_count": 8,
            "tagged_symbol_count": 100,
            "universe_symbol_count": 100,
            "tagged_coverage_pct": 100,
            "name_coverage_pct": 99,
        },
        "recommended_actions": [{"priority": "P1", "title": "刷新目录", "detail": "重新同步"}],
        "focus_assets": [
            {
                "name": "样本股",
                "symbol": "sh600001",
                "role": "持仓",
                "status": "needs_update",
                "sector_names": ["芯片"],
                "relationship_tag_count": 2,
                "theme_etf_count": 0,
                "peer_count": 5,
                "issues": ["缺少主题ETF"],
            }
        ],
        "sources": [
            {
                "label": "概念源",
                "status": "cached",
                "complete": False,
                "tag_count": 10,
                "membership_count": 100,
                "preserved_tag_count": 10,
                "error_count": 1,
            }
        ],
        "findings": [
            {
                "severity": "warning",
                "scope": "关注/持仓图谱",
                "title": "关系覆盖不完整",
                "detail": "1只需要补充",
                "examples": ["样本股：缺少主题ETF"],
                "action": "人工补齐",
            }
        ],
        "methodology": {
            "mode": "只读巡检，不自动修改",
            "catalog_max_age_days": 7,
            "manual_tag_max_age_days": 120,
            "minimum_catalog_coverage_pct": 98,
            "minimum_name_coverage_pct": 95,
            "minimum_relationship_tags_per_focus": 1,
            "minimum_theme_peers_per_focus": 3,
            "minimum_sector_etfs_per_focus": 1,
        },
    }

    report = render_taxonomy_audit_report(payload)

    assert "# 16:30 标签与图谱巡检" in report
    assert "只读检查标签和关联图谱" in report
    assert "| 样本股 | sh600001 | 持仓 | 需更新 | 芯片 | 2 | 0 | 5 | 缺少主题ETF |" in report
    assert "| 一般 | 关注/持仓图谱 | 关系覆盖不完整 |" in report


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


def test_a_share_report_renders_etf_and_index_trend_lead_order() -> None:
    event = {
        "event_type": "rapid_rise",
        "label": "快速拉升",
        "timestamp": "2026-08-28T10:07:00+08:00",
        "move_pct": 1.8,
        "volume_confirmed": True,
    }
    payload = {
        "job": "close",
        "generated_at": "2026-08-28T16:30:00+08:00",
        "market": {"data_as_of": "2026-08-28T15:00:00+08:00", "etfs": []},
        "portfolio_summary": {},
        "holdings": [],
        "intraday_analysis": {
            "enabled": True,
            "definitions": {
                "daily_rise": "首次越过昨收",
                "rapid_rise": "5分钟阈值",
                "limit_actions": "涨停、炸板、回封状态链",
                "reversal": "反向确认",
                "similarity": "分钟收益相关",
                "etf_index_trend": "ETF与指数分开比较",
            },
            "holding_actions": [],
            "holding_events": [
                {
                    "name": "持仓一",
                    "event": event,
                    "leader": {
                        "name": "持仓一",
                        "event_label": "快速拉升",
                    },
                    "leaders": [
                        {
                            "name": "持仓一",
                            "event_label": "快速拉升",
                        }
                    ],
                    "responses": [],
                    "trend_comparisons": [
                        {
                            "reference_type": "sector_etf",
                            "name": "行业ETF",
                            "correlation": 0.91,
                            "trend_state": "similar",
                            "lead_order": "related_leads",
                            "lead_minutes": 2,
                            "matching_event": {"label": "快速拉升"},
                        },
                        {
                            "reference_type": "market_benchmark",
                            "name": "沪深300ETF",
                            "correlation": 0.86,
                            "trend_state": "similar",
                            "lead_order": "holding_leads",
                            "lead_minutes": 1,
                            "matching_event": {"label": "当日上涨"},
                        },
                    ],
                }
            ],
        },
        "sectors": [],
        "errors": [],
        "methodology": {"volume": "v", "patterns": "p", "alignment": "a"},
    }

    report = render_a_share_report(payload)

    assert "### ETF 与宽基指数趋势联动" in report
    assert "行业ETF：是(r=0.91)，ETF先2分钟，对照动作快速拉升" in report
    assert "沪深300ETF：是(r=0.86)，个股先1分钟，对照动作当日上涨" in report


def test_a_share_report_renders_daily_sentiment_breadth() -> None:
    window = {
        "valid_count": 2,
        "above_count": 1,
        "below_count": 1,
        "equal_count": 0,
        "crossed_above_count": 1,
        "crossed_below_count": 1,
        "net_breadth_pct": 0,
        "emotion_score": 50,
    }
    group = {
        "name": "游戏",
        "available_member_count": 2,
        "configured_member_count": 2,
        "score": 0,
        "emotion_score": 50,
        "emotion_label": "中性",
        "label": "中性",
        "windows": {str(value): window for value in [5, 10, 20, 30]},
    }
    payload = {
        "job": "close",
        "generated_at": "2026-08-28T16:30:00+08:00",
        "market": {
            "data_as_of": "2026-08-28T15:00:00+08:00",
            "volume_ratio_median": 1.25,
            "volume_state": "放量",
            "volume_sample_count": 1,
            "configured_etf_count": 1,
            "etfs": [
                {
                    "name": "中证1000ETF",
                    "symbol": "sh512100",
                    "price": 3.2,
                    "volume_ratio": 1.25,
                    "volume_state": "放量",
                }
            ],
        },
        "portfolio_summary": {},
        "holdings": [],
        "sectors": [
            {
                "name": "游戏",
                "member_count": 2,
                "volume_sample_count": 2,
                "volume_reference": "板块成分中位",
                "volume_ratio_median": 0.72,
                "volume_state": "缩量",
            }
        ],
        "daily_sentiment": {
            "enabled": True,
            "score_model": "ma_distance_volatility_v2",
            "score_range": [1, 100],
            "as_of_date": "2026-08-28",
            "requested_cutoff": "2026-08-28",
            "windows": [5, 10, 20, 30],
            "methodology": "收盘价相对均线",
            "score_methodology": "1–100连续情绪分",
            "market": {
                "aggregate": {**group, "name": "大盘指数ETF代理"},
                "assets": [
                    {
                        "name": "中证1000ETF",
                        "symbol": "sh512100",
                        "session_date": "2026-08-28",
                        "close": 3.2,
                        "emotion_score": 100,
                        "emotion_label": "强势",
                        "valid_window_count": 4,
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
            "history": {
                "session_count": 2,
                "requested_sessions": 30,
                "dates": ["2026-08-27", "2026-08-28"],
                "methodology": "只使用观察日及此前数据",
                "groups": [
                    {
                        "id": "market_indices",
                        "title": "大盘与宽基指数代理",
                        "series": [
                            {
                                "id": "market_proxy",
                                "name": "大盘综合",
                                "points": [
                                    {"date": "2026-08-27", "score": 45},
                                    {"date": "2026-08-28", "score": 50},
                                ],
                            }
                        ],
                    }
                ],
            },
        },
        "errors": [],
        "methodology": {
            "volume": "低于0.80x为缩量，高于1.20x为放量",
            "patterns": "p",
            "alignment": "a",
        },
    }

    report = render_a_share_report(payload)

    assert report.index("## 当日复盘") < report.index("## 大盘代理ETF")
    assert "### 当日量能" in report
    assert "| 大盘 | 宽基ETF综合 | 配置宽基指数ETF量比中位数 | 1.25x | 放量 | 1/1 |" in report
    assert "| 板块 | 游戏 | 板块成分中位 | 0.72x | 缩量 | 2/2 |" in report
    assert "### 1–100 连续情绪评分" in report
    assert "| 指数 | 中证1000ETF | 4/4周期 | 上方/上穿 |" in report
    assert "### 过去30个交易日情绪分曲线" in report
    assert "<!-- ashare-pulse:sentiment-history-chart -->" in report
    assert "## 每日均线情绪广度" in report
    assert "| 大盘指数ETF代理 | 2/2 |" in report
    assert "上1/下1/平0；上穿1/下破1；净+0" in report
    assert "| 中证1000ETF | sh512100 | 2026-08-28 | 3.200 | 上方/上穿 |" in report
    assert "| 100.0 / 强势 |" in report
    assert "### 行业/关注板块" in report
    assert "### 独立标签板块" in report

    # A valid breadth reading must never fill in a missing continuous score.
    for item in [payload["daily_sentiment"]["market"]["aggregate"], group]:
        item.update(emotion_score=None, emotion_label="无数据", score=-100, scored_member_count=0)
        for row in item["windows"].values():
            row.update(emotion_score=None, net_breadth_pct=-100)
    missing_report = render_a_share_report(payload)
    assert "| 大盘 | 大盘指数ETF代理 | 0/2 | —（上1/下1/平0）" in missing_report
    assert "| 无数据 |" in missing_report
    assert "0.0 / 无数据" not in missing_report
