from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from ashare_pulse.models import Quote


def _daily_returns(
    frame: pd.DataFrame,
    *,
    as_of_date: date,
    lookback_sessions: int,
) -> pd.DataFrame:
    if not {"日期", "收盘"}.issubset(frame.columns):
        return pd.DataFrame(columns=["date", "return_pct"])
    data = frame[["日期", "收盘"]].copy()
    data["日期"] = pd.to_datetime(data["日期"], errors="coerce")
    data["收盘"] = pd.to_numeric(data["收盘"], errors="coerce")
    data = data.dropna().sort_values("日期")
    data = data[data["日期"].dt.date <= as_of_date]
    data["return_pct"] = data["收盘"].pct_change() * 100
    return (
        data.dropna(subset=["return_pct"])
        .tail(lookback_sessions)
        .rename(columns={"日期": "date"})[["date", "return_pct"]]
        .reset_index(drop=True)
    )


def _path_range(returns: pd.Series) -> float:
    path = (1 + returns.astype(float) / 100).cumprod()
    if path.empty or float(path.min()) <= 0:
        return 0.0
    return (float(path.max()) / float(path.min()) - 1) * 100


def _lagged_samples(
    merged: pd.DataFrame,
    lag_sessions: int,
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    if lag_sessions > 0:
        return (
            merged["holding_return"].iloc[:-lag_sessions].reset_index(drop=True),
            merged["related_return"].iloc[lag_sessions:].reset_index(drop=True),
            merged["date"].iloc[:-lag_sessions].reset_index(drop=True),
            merged["date"].iloc[lag_sessions:].reset_index(drop=True),
        )
    if lag_sessions < 0:
        offset = abs(lag_sessions)
        return (
            merged["holding_return"].iloc[offset:].reset_index(drop=True),
            merged["related_return"].iloc[:-offset].reset_index(drop=True),
            merged["date"].iloc[offset:].reset_index(drop=True),
            merged["date"].iloc[:-offset].reset_index(drop=True),
        )
    return (
        merged["holding_return"].reset_index(drop=True),
        merged["related_return"].reset_index(drop=True),
        merged["date"].reset_index(drop=True),
        merged["date"].reset_index(drop=True),
    )


def find_daily_curve_match(
    holding_frame: pd.DataFrame,
    related_frame: pd.DataFrame,
    *,
    as_of_date: date,
    settings: dict[str, Any],
) -> dict[str, Any] | None:
    lookback = int(settings.get("lookback_sessions", 80))
    window = int(settings.get("window_sessions", 10))
    max_lag = int(settings.get("max_lag_sessions", 10))
    minimum_correlation = float(settings.get("minimum_correlation", 0.85))
    minimum_path_range = float(settings.get("minimum_path_range_pct", 2.0))
    holding = _daily_returns(
        holding_frame,
        as_of_date=as_of_date,
        lookback_sessions=lookback,
    ).rename(columns={"return_pct": "holding_return"})
    related = _daily_returns(
        related_frame,
        as_of_date=as_of_date,
        lookback_sessions=lookback,
    ).rename(columns={"return_pct": "related_return"})
    merged = holding.merge(related, on="date", how="inner")
    if len(merged) < window + max_lag:
        return None

    candidates: list[dict[str, Any]] = []
    for lag in range(-max_lag, max_lag + 1):
        holding_values, related_values, holding_dates, related_dates = _lagged_samples(merged, lag)
        if len(holding_values) < window:
            continue
        for start in range(0, len(holding_values) - window + 1):
            end = start + window
            holding_window = holding_values.iloc[start:end]
            related_window = related_values.iloc[start:end]
            correlation = holding_window.corr(related_window)
            if pd.isna(correlation) or float(correlation) < minimum_correlation:
                continue
            holding_range = _path_range(holding_window)
            related_range = _path_range(related_window)
            if min(holding_range, related_range) < minimum_path_range:
                continue
            if lag > 0:
                order = "holding_leads"
            elif lag < 0:
                order = "related_leads"
            else:
                order = "synchronous"
            candidates.append(
                {
                    "correlation": round(float(correlation), 4),
                    "lag_sessions": lag,
                    "lead_sessions": abs(lag),
                    "order": order,
                    "holding_segment": {
                        "start": pd.Timestamp(holding_dates.iloc[start]).date().isoformat(),
                        "end": pd.Timestamp(holding_dates.iloc[end - 1]).date().isoformat(),
                        "path_range_pct": round(holding_range, 4),
                    },
                    "related_segment": {
                        "start": pd.Timestamp(related_dates.iloc[start]).date().isoformat(),
                        "end": pd.Timestamp(related_dates.iloc[end - 1]).date().isoformat(),
                        "path_range_pct": round(related_range, 4),
                    },
                }
            )
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda item: (
            item["correlation"],
            item["holding_segment"]["end"],
        ),
    )


