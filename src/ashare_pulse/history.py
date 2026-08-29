from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

from ashare_pulse.config import AppConfig
from ashare_pulse.providers.akshare import AkshareProvider
from ashare_pulse.providers.tencent import normalize_cn_symbol


@dataclass(frozen=True, slots=True)
class HistoryDownloadResult:
    symbol: str
    interval: str
    rows: int
    output_path: Path


class HistoryDownloader:
    def __init__(self, config: AppConfig, provider: AkshareProvider | None = None) -> None:
        self.config = config
        self.provider = provider or AkshareProvider()

    @staticmethod
    def _write_parquet(frame: object, output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        connection = duckdb.connect()
        try:
            connection.register("downloaded_history", frame)
            escaped_path = str(output_path).replace("'", "''")
            connection.execute(
                f"COPY downloaded_history TO '{escaped_path}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        finally:
            connection.close()

    def download(
        self,
        symbols: list[str],
        *,
        interval: str,
        start: str,
        end: str,
        adjust: str,
    ) -> list[HistoryDownloadResult]:
        results: list[HistoryDownloadResult] = []
        for raw_symbol in symbols:
            symbol = normalize_cn_symbol(raw_symbol)
            if interval == "daily":
                frame = self.provider.fetch_daily_history(
                    symbol,
                    start_date=start,
                    end_date=end,
                    adjust=adjust,
                )
            else:
                frame = self.provider.fetch_minute_history(
                    symbol,
                    period=interval,
                    start_date=start,
                    end_date=end,
                    adjust=adjust,
                )
            suffix = f"{interval}-{adjust or 'raw'}"
            output_path = self.config.data_dir / "history" / symbol / f"{suffix}.parquet"
            self._write_parquet(frame, output_path)
            metadata = {
                "symbol": symbol,
                "interval": interval,
                "adjust": adjust,
                "start": start,
                "end": end,
                "rows": len(frame),
                "downloaded_at": datetime.now(ZoneInfo(self.config.timezone)).isoformat(),
                "source": frame.attrs.get("source", "unknown_public_web_data"),
            }
            if frame.attrs.get("primary_error"):
                metadata["fallback_reason"] = frame.attrs["primary_error"]
            output_path.with_suffix(".json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            results.append(
                HistoryDownloadResult(
                    symbol=symbol,
                    interval=interval,
                    rows=len(frame),
                    output_path=output_path,
                )
            )
        return results
