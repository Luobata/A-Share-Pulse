from __future__ import annotations

from datetime import date
from math import atan, isfinite, pi, sqrt
from statistics import mean
from typing import Any

import pandas as pd

from ashare_pulse.config import AppConfig
from ashare_pulse.models import Quote
from ashare_pulse.providers.tencent import normalize_cn_symbol

SCORE_MODEL = "ma_distance_volatility_v2"
DEFAULT_VOLATILITY_WINDOW = 20
DEFAULT_VOLATILITY_FLOOR_PCT = 0.5


def continuous_emotion_score(normalized_distance: float) -> float:
    """Monotonic 1..100 mapping with a neutral value of exactly 50."""
    if not isfinite(normalized_distance):
        raise ValueError("标准化均线偏离必须为有限数值")
    unit = 2 / pi * atan(normalized_distance)
    return round(50 + (50 if normalized_distance >= 0 else 49) * unit, 4)


def _validate_score_settings(volatility_window: int, volatility_floor_pct: float) -> None:
    if volatility_window < 2:
        raise ValueError("情绪波动窗口必须至少为2个交易日")
    if not isfinite(volatility_floor_pct) or volatility_floor_pct <= 0:
        raise ValueError("情绪波动率下限必须为正的有限百分比")


def _rolling_volatility(data: pd.DataFrame, window: int) -> pd.Series:
    # The observation-day move does not change its own normalization baseline.
    return data["收盘"].pct_change(fill_method=None).shift(1).rolling(window).std(ddof=0)


def _round_without_negative_zero(value: float, digits: int = 4) -> float:
    rounded = round(value, digits)
    return 0.0 if rounded == 0 else rounded


def _prepare_close_data(
    frame: pd.DataFrame,
    *,
    as_of_date: date,
) -> tuple[pd.DataFrame, str | None]:
    if not {"日期", "收盘"}.issubset(frame.columns):
        return pd.DataFrame(), "日线字段不完整"
    data = frame[["日期", "收盘"]].copy()
    data["日期"] = pd.to_datetime(data["日期"], errors="coerce")
    data["收盘"] = pd.to_numeric(data["收盘"], errors="coerce")
    # Keep missing/invalid price rows so rolling windows cannot bridge an unknown bar.
    data["收盘"] = data["收盘"].where(data["收盘"].map(lambda x: isfinite(x) and x > 0))
    data = data.dropna(subset=["日期"]).sort_values("日期")
    data = data.drop_duplicates(subset=["日期"], keep="last")
    data = data[data["日期"].dt.date <= as_of_date].reset_index(drop=True)
    if data.empty:
        return data, "指定日期前无日线"
    return data, None


