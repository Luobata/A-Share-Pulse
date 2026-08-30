from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from ashare_pulse.models import Quote

_EVENT_LABELS = {
    "rapid_rise": "快速拉升",
    "bullish_reversal": "向上反转",
    "bearish_reversal": "向下反转",
}


def _minutes_between(later: pd.Timestamp | datetime, earlier: pd.Timestamp | datetime) -> float:
    return (pd.Timestamp(later) - pd.Timestamp(earlier)).total_seconds() / 60


def _is_contiguous(frame: pd.DataFrame, start: int, end: int, expected_minutes: int) -> bool:
    elapsed = _minutes_between(frame.iloc[end]["timestamp"], frame.iloc[start]["timestamp"])
    return expected_minutes - 1 <= elapsed <= expected_minutes + 1


def _event(
    event_type: str,
    timestamp: pd.Timestamp | datetime,
    *,
    move_pct: float,
    window_minutes: int,
    volume_ratio: float | None = None,
    volume_confirmed: bool | None = None,
) -> dict[str, Any]:
    parsed = pd.Timestamp(timestamp).to_pydatetime()
    return {
        "event_id": f"{event_type}@{parsed.strftime('%Y%m%dT%H%M')}",
        "event_type": event_type,
        "label": _EVENT_LABELS[event_type],
        "timestamp": parsed.isoformat(),
        "move_pct": round(move_pct, 4),
        "window_minutes": window_minutes,
        "volume_ratio": round(volume_ratio, 4) if volume_ratio is not None else None,
        "volume_confirmed": volume_confirmed,
    }


def detect_intraday_events(
    frame: pd.DataFrame,
    *,
    asset_type: str,
    settings: dict[str, Any],
) -> list[dict[str, Any]]:
    if frame.empty or len(frame) < 8:
        return []
    data = frame.sort_values("timestamp").reset_index(drop=True)
    rapid = settings.get("rapid_rise", {})
    reversal = settings.get("reversal", {})
    cooldown = int(settings.get("cooldown_minutes", 15))
    max_events = int(settings.get("max_events_per_asset", 8))
    events: list[dict[str, Any]] = []

    window = int(rapid.get("window_minutes", 5))
    threshold = float(
        rapid.get("etf_threshold_pct", 0.8)
        if asset_type == "etf"
        else rapid.get("stock_threshold_pct", 1.5)
    )
    baseline_minutes = int(rapid.get("volume_baseline_minutes", 20))
    volume_threshold = float(rapid.get("volume_confirmation_ratio", 1.5))
    ignore_before = str(rapid.get("ignore_before", "09:45"))
    last_rapid: pd.Timestamp | None = None
    for end in range(window, len(data)):
        start = end - window
        if not _is_contiguous(data, start, end, window):
            continue
        start_price = float(data.iloc[start]["price"])
        end_price = float(data.iloc[end]["price"])
        if start_price <= 0:
            continue
        move_pct = (end_price / start_price - 1) * 100
        timestamp = pd.Timestamp(data.iloc[end]["timestamp"])
        if timestamp.strftime("%H:%M") < ignore_before:
            continue
        if move_pct < threshold or (
            last_rapid is not None and _minutes_between(timestamp, last_rapid) < cooldown
        ):
            continue
        baseline_start = max(0, start - baseline_minutes)
        baseline = data.iloc[baseline_start:start]["volume"]
        current_volume = float(data.iloc[start + 1 : end + 1]["volume"].sum())
        volume_ratio = None
        if len(baseline) >= min(10, baseline_minutes) and float(baseline.mean()) > 0:
            expected = float(baseline.mean()) * window
            volume_ratio = current_volume / expected
        events.append(
            _event(
                "rapid_rise",
                timestamp,
                move_pct=move_pct,
                window_minutes=window,
                volume_ratio=volume_ratio,
                volume_confirmed=(
                    volume_ratio >= volume_threshold if volume_ratio is not None else None
                ),
            )
        )
        last_rapid = timestamp

    prior_minutes = int(reversal.get("prior_window_minutes", 15))
    confirm_minutes = int(reversal.get("confirmation_minutes", 10))
    prior_move = float(reversal.get("prior_move_pct", 1.5))
    confirm_move = float(reversal.get("confirmation_move_pct", 1.2))
    last_by_type: dict[str, pd.Timestamp] = {}
    for pivot in range(prior_minutes, max(prior_minutes, len(data) - 1)):
        prior_start = pivot - prior_minutes
        if not _is_contiguous(data, prior_start, pivot, prior_minutes):
            continue
        pivot_price = float(data.iloc[pivot]["price"])
        prior_prices = pd.to_numeric(data.iloc[prior_start:pivot]["price"], errors="coerce")
        if prior_prices.empty or pivot_price <= 0:
            continue
        candidates = [
            (
                "bullish_reversal",
                (pivot_price / float(prior_prices.max()) - 1) * 100 <= -prior_move,
                1,
            ),
            (
                "bearish_reversal",
                (pivot_price / float(prior_prices.min()) - 1) * 100 >= prior_move,
                -1,
            ),
        ]
        for event_type, prior_condition, direction in candidates:
            if not prior_condition:
                continue
            end_limit = min(len(data) - 1, pivot + confirm_minutes)
            for end in range(pivot + 1, end_limit + 1):
                elapsed = _minutes_between(
                    data.iloc[end]["timestamp"], data.iloc[pivot]["timestamp"]
                )
                if elapsed > confirm_minutes + 1:
                    break
                move_pct = (float(data.iloc[end]["price"]) / pivot_price - 1) * 100
                if direction * move_pct < confirm_move:
                    continue
                timestamp = pd.Timestamp(data.iloc[end]["timestamp"])
                last = last_by_type.get(event_type)
                if last is None or _minutes_between(timestamp, last) >= cooldown:
                    events.append(
                        _event(
                            event_type,
                            timestamp,
                            move_pct=move_pct,
                            window_minutes=int(round(elapsed)),
                        )
                    )
                    last_by_type[event_type] = timestamp
                break

    events.sort(key=lambda item: item["timestamp"])
    return events[:max_events]


