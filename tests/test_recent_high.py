from datetime import date

import pandas as pd

from ashare_pulse.analysis.recent_high import confirm_recent_high


def _history(rows: int, last_high: float = 43.0) -> pd.DataFrame:
    dates = pd.bdate_range("2026-08-03", periods=rows)
    highs = [40.0 + index * 0.1 for index in range(rows)]
    highs[-1] = last_high
    return pd.DataFrame({"日期": dates, "最高": highs})


def test_recent_high_requires_full_lookback_and_breakout() -> None:
    result = confirm_recent_high(
        _history(15),
        current_high=44.44,
        session_date=date(2026, 8, 24),
        lookback_sessions=15,
    )

    assert result.confirmed is True
    assert result.observed_sessions == 15
    assert result.previous_high == 43.0


def test_recent_high_rejects_non_breakout_or_short_history() -> None:
    not_high = confirm_recent_high(
        _history(15, last_high=50.0),
        current_high=44.44,
        session_date=date(2026, 8, 24),
        lookback_sessions=15,
    )
    short = confirm_recent_high(
        _history(14),
        current_high=44.44,
        session_date=date(2026, 8, 24),
        lookback_sessions=15,
    )

    assert not_high.confirmed is False
    assert short.confirmed is False
    assert "少于要求" in short.reason
