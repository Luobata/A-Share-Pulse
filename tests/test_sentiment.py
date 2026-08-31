from datetime import date
from math import copysign
from pathlib import Path

import pandas as pd

from ashare_pulse.analysis.sentiment import (
    build_daily_sentiment,
    calculate_close_ma_metric,
)
from ashare_pulse.config import AppConfig, SectorConfig, TagConfig


def _frame(last_close: float) -> pd.DataFrame:
    closes = [10.0] * 30 + [last_close]
    return pd.DataFrame(
        {
            "日期": pd.bdate_range("2026-07-20", periods=len(closes)),
            "收盘": closes,
        }
    )


def test_close_ma_metric_detects_above_below_and_crosses() -> None:
    rising = calculate_close_ma_metric(
        _frame(12),
        symbol="sh600001",
        name="上涨标的",
        as_of_date=date(2026, 8, 31),
        windows=[5, 10, 20, 30],
    )
    falling = calculate_close_ma_metric(
        _frame(8),
        symbol="sh600002",
        name="下跌标的",
        as_of_date=date(2026, 8, 31),
        windows=[5, 10, 20, 30],
    )

    assert all(item["position"] == "above" for item in rising["windows"].values())
    assert all(item["crossed_above"] for item in rising["windows"].values())
    assert all(item["position"] == "below" for item in falling["windows"].values())
    assert all(item["crossed_below"] for item in falling["windows"].values())


def test_daily_sentiment_groups_market_industry_and_tag_sector(tmp_path: Path) -> None:
    config = AppConfig(
        config_dir=tmp_path,
        data_dir=tmp_path / "data",
        timezone="Asia/Shanghai",
        settings={"a_share": {"market_etfs": ["sh600001", "sh600002"]}},
        sectors=(
            SectorConfig(
                id="industry",
                name="测试行业",
                members=("sh600001", "sh600002"),
            ),
        ),
        tags=(TagConfig(id="feature", name="测试板块", members=("sh600001",)),),
    )
    frames = {"sh600001": _frame(12), "sh600002": _frame(8)}

    result = build_daily_sentiment(
        config=config,
        frames=frames,
        quote_map={},
        sector_members={"industry": ["sh600001", "sh600002"]},
        as_of_date=date(2026, 8, 31),
        settings={"windows": [5, 10, 20, 30]},
    )

    market_ma5 = result["market"]["aggregate"]["windows"]["5"]
    assert market_ma5["above_count"] == 1
    assert market_ma5["below_count"] == 1
    assert market_ma5["crossed_above_count"] == 1
    assert market_ma5["crossed_below_count"] == 1
    assert result["market"]["aggregate"]["score"] == 0
    assert copysign(1, result["market"]["aggregate"]["score"]) == 1
    assert result["market"]["aggregate"]["emotion_score"] == 50
    assert result["market"]["assets"][0]["emotion_score"] == 100
    assert result["market"]["assets"][1]["emotion_score"] == 0
    assert result["industry_groups"][0]["label"] == "中性"
    assert result["sector_groups"][0]["score"] == 100
    assert result["sector_groups"][0]["emotion_score"] == 100
    assert result["sector_groups"][0]["label"] == "强势"
    assert result["history"]["session_count"] == 30
    assert result["history"]["dates"][-1] == "2026-08-31"
    assert [group["id"] for group in result["history"]["groups"]] == [
        "market_indices",
        "industry_groups",
    ]
    market_history = result["history"]["groups"][0]["series"]
    assert [item["name"] for item in market_history] == [
        "大盘综合",
        "sh600001",
        "sh600002",
    ]
    assert market_history[0]["points"][-1]["score"] == 50
    assert market_history[1]["points"][-1]["score"] == 100


def test_daily_sentiment_excludes_stale_member_from_target_session(tmp_path: Path) -> None:
    config = AppConfig(
        config_dir=tmp_path,
        data_dir=tmp_path / "data",
        timezone="Asia/Shanghai",
        settings={"a_share": {"market_etfs": ["sh600001", "sh600002"]}},
    )
    frames = {
        "sh600001": _frame(12),
        "sh600002": _frame(8).iloc[:-1].copy(),
    }

    result = build_daily_sentiment(
        config=config,
        frames=frames,
        quote_map={},
        sector_members={},
        as_of_date=date(2026, 8, 31),
        settings={"windows": [5, 10, 20, 30]},
    )

    market = result["market"]["aggregate"]
    assert market["available_member_count"] == 1
    assert market["stale_symbols"] == ["sh600002"]


def test_daily_sentiment_history_does_not_use_future_close(tmp_path: Path) -> None:
    config = AppConfig(
        config_dir=tmp_path,
        data_dir=tmp_path / "data",
        timezone="Asia/Shanghai",
        settings={"a_share": {"market_etfs": ["sh600001"]}},
    )

    result = build_daily_sentiment(
        config=config,
        frames={"sh600001": _frame(12)},
        quote_map={},
        sector_members={},
        as_of_date=date(2026, 8, 28),
        settings={"windows": [5, 10, 20, 30], "history_sessions": 30},
    )

    assert result["as_of_date"] == "2026-08-28"
    assert result["market"]["assets"][0]["emotion_score"] == 50
    assert result["history"]["dates"][-1] == "2026-08-28"
    assert all(item <= "2026-08-28" for item in result["history"]["dates"])
