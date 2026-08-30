from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from ashare_pulse.analysis.intraday_events import (
    analyze_intraday_relationships,
    detect_intraday_events,
)
from ashare_pulse.models import Quote

SETTINGS = {
    "cooldown_minutes": 15,
    "max_events_per_asset": 8,
    "max_events_per_holding": 4,
    "rapid_rise": {
        "window_minutes": 5,
        "stock_threshold_pct": 1.5,
        "etf_threshold_pct": 0.8,
        "volume_baseline_minutes": 20,
        "volume_confirmation_ratio": 1.5,
    },
    "reversal": {
        "prior_window_minutes": 15,
        "confirmation_minutes": 10,
        "prior_move_pct": 1.5,
        "confirmation_move_pct": 1.2,
    },
    "similarity": {
        "window_minutes": 15,
        "minimum_points": 8,
        "minimum_correlation": 0.7,
        "lead_lag_window_minutes": 15,
    },
}


def _curve(rise_start: int) -> pd.DataFrame:
    start = datetime(2026, 8, 28, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    prices = [10.0] * 40
    for index in range(rise_start, min(rise_start + 6, len(prices))):
        prices[index] = 10.0 + (index - rise_start + 1) * 0.04
    for index in range(rise_start + 6, len(prices)):
        prices[index] = 10.24
    return pd.DataFrame(
        {
            "timestamp": [start + timedelta(minutes=index) for index in range(40)],
            "price": prices,
            "volume": [100.0] * 40,
        }
    )


def _bullish_reversal_curve() -> pd.DataFrame:
    start = datetime(2026, 8, 28, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    prices = [10.0] * 15 + [9.8, 9.82, 9.85, 9.89, 9.93] + [9.93] * 10
    return pd.DataFrame(
        {
            "timestamp": [start + timedelta(minutes=index) for index in range(len(prices))],
            "price": prices,
            "volume": [100.0] * len(prices),
        }
    )


def _quote(symbol: str, name: str) -> Quote:
    return Quote(
        symbol=symbol,
        name=name,
        price=10,
        previous_close=10,
        open=10,
        high=10.24,
        low=10,
        volume=1000,
        amount_cny=10000,
        change_pct=2.4,
        volume_ratio=1,
        turnover_rate=1,
        quoted_at=datetime(2026, 8, 28, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
        source="test",
    )


def test_detects_configured_rapid_rise() -> None:
    events = detect_intraday_events(_curve(20), asset_type="stock", settings=SETTINGS)

    assert any(item["event_type"] == "rapid_rise" for item in events)


def test_rapid_rise_ignores_opening_noise_and_detects_reversal() -> None:
    opening_events = detect_intraday_events(_curve(2), asset_type="stock", settings=SETTINGS)
    reversal_events = detect_intraday_events(
        _bullish_reversal_curve(), asset_type="stock", settings=SETTINGS
    )

    assert not any(item["event_type"] == "rapid_rise" for item in opening_events)
    assert any(item["event_type"] == "bullish_reversal" for item in reversal_events)


def test_relationship_analysis_identifies_earlier_responder() -> None:
    curves = {"sh600001": _curve(20), "sh600002": _curve(18)}
    quotes = {
        "sh600001": _quote("sh600001", "持仓"),
        "sh600002": _quote("sh600002", "兄弟标的"),
    }
    catalog = {
        "sh600001": [
            {
                "symbol": "sh600002",
                "name": "兄弟标的",
                "relation_types": ["sector_peer"],
                "sources": ["system"],
            }
        ]
    }

    result = analyze_intraday_relationships(
        holding_symbols=["sh600001"],
        relationship_catalog=catalog,
        curves=curves,
        quote_map=quotes,
        settings=SETTINGS,
    )

    rapid = next(
        item for item in result["holding_events"] if item["event"]["event_type"] == "rapid_rise"
    )
    assert rapid["leader"]["symbol"] == "sh600002"
    assert rapid["holding_is_leader"] is False


def test_relationship_analysis_marks_same_minute_leaders_as_tied() -> None:
    curves = {"sh600001": _curve(20), "sh600002": _curve(20)}
    quotes = {
        "sh600001": _quote("sh600001", "持仓"),
        "sh600002": _quote("sh600002", "兄弟标的"),
    }
    catalog = {
        "sh600001": [
            {
                "symbol": "sh600002",
                "name": "兄弟标的",
                "relation_types": ["sector_peer"],
                "sources": ["system"],
            }
        ]
    }

    result = analyze_intraday_relationships(
        holding_symbols=["sh600001"],
        relationship_catalog=catalog,
        curves=curves,
        quote_map=quotes,
        settings=SETTINGS,
    )

    rapid = next(
        item for item in result["holding_events"] if item["event"]["event_type"] == "rapid_rise"
    )
    assert rapid["joint_leader"] is True
    assert {item["symbol"] for item in rapid["leaders"]} == {"sh600001", "sh600002"}
