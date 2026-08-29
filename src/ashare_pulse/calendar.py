from __future__ import annotations

from datetime import date

import exchange_calendars as xcals


def is_a_share_session(day: date) -> bool:
    calendar = xcals.get_calendar("XSHG")
    return bool(calendar.is_session(day.isoformat()))
