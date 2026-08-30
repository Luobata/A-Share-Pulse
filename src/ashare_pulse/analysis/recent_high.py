from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

import pandas as pd


@dataclass(frozen=True, slots=True)
class RecentHighResult:
    confirmed: bool
    lookback_sessions: int
    observed_sessions: int
    current_high: float | None
    previous_high: float | None
    reason: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def confirm_recent_high(
    frame: pd.DataFrame,
    *,
    current_high: float | None,
    session_date: date,
    lookback_sessions: int = 15,
) -> RecentHighResult:
    if current_high is None or current_high <= 0:
        return RecentHighResult(
            False,
            lookback_sessions,
            0,
            current_high,
            None,
            "当日最高价无效",
        )
    if "日期" not in frame.columns or "最高" not in frame.columns:
        return RecentHighResult(
            False,
            lookback_sessions,
            0,
            current_high,
            None,
            "历史日线缺少日期或最高价字段",
        )

    history = frame[["日期", "最高"]].copy()
    history["日期"] = pd.to_datetime(history["日期"], errors="coerce")
    history["最高"] = pd.to_numeric(history["最高"], errors="coerce")
    history = history.dropna().sort_values("日期")
    previous = history[history["日期"].dt.date < session_date].tail(lookback_sessions)
    observed = len(previous)
    if observed < lookback_sessions:
        return RecentHighResult(
            False,
            lookback_sessions,
            observed,
            current_high,
            float(previous["最高"].max()) if observed else None,
            f"仅有 {observed} 个此前交易日，少于要求的 {lookback_sessions} 个",
        )

    previous_high = float(previous["最高"].max())
    confirmed = current_high >= previous_high - 1e-9
    reason = (
        f"当日高点不低于此前 {lookback_sessions} 个交易日最高价 {previous_high:g}"
        if confirmed
        else f"当日高点低于此前 {lookback_sessions} 个交易日最高价 {previous_high:g}"
    )
    return RecentHighResult(
        confirmed,
        lookback_sessions,
        observed,
        current_high,
        previous_high,
        reason,
    )
