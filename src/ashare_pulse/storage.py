from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import duckdb

from ashare_pulse.models import Quote, USAssetMetric


class PulseRepository:
    def __init__(self, database_path: Path) -> None:
        database_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = duckdb.connect(str(database_path))
        self._create_schema()

    def _create_schema(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS quote_snapshots (
                run_id VARCHAR NOT NULL,
                phase VARCHAR NOT NULL,
                captured_at TIMESTAMPTZ NOT NULL,
                quoted_at TIMESTAMPTZ NOT NULL,
                symbol VARCHAR NOT NULL,
                name VARCHAR,
                asset_type VARCHAR,
                price DOUBLE,
                previous_close DOUBLE,
                open DOUBLE,
                high DOUBLE,
                low DOUBLE,
                volume DOUBLE,
                amount_cny DOUBLE,
                change_pct DOUBLE,
                volume_ratio DOUBLE,
                turnover_rate DOUBLE,
                upper_limit DOUBLE,
                lower_limit DOUBLE,
                source VARCHAR
            );

            CREATE TABLE IF NOT EXISTS us_daily_metrics (
                run_id VARCHAR NOT NULL,
                captured_at TIMESTAMPTZ NOT NULL,
                symbol VARCHAR NOT NULL,
                name VARCHAR,
                session_date DATE,
                close DOUBLE,
                change_pct DOUBLE,
                volume DOUBLE,
                average_volume DOUBLE,
                volume_ratio DOUBLE,
                volume_state VARCHAR,
                error VARCHAR
            );

            CREATE TABLE IF NOT EXISTS job_runs (
                run_id VARCHAR PRIMARY KEY,
                job_name VARCHAR NOT NULL,
                started_at TIMESTAMPTZ NOT NULL,
                finished_at TIMESTAMPTZ,
                status VARCHAR NOT NULL,
                report_path VARCHAR,
                error VARCHAR,
                metadata_json VARCHAR
            );
            """
        )
        self.connection.execute(
            "ALTER TABLE quote_snapshots ADD COLUMN IF NOT EXISTS upper_limit DOUBLE"
        )
        self.connection.execute(
            "ALTER TABLE quote_snapshots ADD COLUMN IF NOT EXISTS lower_limit DOUBLE"
        )

    def start_job(self, run_id: str, job_name: str, started_at: datetime) -> None:
        self.connection.execute(
            """
            INSERT INTO job_runs(run_id, job_name, started_at, status)
            VALUES (?, ?, ?, 'running')
            """,
            [run_id, job_name, started_at],
        )

    def finish_job(
        self,
        run_id: str,
        *,
        finished_at: datetime,
        status: str,
        report_path: str | None = None,
        error: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        self.connection.execute(
            """
            UPDATE job_runs
            SET finished_at = ?, status = ?, report_path = ?, error = ?, metadata_json = ?
            WHERE run_id = ?
            """,
            [
                finished_at,
                status,
                report_path,
                error,
                json.dumps(metadata or {}, ensure_ascii=False),
                run_id,
            ],
        )

    def save_quotes(
        self,
        run_id: str,
        phase: str,
        captured_at: datetime,
        quotes: Iterable[Quote],
    ) -> None:
        rows = [
            (
                run_id,
                phase,
                captured_at,
                quote.quoted_at,
                quote.symbol,
                quote.name,
                quote.asset_type,
                quote.price,
                quote.previous_close,
                quote.open,
                quote.high,
                quote.low,
                quote.volume,
                quote.amount_cny,
                quote.change_pct,
                quote.volume_ratio,
                quote.turnover_rate,
                quote.upper_limit,
                quote.lower_limit,
                quote.source,
            )
            for quote in quotes
        ]
        if not rows:
            return
        self.connection.executemany(
            """
            INSERT INTO quote_snapshots(
                run_id, phase, captured_at, quoted_at, symbol, name, asset_type,
                price, previous_close, open, high, low, volume, amount_cny,
                change_pct, volume_ratio, turnover_rate, upper_limit, lower_limit, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    def save_us_metrics(
        self,
        run_id: str,
        captured_at: datetime,
        metrics: Iterable[USAssetMetric],
    ) -> None:
        rows = [
            (
                run_id,
                captured_at,
                item.symbol,
                item.name,
                item.session_date,
                item.close,
                item.change_pct,
                item.volume,
                item.average_volume,
                item.volume_ratio,
                item.volume_state,
                item.error,
            )
            for item in metrics
        ]
        if rows:
            self.connection.executemany(
                "INSERT INTO us_daily_metrics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> PulseRepository:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
