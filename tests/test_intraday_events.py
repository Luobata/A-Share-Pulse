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


def _quote(
    symbol: str,
    name: str,
    *,
    price: float = 10,
    previous_close: float = 10,
    high: float = 10.24,
    change_pct: float = 2.4,
    upper_limit: float | None = None,
    asset_type: str = "stock",
) -> Quote:
    return Quote(
        symbol=symbol,
        name=name,
        price=price,
        previous_close=previous_close,
        open=10,
        high=high,
        low=10,
        volume=1000,
        amount_cny=10000,
        change_pct=change_pct,
        volume_ratio=1,
        turnover_rate=1,
        quoted_at=datetime(2026, 8, 28, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
        source="test",
        asset_type=asset_type,
        upper_limit=upper_limit,
    )


def _limit_reseal_curve() -> pd.DataFrame:
    start = datetime(2026, 8, 28, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    prices = [9.5, 9.6, 9.8, 10.0, 10.0, 9.95, 9.98, 10.0, 10.0]
    return pd.DataFrame(
        {
            "timestamp": [start + timedelta(minutes=index) for index in range(len(prices))],
            "price": prices,
            "volume": [100.0] * len(prices),
        }
    )


def _limit_response_curve(*, rapid_start: int, limit_at: int) -> pd.DataFrame:
    start = datetime(2026, 8, 28, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    prices = [10.0] * 61
    for index in range(rapid_start, rapid_start + 6):
        prices[index] = 10.0 + (index - rapid_start + 1) * 0.04
    for index in range(rapid_start + 6, limit_at):
        prices[index] = 10.24
    for index in range(limit_at, len(prices)):
        prices[index] = 11.0
    return pd.DataFrame(
        {
            "timestamp": [start + timedelta(minutes=index) for index in range(len(prices))],
            "price": prices,
            "volume": [100.0] * len(prices),
        }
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


def test_detects_daily_rise_limit_break_and_reseal_in_order() -> None:
    quote = _quote(
        "sh600001",
        "涨停测试",
        price=10,
        previous_close=9.09,
        high=10,
        change_pct=10.01,
        upper_limit=10,
    )

    events = detect_intraday_events(
        _limit_reseal_curve(), asset_type="stock", settings=SETTINGS, quote=quote
    )
    event_types = [item["event_type"] for item in events]

    assert "daily_rise" in event_types
    assert event_types.index("limit_up") < event_types.index("limit_break")
    assert event_types.index("limit_break") < event_types.index("limit_reseal")


def test_event_cap_never_discards_limit_state_chain() -> None:
    quote = _quote(
        "sh600001",
        "涨停测试",
        price=10,
        previous_close=9.09,
        high=10,
        change_pct=10.01,
        upper_limit=10,
    )
    limited_settings = {**SETTINGS, "max_events_per_asset": 2}

    events = detect_intraday_events(
        _limit_reseal_curve(), asset_type="stock", settings=limited_settings, quote=quote
    )

    assert {item["event_type"] for item in events} >= {
        "daily_rise",
        "limit_up",
        "limit_break",
        "limit_reseal",
    }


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


def test_etf_and_market_trends_are_separate_and_report_explicit_lead_order() -> None:
    curve = _curve(20)
    curves = {
        "sh600001": curve,
        "sh510001": curve.copy(),
        "sh510300": curve.copy(),
        "sh600002": curve.copy(),
    }
    quotes = {
        "sh600001": _quote("sh600001", "持仓", price=10.24, previous_close=10.10, change_pct=1.39),
        "sh510001": _quote(
            "sh510001",
            "行业ETF",
            price=10.24,
            previous_close=10.02,
            change_pct=2.20,
            asset_type="etf",
        ),
        "sh510300": _quote(
            "sh510300",
            "沪深300ETF",
            price=10.24,
            previous_close=10.14,
            change_pct=0.99,
            asset_type="etf",
        ),
        "sh600002": _quote("sh600002", "同板块个股"),
    }
    catalog = {
        "sh600001": [
            {
                "symbol": "sh510001",
                "name": "行业ETF",
                "relation_types": ["sector_etf"],
                "sources": ["sector"],
            },
            {
                "symbol": "sh510300",
                "name": "沪深300ETF",
                "relation_types": ["market_benchmark"],
                "sources": ["system"],
            },
            {
                "symbol": "sh600002",
                "name": "同板块个股",
                "relation_types": ["sector_peer"],
                "sources": ["sector"],
            },
        ]
    }

    result = analyze_intraday_relationships(
        holding_symbols=["sh600001"],
        relationship_catalog=catalog,
        curves=curves,
        quote_map=quotes,
        settings=SETTINGS,
    )

    daily_rise = next(
        item for item in result["holding_events"] if item["event"]["event_type"] == "daily_rise"
    )
    comparisons = {item["symbol"]: item for item in daily_rise["trend_comparisons"]}
    assert set(comparisons) == {"sh510001", "sh510300"}
    assert comparisons["sh510001"]["reference_type"] == "sector_etf"
    assert comparisons["sh510001"]["trend_similar"] is True
    assert comparisons["sh510001"]["lead_order"] == "related_leads"
    assert comparisons["sh510001"]["lead_minutes"] == 2
    assert comparisons["sh510300"]["reference_type"] == "market_benchmark"
    assert comparisons["sh510300"]["trend_similar"] is True
    assert comparisons["sh510300"]["lead_order"] == "holding_leads"
    assert comparisons["sh510300"]["lead_minutes"] == 1


def test_etf_index_lead_is_undetermined_when_trend_is_not_similar() -> None:
    settings = {
        **SETTINGS,
        "similarity": {**SETTINGS["similarity"], "minimum_correlation": 1.01},
    }
    curve = _curve(20)
    result = analyze_intraday_relationships(
        holding_symbols=["sh600001"],
        relationship_catalog={
            "sh600001": [
                {
                    "symbol": "sh510300",
                    "name": "沪深300ETF",
                    "relation_types": ["market_benchmark"],
                    "sources": ["system"],
                }
            ]
        },
        curves={"sh600001": curve, "sh510300": curve.copy()},
        quote_map={
            "sh600001": _quote(
                "sh600001", "持仓", price=10.24, previous_close=10.10, change_pct=1.39
            ),
            "sh510300": _quote(
                "sh510300",
                "沪深300ETF",
                price=10.24,
                previous_close=10.14,
                change_pct=0.99,
                asset_type="etf",
            ),
        },
        settings=settings,
    )

    daily_rise = next(
        item for item in result["holding_events"] if item["event"]["event_type"] == "daily_rise"
    )
    comparison = daily_rise["trend_comparisons"][0]
    assert comparison["matching_event"] is not None
    assert comparison["trend_state"] == "not_similar"
    assert comparison["lead_order"] == "undetermined"
    assert comparison["lead_basis"] == "trend_not_similar"


def test_configured_etf_is_retained_when_minute_curve_is_unavailable() -> None:
    result = analyze_intraday_relationships(
        holding_symbols=["sh600001"],
        relationship_catalog={
            "sh600001": [
                {
                    "symbol": "sh510001",
                    "name": "行业ETF",
                    "relation_types": ["sector_etf"],
                    "sources": ["sector"],
                }
            ]
        },
        curves={"sh600001": _curve(20)},
        quote_map={"sh600001": _quote("sh600001", "持仓")},
        settings=SETTINGS,
    )

    daily_rise = next(
        item for item in result["holding_events"] if item["event"]["event_type"] == "daily_rise"
    )
    comparison = daily_rise["trend_comparisons"][0]
    assert comparison["symbol"] == "sh510001"
    assert comparison["trend_state"] == "unavailable"
    assert comparison["trend_similar"] is None
    assert comparison["lead_order"] == "undetermined"
    assert comparison["lead_basis"] == "minute_curve_unavailable"


def test_limit_response_prefers_exact_limit_event_over_nearer_rapid_rise() -> None:
    curves = {
        "sh600001": _limit_response_curve(rapid_start=25, limit_at=30),
        "sh600002": _limit_response_curve(rapid_start=20, limit_at=40),
    }
    quotes = {
        "sh600001": _quote(
            "sh600001",
            "持仓",
            price=11,
            previous_close=10,
            high=11,
            change_pct=10,
            upper_limit=11,
        ),
        "sh600002": _quote(
            "sh600002",
            "同标签标的",
            price=11,
            previous_close=10,
            high=11,
            change_pct=10,
            upper_limit=11,
        ),
    }
    result = analyze_intraday_relationships(
        holding_symbols=["sh600001"],
        relationship_catalog={
            "sh600001": [
                {
                    "symbol": "sh600002",
                    "name": "同标签标的",
                    "relation_types": ["tag_peer"],
                    "tag_ids": ["cpo"],
                    "sources": ["tag_system"],
                }
            ]
        },
        curves=curves,
        quote_map=quotes,
        settings=SETTINGS,
    )

    limit_event = next(
        item for item in result["holding_events"] if item["event"]["event_type"] == "limit_up"
    )
    response = limit_event["responses"][0]
    assert response["matching_kind"] == "exact"
    assert response["matching_event"]["event_type"] == "limit_up"
    assert response["lag_minutes"] == 10
