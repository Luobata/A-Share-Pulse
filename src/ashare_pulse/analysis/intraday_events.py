from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from ashare_pulse.models import Quote

_EVENT_LABELS = {
    "daily_rise": "当日上涨",
    "rapid_rise": "快速拉升",
    "limit_up": "涨停",
    "limit_break": "炸板",
    "limit_reseal": "炸板后回封",
    "bullish_reversal": "向上反转",
    "bearish_reversal": "向下反转",
}

# Events in one group are comparable directional responses. The leader calculation
# never mixes a weak daily-rise crossing into a rapid-rise or limit-up comparison.
_COMPARABLE_EVENT_TYPES = {
    "daily_rise": {"daily_rise", "rapid_rise", "limit_up", "limit_reseal"},
    "rapid_rise": {"rapid_rise", "limit_up", "limit_reseal"},
    "limit_up": {"rapid_rise", "limit_up", "limit_reseal"},
    "limit_break": {"limit_break"},
    "limit_reseal": {"rapid_rise", "limit_up", "limit_reseal"},
    "bullish_reversal": {"bullish_reversal"},
    "bearish_reversal": {"bearish_reversal"},
}

_CORE_ACTION_TYPES = {"daily_rise", "rapid_rise", "limit_up", "limit_break", "limit_reseal"}

_TREND_REFERENCE_LABELS = {
    "sector_etf": "主题/行业ETF",
    "market_benchmark": "宽基指数代理",
}


def _trend_reference_type(relation_types: list[str]) -> str | None:
    relation_type_set = set(relation_types)
    # A symbol can be both a configured theme ETF and a broad benchmark. Prefer
    # the more specific theme relationship so it is not rendered twice.
    if relation_type_set & {"sector_etf", "manual_etf"}:
        return "sector_etf"
    if "market_benchmark" in relation_type_set:
        return "market_benchmark"
    return None


def _trend_lead_result(
    *,
    holding_symbol: str,
    holding_name: str,
    related_symbol: str,
    related_name: str,
    similar_curve: bool,
    matched_event: dict[str, Any] | None,
    lag_minutes: float | None,
) -> dict[str, Any]:
    if not similar_curve:
        return {
            "lead_order": "undetermined",
            "leader_symbol": None,
            "leader_name": None,
            "lead_minutes": None,
            "lead_basis": "trend_not_similar",
        }
    if matched_event is None or lag_minutes is None:
        return {
            "lead_order": "undetermined",
            "leader_symbol": None,
            "leader_name": None,
            "lead_minutes": None,
            "lead_basis": "no_comparable_event",
        }
    if lag_minutes < 0:
        return {
            "lead_order": "related_leads",
            "leader_symbol": related_symbol,
            "leader_name": related_name,
            "lead_minutes": abs(lag_minutes),
            "lead_basis": "comparable_event",
        }
    if lag_minutes > 0:
        return {
            "lead_order": "holding_leads",
            "leader_symbol": holding_symbol,
            "leader_name": holding_name,
            "lead_minutes": abs(lag_minutes),
            "lead_basis": "comparable_event",
        }
    return {
        "lead_order": "synchronous",
        "leader_symbol": None,
        "leader_name": None,
        "lead_minutes": 0.0,
        "lead_basis": "comparable_event",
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
    price: float | None = None,
    reference_price: float | None = None,
    evidence: str | None = None,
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
        "price": round(price, 4) if price is not None else None,
        "reference_price": round(reference_price, 4) if reference_price is not None else None,
        "evidence": evidence,
        "volume_ratio": round(volume_ratio, 4) if volume_ratio is not None else None,
        "volume_confirmed": volume_confirmed,
    }


def _retain_core_actions(
    events: list[dict[str, Any]],
    *,
    maximum: int,
) -> list[dict[str, Any]]:
    """Cap secondary reversal noise without dropping requested action-state events."""
    core = [item for item in events if item["event_type"] in _CORE_ACTION_TYPES]
    secondary = [item for item in events if item["event_type"] not in _CORE_ACTION_TYPES]
    selected = [*core, *secondary[: max(0, maximum - len(core))]]
    return sorted(selected, key=lambda item: (item["timestamp"], item["event_type"]))


