from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ashare_pulse.calendar import get_us_overnight_session, is_a_share_session

SHANGHAI = ZoneInfo("Asia/Shanghai")


@pytest.mark.parametrize(
    ("reviewed_at", "session_date", "is_open"),
    [
        (datetime(2026, 8, 29, 9, tzinfo=SHANGHAI), "2026-08-28", True),
        (datetime(2026, 8, 30, 9, tzinfo=SHANGHAI), "2026-08-29", False),
        (datetime(2026, 8, 31, 9, tzinfo=SHANGHAI), "2026-08-30", False),
        (datetime(2026, 9, 1, 9, tzinfo=SHANGHAI), "2026-08-31", True),
        (datetime(2026, 9, 8, 9, tzinfo=SHANGHAI), "2026-09-07", False),
    ],
)
def test_us_overnight_session_uses_previous_natural_date(
    reviewed_at: datetime,
    session_date: str,
    is_open: bool,
) -> None:
    status = get_us_overnight_session(reviewed_at)

    assert status.session_date.isoformat() == session_date
    assert status.is_open is is_open
    assert status.calendar == "XNYS"


def test_us_overnight_session_requires_timezone() -> None:
    with pytest.raises(ValueError, match="必须包含时区"):
        get_us_overnight_session(datetime(2026, 8, 31, 9))


def test_a_share_session_uses_exchange_calendar() -> None:
    assert is_a_share_session(datetime(2026, 8, 31).date()) is True
    assert is_a_share_session(datetime(2026, 8, 30).date()) is False