def curve_similarity(
    left: pd.DataFrame,
    right: pd.DataFrame,
    *,
    center: datetime,
    window_minutes: int,
    minimum_points: int,
) -> float | None:
    start = center - timedelta(minutes=window_minutes)
    end = center + timedelta(minutes=window_minutes)
    left_slice = left[
        (pd.to_datetime(left["timestamp"]) >= start) & (pd.to_datetime(left["timestamp"]) <= end)
    ][["timestamp", "price"]].rename(columns={"price": "left"})
    right_slice = right[
        (pd.to_datetime(right["timestamp"]) >= start) & (pd.to_datetime(right["timestamp"]) <= end)
    ][["timestamp", "price"]].rename(columns={"price": "right"})
    merged = left_slice.merge(right_slice, on="timestamp", how="inner")
    if len(merged) < minimum_points:
        return None
    returns = merged[["left", "right"]].pct_change().dropna()
    if len(returns) < minimum_points - 1:
        return None
    correlation = returns["left"].corr(returns["right"])
    return round(float(correlation), 4) if pd.notna(correlation) else None


def analyze_intraday_relationships(
    *,
    holding_symbols: list[str],
    relationship_catalog: dict[str, list[dict[str, Any]]],
    curves: dict[str, pd.DataFrame],
    quote_map: dict[str, Quote],
    settings: dict[str, Any],
) -> dict[str, Any]:
    event_map = {
        symbol: detect_intraday_events(
            frame,
            asset_type=quote_map[symbol].asset_type if symbol in quote_map else "stock",
            settings=settings,
        )
        for symbol, frame in curves.items()
    }
    similarity = settings.get("similarity", {})
    similarity_window = int(similarity.get("window_minutes", 15))
    minimum_points = int(similarity.get("minimum_points", 8))
    minimum_correlation = float(similarity.get("minimum_correlation", 0.75))
    lead_lag_window = int(similarity.get("lead_lag_window_minutes", 15))
    max_holding_events = int(settings.get("max_events_per_holding", 4))
    holding_rows: list[dict[str, Any]] = []

    for symbol in holding_symbols:
        if symbol not in curves:
            continue
        relationships = relationship_catalog.get(symbol, [])
        for event in event_map.get(symbol, [])[:max_holding_events]:
            event_time = datetime.fromisoformat(event["timestamp"])
            responses: list[dict[str, Any]] = []
            timed_candidates = [
                {
                    "symbol": symbol,
                    "name": quote_map.get(symbol).name if symbol in quote_map else symbol,
                    "timestamp": event["timestamp"],
                    "relation_types": ["holding"],
                }
            ]
            for relationship in relationships:
                related_symbol = relationship["symbol"]
                related_curve = curves.get(related_symbol)
                if related_curve is None:
                    continue
                correlation = curve_similarity(
                    curves[symbol],
                    related_curve,
                    center=event_time,
                    window_minutes=similarity_window,
                    minimum_points=minimum_points,
                )
                candidates = [
                    item
                    for item in event_map.get(related_symbol, [])
                    if item["event_type"] == event["event_type"]
                    and abs(_minutes_between(datetime.fromisoformat(item["timestamp"]), event_time))
                    <= lead_lag_window
                ]
                matched = min(
                    candidates,
                    key=lambda item: abs(
                        _minutes_between(datetime.fromisoformat(item["timestamp"]), event_time)
                    ),
                    default=None,
                )
                similar_curve = correlation is not None and correlation >= minimum_correlation
                if matched is None and not similar_curve:
                    continue
                lag_minutes = (
                    _minutes_between(datetime.fromisoformat(matched["timestamp"]), event_time)
                    if matched
                    else None
                )
                response = {
                    "symbol": related_symbol,
                    "name": relationship.get("name") or related_symbol,
                    "relation_types": relationship.get("relation_types", []),
                    "sources": relationship.get("sources", []),
                    "correlation": correlation,
                    "similar_curve": similar_curve,
                    "matching_event": matched,
                    "lag_minutes": lag_minutes,
                }
                responses.append(response)
                if matched:
                    timed_candidates.append(
                        {
                            "symbol": related_symbol,
                            "name": response["name"],
                            "timestamp": matched["timestamp"],
                            "relation_types": response["relation_types"],
                        }
                    )
            leader_time = min(item["timestamp"] for item in timed_candidates)
            leaders = [item for item in timed_candidates if item["timestamp"] == leader_time]
            leader = leaders[0]
            leader_lead_minutes = _minutes_between(
                event_time, datetime.fromisoformat(leader["timestamp"])
            )
            holding_rows.append(
                {
                    "symbol": symbol,
                    "name": quote_map.get(symbol).name if symbol in quote_map else symbol,
                    "event": event,
                    "leader": leader,
                    "leaders": leaders,
                    "joint_leader": len(leaders) > 1,
                    "holding_is_leader": leader["symbol"] == symbol,
                    "leader_lead_minutes": max(0.0, leader_lead_minutes),
                    "matching_event_count": sum(
                        item.get("matching_event") is not None for item in responses
                    ),
                    "similar_curve_count": sum(item["similar_curve"] for item in responses),
                    "responses": responses,
                }
            )

    return {
        "enabled": True,
        "definitions": {
            "rapid_rise": (
                f"{int(settings.get('rapid_rise', {}).get('window_minutes', 5))}分钟涨幅达到"
                f"股票{float(settings.get('rapid_rise', {}).get('stock_threshold_pct', 1.5)):g}%/"
                f"ETF{float(settings.get('rapid_rise', {}).get('etf_threshold_pct', 0.8)):g}%，"
                f"默认忽略{settings.get('rapid_rise', {}).get('ignore_before', '09:45')}前"
            ),
            "reversal": (
                f"候选拐点相对此前"
                f"{int(settings.get('reversal', {}).get('prior_window_minutes', 15))}分钟"
                f"区间高点/低点偏离达到"
                f"{float(settings.get('reversal', {}).get('prior_move_pct', 1.5)):g}%，"
                f"随后确认反向波动达到"
                f"{float(settings.get('reversal', {}).get('confirmation_move_pct', 1.2)):g}%"
            ),
            "similarity": (
                f"事件前后{similarity_window}分钟的一分钟收益相关系数不低于{minimum_correlation:g}"
            ),
        },
        "curve_count": len(curves),
        "asset_event_counts": {symbol: len(events) for symbol, events in event_map.items()},
        "holding_events": holding_rows,
    }
