from __future__ import annotations

from datetime import date
from statistics import median
from typing import Any

import pandas as pd

from ashare_pulse.config import AppConfig
from ashare_pulse.models import Quote
from ashare_pulse.providers.tencent import normalize_cn_symbol


def _median(values: list[float | None]) -> float | None:
    filtered = [value for value in values if value is not None]
    return median(filtered) if filtered else None


def calculate_daily_metric(
    frame: pd.DataFrame,
    *,
    symbol: str,
    name: str,
    session_date: date,
) -> dict[str, Any]:
    required = {"日期", "收盘", "最高", "最低", "成交量"}
    if not required.issubset(frame.columns):
        return {"symbol": symbol, "name": name, "error": "日线字段不完整"}
    data = frame[list(required)].copy()
    data["日期"] = pd.to_datetime(data["日期"], errors="coerce")
    for column in required - {"日期"}:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.dropna(subset=["日期", "收盘"]).sort_values("日期")
    data = data[data["日期"].dt.date <= session_date].reset_index(drop=True)
    if data.empty:
        return {"symbol": symbol, "name": name, "error": "指定日期前无日线"}

    closes = data["收盘"]
    latest_close = float(closes.iloc[-1])

    def return_for(intervals: int) -> float | None:
        if len(closes) <= intervals or float(closes.iloc[-intervals - 1]) == 0:
            return None
        return (latest_close / float(closes.iloc[-intervals - 1]) - 1) * 100

    prior_volume = data["成交量"].iloc[-21:-1]
    volume_ratio_20 = (
        float(data["成交量"].iloc[-1]) / float(prior_volume.mean())
        if len(prior_volume) == 20 and float(prior_volume.mean()) > 0
        else None
    )
    recent_20 = data.tail(20)
    high_20 = float(recent_20["最高"].max()) if len(recent_20) >= 15 else None
    low_20 = float(recent_20["最低"].min()) if len(recent_20) >= 15 else None
    ma5 = float(closes.tail(5).mean()) if len(closes) >= 5 else None
    ma10 = float(closes.tail(10).mean()) if len(closes) >= 10 else None
    ma20 = float(closes.tail(20).mean()) if len(closes) >= 20 else None
    if None not in {ma5, ma10, ma20} and latest_close > ma5 > ma10 > ma20:
        trend = "多头排列"
    elif None not in {ma5, ma10, ma20} and latest_close < ma5 < ma10 < ma20:
        trend = "空头排列"
    else:
        trend = "震荡/交叉"
    return {
        "symbol": symbol,
        "name": name,
        "session_date": data.iloc[-1]["日期"].date().isoformat(),
        "close": latest_close,
        "return_5d_pct": return_for(5),
        "return_20d_pct": return_for(20),
        "volume_ratio_20d": volume_ratio_20,
        "high_20d": high_20,
        "low_20d": low_20,
        "distance_to_20d_high_pct": (
            (latest_close / high_20 - 1) * 100 if high_20 not in {None, 0} else None
        ),
        "ma5": ma5,
        "ma10": ma10,
        "ma20": ma20,
        "trend": trend,
        "sessions": len(data),
    }


def build_weekly_daily_review(
    *,
    config: AppConfig,
    frames: dict[str, pd.DataFrame],
    quote_map: dict[str, Quote],
    relationship_catalog: dict[str, list[dict[str, Any]]],
    sector_members: dict[str, list[str]],
    session_date: date,
) -> dict[str, Any]:
    metrics: dict[str, dict[str, Any]] = {}
    for symbol, frame in frames.items():
        name = quote_map[symbol].name if symbol in quote_map else symbol
        metrics[symbol] = calculate_daily_metric(
            frame,
            symbol=symbol,
            name=name,
            session_date=session_date,
        )

    sector_rows: list[dict[str, Any]] = []
    sector_metric_map: dict[str, dict[str, Any]] = {}
    for sector in config.sectors:
        if not sector.enabled:
            continue
        members = [
            metrics[symbol]
            for symbol in sector_members.get(sector.id, [])
            if symbol in metrics and not metrics[symbol].get("error")
        ]
        etf_symbols = [normalize_cn_symbol(item) for item in sector.etfs]
        etfs = [
            metrics[symbol]
            for symbol in etf_symbols
            if symbol in metrics and not metrics[symbol].get("error")
        ]
        row = {
            "id": sector.id,
            "name": sector.name,
            "member_count": len(members),
            "median_return_5d_pct": _median([item.get("return_5d_pct") for item in members]),
            "median_return_20d_pct": _median([item.get("return_20d_pct") for item in members]),
            "median_volume_ratio_20d": _median([item.get("volume_ratio_20d") for item in members]),
            "etf_median_return_5d_pct": _median([item.get("return_5d_pct") for item in etfs]),
        }
        sector_rows.append(row)
        sector_metric_map[sector.id] = row

    holding_rows: list[dict[str, Any]] = []
    for holding in config.holdings:
        symbol = normalize_cn_symbol(holding.symbol)
        metric = metrics.get(symbol)
        if metric is None or metric.get("error"):
            holding_rows.append(
                {
                    "symbol": symbol,
                    "name": holding.name or symbol,
                    "error": metric.get("error") if metric else "日线缺失",
                }
            )
            continue
        sector_5d = _median(
            [
                sector_metric_map[sector_id].get("median_return_5d_pct")
                for sector_id in holding.sectors
                if sector_id in sector_metric_map
            ]
        )
        related_symbols = [
            item["symbol"]
            for item in relationship_catalog.get(symbol, [])
            if any(
                relation_type not in {"sector_peer", "market_benchmark"}
                for relation_type in item.get("relation_types", [])
            )
        ]
        related_5d = _median(
            [
                metrics[item].get("return_5d_pct")
                for item in related_symbols
                if item in metrics and not metrics[item].get("error")
            ]
        )
        holding_rows.append(
            {
                **metric,
                "sector_return_5d_pct": sector_5d,
                "relative_to_sector_5d_pct": (
                    metric["return_5d_pct"] - sector_5d
                    if metric.get("return_5d_pct") is not None and sector_5d is not None
                    else None
                ),
                "related_asset_return_5d_pct": related_5d,
                "relative_to_related_5d_pct": (
                    metric["return_5d_pct"] - related_5d
                    if metric.get("return_5d_pct") is not None and related_5d is not None
                    else None
                ),
            }
        )

    valid_holdings = [item for item in holding_rows if not item.get("error")]
    return {
        "enabled": True,
        "session_date": session_date.isoformat(),
        "methodology": (
            "使用前复权日线；5日收益为本周五收盘相对5个交易日前收盘，"
            "20日量比为当日成交量/此前20日均量。"
        ),
        "summary": {
            "holding_count": len(holding_rows),
            "median_return_5d_pct": _median([item.get("return_5d_pct") for item in valid_holdings]),
            "median_return_20d_pct": _median(
                [item.get("return_20d_pct") for item in valid_holdings]
            ),
            "above_ma20_count": sum(
                item.get("ma20") is not None and item.get("close", 0) > item["ma20"]
                for item in valid_holdings
            ),
            "expanded_volume_count": sum(
                item.get("volume_ratio_20d") is not None and item["volume_ratio_20d"] >= 1.2
                for item in valid_holdings
            ),
        },
        "holdings": holding_rows,
        "sectors": sector_rows,
    }
