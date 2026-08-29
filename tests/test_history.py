from pathlib import Path

import duckdb
import pandas as pd

from ashare_pulse.config import load_config
from ashare_pulse.history import HistoryDownloader


class FakeHistoryProvider:
    def fetch_daily_history(self, *_: object, **__: object) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "日期": ["2026-08-27", "2026-08-28"],
                "开盘": [10.0, 10.2],
                "收盘": [10.2, 10.3],
            }
        )


def test_history_download_writes_parquet_and_metadata(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text(
        "timezone: Asia/Shanghai\ndata_dir: data\n", encoding="utf-8"
    )
    (config_dir / "portfolio.yaml").write_text("holdings: []\n", encoding="utf-8")
    (config_dir / "sectors.yaml").write_text("sectors: []\n", encoding="utf-8")
    config = load_config(config_dir)

    result = HistoryDownloader(config, FakeHistoryProvider()).download(
        ["sh600519"],
        interval="daily",
        start="20260827",
        end="20260828",
        adjust="qfq",
    )[0]

    assert result.rows == 2
    assert result.output_path.exists()
    assert result.output_path.with_suffix(".json").exists()
    rows = duckdb.sql(f"SELECT count(*) FROM '{result.output_path}'").fetchone()[0]
    assert rows == 2