def _metric_at_index(
    data: pd.DataFrame,
    *,
    index: int,
    symbol: str,
    name: str,
    windows: list[int],
    rolling_means: dict[int, pd.Series],
    rolling_volatility: pd.Series,
    volatility_window: int,
    volatility_floor_pct: float,
) -> dict[str, Any]:
    closes = data["收盘"].astype(float)
    latest_close = float(closes.iloc[index])
    session_date = data.iloc[index]["日期"].date().isoformat()
    if not isfinite(latest_close) or latest_close <= 0:
        return {
            "symbol": symbol,
            "name": name,
            "session_date": session_date,
            "error": "当日收盘缺失、非正或非有限值",
        }
    raw_volatility = float(rolling_volatility.iloc[index])
    volatility = raw_volatility if isfinite(raw_volatility) and raw_volatility >= 0 else None
    effective_volatility = (
        max(volatility, volatility_floor_pct / 100) if volatility is not None else None
    )
    window_rows: dict[str, dict[str, Any]] = {}
    for window in windows:
        rolling = rolling_means[window]
        current_ma = rolling.iloc[index]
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
        if index > 0 and pd.notna(rolling.iloc[index - 1]):
            previous_close = float(closes.iloc[index - 1])
            previous_ma = float(rolling.iloc[index - 1])
            crossed_above = position == "above" and previous_close <= previous_ma + 1e-9
            crossed_below = position == "below" and previous_close >= previous_ma - 1e-9
        window_rows[str(window)] = {
            "valid": True,
            "ma": round(current_ma_value, 6),
            "position": position,
            "crossed_above": crossed_above,
            "crossed_below": crossed_below,
        }
        distance = latest_close / current_ma_value - 1 if position != "equal" else 0.0
        scale = effective_volatility * sqrt(window) if effective_volatility is not None else None
        normalized_distance = distance / scale if scale is not None else None
        window_rows[str(window)].update(
            {
                "distance_pct": _round_without_negative_zero(distance * 100, 6),
                "normalization_scale_pct": round(scale * 100, 6) if scale is not None else None,
                "normalized_distance": (
                    _round_without_negative_zero(normalized_distance, 6)
                    if normalized_distance is not None
                    else None
                ),
                "emotion_score": (
                    continuous_emotion_score(normalized_distance)
                    if normalized_distance is not None
                    else None
                ),
            }
        )

    return {
        "symbol": symbol,
        "name": name,
        "session_date": session_date,
        "close": latest_close,
        "sessions": index + 1,
        "windows": window_rows,
        "score_model": SCORE_MODEL,
        "volatility_window": volatility_window,
        "volatility_pct": round(volatility * 100, 6) if volatility is not None else None,
        "effective_volatility_pct": (
            round(effective_volatility * 100, 6) if effective_volatility is not None else None
        ),
        "volatility_floor_pct": volatility_floor_pct,
        "volatility_as_of": data.iloc[index - 1]["日期"].date().isoformat() if index else None,
    }


def calculate_close_ma_metric(
    frame: pd.DataFrame,
    *,
    symbol: str,
    name: str,
    as_of_date: date,
    windows: list[int],
    volatility_window: int = DEFAULT_VOLATILITY_WINDOW,
    volatility_floor_pct: float = DEFAULT_VOLATILITY_FLOOR_PCT,
) -> dict[str, Any]:
    _validate_score_settings(volatility_window, volatility_floor_pct)
    data, error = _prepare_close_data(frame, as_of_date=as_of_date)
    if error:
        return {"symbol": symbol, "name": name, "error": error}
    closes = data["收盘"].astype(float)
    rolling_means = {window: closes.rolling(window).mean() for window in windows}
    return _metric_at_index(
        data,
        index=len(data) - 1,
        symbol=symbol,
        name=name,
        windows=windows,
        rolling_means=rolling_means,
        rolling_volatility=_rolling_volatility(data, volatility_window),
        volatility_window=volatility_window,
        volatility_floor_pct=volatility_floor_pct,
    )


def calculate_close_ma_history(
    frame: pd.DataFrame,
    *,
    symbol: str,
    name: str,
    as_of_date: date,
    session_dates: list[str],
    windows: list[int],
    volatility_window: int = DEFAULT_VOLATILITY_WINDOW,
    volatility_floor_pct: float = DEFAULT_VOLATILITY_FLOOR_PCT,
) -> dict[str, dict[str, Any]]:
    """Calculate exact-session metrics in one pass for a short review history."""
    _validate_score_settings(volatility_window, volatility_floor_pct)
    data, error = _prepare_close_data(frame, as_of_date=as_of_date)
    if error:
        return {}
    requested = set(session_dates)
    closes = data["收盘"].astype(float)
    rolling_means = {window: closes.rolling(window).mean() for window in windows}
    rolling_volatility = _rolling_volatility(data, volatility_window)
    result: dict[str, dict[str, Any]] = {}
    for index, timestamp in enumerate(data["日期"]):
        session_date = timestamp.date().isoformat()
        if session_date not in requested:
            continue
        result[session_date] = _metric_at_index(
            data,
            index=index,
            symbol=symbol,
            name=name,
            windows=windows,
            rolling_means=rolling_means,
            rolling_volatility=rolling_volatility,
            volatility_window=volatility_window,
            volatility_floor_pct=volatility_floor_pct,
        )
    return result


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


