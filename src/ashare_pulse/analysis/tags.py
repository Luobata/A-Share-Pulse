from __future__ import annotations

from typing import Any

from ashare_pulse.config import AppConfig
from ashare_pulse.providers.tencent import normalize_cn_symbol


def build_asset_tag_map(
    config: AppConfig,
    symbols: set[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Build a normalized, security-level tag index from independent tag definitions."""
    result: dict[str, list[dict[str, Any]]] = {}
    for tag in config.tags:
        if not tag.enabled:
            continue
        payload = {
            "id": tag.id,
            "name": tag.name,
            "category": tag.category,
            "description": tag.description,
            "source": tag.source,
            "taxonomy": tag.taxonomy,
            "confidence": tag.confidence,
            "relationship_enabled": tag.relationship_enabled,
            "sentiment_enabled": tag.sentiment_enabled,
            "updated_at": tag.updated_at,
        }
        for symbol in tag.members:
            normalized = normalize_cn_symbol(symbol)
            if symbols is not None and normalized not in symbols:
                continue
            result.setdefault(normalized, []).append(payload)
    return result


def tag_catalog_payload(
    config: AppConfig,
    tag_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    return [
        {
            "id": tag.id,
            "name": tag.name,
            "category": tag.category,
            "description": tag.description,
            "aliases": list(tag.aliases),
            "members": [normalize_cn_symbol(symbol) for symbol in tag.members],
            "member_count": len(tag.members),
            "source": tag.source,
            "source_url": tag.source_url,
            "taxonomy": tag.taxonomy,
            "confidence": tag.confidence,
            "generated": tag.generated,
            "relationship_enabled": tag.relationship_enabled,
            "sentiment_enabled": tag.sentiment_enabled,
            "updated_at": tag.updated_at,
        }
        for tag in config.tags
        if tag.enabled and (tag_ids is None or tag.id in tag_ids)
    ]