def analyze_daily_curve_relationships(
    *,
    holding_symbols: list[str],
    relationship_catalog: dict[str, list[dict[str, Any]]],
    frames: dict[str, pd.DataFrame],
    quote_map: dict[str, Quote],
    as_of_date: date,
    settings: dict[str, Any],
) -> dict[str, Any]:
    max_matches = int(settings.get("max_matches_per_holding", 5))
    available_dates: list[pd.Timestamp] = []
    for frame in frames.values():
        if "日期" not in frame.columns:
            continue
        dates = pd.to_datetime(frame["日期"], errors="coerce").dropna()
        dates = dates[dates.dt.date <= as_of_date]
        if not dates.empty:
            available_dates.append(pd.Timestamp(dates.max()))
    effective_as_of = max(available_dates).date() if available_dates else None
    holding_results: list[dict[str, Any]] = []
    for symbol in holding_symbols:
        if symbol not in frames:
            continue
        matches: list[dict[str, Any]] = []
        for relationship in relationship_catalog.get(symbol, []):
            related_symbol = relationship["symbol"]
            if related_symbol not in frames:
                continue
            match = find_daily_curve_match(
                frames[symbol],
                frames[related_symbol],
                as_of_date=as_of_date,
                settings=settings,
            )
            if match is None:
                continue
            if match["order"] == "holding_leads":
                leader_symbol = symbol
            elif match["order"] == "related_leads":
                leader_symbol = related_symbol
            else:
                leader_symbol = None
            matches.append(
                {
                    "holding_symbol": symbol,
                    "holding_name": quote_map[symbol].name if symbol in quote_map else symbol,
                    "related_symbol": related_symbol,
                    "related_name": (
                        relationship.get("name")
                        or (
                            quote_map[related_symbol].name
                            if related_symbol in quote_map
                            else related_symbol
                        )
                    ),
                    "relation_types": relationship.get("relation_types", []),
                    "tag_ids": relationship.get("tag_ids", []),
                    "leader_symbol": leader_symbol,
                    **match,
                }
            )
        matches.sort(key=lambda item: item["correlation"], reverse=True)
        if matches:
            holding_results.append(
                {
                    "symbol": symbol,
                    "name": quote_map[symbol].name if symbol in quote_map else symbol,
                    "matches": matches[:max_matches],
                }
            )
    return {
        "enabled": True,
        "as_of_date": effective_as_of.isoformat() if effective_as_of else None,
        "requested_cutoff": as_of_date.isoformat(),
        "methodology": (
            f"最近{int(settings.get('lookback_sessions', 80))}个交易日内滚动搜索"
            f"{int(settings.get('window_sessions', 10))}日收益曲线；相关系数至少"
            f"{float(settings.get('minimum_correlation', 0.85)):g}，两段路径振幅至少"
            f"{float(settings.get('minimum_path_range_pct', 2.0)):g}%，允许前后"
            f"{int(settings.get('max_lag_sessions', 10))}个交易日"
        ),
        "holding_match_count": len(holding_results),
        "holdings": holding_results,
    }