def _detect_daily_rise(
    data: pd.DataFrame,
    quote: Quote | None,
    settings: dict[str, Any],
) -> list[dict[str, Any]]:
    if quote is None or quote.previous_close in {None, 0} or quote.change_pct is None:
        return []
    rise_settings = settings.get("daily_rise", {})
    threshold = float(rise_settings.get("minimum_change_pct", 0.0))
    if quote.change_pct <= threshold:
        return []
    reference = float(quote.previous_close)
    threshold_price = reference * (1 + threshold / 100)
    crossed = data[pd.to_numeric(data["price"], errors="coerce") > threshold_price + 1e-9]
    if crossed.empty:
        return []
    row = crossed.iloc[0]
    price = float(row["price"])
    return [
        _event(
            "daily_rise",
            row["timestamp"],
            move_pct=(price / reference - 1) * 100,
            window_minutes=0,
            price=price,
            reference_price=reference,
            evidence=f"收盘/快照涨幅为正，首次越过昨收 {reference:g}",
        )
    ]


def _detect_limit_events(
    data: pd.DataFrame,
    quote: Quote | None,
    settings: dict[str, Any],
) -> list[dict[str, Any]]:
    limit_settings = settings.get("limit_actions", {})
    if not bool(limit_settings.get("enabled", True)):
        return []
    if quote is None or quote.upper_limit in {None, 0}:
        return []
    upper_limit = float(quote.upper_limit)
    tolerance = float(limit_settings.get("price_tolerance", 0.005))
    events: list[dict[str, Any]] = []
    has_hit_limit = False
    was_at_limit = False
    broke_after_hit = False

    for row in data.itertuples(index=False):
        price = float(row.price)
        at_limit = price >= upper_limit - tolerance
        if at_limit and not was_at_limit:
            event_type = "limit_reseal" if has_hit_limit and broke_after_hit else "limit_up"
            events.append(
                _event(
                    event_type,
                    row.timestamp,
                    move_pct=(price / upper_limit - 1) * 100,
                    window_minutes=0,
                    price=price,
                    reference_price=upper_limit,
                    evidence=f"一分钟价格达到当日涨停价 {upper_limit:g}",
                )
            )
            has_hit_limit = True
            broke_after_hit = False
        elif not at_limit and was_at_limit and has_hit_limit:
            events.append(
                _event(
                    "limit_break",
                    row.timestamp,
                    move_pct=(price / upper_limit - 1) * 100,
                    window_minutes=0,
                    price=price,
                    reference_price=upper_limit,
                    evidence=f"触及涨停后一分钟价格离开涨停价 {upper_limit:g}",
                )
            )
            broke_after_hit = True
        was_at_limit = at_limit
    return events


def detect_intraday_events(
    frame: pd.DataFrame,
    *,
    asset_type: str,
    settings: dict[str, Any],
    quote: Quote | None = None,
) -> list[dict[str, Any]]:
    if frame.empty:
        return []
    data = frame.sort_values("timestamp").reset_index(drop=True)
    rapid = settings.get("rapid_rise", {})
    reversal = settings.get("reversal", {})
    cooldown = int(settings.get("cooldown_minutes", 15))
    max_events = int(settings.get("max_events_per_asset", 16))
    events = [
        *_detect_daily_rise(data, quote, settings),
        *_detect_limit_events(data, quote, settings),
    ]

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
                price=end_price,
                reference_price=start_price,
                evidence=f"连续 {window} 分钟上涨达到阈值",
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
                end_price = float(data.iloc[end]["price"])
                move_pct = (end_price / pivot_price - 1) * 100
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
                            price=end_price,
                            reference_price=pivot_price,
                            evidence=f"此前 {prior_minutes} 分钟偏离后发生反向确认",
                        )
                    )
                    last_by_type[event_type] = timestamp
                break

    events.sort(key=lambda item: (item["timestamp"], item["event_type"]))
    return _retain_core_actions(events, maximum=max_events)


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


