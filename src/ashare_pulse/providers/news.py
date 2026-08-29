from __future__ import annotations

from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus
from xml.etree import ElementTree

import httpx

from ashare_pulse.models import NewsItem
from ashare_pulse.providers.base import DataProviderError


class GoogleNewsRSSProvider:
    endpoint = "https://news.google.com/rss/search"

    def __init__(self, client: httpx.Client | None = None, timeout: float = 12.0) -> None:
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "A-Share-Pulse/0.1 (+personal research)"},
        )

    @staticmethod
    def search_url(query: str) -> str:
        return f"https://www.google.com/search?q={quote_plus(query)}&tbm=nws"

    def search(self, query: str, limit: int = 5) -> list[NewsItem]:
        try:
            response = self.client.get(
                self.endpoint,
                params={"q": query, "hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"},
            )
            response.raise_for_status()
            root = ElementTree.fromstring(response.content)
        except (httpx.HTTPError, ElementTree.ParseError) as exc:
            raise DataProviderError(f"新闻检索失败 {query}: {exc}") from exc
        items: list[NewsItem] = []
        for node in root.findall("./channel/item")[:limit]:
            title = node.findtext("title") or "无标题"
            link = node.findtext("link") or self.search_url(query)
            published_raw = node.findtext("pubDate")
            try:
                published = (
                    parsedate_to_datetime(published_raw).isoformat() if published_raw else None
                )
            except (TypeError, ValueError):
                published = published_raw
            source_node = node.find("source")
            items.append(
                NewsItem(
                    query=query,
                    title=title,
                    url=link,
                    published_at=published,
                    source=source_node.text if source_node is not None else None,
                )
            )
        return items

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> GoogleNewsRSSProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
