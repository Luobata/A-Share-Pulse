from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from ashare_pulse.analysis.patterns import detect_price_patterns
from ashare_pulse.analysis.volume import classify_volume
from ashare_pulse.config import AppConfig, SectorConfig
from ashare_pulse.models import Quote
from ashare_pulse.providers.akshare import AkshareProvider
from ashare_pulse.providers.base import DataProviderError
from ashare_pulse.providers.tencent import TencentQuoteProvider, normalize_cn_symbol


def _median(values: list[float | None]) -> float | None:
    filtered = [value for value in values if value is not None]
    return median(filtered) if filtered else None


def _alignment(left: float | None, right: float | None, flat: float) -> str:
    if left is None or right is None:
        return "无数据"
    if abs(left) <= flat or abs(right) <= flat:
        return "一方中性"
    return "同向" if (left > 0) == (right > 0) else "背离"


class AShareReviewAnalyzer:
    def __init__(
        self,
        config: AppConfig,
        quotes: TencentQuoteProvider,
        akshare: AkshareProvider,
    ) -> None:
        self.config = config
        self.quote_provider = quotes
        self.akshare = akshare

    def _sector_cache_path(self, sector: SectorConfig) -> Path:
        return self.config.data_dir / "cache" / "sectors" / f"{sector.id}.json"

    def _write_sector_cache(self, sector: SectorConfig, members: list[dict[str, str]]) -> None:
        cache_path = self._sector_cache_path(sector)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = cache_path.with_suffix(".tmp")
        temporary_path.write_text(
            json.dumps(members, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary_path.replace(cache_path)

    def _read_sector_cache(self, sector: SectorConfig) -> list[dict[str, str]]:
        cache_path = self._sector_cache_path(sector)
        if not cache_path.exists():
            return []
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(payload, list):
            return []
        return [
            item
            for item in payload
            if isinstance(item, dict) and item.get("symbol") and item.get("name")
        ]

    def _resolve_sector_members(
        self, sector: SectorConfig, errors: list[str]
    ) -> tuple[list[str], dict[str, str], str]:
        members = [normalize_cn_symbol(item) for item in sector.members]
        names: dict[str, str] = {}
        sources = ["手工配置"] if members else []
        if sector.auto_discover and sector.eastmoney_board:
            try:
                discovered = self.akshare.discover_sector_members(sector.eastmoney_board)
                try:
                    self._write_sector_cache(sector, discovered)
                except OSError as exc:
                    errors.append(f"板块成员缓存写入失败 {sector.name}: {exc}")
                sources.append("东方财富在线发现")
                for item in discovered:
                    symbol = normalize_cn_symbol(item["symbol"])
                    members.append(symbol)
                    names[symbol] = item["name"]
            except DataProviderError as exc:
                cached = self._read_sector_cache(sector)
                if cached:
                    sources.append("上次成功缓存")
                    errors.append(f"{exc}；已使用上次成功缓存（{len(cached)}只）")
                    for item in cached:
                        symbol = normalize_cn_symbol(item["symbol"])
                        members.append(symbol)
                        names[symbol] = item["name"]
                else:
                    errors.append(f"{exc}；当前使用手工配置成员")
        return list(dict.fromkeys(members)), names, " + ".join(sources) or "仅ETF代理"

    def run(self, phase: str, generated_at: datetime) -> tuple[dict[str, Any], list[Quote]]:
        analysis_settings = self.config.settings.get("analysis", {})
        volume_settings = analysis_settings.get("volume", {})
        shrink_below = float(volume_settings.get("shrink_below", 0.8))
        expand_above = float(volume_settings.get("expand_above", 1.2))
        pattern_settings = analysis_settings.get("patterns", {})
        alignment_settings = analysis_settings.get("alignment", {})
        flat_change = float(alignment_settings.get("flat_change_pct", 0.15))
        divergence_pct = float(alignment_settings.get("divergence_pct", 1.5))
        cluster_settings = analysis_settings.get("pattern_cluster", {})
        minimum_pattern_count = int(cluster_settings.get("minimum_count", 3))
        minimum_pattern_ratio = float(cluster_settings.get("minimum_ratio", 0.15))

        errors: list[str] = []
        sector_members: dict[str, list[str]] = {}
        sector_member_sources: dict[str, str] = {}
        discovered_names: dict[str, str] = {}
        for sector in self.config.sectors:
            if not sector.enabled:
                continue
            members, names, source = self._resolve_sector_members(sector, errors)
            sector_members[sector.id] = members
            sector_member_sources[sector.id] = source
            discovered_names.update(names)

        required_symbols: list[str] = []
        required_symbols.extend(holding.symbol for holding in self.config.holdings)
        required_symbols.extend(self.config.settings.get("a_share", {}).get("market_etfs", []))
        for sector in self.config.sectors:
            if sector.enabled:
                required_symbols.extend(sector_members.get(sector.id, []))
                required_symbols.extend(sector.etfs)
        for holding in self.config.holdings:
            required_symbols.extend(holding.related_etfs)
        normalized_required = list(
            dict.fromkeys(normalize_cn_symbol(symbol) for symbol in required_symbols)
        )
        quote_map = self.quote_provider.fetch_quotes(normalized_required)
        missing = set(normalized_required) - set(quote_map)
        if missing:
            errors.append(f"行情缺失: {', '.join(sorted(missing))}")
        market_data_as_of = max((quote.quoted_at for quote in quote_map.values()), default=None)

        market_symbols = [
            normalize_cn_symbol(item)
            for item in self.config.settings.get("a_share", {}).get("market_etfs", [])
        ]
        market_quotes = [quote_map[item] for item in market_symbols if item in quote_map]
        market_change = _median([item.change_pct for item in market_quotes])

        sector_rows: list[dict[str, Any]] = []
        sector_result_map: dict[str, dict[str, Any]] = {}
        for sector in self.config.sectors:
            if not sector.enabled:
                continue
            member_quotes = [
                quote_map[symbol]
                for symbol in sector_members.get(sector.id, [])
                if symbol in quote_map
            ]
            etf_symbols = [normalize_cn_symbol(item) for item in sector.etfs]
            etf_quotes = [quote_map[symbol] for symbol in etf_symbols if symbol in quote_map]
            reference_quotes = member_quotes or etf_quotes
            change_median = _median([item.change_pct for item in reference_quotes])
            etf_change_median = _median([item.change_pct for item in etf_quotes])
            volume_median = _median([item.volume_ratio for item in reference_quotes])
            comparable_changes = [
                item.change_pct for item in member_quotes if item.change_pct is not None
            ]
            advancer_ratio = (
                sum(value > 0 for value in comparable_changes) / len(comparable_changes)
                if comparable_changes
                else None
            )
            pattern_events: list[dict[str, Any]] = []
            for quote in member_quotes:
                decimals = int(
                    pattern_settings.get(
                        (
                            "price_decimals_etf"
                            if quote.asset_type == "etf"
                            else "price_decimals_stock"
                        ),
                        3 if quote.asset_type == "etf" else 2,
                    )
                )
                matches = detect_price_patterns(
                    quote.high,
                    decimals=decimals,
                    enabled_types=pattern_settings.get("enabled_types"),
                    custom_regex=pattern_settings.get("custom_regex"),
                )
                for match in matches:
                    pattern_events.append(
                        {
                            "symbol": quote.symbol,
                            "name": quote.name or discovered_names.get(quote.symbol),
                            "high": quote.high,
                            "change_pct": quote.change_pct,
                            **match.to_dict(),
                        }
                    )
            patterned_symbols = {item["symbol"] for item in pattern_events}
            pattern_ratio = len(patterned_symbols) / len(member_quotes) if member_quotes else 0.0
            clustered = len(patterned_symbols) >= minimum_pattern_count and (
                pattern_ratio >= minimum_pattern_ratio
            )
            row = {
                "id": sector.id,
                "name": sector.name,
                "member_source": sector_member_sources.get(sector.id),
                "member_count": len(member_quotes),
                "change_pct_median": change_median,
                "etf_change_pct_median": etf_change_median,
                "advancer_ratio": advancer_ratio,
                "volume_ratio_median": volume_median,
                "volume_state": classify_volume(
                    volume_median,
                    shrink_below=shrink_below,
                    expand_above=expand_above,
                ),
                "market_alignment": _alignment(change_median, market_change, flat_change),
                "pattern_symbol_count": len(patterned_symbols),
                "pattern_ratio": pattern_ratio,
                "pattern_cluster": clustered,
                "pattern_events": pattern_events,
                "etfs": [quote.to_dict() for quote in etf_quotes],
            }
            sector_rows.append(row)
            sector_result_map[sector.id] = row

        holding_rows: list[dict[str, Any]] = []
        for holding in self.config.holdings:
            symbol = normalize_cn_symbol(holding.symbol)
            quote = quote_map.get(symbol)
            if quote is None:
                holding_rows.append(
                    {
                        "symbol": symbol,
                        "name": holding.name or symbol,
                        "error": "行情缺失",
                    }
                )
                continue
            linked_sectors = [
                sector_result_map[sector_id]
                for sector_id in holding.sectors
                if sector_id in sector_result_map
            ]
            sector_change = _median([item.get("change_pct_median") for item in linked_sectors])
            related_etf_symbols = list(holding.related_etfs)
            for sector_id in holding.sectors:
                sector_config = self.config.sector_map().get(sector_id)
                if sector_config:
                    related_etf_symbols.extend(sector_config.etfs)
            related_etf_quotes = [
                quote_map[normalized]
                for normalized in dict.fromkeys(
                    normalize_cn_symbol(item) for item in related_etf_symbols
                )
                if normalized in quote_map
            ]
            related_etf_change = _median([item.change_pct for item in related_etf_quotes])
            decimals = int(
                pattern_settings.get(
                    "price_decimals_etf" if quote.asset_type == "etf" else "price_decimals_stock",
                    3 if quote.asset_type == "etf" else 2,
                )
            )
            patterns = detect_price_patterns(
                quote.high,
                decimals=decimals,
                enabled_types=pattern_settings.get("enabled_types"),
                custom_regex=pattern_settings.get("custom_regex"),
            )
            cost_return_pct = (
                (quote.price / holding.cost - 1) * 100
                if quote.price is not None and holding.cost not in {None, 0}
                else None
            )
            sector_relative = (
                quote.change_pct - sector_change
                if quote.change_pct is not None and sector_change is not None
                else None
            )
            divergence = abs(sector_relative) if sector_relative is not None else None
            holding_rows.append(
                {
                    "symbol": quote.symbol,
                    "name": holding.name or quote.name,
                    "price": quote.price,
                    "change_pct": quote.change_pct,
                    "high": quote.high,
                    "volume_ratio": quote.volume_ratio,
                    "volume_state": classify_volume(
                        quote.volume_ratio,
                        shrink_below=shrink_below,
                        expand_above=expand_above,
                    ),
                    "cost": holding.cost,
                    "shares": holding.shares,
                    "cost_return_pct": cost_return_pct,
                    "sector_change_pct": sector_change,
                    "sector_alignment": _alignment(quote.change_pct, sector_change, flat_change),
                    "sector_relative_pct": sector_relative,
                    "sector_divergence_pct": divergence,
                    "sector_divergence_alert": (
                        divergence is not None and divergence >= divergence_pct
                    ),
                    "related_etf_change_pct": related_etf_change,
                    "etf_alignment": _alignment(quote.change_pct, related_etf_change, flat_change),
                    "patterns": [item.to_dict() for item in patterns],
                    "sector_pattern_cluster": any(
                        item.get("pattern_cluster") for item in linked_sectors
                    ),
                    "related_etfs": [item.to_dict() for item in related_etf_quotes],
                }
            )

        valid_holdings = [item for item in holding_rows if not item.get("error")]
        comparable_holdings = [
            item for item in valid_holdings if item.get("change_pct") is not None
        ]
        ordered_by_change = sorted(comparable_holdings, key=lambda item: float(item["change_pct"]))
        holding_change_values = [float(item["change_pct"]) for item in comparable_holdings]
        portfolio_summary = {
            "holding_count": len(holding_rows),
            "quoted_count": len(valid_holdings),
            "advancing_count": sum(value > 0 for value in holding_change_values),
            "declining_count": sum(value < 0 for value in holding_change_values),
            "flat_count": sum(value == 0 for value in holding_change_values),
            "median_change_pct": _median(holding_change_values),
            "expanded_volume_count": sum(
                item.get("volume_state") == "放量" for item in valid_holdings
            ),
            "contracted_volume_count": sum(
                item.get("volume_state") == "缩量" for item in valid_holdings
            ),
            "sector_divergence_alert_count": sum(
                bool(item.get("sector_divergence_alert")) for item in valid_holdings
            ),
            "patterned_holding_count": sum(bool(item.get("patterns")) for item in valid_holdings),
            "pattern_cluster_sectors": [
                item["name"] for item in sector_rows if item.get("pattern_cluster")
            ],
            "strongest": [
                {
                    "symbol": item["symbol"],
                    "name": item["name"],
                    "change_pct": item["change_pct"],
                }
                for item in reversed(ordered_by_change[-3:])
            ],
            "weakest": [
                {
                    "symbol": item["symbol"],
                    "name": item["name"],
                    "change_pct": item["change_pct"],
                }
                for item in ordered_by_change[:3]
            ],
            "weighting_note": "未配置持仓数量时，涨跌统计按标的数量计算，不代表账户收益率。",
        }

        payload = {
            "job": phase,
            "generated_at": generated_at.isoformat(),
            "methodology": {
                "volume": "使用腾讯行情量比字段；阈值由 settings.yaml 配置。",
                "patterns": "对当日截至任务时刻的最高价做数字形态标记，不代表技术分析结论。",
                "alignment": "比较涨跌方向与涨跌幅差异。",
            },
            "market": {
                "data_as_of": market_data_as_of.isoformat() if market_data_as_of else None,
                "is_stale": (
                    market_data_as_of.date() != generated_at.date() if market_data_as_of else None
                ),
                "change_pct_median": market_change,
                "etfs": [item.to_dict() for item in market_quotes],
            },
            "portfolio_summary": portfolio_summary,
            "holdings": holding_rows,
            "sectors": sector_rows,
            "errors": errors,
        }
        return payload, list(quote_map.values())
