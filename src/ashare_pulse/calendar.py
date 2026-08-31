from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import exchange_calendars as xcals


@dataclass(frozen=True, slots=True)
class MarketSessionStatus:
    market: str
    calendar: str
    session_date: date
    is_open: bool


def _is_session(calendar_name: str, day: date) -> bool:
    calendar = xcals.get_calendar(calendar_name)
    return bool(calendar.is_session(day.isoformat()))


def is_a_share_session(day: date) -> bool:
    return _is_session("XSHG", day)


def get_us_overnight_session(
    reviewed_at: datetime,
    *,
    review_timezone: str = "Asia/Shanghai",
) -> MarketSessionStatus:
    """Return whether the US session from the immediately preceding local night opened.

    The morning review intentionally uses the previous *calendar* date in the configured
    review timezone. It does not search backwards for the latest NYSE session, because doing
    so would make a Monday report silently reuse Friday data as if it traded Sunday night.
    """

    if reviewed_at.tzinfo is None or reviewed_at.utcoffset() is None:
        raise ValueError("隔夜复盘时间必须包含时区")
    local_date = reviewed_at.astimezone(ZoneInfo(review_timezone)).date()
    session_date = local_date - timedelta(days=1)
    return MarketSessionStatus(
        market="US",
        calendar="XNYS",
        session_date=session_date,
        is_open=_is_session("XNYS", session_date),
    )
