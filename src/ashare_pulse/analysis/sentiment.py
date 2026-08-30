from __future__ import annotations

from datetime import date
from statistics import mean
from typing import Any

import pandas as pd

from ashare_pulse.config import AppConfig
from ashare_pulse.models import Quote
from ashare_pulse.providers.tencent import normalize_cn_symbol


def _round_without_negative_zero(value: float, digits: int = 4) -> float:
    rounded = round(value, digits)
    return 0.0 if rounded == 0 else rounded


def calculate_close_ma_metric(
    frame: pd.DataFrame,
    *,
    symbol: str,
    name: str,
    as_of_date: date,
    windows: list[int],
) -> dict[str, Any]:
    if not {"日期", "收盘"}.issubset(frame.columns):
        return {"symbol": symbol, "name": name, "error": "日线字段不完整"}
    data = frame[["日期", "收盘"]].copy()
    data["日期"] = pd.to_datetime(data["日期"], errors="coerce")
    data["收盘"] = pd.to_numeric(data["收盘"], errors="coerce")
    data = data.dropna().sort_values("日期")
    data = data[data["日期"].dt.date <= as_of_date].reset_index(drop=True)
    if data.empty:
        return {"symbol": symbol, "name": name, "error": "指定日期前无日线"}

    closes = data["收盘"].astype(float)
    latest_close = float(closes.iloc[-1])
    window_rows: dict[str, dict[str, Any]] = {}
    for window in windows:
        rolling = closes.rolling(window).mean()
        current_ma = rolling.iloc[-1]
        if pd.isna(current_ma):
            window_rows[str(window)] = {
                "valid": False,
                "reason": f"不足{window}个交易日",
            }
            continue
        current_ma_value = float(current_ma)
        if latest_close > current_ma_value + 1e-9:
            position = "above"
        elif latest_close < current_ma_value - 1e-9:
            position = "below"
        else:
            position = "equal"

        crossed_above = False
        crossed_below = False
        if len(data) >= window + 1 and pd.notna(rolling.iloc[-2]):
            previous_close = float(closes.iloc[-2])
            previous_ma = float(rolling.iloc[-2])
            crossed_above = position == "above" and previous_close <= previous_ma + 1e-9
            crossed_below = position == "below" and previous_close >= previous_ma - 1e-9
        window_rows[str(window)] = {
            "valid": True,
            "ma": round(current_ma_value, 6),
            "position": position,
            "crossed_above": crossed_above,
            "crossed_below": crossed_below,
        }

    return {
        "symbol": symbol,
        "name": name,
        "session_date": data.iloc[-1]["日期"].date().isoformat(),
        "close": latest_close,
        "sessions": len(data),
        "windows": window_rows,
    }


def _sentiment_label(score: float | None, thresholds: dict[str, Any]) -> str:
    if score is None:
        return "无数据"
    strong_at = float(thresholds.get("strong_at", 40))
    positive_at = float(thresholds.get("positive_at", 15))
    negative_at = float(thresholds.get("negative_at", -15))
    weak_at = float(thresholds.get("weak_at", -40))
    if score >= strong_at:
        return "强势"
    if score >= positive_at:
        return "偏强"
    if score > negative_at:
        return "中性"
    if score > weak_at:
        return "偏弱"
    return "弱势"


def aggregate_sentiment_group(
    *,
    group_id: str,
    name: str,
    scope: str,
    symbols: list[str],
    metrics: dict[str, dict[str, Any]],
    windows: list[int],
    thresholds: dict[str, Any],
    required_session_date: str | None = None,
) -> dict[str, Any]:
    normalized = list(dict.fromkeys(normalize_cn_symbol(symbol) for symbol in symbols))
    available = [
        metrics[symbol]
        for symbol in normalized
        if symbol in metrics
        and not metrics[symbol].get("error")
        and (
            required_session_date is None
            or metrics[symbol].get("session_date") == required_session_date
        )
    ]
    window_rows: dict[str, dict[str, Any]] = {}
    net_values: list[float] = []
    for window in windows:
        states = [
            item["windows"][str(window)]
            for item in available
            if item.get("windows", {}).get(str(window), {}).get("valid")
        ]
        valid_count = len(states)
        above_count = sum(item["position"] == "above" for item in states)
        below_count = sum(item["position"] == "below" for item in states)
        equal_count = sum(item["position"] == "equal" for item in states)
        crossed_above_count = sum(bool(item["crossed_above"]) for item in states)
        crossed_below_count = sum(bool(item["crossed_below"]) for item in states)
        net_breadth = (above_count - below_count) / valid_count * 100 if valid_count else None
        if net_breadth is not None:
            net_values.append(net_breadth)
        window_rows[str(window)] = {
            "valid_count": valid_count,
            "above_count": above_count,
            "below_count": below_count,
            "equal_count": equal_count,
            "above_ratio": above_count / valid_count if valid_count else None,
            "below_ratio": below_count / valid_count if valid_count else None,
            "crossed_above_count": crossed_above_count,
            "crossed_below_count": crossed_below_count,
            "net_breadth_pct": (
                _round_without_negative_zero(net_breadth) if net_breadth is not None else None
            ),
        }
    score = _round_without_negative_zero(mean(net_values)) if net_values else None
    return {
        "id": group_id,
        "name": name,
        "scope": scope,
        "configured_member_count": len(normalized),
        "available_member_count": len(available),
        "unavailable_symbols": [
            symbol for symbol in normalized if symbol not in metrics or metrics[symbol].get("error")
        ],
        "stale_symbols": [
            symbol
            for symbol in normalized
            if symbol in metrics
            and not metrics[symbol].get("error")
            and required_session_date is not None
            and metrics[symbol].get("session_date") != required_session_date
        ],
        "score": score,
        "label": _sentiment_label(score, thresholds),
        "windows": window_rows,
    }


