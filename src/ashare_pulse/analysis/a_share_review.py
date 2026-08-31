from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from ashare_pulse.analysis.daily_similarity import analyze_daily_curve_relationships
from ashare_pulse.analysis.intraday_events import analyze_intraday_relationships
from ashare_pulse.analysis.patterns import detect_price_patterns
from ashare_pulse.analysis.recent_high import confirm_recent_high
from ashare_pulse.analysis.relationships import (
    build_relationship_catalog,
    relationship_type_counts,
)
from ashare_pulse.analysis.sentiment import build_daily_sentiment
from ashare_pulse.analysis.tags import build_asset_tag_map, tag_catalog_payload
from ashare_pulse.analysis.volume import classify_volume
from ashare_pulse.analysis.weekly_review import build_weekly_daily_review
from ashare_pulse.config import AppConfig, SectorConfig
from ashare_pulse.models import Quote
from ashare_pulse.providers.akshare import AkshareProvider
from ashare_pulse.providers.base import DataProviderError
from ashare_pulse.providers.tencent import TencentQuoteProvider, normalize_cn_symbol
from ashare_pulse.providers.tencent_history import TencentDailyHistoryProvider
from ashare_pulse.providers.tencent_minute import TencentMinuteProvider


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
        daily_history: TencentDailyHistoryProvider | None = None,
        minute_data: TencentMinuteProvider | None = None,
    ) -> None:
        self.config = config
        self.quote_provider = quotes
        self.akshare = akshare
        self.daily_history = daily_history
        self.minute_data = minute_data
        self._daily_history_cache: dict[str, Any] = {}
        self.minute_curves: dict[str, Any] = {}

    def _confirmed_price_patterns(
        self,
        quote: Quote,
        *,
        decimals: int,
        pattern_settings: dict[str, Any],
        session_date: date,
        errors: list[str],
    ) -> list[dict[str, Any]]:
        matches = detect_price_patterns(
            quote.high,
            decimals=decimals,
            enabled_types=pattern_settings.get("enabled_types"),
            custom_regex=pattern_settings.get("custom_regex"),
        )
        if not matches:
            return []
        # Production reviews intentionally reject shorter windows: a visually meaningful
        # recent high must have at least 15 complete sessions behind it.
        lookback_sessions = max(15, int(pattern_settings.get("recent_high_sessions", 15)))
        if self.daily_history is None:
            errors.append(f"数字顶未确认 {quote.symbol}: 未配置历史日线数据源")
            return []
        try:
            frame = self._daily_history_cache.get(quote.symbol)
            if frame is None:
                frame = self.daily_history.fetch_daily_history(
                    quote.symbol,
                    start_date=(
                        session_date - timedelta(days=max(60, lookback_sessions * 4))
                    ).strftime("%Y%m%d"),
                    end_date=session_date.strftime("%Y%m%d"),
                    adjust="",
                )
                self._daily_history_cache[quote.symbol] = frame
            high_check = confirm_recent_high(
                frame,
                current_high=quote.high,
                session_date=session_date,
                lookback_sessions=lookback_sessions,
            )
        except (DataProviderError, ValueError) as exc:
            errors.append(f"数字顶未确认 {quote.symbol}: {exc}")
            return []
        if not high_check.confirmed:
            return []
        return [
            {
                **match.to_dict(),
                "evidence": f"{match.evidence}；{high_check.reason}",
                "recent_high": high_check.to_dict(),
            }
            for match in matches
        ]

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

        relationship_catalog = build_relationship_catalog(self.config, sector_members)
        holding_symbols = {normalize_cn_symbol(holding.symbol) for holding in self.config.holdings}
        active_tags = []
        for tag in self.config.tags:
            if not tag.enabled or not (tag.relationship_enabled or tag.sentiment_enabled):
                continue
            tag_members = {normalize_cn_symbol(symbol) for symbol in tag.members}
            if holding_symbols & tag_members:
                active_tags.append(tag)
        active_tag_ids = {tag.id for tag in active_tags}

        required_symbols: list[str] = []
        required_symbols.extend(holding.symbol for holding in self.config.holdings)
        required_symbols.extend(self.config.settings.get("a_share", {}).get("market_etfs", []))
        for sector in self.config.sectors:
            if sector.enabled:
                required_symbols.extend(sector_members.get(sector.id, []))
                required_symbols.extend(sector.etfs)
        for holding in self.config.holdings:
            required_symbols.extend(holding.related_etfs)
        for tag in active_tags:
            required_symbols.extend(tag.members)
        for relationships in relationship_catalog.values():
            required_symbols.extend(item["symbol"] for item in relationships)
        normalized_required = list(
            dict.fromkeys(normalize_cn_symbol(symbol) for symbol in required_symbols)
        )
        asset_tag_map = build_asset_tag_map(self.config, set(normalized_required))
        quote_map = self.quote_provider.fetch_quotes(normalized_required)
        missing = set(normalized_required) - set(quote_map)
        if missing:
            errors.append(f"行情缺失: {', '.join(sorted(missing))}")
        relationship_catalog = build_relationship_catalog(self.config, sector_members, quote_map)
        market_data_as_of = max((quote.quoted_at for quote in quote_map.values()), default=None)
        session_date = market_data_as_of.date() if market_data_as_of else generated_at.date()

        market_symbols = [
            normalize_cn_symbol(item)
            for item in self.config.settings.get("a_share", {}).get("market_etfs", [])
        ]
        market_quotes = [quote_map[item] for item in market_symbols if item in quote_map]
        market_change = _median([item.change_pct for item in market_quotes])
        market_volume = _median([item.volume_ratio for item in market_quotes])
        market_volume_sample_count = sum(item.volume_ratio is not None for item in market_quotes)
        market_etf_rows = [
            {
                **item.to_dict(),
                "volume_state": classify_volume(
                    item.volume_ratio,
                    shrink_below=shrink_below,
                    expand_above=expand_above,
                ),
            }
            for item in market_quotes
        ]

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
                matches = self._confirmed_price_patterns(
                    quote,
                    decimals=decimals,
                    pattern_settings=pattern_settings,
                    session_date=session_date,
                    errors=errors,
                )
                for match in matches:
                    pattern_events.append(
                        {
                            "symbol": quote.symbol,
                            "name": quote.name or discovered_names.get(quote.symbol),
                            "high": quote.high,
                            "change_pct": quote.change_pct,
                            **match,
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
                "volume_sample_count": sum(
                    item.volume_ratio is not None for item in reference_quotes
                ),
                "volume_reference": "板块成分中位" if member_quotes else "板块ETF代理中位",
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
            relationships = relationship_catalog.get(symbol, [])
            comparison_relationships = [
                item
                for item in relationships
                if any(
                    relation_type not in {"sector_peer", "market_benchmark"}
                    for relation_type in item.get("relation_types", [])
                )
            ]
            related_asset_quotes = [
                quote_map[item["symbol"]]
                for item in comparison_relationships
                if item["symbol"] in quote_map
            ]
            related_asset_change = _median([item.change_pct for item in related_asset_quotes])
            decimals = int(
                pattern_settings.get(
                    "price_decimals_etf" if quote.asset_type == "etf" else "price_decimals_stock",
                    3 if quote.asset_type == "etf" else 2,
                )
            )
            patterns = self._confirmed_price_patterns(
                quote,
                decimals=decimals,
                pattern_settings=pattern_settings,
                session_date=session_date,
                errors=errors,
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
                    "related_asset_change_pct": related_asset_change,
                    "related_asset_alignment": _alignment(
                        quote.change_pct, related_asset_change, flat_change
                    ),
                    # Backward-compatible aliases for existing JSON consumers.
                    "related_etf_change_pct": related_asset_change,
                    "etf_alignment": _alignment(
                        quote.change_pct, related_asset_change, flat_change
                    ),
                    "patterns": patterns,
                    "sector_pattern_cluster": any(
                        item.get("pattern_cluster") for item in linked_sectors
                    ),
                    "related_assets": [
                        {
                            **relationship,
                            "quote": quote_map[relationship["symbol"]].to_dict(),
                        }
                        for relationship in comparison_relationships
                        if relationship["symbol"] in quote_map
                    ],
                    "relationship_type_counts": relationship_type_counts(relationships),
                    "asset_tags": asset_tag_map.get(symbol, []),
                    "related_etfs": [item.to_dict() for item in related_asset_quotes],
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

        intraday_settings = analysis_settings.get("intraday_events", {})
        intraday_analysis: dict[str, Any] = {
            "enabled": bool(intraday_settings.get("enabled", True)),
            "holding_events": [],
        }
        if intraday_analysis["enabled"] and self.minute_data is not None:
            curve_symbols = [normalize_cn_symbol(item.symbol) for item in self.config.holdings]
            for relationships in relationship_catalog.values():
                curve_symbols.extend(item["symbol"] for item in relationships)
            self.minute_curves, minute_errors = self.minute_data.fetch_many(
                list(dict.fromkeys(curve_symbols)),
                session_date=session_date,
                max_workers=int(intraday_settings.get("fetch_workers", 8)),
            )
            errors.extend(minute_errors)
            intraday_analysis = analyze_intraday_relationships(
                holding_symbols=[normalize_cn_symbol(item.symbol) for item in self.config.holdings],
                relationship_catalog=relationship_catalog,
                curves=self.minute_curves,
                quote_map=quote_map,
                settings=intraday_settings,
            )
        elif intraday_analysis["enabled"]:
            intraday_analysis["reason"] = "未配置分钟线数据源"

        daily_similarity_settings = analysis_settings.get("daily_curve_similarity", {})
        daily_similarity_phases = set(daily_similarity_settings.get("phases", ["close"]))
        should_run_daily_similarity = bool(daily_similarity_settings.get("enabled", True)) and (
            phase in daily_similarity_phases
        )
        daily_curve_similarity: dict[str, Any] = {
            "enabled": should_run_daily_similarity,
            "holdings": [],
        }
        daily_sentiment_settings = analysis_settings.get("daily_sentiment", {})
        daily_sentiment_phases = set(daily_sentiment_settings.get("phases", ["intraday", "close"]))
        should_run_daily_sentiment = (
            bool(daily_sentiment_settings.get("enabled", False)) and phase in daily_sentiment_phases
        )
        daily_sentiment: dict[str, Any] = {
            "enabled": should_run_daily_sentiment,
        }
        weekly_settings = analysis_settings.get("weekly_daily_review", {})
        weekly_daily_review: dict[str, Any] = {
            "enabled": False,
            "scheduled_for_session": session_date.weekday() == 4,
        }
        should_run_weekly = (
            phase == "close"
            and session_date.weekday() == 4
            and bool(weekly_settings.get("enabled", True))
        )
        daily_frames: dict[str, Any] = {}
        completed_daily_cutoff = (
            session_date if phase == "close" else session_date - timedelta(days=1)
        )
        if (
            should_run_daily_similarity or should_run_daily_sentiment or should_run_weekly
        ) and self.daily_history is not None:
            history_end_date = session_date if should_run_weekly else completed_daily_cutoff
            history_days = max(
                int(daily_similarity_settings.get("history_calendar_days", 240))
                if should_run_daily_similarity
                else 0,
                int(daily_sentiment_settings.get("history_calendar_days", 120))
                if should_run_daily_sentiment
                else 0,
                int(weekly_settings.get("history_calendar_days", 150)) if should_run_weekly else 0,
            )
            daily_frames, daily_errors = self.daily_history.fetch_many(
                normalized_required,
                start_date=(history_end_date - timedelta(days=history_days)).strftime("%Y%m%d"),
                end_date=history_end_date.strftime("%Y%m%d"),
                adjust="qfq",
                max_workers=max(
                    int(daily_similarity_settings.get("fetch_workers", 8))
                    if should_run_daily_similarity
                    else 1,
                    int(daily_sentiment_settings.get("fetch_workers", 8))
                    if should_run_daily_sentiment
                    else 1,
                    int(weekly_settings.get("fetch_workers", 8)) if should_run_weekly else 1,
                ),
            )
            errors.extend(daily_errors)
            if should_run_daily_similarity:
                daily_curve_similarity = analyze_daily_curve_relationships(
                    holding_symbols=[
                        normalize_cn_symbol(item.symbol) for item in self.config.holdings
                    ],
                    relationship_catalog=relationship_catalog,
                    frames=daily_frames,
                    quote_map=quote_map,
                    as_of_date=completed_daily_cutoff,
                    settings=daily_similarity_settings,
                )
            if should_run_daily_sentiment:
                daily_sentiment = build_daily_sentiment(
                    config=self.config,
                    frames=daily_frames,
                    quote_map=quote_map,
                    sector_members=sector_members,
                    as_of_date=completed_daily_cutoff,
                    settings=daily_sentiment_settings,
                )
        elif should_run_daily_similarity or should_run_daily_sentiment:
            if should_run_daily_similarity:
                daily_curve_similarity["reason"] = "未配置历史日线数据源"
            if should_run_daily_sentiment:
                daily_sentiment["reason"] = "未配置历史日线数据源"

        if should_run_weekly and self.daily_history is not None:
            weekly_daily_review = build_weekly_daily_review(
                config=self.config,
                frames=daily_frames,
                quote_map=quote_map,
                relationship_catalog=relationship_catalog,
                sector_members=sector_members,
                session_date=session_date,
            )
            weekly_daily_review["scheduled_for_session"] = True

        payload = {
            "job": phase,
            "sop_version": str(self.config.settings.get("sop_version", "unversioned")),
            "generated_at": generated_at.isoformat(),
            "methodology": {
                "volume": (
                    f"使用腾讯行情量比字段；低于{shrink_below:.2f}x为缩量，"
                    f"高于{expand_above:.2f}x为放量，其余为正常。"
                ),
                "patterns": (
                    "完整价格数字须严格匹配，且须不低于此前至少15个交易日最高价；"
                    "形态标签不代表技术分析结论。"
                ),
                "alignment": "比较涨跌方向与涨跌幅差异。",
                "tags": "独立证券标签共享成员自动形成 tag_peer 关联标的。",
            },
            "market": {
                "data_as_of": market_data_as_of.isoformat() if market_data_as_of else None,
                "is_stale": (
                    market_data_as_of.date() != generated_at.date() if market_data_as_of else None
                ),
                "change_pct_median": market_change,
                "volume_ratio_median": market_volume,
                "volume_state": classify_volume(
                    market_volume,
                    shrink_below=shrink_below,
                    expand_above=expand_above,
                ),
                "volume_sample_count": market_volume_sample_count,
                "configured_etf_count": len(market_symbols),
                "volume_reference": "配置宽基指数ETF量比中位数",
                "etfs": market_etf_rows,
            },
            "portfolio_summary": portfolio_summary,
            "tag_catalog": tag_catalog_payload(self.config, active_tag_ids),
            "asset_tag_map": asset_tag_map,
            "relationship_catalog": relationship_catalog,
            "intraday_analysis": intraday_analysis,
            "daily_sentiment": daily_sentiment,
            "daily_curve_similarity": daily_curve_similarity,
            "weekly_daily_review": weekly_daily_review,
            "holdings": holding_rows,
            "sectors": sector_rows,
            "errors": errors,
        }
        return payload, list(quote_map.values())
