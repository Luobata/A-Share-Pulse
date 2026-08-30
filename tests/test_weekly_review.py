from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from ashare_pulse.analysis.weekly_review import (
    build_weekly_daily_review,
    calculate_daily_metric,
)
from ashare_pulse.config import load_config
from ashare_pulse.models import Quote


def _frame(multiplier: float = 1.0) -> pd.DataFrame:
    dates = pd.bdate_range("2026-07-20", periods=30)
    closes = [(10 + index * 0.1) * multiplier for index in range(30)]
    return pd.DataFrame(
        {
            "日期": dates,
            "开盘": closes,
            "收盘": closes,
            "最高": [item * 1.01 for item in closes],
            "最低": [item * 0.99 for item in closes],
            "成交量": [1000 + index * 10 for index in range(30)],
        }
    )


def _quote(symbol: str) -> Quote:
    return Quote(
        symbol=symbol,
        name=symbol,
        price=12.9,
        previous_close=12.8,
        open=12.8,
        high=13,
        low=12.7,
        volume=1000,
        amount_cny=10000,
        change_pct=1,
        volume_ratio=1,
        turnover_rate=1,
        quoted_at=datetime(2026, 8, 28, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
        source="test",
    )


def test_daily_metric_calculates_week_and_trend() -> None:
    metric = calculate_daily_metric(
        _frame(), symbol="sh600001", name="测试", session_date=date(2026, 8, 28)
    )

    assert metric["return_5d_pct"] > 0
    assert metric["return_20d_pct"] > metric["return_5d_pct"]
    assert metric["trend"] == "多头排列"


def test_weekly_review_compares_holding_sector_and_related_asset(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text("data_dir: data\n", encoding="utf-8")
    (config_dir / "portfolio.yaml").write_text(
        "holdings: [{symbol: sh600001, sectors: [tech]}]\n", encoding="utf-8"
    )
    (config_dir / "sectors.yaml").write_text(
        "sectors: [{id: tech, name: 科技, members: [sh600001, sh600002], etfs: [sh510300]}]\n",
        encoding="utf-8",
    )
    config = load_config(config_dir)
    frames = {
        "sh600001": _frame(1.1),
        "sh600002": _frame(1.0),
        "sh510300": _frame(0.9),
    }
    quotes = {symbol: _quote(symbol) for symbol in frames}
    catalog = {
        "sh600001": [
            {"symbol": "sh600002", "relation_types": ["sector_peer"]},
            {"symbol": "sh510300", "relation_types": ["sector_etf"]},
        ]
    }

    review = build_weekly_daily_review(
        config=config,
        frames=frames,
        quote_map=quotes,
        relationship_catalog=catalog,
        sector_members={"tech": ["sh600001", "sh600002"]},
        session_date=date(2026, 8, 28),
    )

    assert review["holdings"][0]["sector_return_5d_pct"] is not None
    assert review["holdings"][0]["related_asset_return_5d_pct"] is not None
