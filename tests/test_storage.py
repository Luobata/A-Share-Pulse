from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

from ashare_pulse.models import Quote
from ashare_pulse.storage import PulseRepository


def test_quote_storage_migrates_existing_table_for_limit_prices(tmp_path: Path) -> None:
    database_path = tmp_path / "pulse.duckdb"
    connection = duckdb.connect(str(database_path))
    connection.execute(
        """
        CREATE TABLE quote_snapshots (
            run_id VARCHAR, phase VARCHAR, captured_at TIMESTAMPTZ, quoted_at TIMESTAMPTZ,
            symbol VARCHAR, name VARCHAR, asset_type VARCHAR, price DOUBLE,
            previous_close DOUBLE, open DOUBLE, high DOUBLE, low DOUBLE, volume DOUBLE,
            amount_cny DOUBLE, change_pct DOUBLE, volume_ratio DOUBLE,
            turnover_rate DOUBLE, source VARCHAR
        )
        """
    )
    connection.close()
    captured_at = datetime(2026, 8, 28, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    quote = Quote(
        symbol="sh600001",
        name="测试标的",
        price=11,
        previous_close=10,
        open=10,
        high=11,
        low=9.9,
        volume=100,
        amount_cny=1000,
        change_pct=10,
        volume_ratio=1.2,
        turnover_rate=2,
        quoted_at=captured_at,
        source="test",
        upper_limit=11,
        lower_limit=9,
    )

    with PulseRepository(database_path) as repository:
        repository.save_quotes("run-1", "close", captured_at, [quote])
        stored = repository.connection.execute(
            "SELECT upper_limit, lower_limit FROM quote_snapshots"
        ).fetchone()

    assert stored == (11.0, 9.0)