def build_daily_sentiment(
    *,
    config: AppConfig,
    frames: dict[str, pd.DataFrame],
    quote_map: dict[str, Quote],
    sector_members: dict[str, list[str]],
    as_of_date: date,
    settings: dict[str, Any],
) -> dict[str, Any]:
    windows = sorted(
        {int(value) for value in settings.get("windows", [5, 10, 20, 30]) if int(value) > 1}
    )
    thresholds = settings.get("score_thresholds", {})
    metrics = {
        symbol: calculate_close_ma_metric(
            frame,
            symbol=symbol,
            name=quote_map[symbol].name if symbol in quote_map else symbol,
            as_of_date=as_of_date,
            windows=windows,
        )
        for symbol, frame in frames.items()
    }
    market_symbols = [
        normalize_cn_symbol(symbol)
        for symbol in config.settings.get("a_share", {}).get("market_etfs", [])
    ]
    all_effective_dates = [
        item["session_date"]
        for item in metrics.values()
        if not item.get("error") and item.get("session_date")
    ]
    market_effective_dates = [
        metrics[symbol]["session_date"]
        for symbol in market_symbols
        if symbol in metrics
        and not metrics[symbol].get("error")
        and metrics[symbol].get("session_date")
    ]
    effective_as_of = max(market_effective_dates or all_effective_dates, default=None)
    market_group = aggregate_sentiment_group(
        group_id="market_proxy",
        name="大盘指数ETF代理",
        scope="market",
        symbols=market_symbols,
        metrics=metrics,
        windows=windows,
        thresholds=thresholds,
        required_session_date=effective_as_of,
    )
    industry_groups = [
        aggregate_sentiment_group(
            group_id=sector.id,
            name=sector.name,
            scope="industry",
            symbols=sector_members.get(sector.id, []),
            metrics=metrics,
            windows=windows,
            thresholds=thresholds,
            required_session_date=effective_as_of,
        )
        for sector in config.sectors
        if sector.enabled
    ]
    holding_symbols = {normalize_cn_symbol(holding.symbol) for holding in config.holdings}
    sector_groups = [
        aggregate_sentiment_group(
            group_id=tag.id,
            name=tag.name,
            scope="tag_sector",
            symbols=list(tag.members),
            metrics=metrics,
            windows=windows,
            thresholds=thresholds,
            required_session_date=effective_as_of,
        )
        for tag in config.tags
        if tag.enabled
        and tag.sentiment_enabled
        and (
            not holding_symbols
            or holding_symbols.intersection(normalize_cn_symbol(symbol) for symbol in tag.members)
        )
    ]
    return {
        "enabled": True,
        "as_of_date": effective_as_of,
        "requested_cutoff": as_of_date.isoformat(),
        "windows": windows,
        "methodology": (
            "使用前复权收盘价及包含当日的MA5/10/20/30；收盘价高于/低于均线分别"
            "计入上方/下方，上穿/下破要求相对前一交易日发生方向切换"
        ),
        "score_methodology": (
            "各周期净广度=(均线上方数-均线下方数)/有效样本数，综合分为各周期净广度等权平均"
        ),
        "market": {
            "aggregate": market_group,
            "assets": [metrics[symbol] for symbol in market_symbols if symbol in metrics],
        },
        "industry_groups": industry_groups,
        "sector_groups": sector_groups,
        "metric_count": len(metrics),
    }
