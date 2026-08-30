from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class Quote:
    symbol: str
    name: str
    price: float | None
    previous_close: float | None
    open: float | None
    high: float | None
    low: float | None
    volume: float | None
    amount_cny: float | None
    change_pct: float | None
    volume_ratio: float | None
    turnover_rate: float | None
    quoted_at: datetime
    source: str
    asset_type: str = "stock"
    upper_limit: float | None = None
    lower_limit: float | None = None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["quoted_at"] = self.quoted_at.isoformat()
        return payload


@dataclass(frozen=True, slots=True)
class USAssetMetric:
    symbol: str
    name: str
    session_date: str | None
    close: float | None
    change_pct: float | None
    volume: float | None
    average_volume: float | None
    volume_ratio: float | None
    volume_state: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class NewsItem:
    query: str
    title: str
    url: str
    published_at: str | None = None
    source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PatternMatch:
    pattern_id: str
    label: str
    price: float
    normalized_digits: str
    evidence: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
