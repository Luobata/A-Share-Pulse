from __future__ import annotations

from datetime import datetime
from statistics import median
from typing import Any

from ashare_pulse.analysis.volume import classify_volume
from ashare_pulse.models import NewsItem, USAssetMetric
from ashare_pulse.providers.base import DataProviderError
from ashare_pulse.providers.news import GoogleNewsRSSProvider
from ashare_pulse.providers.tencent_us import TencentUSQuoteProvider


class USOvernightAnalyzer:
    def __init__(
        self,
        market_data: TencentUSQuoteProvider,
        news: GoogleNewsRSSProvider,
        settings: dict[str, Any],
    ) -> None:
        self.market_data = market_data
        self.news = news
        self.settings = settings

    def run(self, generated_at: datetime) -> tuple[dict[str, Any], list[USAssetMetric]]:
        us_settings = self.settings.get("us_overnight", {})
        volume_settings = self.settings.get("analysis", {}).get("volume", {})
        lookback = int(volume_settings.get("lookback_days", 20))
        shrink_below = float(volume_settings.get("shrink_below", 0.8))
        expand_above = float(volume_settings.get("expand_above", 1.2))

        benchmarks = list(us_settings.get("benchmarks", []))
        groups = list(us_settings.get("groups", []))
        all_assets: dict[str, dict[str, str]] = {
            str(asset["symbol"]): asset for asset in benchmarks if asset.get("symbol")
        }
        for group in groups:
            for asset in group.get("symbols", []):
                if asset.get("symbol"):
                    all_assets[str(asset["symbol"])] = asset

        metrics = self.market_data.fetch_metrics(
            all_assets.values(),
            lookback_days=lookback,
            shrink_below=shrink_below,
            expand_above=expand_above,
        )
        metric_map = {metric.symbol: metric for metric in metrics}
        benchmark_rows = [
            metric_map[str(asset["symbol"])].to_dict()
            for asset in benchmarks
            if str(asset.get("symbol")) in metric_map
        ]

        group_rows: list[dict[str, Any]] = []
        for group in groups:
            group_metrics = [
                metric_map[str(asset["symbol"])]
                for asset in group.get("symbols", [])
                if str(asset.get("symbol")) in metric_map
            ]
            change_values = [
                item.change_pct for item in group_metrics if item.change_pct is not None
            ]
            volume_values = [
                item.volume_ratio for item in group_metrics if item.volume_ratio is not None
            ]
            median_volume = median(volume_values) if volume_values else None
            group_rows.append(
                {
                    "id": group.get("id"),
                    "name": group.get("name") or group.get("id"),
                    "median_change_pct": median(change_values) if change_values else None,
                    "median_volume_ratio": median_volume,
                    "volume_state": classify_volume(
                        median_volume,
                        shrink_below=shrink_below,
                        expand_above=expand_above,
                    ),
                    "assets": [item.to_dict() for item in group_metrics],
                }
            )

        news_items: list[NewsItem] = []
        errors = [f"{metric.symbol}: {metric.error}" for metric in metrics if metric.error]
        max_news = int(us_settings.get("max_news_per_query", 5))
        for query in us_settings.get("news_queries", []):
            try:
                found = self.news.search(str(query), limit=max_news)
                if not found:
                    news_items.append(
                        NewsItem(
                            query=str(query),
                            title="未返回标题，打开检索页",
                            url=self.news.search_url(str(query)),
                        )
                    )
                else:
                    news_items.extend(found)
            except DataProviderError as exc:
                errors.append(str(exc))
                news_items.append(
                    NewsItem(
                        query=str(query),
                        title="自动检索失败，打开检索页",
                        url=self.news.search_url(str(query)),
                    )
                )

        payload = {
            "job": "morning",
            "sop_version": str(self.settings.get("sop_version", "unversioned")),
            "generated_at": generated_at.isoformat(),
            "methodology": {
                "volume_ratio_source": "腾讯全球行情量比字段",
                "note": "仅汇总行情与检索结果，不由模型生成投资结论。",
            },
            "benchmarks": benchmark_rows,
            "groups": group_rows,
            "news": [item.to_dict() for item in news_items],
            "errors": errors,
        }
        return payload, metrics
