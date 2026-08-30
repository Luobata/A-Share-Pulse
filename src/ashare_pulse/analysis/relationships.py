from __future__ import annotations

from typing import Any

from ashare_pulse.config import AppConfig
from ashare_pulse.models import Quote
from ashare_pulse.providers.tencent import normalize_cn_symbol


def build_relationship_catalog(
    config: AppConfig,
    sector_members: dict[str, list[str]],
    quote_map: dict[str, Quote] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Rebuild system relationships each run, then merge human labels."""
    quotes = quote_map or {}
    catalog: dict[str, list[dict[str, Any]]] = {}
    manual_by_owner: dict[str, list[Any]] = {}
    for relation in config.manual_relationships:
        if relation.enabled:
            owner = normalize_cn_symbol(relation.owner_symbol)
            manual_by_owner.setdefault(owner, []).append(relation)

    for holding in config.holdings:
        owner = normalize_cn_symbol(holding.symbol)
        entries: dict[str, dict[str, Any]] = {}

        def add(
            symbol: str,
            *,
            relation_type: str,
            source: str,
            sector_id: str | None = None,
            tag_id: str | None = None,
            label: str | None = None,
            tags: tuple[str, ...] = (),
            note: str | None = None,
            _owner: str = owner,
            _entries: dict[str, dict[str, Any]] = entries,
        ) -> None:
            normalized = normalize_cn_symbol(symbol)
            if normalized == _owner:
                return
            entry = _entries.setdefault(
                normalized,
                {
                    "symbol": normalized,
                    "name": quotes.get(normalized).name if normalized in quotes else label,
                    "relation_types": [],
                    "sources": [],
                    "sector_ids": [],
                    "tag_ids": [],
                    "tags": [],
                    "note": None,
                },
            )
            if relation_type not in entry["relation_types"]:
                entry["relation_types"].append(relation_type)
            if source not in entry["sources"]:
                entry["sources"].append(source)
            if sector_id and sector_id not in entry["sector_ids"]:
                entry["sector_ids"].append(sector_id)
            if tag_id and tag_id not in entry["tag_ids"]:
                entry["tag_ids"].append(tag_id)
            for tag in tags:
                if tag not in entry["tags"]:
                    entry["tags"].append(tag)
            if label:
                entry["name"] = label
            if note:
                entry["note"] = note

        for sector_id in holding.sectors:
            sector = config.sector_map().get(sector_id)
            if not sector:
                continue
            for symbol in sector_members.get(sector_id, []):
                add(
                    symbol,
                    relation_type="sector_peer",
                    source="system",
                    sector_id=sector_id,
                    tags=(f"sector:{sector_id}",),
                )
            for symbol in sector.etfs:
                add(
                    symbol,
                    relation_type="sector_etf",
                    source="system",
                    sector_id=sector_id,
                    tags=(f"sector:{sector_id}", "etf"),
                )
        for symbol in config.settings.get("a_share", {}).get("market_etfs", []):
            add(
                symbol,
                relation_type="market_benchmark",
                source="system",
                tags=("market_benchmark", "etf"),
            )
        for tag in config.tags:
            if not tag.enabled or not tag.relationship_enabled:
                continue
            tag_members = [normalize_cn_symbol(symbol) for symbol in tag.members]
            if owner not in tag_members:
                continue
            for symbol in tag_members:
                add(
                    symbol,
                    relation_type="tag_peer",
                    source="tag_system",
                    tag_id=tag.id,
                    tags=(f"tag:{tag.id}",),
                )
        for symbol in holding.related_etfs:
            add(
                symbol,
                relation_type="manual_etf",
                source="manual",
                tags=("etf", "legacy_config"),
            )
        for relation in manual_by_owner.get(owner, []):
            add(
                relation.symbol,
                relation_type=relation.relation_type,
                source="manual",
                label=relation.label,
                tags=relation.tags,
                note=relation.note,
            )

        for entry in entries.values():
            if not entry["name"] and entry["symbol"] in quotes:
                entry["name"] = quotes[entry["symbol"]].name
        catalog[owner] = list(entries.values())
    return catalog


def relationship_type_counts(entries: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in entries:
        for relation_type in entry.get("relation_types", []):
            counts[relation_type] = counts.get(relation_type, 0) + 1
    return counts
