from datetime import date

import pandas as pd

from ashare_pulse.analysis.daily_similarity import (
    analyze_daily_curve_relationships,
    find_daily_curve_match,
)


def _frame(returns: list[float]) -> pd.DataFrame:
    dates = pd.bdate_range("2026-06-01", periods=len(returns) + 1)
    closes = [100.0]
    for value in returns:
        closes.append(closes[-1] * (1 + value / 100))
    return pd.DataFrame({"日期": dates, "收盘": closes})


def test_daily_curve_match_identifies_related_asset_lag() -> None:
    pattern = [1.2, -0.8, 1.8, 0.4, -1.1, 2.0, -0.5, 1.4, 0.7, -0.9]
    holding_returns = [*pattern, *pattern, *pattern]
    related_returns = [0.1, -0.1, *holding_returns[:-2]]
    settings = {
        "lookback_sessions": 40,
        "window_sessions": 10,
        "max_lag_sessions": 4,
        "minimum_correlation": 0.95,
        "minimum_path_range_pct": 0,
    }

    match = find_daily_curve_match(
        _frame(holding_returns),
        _frame(related_returns),
        as_of_date=date(2026, 8, 31),
        settings=settings,
    )

    assert match is not None
    assert match["lag_sessions"] == 2
    assert match["order"] == "holding_leads"


def test_daily_relationship_result_keeps_tag_and_leader() -> None:
    pattern = [1.2, -0.8, 1.8, 0.4, -1.1, 2.0, -0.5, 1.4, 0.7, -0.9]
    frames = {
        "sh600001": _frame([*pattern, *pattern]),
        "sh600002": _frame([0.1, -0.1, *pattern, *pattern[:-2]]),
    }
    result = analyze_daily_curve_relationships(
        holding_symbols=["sh600001"],
        relationship_catalog={
            "sh600001": [
                {
                    "symbol": "sh600002",
                    "name": "同标签标的",
                    "relation_types": ["tag_peer"],
                    "tag_ids": ["cpo"],
                }
            ]
        },
        frames=frames,
        quote_map={},
        as_of_date=date(2026, 8, 31),
        settings={
            "lookback_sessions": 30,
            "window_sessions": 8,
            "max_lag_sessions": 4,
            "minimum_correlation": 0.9,
            "minimum_path_range_pct": 0,
        },
    )

    match = result["holdings"][0]["matches"][0]
    assert match["relation_types"] == ["tag_peer"]
    assert match["tag_ids"] == ["cpo"]
    assert match["leader_symbol"] == "sh600001"
    assert result["as_of_date"] == "2026-06-29"
    assert result["requested_cutoff"] == "2026-08-31"