def _emotion_thresholds(settings: dict[str, Any]) -> dict[str, float]:
    explicit = settings.get("emotion_score_thresholds")
    if isinstance(explicit, dict):
        return {
            "strong_at": float(explicit.get("strong_at", 70)),
            "positive_at": float(explicit.get("positive_at", 57.5)),
            "negative_at": float(explicit.get("negative_at", 42.5)),
            "weak_at": float(explicit.get("weak_at", 30)),
        }
    legacy = settings.get("score_thresholds", {})
    return {
        "strong_at": (float(legacy.get("strong_at", 40)) + 100) / 2,
        "positive_at": (float(legacy.get("positive_at", 15)) + 100) / 2,
        "negative_at": (float(legacy.get("negative_at", -15)) + 100) / 2,
        "weak_at": (float(legacy.get("weak_at", -40)) + 100) / 2,
    }


def _emotion_label(score: float | None, thresholds: dict[str, float]) -> str:
    if score is None:
        return "无数据"
    if score >= thresholds["strong_at"]:
        return "强势"
    if score >= thresholds["positive_at"]:
        return "偏强"
    if score > thresholds["negative_at"]:
        return "中性"
    if score > thresholds["weak_at"]:
        return "偏弱"
    return "弱势"


def _with_asset_emotion_score(
    metric: dict[str, Any],
    *,
    windows: list[int],
    thresholds: dict[str, float],
) -> dict[str, Any]:
    if metric.get("error"):
        return {**metric, "emotion_score": None, "emotion_label": "无数据"}
    position_scores = {"above": 100.0, "equal": 50.0, "below": 0.0}
    breadth_scores = [
        position_scores[row["position"]]
        for window in windows
        if (row := metric.get("windows", {}).get(str(window), {})).get("valid")
        and row.get("position") in position_scores
    ]
    scores = [
        row["emotion_score"]
        for window in windows
        if (row := metric.get("windows", {}).get(str(window), {})).get("emotion_score") is not None
    ]
    # Partial periods would silently change the meaning and weights of the indicator.
    score = round(mean(scores), 4) if scores and len(scores) == len(windows) else None
    return {
        **metric,
        "emotion_score": score,
        "emotion_label": _emotion_label(score, thresholds),
        "valid_window_count": len(breadth_scores),
        "valid_score_window_count": len(scores),
        "score_reason": None if score is not None else "均线周期或历史波动基线不完整",
        "breadth_score": round(mean(breadth_scores), 4) if breadth_scores else None,
    }


def aggregate_sentiment_group(
    *,
    group_id: str,
    name: str,
    scope: str,
    symbols: list[str],
    metrics: dict[str, dict[str, Any]],
    windows: list[int],
    thresholds: dict[str, Any],
    emotion_thresholds: dict[str, float] | None = None,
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
    breadth_values: list[float] = []
    scored = [item for item in available if item.get("emotion_score") is not None]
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
        breadth_score = (
            (above_count + equal_count * 0.5) / valid_count * 100 if valid_count else None
        )
        continuous_scores = [item["windows"][str(window)]["emotion_score"] for item in scored]
        emotion_score = mean(continuous_scores) if continuous_scores else None
        if net_breadth is not None:
            net_values.append(net_breadth)
        if breadth_score is not None:
            breadth_values.append(breadth_score)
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
            "emotion_score": (
                _round_without_negative_zero(emotion_score) if emotion_score is not None else None
            ),
            "scored_member_count": len(scored),
            "breadth_score": round(breadth_score, 4) if breadth_score is not None else None,
        }
    legacy_score = _round_without_negative_zero(mean(net_values)) if net_values else None
    emotion_score = round(mean(item["emotion_score"] for item in scored), 4) if scored else None
    resolved_emotion_thresholds = emotion_thresholds or {
        "strong_at": 70,
        "positive_at": 57.5,
        "negative_at": 42.5,
        "weak_at": 30,
    }
    return {
        "id": group_id,
        "name": name,
        "scope": scope,
        "configured_member_count": len(normalized),
        "available_member_count": len(available),
        "scored_member_count": len(scored),
        "unscored_symbols": [
            item["symbol"] for item in available if item.get("emotion_score") is None
        ],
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
        # score is retained as the legacy -100..+100 field for existing JSON consumers.
        "score": legacy_score,
        "net_breadth_score": legacy_score,
        "legacy_label": _sentiment_label(legacy_score, thresholds),
        "emotion_score": emotion_score,
        "emotion_label": _emotion_label(emotion_score, resolved_emotion_thresholds),
        "breadth_score": round(mean(breadth_values), 4) if breadth_values else None,
        "score_model": SCORE_MODEL,
        "label": _emotion_label(emotion_score, resolved_emotion_thresholds),
        "windows": window_rows,
    }


