from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from ashare_pulse.analysis.a_share_review import AShareReviewAnalyzer
from ashare_pulse.config import load_config
from ashare_pulse.models import Quote


def _quote(
    symbol: str,
    name: str,
    change: float,
    high: float,
    volume_ratio: float,
    asset_type: str = "stock",
) -> Quote:
    return Quote(
        symbol=symbol,
        name=name,
        price=10.0,
        previous_close=9.8,
        open=9.9,
        high=high,
        low=9.7,
        volume=1000,
        amount_cny=1_000_000,
        change_pct=change,
        volume_ratio=volume_ratio,
        turnover_rate=1.0,
        quoted_at=datetime(2026, 8, 28, 14, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
        source="test",
        asset_type=asset_type,
    )


class FakeQuoteProvider:
    def __init__(self, quotes: dict[str, Quote]) -> None:
        self.quotes = quotes

    def fetch_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        return {symbol: self.quotes[symbol] for symbol in symbols if symbol in self.quotes}


class FakeAkshareProvider:
    def discover_sector_members(self, _: str) -> list[dict[str, str]]:
        return [
            {"symbol": "sh688001", "name": "成员一"},
            {"symbol": "sh688002", "name": "成员二"},
            {"symbol": "sh688003", "name": "成员三"},
        ]


class FakeDailyHistoryProvider:
    def __init__(self) -> None:
        self.last_fetch_many_end_date: str | None = None

    def fetch_daily_history(self, *_: object, **__: object) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "日期": pd.bdate_range("2026-08-03", periods=15),
                "最高": [10.0 + index for index in range(15)],
            }
        )

    def fetch_many(
        self,
        symbols: list[str],
        *,
        start_date: str,
        end_date: str,
        adjust: str,
        max_workers: int,
    ) -> tuple[dict[str, pd.DataFrame], list[str]]:
        del start_date, adjust, max_workers
        self.last_fetch_many_end_date = end_date
        dates = pd.bdate_range(end=pd.Timestamp(end_date), periods=40)
        frame = pd.DataFrame(
            {
                "日期": dates,
                "收盘": [10 + index * 0.1 for index in range(40)],
            }
        )
        return {symbol: frame.copy() for symbol in symbols}, []


def _config(tmp_path: Path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text(
        """
timezone: Asia/Shanghai
data_dir: data
sop_version: "1.0.0"
analysis:
  volume: {shrink_below: 0.8, expand_above: 1.2}
  patterns:
    price_decimals_stock: 2
    price_decimals_etf: 3
    recent_high_sessions: 5
    enabled_types: [pair_top, leopard_top]
    custom_regex: []
  alignment: {flat_change_pct: 0.15, divergence_pct: 1.5}
  pattern_cluster: {minimum_count: 3, minimum_ratio: 0.5}
a_share:
  market_etfs: [sh510300]
""",
        encoding="utf-8",
    )
    (config_dir / "portfolio.yaml").write_text(
        """
holdings:
  - symbol: sh600001
    name: 持仓一
    cost: 8
    sectors: [semiconductor]
    related_etfs: [sh512480]
""",
        encoding="utf-8",
    )
    (config_dir / "sectors.yaml").write_text(
        """
sectors:
  - id: semiconductor
    name: 半导体
    auto_discover: true
    eastmoney_board: 半导体
    members: []
    etfs: [sh512480]
""",
        encoding="utf-8",
    )
    return load_config(config_dir)


def test_review_computes_alignment_volume_and_pattern_cluster(tmp_path: Path) -> None:
    quotes = {
        "sh510300": _quote("sh510300", "沪深300ETF", 0.5, 4.123, 1.0, "etf"),
        "sh512480": _quote("sh512480", "半导体ETF", 1.2, 1.234, 1.3, "etf"),
        "sh600001": _quote("sh600001", "持仓一", -1.0, 88.99, 0.6),
        "sh688001": _quote("sh688001", "成员一", 2.0, 36.36, 1.4),
        "sh688002": _quote("sh688002", "成员二", 1.0, 77.77, 1.3),
        "sh688003": _quote("sh688003", "成员三", -0.5, 111.11, 0.9),
    }
    analyzer = AShareReviewAnalyzer(
        _config(tmp_path),
        FakeQuoteProvider(quotes),
        FakeAkshareProvider(),
        FakeDailyHistoryProvider(),
    )
    payload, captured = analyzer.run(
        "intraday", datetime(2026, 8, 28, 14, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    )

    assert len(captured) == len(quotes)
    assert payload["sop_version"] == "1.0.0"
    assert payload["market"]["data_as_of"].startswith("2026-08-28T14:00:00")
    assert payload["market"]["is_stale"] is False
    assert payload["market"]["volume_ratio_median"] == 1.0
    assert payload["market"]["volume_state"] == "正常"
    assert payload["market"]["volume_sample_count"] == 1
    assert payload["market"]["etfs"][0]["volume_state"] == "正常"
    assert payload["portfolio_summary"]["holding_count"] == 1
    assert payload["portfolio_summary"]["declining_count"] == 1
    holding = payload["holdings"][0]
    assert holding["volume_state"] == "缩量"
    assert holding["sector_alignment"] == "背离"
    assert holding["sector_relative_pct"] == -2.0
    assert holding["etf_alignment"] == "背离"
    assert holding["patterns"][0]["label"] == "对子顶"
    assert holding["patterns"][0]["recent_high"]["lookback_sessions"] == 15
    sector = payload["sectors"][0]
    assert sector["volume_ratio_median"] == 1.3
    assert sector["volume_sample_count"] == 3
    assert sector["volume_reference"] == "板块成分中位"
    assert sector["pattern_symbol_count"] == 3
    assert sector["pattern_cluster"] is True


def test_intraday_sentiment_only_uses_previous_complete_daily_bar(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config.settings["analysis"]["daily_sentiment"] = {
        "enabled": True,
        "phases": ["intraday"],
        "windows": [5, 10, 20, 30],
    }
    quotes = {
        "sh510300": _quote("sh510300", "沪深300ETF", 0.5, 4.123, 1.0, "etf"),
        "sh512480": _quote("sh512480", "半导体ETF", 1.2, 1.234, 1.3, "etf"),
        "sh600001": _quote("sh600001", "持仓一", -1.0, 10.1, 0.6),
        "sh688001": _quote("sh688001", "成员一", 2.0, 10.2, 1.4),
        "sh688002": _quote("sh688002", "成员二", 1.0, 10.3, 1.3),
        "sh688003": _quote("sh688003", "成员三", -0.5, 10.4, 0.9),
    }
    daily_history = FakeDailyHistoryProvider()
    analyzer = AShareReviewAnalyzer(
        config,
        FakeQuoteProvider(quotes),
        FakeAkshareProvider(),
        daily_history,
    )

    payload, _ = analyzer.run(
        "intraday", datetime(2026, 8, 28, 14, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    )

    assert daily_history.last_fetch_many_end_date == "20260827"
    assert payload["daily_sentiment"]["requested_cutoff"] == "2026-08-27"
    assert payload["daily_sentiment"]["as_of_date"] == "2026-08-27"
    assert 50 < payload["daily_sentiment"]["market"]["aggregate"]["emotion_score"] <= 100
    assert payload["daily_sentiment"]["score_range"] == [1, 100]
    assert payload["daily_sentiment"]["history"]["session_count"] == 30
    assert payload["daily_sentiment"]["history"]["dates"][-1] == "2026-08-27"