def _asset_action_summary(
    quote: Quote,
    events: list[dict[str, Any]],
    settings: dict[str, Any],
) -> dict[str, Any]:
    event_types = [item["event_type"] for item in events]
    tolerance = float(settings.get("limit_actions", {}).get("price_tolerance", 0.005))
    touched_limit = bool(
        quote.upper_limit is not None
        and quote.high is not None
        and quote.high >= quote.upper_limit - tolerance
    )
    at_limit = bool(
        quote.upper_limit is not None
        and quote.price is not None
        and quote.price >= quote.upper_limit - tolerance
    )
    if "limit_reseal" in event_types and at_limit:
        limit_status = "炸板后回封"
    elif touched_limit and not at_limit:
        limit_status = "炸板"
    elif at_limit:
        limit_status = "涨停"
    elif touched_limit:
        limit_status = "触及涨停"
    else:
        limit_status = "未触板"
    return {
        "symbol": quote.symbol,
        "name": quote.name,
        "daily_rise": quote.change_pct is not None and quote.change_pct > 0,
        "change_pct": quote.change_pct,
        "rapid_rise_count": event_types.count("rapid_rise"),
        "touched_limit_up": touched_limit,
        "at_limit_up": at_limit,
        "limit_break_count": event_types.count("limit_break"),
        "limit_reseal_count": event_types.count("limit_reseal"),
        "limit_status": limit_status,
        "upper_limit": quote.upper_limit,
        "event_count": len(events),
    }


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
            quote=quote_map.get(symbol),
        )
        for symbol, frame in curves.items()
    }
    similarity = settings.get("similarity", {})
    similarity_window = int(similarity.get("window_minutes", 15))
    minimum_points = int(similarity.get("minimum_points", 8))
    minimum_correlation = float(similarity.get("minimum_correlation", 0.75))
    lead_lag_window = int(similarity.get("lead_lag_window_minutes", 30))
    max_holding_events = int(settings.get("max_events_per_holding", 8))
    holding_rows: list[dict[str, Any]] = []

    for symbol in holding_symbols:
        if symbol not in curves:
            continue
        relationships = relationship_catalog.get(symbol, [])
        holding_events = _retain_core_actions(event_map.get(symbol, []), maximum=max_holding_events)
        for event in holding_events:
            event_time = datetime.fromisoformat(event["timestamp"])
            responses: list[dict[str, Any]] = []
            trend_comparisons: list[dict[str, Any]] = []
            holding_name = quote_map.get(symbol).name if symbol in quote_map else symbol
            timed_candidates = [
                {
                    "symbol": symbol,
                    "name": holding_name,
                    "timestamp": event["timestamp"],
                    "event_type": event["event_type"],
                    "event_label": event["label"],
                    "relation_types": ["holding"],
                }
            ]
            comparable_types = _COMPARABLE_EVENT_TYPES.get(
                event["event_type"], {event["event_type"]}
            )
            for relationship in relationships:
                related_symbol = relationship["symbol"]
                relation_types = relationship.get("relation_types", [])
                reference_type = _trend_reference_type(relation_types)
                related_name = relationship.get("name") or related_symbol
                related_curve = curves.get(related_symbol)
                if related_curve is None:
                    if reference_type is not None:
                        trend_comparisons.append(
                            {
                                "reference_type": reference_type,
                                "reference_label": _TREND_REFERENCE_LABELS[reference_type],
                                "symbol": related_symbol,
                                "name": related_name,
                                "relation_types": relation_types,
                                "tag_ids": relationship.get("tag_ids", []),
                                "sources": relationship.get("sources", []),
                                "correlation": None,
                                "trend_state": "unavailable",
                                "trend_similar": None,
                                "matching_event": None,
                                "matching_kind": None,
                                "lag_minutes": None,
                                "lead_order": "undetermined",
                                "leader_symbol": None,
                                "leader_name": None,
                                "lead_minutes": None,
                                "lead_basis": "minute_curve_unavailable",
                            }
                        )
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
                    if item["event_type"] in comparable_types
                    and abs(_minutes_between(datetime.fromisoformat(item["timestamp"]), event_time))
                    <= lead_lag_window
                ]
                # Prefer the same action threshold when it exists. A nearby rapid rise is
                # still a useful response to a limit-up, but it must not hide a true
                # limit-up response that occurred inside the same comparison window.
                matched = min(
                    candidates,
                    key=lambda item: (
                        item["event_type"] != event["event_type"],
                        abs(
                            _minutes_between(datetime.fromisoformat(item["timestamp"]), event_time)
                        ),
                    ),
                    default=None,
                )
                similar_curve = correlation is not None and correlation >= minimum_correlation
                lag_minutes = (
                    _minutes_between(datetime.fromisoformat(matched["timestamp"]), event_time)
                    if matched
                    else None
                )
                matching_kind = (
                    "exact"
                    if matched and matched["event_type"] == event["event_type"]
                    else "similar"
                    if matched
                    else None
                )
                if reference_type is not None:
                    trend_state = (
                        "insufficient_data"
                        if correlation is None
                        else "similar"
                        if similar_curve
                        else "not_similar"
                    )
                    lead_result = _trend_lead_result(
                        holding_symbol=symbol,
                        holding_name=holding_name,
                        related_symbol=related_symbol,
                        related_name=related_name,
                        similar_curve=similar_curve,
                        matched_event=matched,
                        lag_minutes=lag_minutes,
                    )
                    if correlation is None:
                        lead_result["lead_basis"] = "insufficient_aligned_points"
                    trend_comparisons.append(
                        {
                            "reference_type": reference_type,
                            "reference_label": _TREND_REFERENCE_LABELS[reference_type],
                            "symbol": related_symbol,
                            "name": related_name,
                            "relation_types": relation_types,
                            "tag_ids": relationship.get("tag_ids", []),
                            "sources": relationship.get("sources", []),
                            "correlation": correlation,
                            "trend_state": trend_state,
                            "trend_similar": (similar_curve if correlation is not None else None),
                            "matching_event": matched,
                            "matching_kind": matching_kind,
                            "lag_minutes": lag_minutes,
                            **lead_result,
                        }
                    )
                if matched is None and not similar_curve:
                    continue
                response = {
                    "symbol": related_symbol,
                    "name": related_name,
                    "relation_types": relation_types,
                    "tag_ids": relationship.get("tag_ids", []),
                    "sources": relationship.get("sources", []),
                    "correlation": correlation,
                    "similar_curve": similar_curve,
                    "matching_event": matched,
                    "matching_kind": matching_kind,
                    "lag_minutes": lag_minutes,
                }
                responses.append(response)
                if matched:
                    timed_candidates.append(
                        {
                            "symbol": related_symbol,
                            "name": response["name"],
                            "timestamp": matched["timestamp"],
                            "event_type": matched["event_type"],
                            "event_label": matched["label"],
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
                    "name": holding_name,
                    "event": event,
                    "leader": leader,
                    "leaders": leaders,
                    "joint_leader": len(leaders) > 1,
                    "holding_is_leader": any(item["symbol"] == symbol for item in leaders),
                    "leader_lead_minutes": max(0.0, leader_lead_minutes),
                    "matching_event_count": sum(
                        item.get("matching_event") is not None for item in responses
                    ),
                    "similar_curve_count": sum(item["similar_curve"] for item in responses),
                    "responses": responses,
                    "trend_comparisons": trend_comparisons,
                }
            )

    asset_actions = {
        symbol: _asset_action_summary(quote, event_map.get(symbol, []), settings)
        for symbol, quote in quote_map.items()
    }
    return {
        "enabled": True,
        "definitions": {
            "daily_rise": "收盘或当前快照涨幅为正，事件时间取一分钟价格首次越过昨收",
            "rapid_rise": (
                f"{int(settings.get('rapid_rise', {}).get('window_minutes', 5))}分钟涨幅达到"
                f"股票{float(settings.get('rapid_rise', {}).get('stock_threshold_pct', 1.5)):g}%/"
                f"ETF{float(settings.get('rapid_rise', {}).get('etf_threshold_pct', 0.8)):g}%，"
                f"默认忽略{settings.get('rapid_rise', {}).get('ignore_before', '09:45')}前"
            ),
            "limit_actions": (
                "使用行情快照返回的当日涨停价；首次达到为涨停，离开为炸板，炸板后再次达到为回封"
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
                f"事件前后{similarity_window}分钟的一分钟收益相关系数不低于"
                f"{minimum_correlation:g}，同类响应窗口前后{lead_lag_window}分钟"
            ),
            "etf_index_trend": (
                "主题/行业ETF与宽基指数代理分别比较；同趋势复用分钟收益相关阈值，"
                "仅同趋势且存在可比动作时判断个股、ETF或指数谁先达到阈值"
            ),
        },
        "curve_count": len(curves),
        "asset_event_counts": {symbol: len(events) for symbol, events in event_map.items()},
        "asset_actions": asset_actions,
        "holding_actions": [
            asset_actions[symbol] for symbol in holding_symbols if symbol in asset_actions
        ],
        "holding_events": holding_rows,
    }