def _frame_session_dates(frame: pd.DataFrame, *, as_of_date: date) -> list[str]:
    if "日期" not in frame.columns:
        return []
    values = pd.to_datetime(frame["日期"], errors="coerce").dropna()
    return sorted({value.date().isoformat() for value in values if value.date() <= as_of_date})


def _history_point(group: dict[str, Any], session_date: str) -> dict[str, Any]:
    return {
        "date": session_date,
        "score": group.get("emotion_score"),
        "label": group.get("emotion_label"),
        "available_member_count": group.get("available_member_count", 0),
        "scored_member_count": group.get("scored_member_count", 0),
        "configured_member_count": group.get("configured_member_count", 0),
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
    if not windows:
        raise ValueError("情绪指标至少需要一个有效均线周期")
    score_settings = settings.get("continuous_score", {})
    volatility_window = int(score_settings.get("volatility_window", DEFAULT_VOLATILITY_WINDOW))
    volatility_floor_pct = float(
        score_settings.get("volatility_floor_pct", DEFAULT_VOLATILITY_FLOOR_PCT)
    )
    _validate_score_settings(volatility_window, volatility_floor_pct)
    thresholds = settings.get("score_thresholds", {})
    emotion_thresholds = _emotion_thresholds(settings)
    normalized_frames = {normalize_cn_symbol(symbol): frame for symbol, frame in frames.items()}

    def asset_name(symbol: str) -> str:
        quote_name = quote_map[symbol].name if symbol in quote_map else None
        configured_name = config.settings.get("a_share", {}).get("asset_names", {}).get(symbol)
        return str(quote_name or configured_name or symbol)

    metrics = {
        symbol: _with_asset_emotion_score(
            calculate_close_ma_metric(
                frame,
                symbol=symbol,
                name=asset_name(symbol),
                as_of_date=as_of_date,
                windows=windows,
                volatility_window=volatility_window,
                volatility_floor_pct=volatility_floor_pct,
            ),
            windows=windows,
            thresholds=emotion_thresholds,
        )
        for symbol, frame in normalized_frames.items()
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
        emotion_thresholds=emotion_thresholds,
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
            emotion_thresholds=emotion_thresholds,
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
            emotion_thresholds=emotion_thresholds,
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

    history_session_limit = max(1, int(settings.get("history_sessions", 30)))
    calendar_candidates = [
        _frame_session_dates(normalized_frames[symbol], as_of_date=as_of_date)
        for symbol in market_symbols
        if symbol in normalized_frames
    ]
    if not calendar_candidates:
        calendar_candidates = [
            _frame_session_dates(frame, as_of_date=as_of_date)
            for frame in normalized_frames.values()
        ]
    history_dates = (
        max(calendar_candidates, key=len)[-history_session_limit:] if calendar_candidates else []
    )
    history_symbols = set(market_symbols)
    for sector in config.sectors:
        if sector.enabled:
            history_symbols.update(
                normalize_cn_symbol(symbol) for symbol in sector_members.get(sector.id, [])
            )
    metrics_by_date: dict[str, dict[str, dict[str, Any]]] = {
        session_date: {} for session_date in history_dates
    }
    for symbol in history_symbols:
        frame = normalized_frames.get(symbol)
        if frame is None:
            continue
        series = calculate_close_ma_history(
            frame,
            symbol=symbol,
            name=asset_name(symbol),
            as_of_date=as_of_date,
            session_dates=history_dates,
            windows=windows,
            volatility_window=volatility_window,
            volatility_floor_pct=volatility_floor_pct,
        )
        for session_date, metric in series.items():
            metrics_by_date[session_date][symbol] = _with_asset_emotion_score(
                metric,
                windows=windows,
                thresholds=emotion_thresholds,
            )

    def group_history(
        *,
        group_id: str,
        name: str,
        scope: str,
        symbols: list[str],
    ) -> dict[str, Any]:
        points = []
        for session_date in history_dates:
            group = aggregate_sentiment_group(
                group_id=group_id,
                name=name,
                scope=scope,
                symbols=symbols,
                metrics=metrics_by_date[session_date],
                windows=windows,
                thresholds=thresholds,
                emotion_thresholds=emotion_thresholds,
                required_session_date=session_date,
            )
            points.append(_history_point(group, session_date))
        return {"id": group_id, "name": name, "scope": scope, "points": points}

    market_history_series = [
        group_history(
            group_id="market_proxy",
            name="大盘综合",
            scope="market",
            symbols=market_symbols,
        )
    ]
    for symbol in market_symbols:
        points = []
        for session_date in history_dates:
            metric = metrics_by_date[session_date].get(symbol)
            points.append(
                {
                    "date": session_date,
                    "score": metric.get("emotion_score") if metric else None,
                    "label": metric.get("emotion_label") if metric else "无数据",
                    "available_member_count": 1 if metric and not metric.get("error") else 0,
                    "scored_member_count": (
                        1 if metric and metric.get("emotion_score") is not None else 0
                    ),
                    "configured_member_count": 1,
                }
            )
        market_history_series.append(
            {
                "id": symbol,
                "name": asset_name(symbol),
                "scope": "market_index",
                "points": points,
            }
        )

    industry_history_series = [
        group_history(
            group_id=sector.id,
            name=sector.name,
            scope="industry",
            symbols=sector_members.get(sector.id, []),
        )
        for sector in config.sectors
        if sector.enabled
    ]
    history = {
        "score_model": SCORE_MODEL,
        "score_range": [1, 100],
        "score_neutral": 50,
        "requested_sessions": history_session_limit,
        "session_count": len(history_dates),
        "dates": history_dates,
        "groups": [
            {
                "id": "market_indices",
                "title": "大盘与宽基指数代理",
                "series": market_history_series,
            },
            {
                "id": "industry_groups",
                "title": "行业 / 关注板块",
                "series": industry_history_series,
            },
        ],
        "methodology": (
            "每个历史交易日只使用当日及此前前复权收盘数据；板块按当前配置成员回算，"
            "适合复盘观察，不替代保存历史成分的正式回测"
        ),
    }
    return {
        "enabled": True,
        "score_model": SCORE_MODEL,
        "score_range": [1, 100],
        "score_neutral": 50,
        "score_parameters": {
            "volatility_window": volatility_window,
            "volatility_floor_pct": volatility_floor_pct,
            "volatility_ddof": 0,
            "volatility_lag_sessions": 1,
        },
        "as_of_date": effective_as_of,
        "requested_cutoff": as_of_date.isoformat(),
        "windows": windows,
        "methodology": (
            "使用前复权收盘价及包含当日的MA5/10/20/30；收盘价高于/低于均线分别"
            "计入上方/下方，上穿/下破要求相对前一交易日发生方向切换"
        ),
        "score_methodology": (
            f"1–100连续情绪分（{SCORE_MODEL}）："
            f"z=(收盘/MA-1)/(max(此前{volatility_window}日收益率标准差,"
            f"{volatility_floor_pct:g}%)×√周期)，u=2/π×atan(z)；"
            "z≥0时为50+50u，否则50+49u；50为中性，"
            "各均线周期等权，再对完整可评分成员等权；缺失记无数据"
        ),
        "legacy_score_methodology": (
            "兼容字段score/net_breadth_score仍为各周期净广度等权平均，范围-100到+100"
        ),
        "emotion_score_thresholds": emotion_thresholds,
        "market": {
            "aggregate": market_group,
            "assets": [metrics[symbol] for symbol in market_symbols if symbol in metrics],
        },
        "industry_groups": industry_groups,
        "sector_groups": sector_groups,
        "history": history,
        "metric_count": len(metrics),
    }
