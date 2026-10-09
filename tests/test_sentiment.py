from datetime import date
from math import copysign
from pathlib import Path

import pandas as pd
import pytest

from ashare_pulse.analysis.sentiment import (
    build_daily_sentiment,
    calculate_close_ma_metric,
    continuous_emotion_score,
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
    assets = result["market"]["assets"]
    market_score = result["market"]["aggregate"]["emotion_score"]
    assert market_score == pytest.approx(
        sum(item["emotion_score"] for item in assets) / 2, abs=1e-4
    )
    assert 70 < assets[0]["emotion_score"] < 100
    assert 1 < assets[1]["emotion_score"] < 30
    assert result["market"]["aggregate"]["breadth_score"] == 50
    assert result["market"]["aggregate"]["scored_member_count"] == 2
    assert result["industry_groups"][0]["label"] == "中性"
    assert result["sector_groups"][0]["score"] == 100
    assert result["sector_groups"][0]["emotion_score"] == assets[0]["emotion_score"]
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
    assert market_history[0]["points"][-1]["score"] == market_score
    assert market_history[1]["points"][-1]["score"] == assets[0]["emotion_score"]
    assert result["history"]["score_model"] == "ma_distance_volatility_v2"
    assert result["history"]["score_range"] == [1, 100]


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


def _single_asset_result(frame: pd.DataFrame, **settings: object) -> dict:
    config = AppConfig(
        config_dir=Path("config"),
        data_dir=Path("data"),
        timezone="Asia/Shanghai",
        settings={"a_share": {"market_etfs": ["sh600001"]}},
    )
    return build_daily_sentiment(
        config=config,
        frames={"sh600001": frame},
        quote_map={},
        sector_members={},
        as_of_date=date(2026, 8, 31),
        settings={"windows": [5, 10, 20, 30], **settings},
    )


def test_continuous_mapping_is_bounded_monotonic_and_neutral() -> None:
    scores = [continuous_emotion_score(z) for z in [-1e12, -10, -1, -0.01, 0, 0.01, 1, 10, 1e12]]
    assert all(1 <= value <= 100 for value in scores)
    assert all(left < right for left, right in zip(scores, scores[1:], strict=False))
    assert continuous_emotion_score(-1) == 25.5
    assert continuous_emotion_score(0) == 50
    assert continuous_emotion_score(1) == 75


def test_below_all_mas_still_distinguishes_depth_and_is_price_scale_invariant() -> None:
    scores = []
    for close in [9.99, 9.9, 9.0, 8.0]:
        result = _single_asset_result(_frame(close))
        asset = result["market"]["assets"][0]
        assert asset["breadth_score"] == 0
        assert asset["volatility_pct"] == 0  # Current shock is excluded from the baseline.
        assert asset["effective_volatility_pct"] == 0.5
        assert 1 < asset["emotion_score"] < 50
        scores.append(asset["emotion_score"])
    assert all(left > right for left, right in zip(scores, scores[1:], strict=False))
    scaled = _frame(8.0)
    scaled["收盘"] *= 100
    assert _single_asset_result(scaled)["market"]["aggregate"]["emotion_score"] == scores[-1]
    assert _single_asset_result(_frame(10))["market"]["aggregate"]["emotion_score"] == 50


def test_incomplete_score_does_not_fall_back_to_breadth_or_neutral() -> None:
    short = _frame(8).iloc[-22:].copy()
    result = _single_asset_result(short)
    group = result["market"]["aggregate"]
    assert group["emotion_score"] is None
    assert group["emotion_label"] == "无数据"
    assert group["breadth_score"] == 0
    assert group["available_member_count"] == 1
    assert group["scored_member_count"] == 0
    assert group["unscored_symbols"] == ["sh600001"]
    assert result["history"]["groups"][0]["series"][0]["points"][-1]["score"] is None


@pytest.mark.parametrize("invalid_close", [float("nan"), float("inf"), 0, -1])
def test_invalid_current_close_is_unavailable(invalid_close: float) -> None:
    result = _single_asset_result(_frame(invalid_close))
    group = result["market"]["aggregate"]
    assert group["emotion_score"] is None
    assert group["unavailable_symbols"] == ["sh600001"]
    assert result["history"]["groups"][0]["series"][0]["points"][-1]["score"] is None


def test_missing_price_inside_volatility_window_is_not_bridged() -> None:
    frame = _frame(8)
    frame.loc[15, "收盘"] = float("nan")
    result = _single_asset_result(frame)
    asset = result["market"]["assets"][0]
    assert asset["sessions"] == 31
    assert asset["effective_volatility_pct"] is None
    assert asset["emotion_score"] is None


def test_historical_scores_are_identical_with_or_without_future_bars() -> None:
    dates = pd.bdate_range(end="2026-08-31", periods=90)
    frame = pd.DataFrame(
        {"日期": dates, "收盘": [10 + i * 0.01 + (i % 3) * 0.02 for i in range(90)]}
    )
    full = _single_asset_result(frame)
    points = full["history"]["groups"][0]["series"][0]["points"]
    for point in points:
        partial = _single_asset_result(frame[frame["日期"] <= point["date"]].copy())
        assert partial["market"]["aggregate"]["emotion_score"] == point["score"]
        assert 1 <= point["score"] <= 100


def test_volatility_settings_affect_current_and_history_consistently() -> None:
    result = _single_asset_result(
        _frame(9.9),
        continuous_score={"volatility_window": 10, "volatility_floor_pct": 1.0},
    )
    asset = result["market"]["assets"][0]
    default_score = _single_asset_result(_frame(9.9))["market"]["aggregate"]["emotion_score"]
    assert default_score < asset["emotion_score"] < 50
    assert (
        result["history"]["groups"][0]["series"][0]["points"][-1]["score"] == asset["emotion_score"]
    )
    with pytest.raises(ValueError, match="波动率下限"):
        _single_asset_result(_frame(10), continuous_score={"volatility_floor_pct": 0})
