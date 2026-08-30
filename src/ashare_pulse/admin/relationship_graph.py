from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ashare_pulse.config import AppConfig
from ashare_pulse.providers.tencent import normalize_cn_symbol

DEFAULT_GRAPH_SETTINGS: dict[str, Any] = {
    "max_asset_nodes": 42,
    "max_tag_hubs": 10,
    "additional_shared_tag_factor": 0.45,
    "multi_source_bonus": 4,
    "multi_source_bonus_cap": 8,
    "weights": {
        "manual": 75,
        "sector_etf": 68,
        "manual_etf": 75,
        "sector_peer": 42,
        "market_benchmark": 18,
        "tag": {
            "industry": 30,
            "product": 26,
            "personal": 24,
            "concept": 20,
            "feature": 12,
            "region": 6,
            "market": 5,
            "default": 10,
        },
    },
    "confidence_multipliers": {"high": 1.0, "medium": 0.85, "low": 0.65, "default": 1.0},
    "tiers": {"core": 75, "strong": 55, "related": 30},
}

RELATION_LABELS = {
    "sector_peer": "同板块",
    "sector_etf": "板块 ETF",
    "market_benchmark": "大盘基准",
    "tag_peer": "同标签",
    "manual_etf": "人工 ETF",
    "sibling": "兄弟标的",
    "competitor": "竞品",
    "supply_chain": "产业链",
    "manual": "人工关系",
}

CATEGORY_LABELS = {
    "industry": "行业",
    "product": "产品",
    "concept": "概念",
    "feature": "特征",
    "personal": "个人",
    "region": "地域",
    "market": "市场",
}


def _deep_settings(config: AppConfig) -> dict[str, Any]:
    configured = config.settings.get("analysis", {}).get("relationship_graph", {})
    defaults = DEFAULT_GRAPH_SETTINGS
    return {
        **defaults,
        **configured,
        "weights": {
            **defaults["weights"],
            **configured.get("weights", {}),
            "tag": {
                **defaults["weights"]["tag"],
                **configured.get("weights", {}).get("tag", {}),
            },
        },
        "confidence_multipliers": {
            **defaults["confidence_multipliers"],
            **configured.get("confidence_multipliers", {}),
        },
        "tiers": {**defaults["tiers"], **configured.get("tiers", {})},
    }


def _score_band(score: int, tiers: Mapping[str, Any]) -> tuple[str, str]:
    if score >= int(tiers["core"]):
        return "core", "核心关联"
    if score >= int(tiers["strong"]):
        return "strong", "强关联"
    if score >= int(tiers["related"]):
        return "related", "中关联"
    return "reference", "观察基准"


def _tag_group_priority(group: dict[str, Any]) -> tuple[Any, ...]:
    category_rank = {
        "industry": 0,
        "product": 1,
        "personal": 2,
        "concept": 3,
        "feature": 4,
        "region": 5,
        "market": 6,
    }
    confidence_rank = {"high": 0, "medium": 1, "low": 2}
    return (
        category_rank.get(group["category"], 9),
        confidence_rank.get(group["confidence"], 3),
        group["member_count"],
        group["name"],
    )


def _group_owner_tags(
    tags: Iterable[Mapping[str, Any]], owner: str, *, maximum: int
) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for tag in tags:
        if not tag.get("enabled", True) or not tag.get("relationship_enabled", True):
            continue
        members = {normalize_cn_symbol(str(symbol)) for symbol in tag.get("members", []) if symbol}
        if owner not in members:
            continue
        name = str(tag.get("name") or tag.get("id") or "未命名标签").strip()
        key = name.casefold()
        group = groups.setdefault(
            key,
            {
                "id": str(tag.get("id") or key),
                "name": name,
                "category": str(tag.get("category") or "feature"),
                "confidence": str(tag.get("confidence") or ""),
                "members": set(),
                "tag_ids": [],
                "sources": [],
            },
        )
        group["members"].update(members)
        tag_id = str(tag.get("id") or "")
        if tag_id and tag_id not in group["tag_ids"]:
            group["tag_ids"].append(tag_id)
        source = str(tag.get("taxonomy") or tag.get("source") or "人工口径")
        if source not in group["sources"]:
            group["sources"].append(source)
        confidence = str(tag.get("confidence") or "")
        confidence_rank = {"high": 3, "medium": 2, "low": 1, "": 0}
        if confidence_rank.get(confidence, 0) > confidence_rank.get(group["confidence"], 0):
            group["confidence"] = confidence
    values = []
    for group in groups.values():
        group["members"] = sorted(group["members"])
        group["member_count"] = len(group["members"])
        values.append(group)
    return sorted(values, key=_tag_group_priority)[:maximum]


def build_relationship_graph(
    config: AppConfig,
    symbol: str,
    *,
    names: Mapping[str, str],
    tags: Iterable[Mapping[str, Any]],
    watchlist: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build a bounded, explainable semantic relationship graph for one security."""
    owner = normalize_cn_symbol(symbol)
    settings = _deep_settings(config)
    weights = settings["weights"]
    confidence_multipliers = settings["confidence_multipliers"]
    holding_map = {normalize_cn_symbol(item.symbol): item for item in config.holdings}
    watching_symbols = {
        normalize_cn_symbol(str(item["symbol"]))
        for item in watchlist
        if item.get("enabled", True) and item.get("symbol")
    }
    owner_holding = holding_map.get(owner)
    owner_sector_ids = set(owner_holding.sectors if owner_holding else ())
    hubs: dict[str, dict[str, Any]] = {}
    candidates: dict[str, dict[str, Any]] = {}

    etf_symbols = {normalize_cn_symbol(item) for sector in config.sectors for item in sector.etfs}
    etf_symbols.update(
        normalize_cn_symbol(item)
        for item in config.settings.get("a_share", {}).get("market_etfs", [])
    )

    def add_hub(
        hub_id: str,
        *,
        label: str,
        group: str,
        subtitle: str,
        member_count: int = 0,
        tag_ids: list[str] | None = None,
        sources: list[str] | None = None,
    ) -> None:
        hubs[hub_id] = {
            "id": hub_id,
            "type": "hub",
            "label": label,
            "group": group,
            "subtitle": subtitle,
            "member_count": member_count,
            "tag_ids": tag_ids or [],
            "sources": sources or [],
        }

    def add_candidate(
        candidate_symbol: str,
        *,
        relation_type: str,
        hub_id: str,
        evidence_id: str,
        evidence_label: str,
        points: float,
        source: str,
        sector_id: str | None = None,
        tag_ids: list[str] | None = None,
        note: str | None = None,
        explicit_name: str | None = None,
    ) -> None:
        normalized = normalize_cn_symbol(candidate_symbol)
        if normalized == owner:
            return
        item = candidates.setdefault(
            normalized,
            {
                "symbol": normalized,
                "name": explicit_name or names.get(normalized, normalized),
                "asset_type": "etf" if normalized in etf_symbols else "stock",
                "relation_types": [],
                "sector_ids": [],
                "tag_ids": [],
                "sources": [],
                "notes": [],
                "evidence": {},
            },
        )
        if explicit_name:
            item["name"] = explicit_name
        if relation_type not in item["relation_types"]:
            item["relation_types"].append(relation_type)
        if relation_type in {"sector_etf", "manual_etf", "market_benchmark"}:
            item["asset_type"] = "etf"
        if sector_id and sector_id not in item["sector_ids"]:
            item["sector_ids"].append(sector_id)
        for tag_id in tag_ids or []:
            if tag_id not in item["tag_ids"]:
                item["tag_ids"].append(tag_id)
        if source not in item["sources"]:
            item["sources"].append(source)
        if note and note not in item["notes"]:
            item["notes"].append(note)
        key = f"{relation_type}:{evidence_id}"
        item["evidence"][key] = {
            "id": evidence_id,
            "kind": relation_type,
            "hub_id": hub_id,
            "label": evidence_label,
            "base_points": round(float(points), 1),
            "source": source,
        }

    sector_map = config.sector_map()
    for sector in sector_map.values():
        members = {normalize_cn_symbol(item) for item in sector.members}
        if owner not in members and sector.id not in owner_sector_ids:
            continue
        hub_id = f"sector:{sector.id}"
        add_hub(
            hub_id,
            label=sector.name,
            group="sector",
            subtitle="配置行业 / 板块",
            member_count=len(members),
        )
        for member in members:
            add_candidate(
                member,
                relation_type="sector_peer",
                hub_id=hub_id,
                evidence_id=sector.id,
                evidence_label=f"同板块 · {sector.name}",
                points=float(weights["sector_peer"]),
                source="sectors.yaml",
                sector_id=sector.id,
            )
        for etf in sector.etfs:
            add_candidate(
                etf,
                relation_type="sector_etf",
                hub_id=hub_id,
                evidence_id=sector.id,
                evidence_label=f"板块 ETF · {sector.name}",
                points=float(weights["sector_etf"]),
                source="sectors.yaml",
                sector_id=sector.id,
            )

    owner_tag_groups = _group_owner_tags(tags, owner, maximum=int(settings["max_tag_hubs"]))
    tag_weights = weights["tag"]
    for group in owner_tag_groups:
        hub_id = f"tag:{group['id']}"
        category_label = CATEGORY_LABELS.get(group["category"], group["category"])
        add_hub(
            hub_id,
            label=group["name"],
            group="tag",
            subtitle=f"{category_label}标签 · {len(group['sources'])} 个来源",
            member_count=group["member_count"],
            tag_ids=group["tag_ids"],
            sources=group["sources"],
        )
        category_weight = float(tag_weights.get(group["category"], tag_weights["default"]))
        confidence = group["confidence"] or "default"
        multiplier = float(
            confidence_multipliers.get(confidence, confidence_multipliers["default"])
        )
        source_bonus = min(
            max(0, len(group["sources"]) - 1) * float(settings["multi_source_bonus"]),
            float(settings["multi_source_bonus_cap"]),
        )
        points = category_weight * multiplier + source_bonus
        for member in group["members"]:
            add_candidate(
                member,
                relation_type="tag_peer",
                hub_id=hub_id,
                evidence_id=group["id"],
                evidence_label=f"共享{category_label}标签 · {group['name']}",
                points=points,
                source=" / ".join(group["sources"]),
                tag_ids=group["tag_ids"],
            )

    benchmark_symbols = [
        normalize_cn_symbol(item)
        for item in config.settings.get("a_share", {}).get("market_etfs", [])
    ]
    if benchmark_symbols:
        add_hub(
            "benchmark:market",
            label="宽基指数",
            group="benchmark",
            subtitle="默认大盘基准",
            member_count=len(benchmark_symbols),
        )
        for benchmark in benchmark_symbols:
            add_candidate(
                benchmark,
                relation_type="market_benchmark",
                hub_id="benchmark:market",
                evidence_id="market",
                evidence_label="默认大盘基准",
                points=float(weights["market_benchmark"]),
                source="settings.yaml",
            )

    if owner_holding and owner_holding.related_etfs:
        add_hub(
            "manual:legacy-etf",
            label="人工 ETF",
            group="manual",
            subtitle="旧持仓兼容关系",
            member_count=len(owner_holding.related_etfs),
        )
        for etf in owner_holding.related_etfs:
            add_candidate(
                etf,
                relation_type="manual_etf",
                hub_id="manual:legacy-etf",
                evidence_id="legacy-etf",
                evidence_label="人工指定 ETF",
                points=float(weights["manual_etf"]),
                source="portfolio.local.yaml",
            )

    owner_manual = [
        relation
        for relation in config.manual_relationships
        if relation.enabled and normalize_cn_symbol(relation.owner_symbol) == owner
    ]
    if owner_manual:
        add_hub(
            "manual:confirmed",
            label="人工关系",
            group="manual",
            subtitle="人工确认 / 修订",
            member_count=len(owner_manual),
        )
        for index, relation in enumerate(owner_manual):
            label = RELATION_LABELS.get(relation.relation_type, relation.relation_type)
            add_candidate(
                relation.symbol,
                relation_type=relation.relation_type,
                hub_id="manual:confirmed",
                evidence_id=f"manual-{index}",
                evidence_label=f"人工确认 · {label}",
                points=float(weights["manual"]),
                source="relationships.local.yaml",
                note=relation.note,
                explicit_name=relation.label,
            )

    scored: list[dict[str, Any]] = []
    tag_decay = float(settings["additional_shared_tag_factor"])
    for item in candidates.values():
        evidence = list(item.pop("evidence").values())
        tag_evidence = sorted(
            [entry for entry in evidence if entry["kind"] == "tag_peer"],
            key=lambda entry: -entry["base_points"],
        )
        non_tag_evidence = [entry for entry in evidence if entry["kind"] != "tag_peer"]
        for index, entry in enumerate(tag_evidence):
            entry["points"] = round(entry["base_points"] * (1 if index == 0 else tag_decay), 1)
        for entry in non_tag_evidence:
            entry["points"] = entry["base_points"]
        adjusted = sorted(
            [*non_tag_evidence, *tag_evidence],
            key=lambda entry: (-entry["points"], entry["label"]),
        )
        score = min(100, round(sum(entry["points"] for entry in adjusted)))
        band, band_label = _score_band(score, settings["tiers"])
        primary = adjusted[0]
        item.update(
            {
                "score": score,
                "score_band": band,
                "score_label": band_label,
                "primary_hub_id": primary["hub_id"],
                "primary_relation": primary["kind"],
                "relation_labels": [
                    RELATION_LABELS.get(value, value) for value in item["relation_types"]
                ],
                "evidence": adjusted,
                "is_holding": item["symbol"] in holding_map,
                "is_watching": item["symbol"] in watching_symbols,
            }
        )
        scored.append(item)

    ranked = sorted(
        scored,
        key=lambda item: (
            -item["score"],
            item["asset_type"] != "etf",
            not item["is_holding"],
            not item["is_watching"],
            item["name"],
        ),
    )
    protected = [
        item
        for item in ranked
        if item["asset_type"] == "etf"
        or item["is_holding"]
        or item["is_watching"]
        or "manual" in item["sources"]
        or any(source.endswith("relationships.local.yaml") for source in item["sources"])
    ]
    maximum = int(settings["max_asset_nodes"])
    selected_symbols = {item["symbol"] for item in protected[:maximum]}
    for item in ranked:
        if len(selected_symbols) >= maximum:
            break
        selected_symbols.add(item["symbol"])
    assets = [item for item in ranked if item["symbol"] in selected_symbols]

    used_hub_ids = {entry["hub_id"] for asset in assets for entry in asset["evidence"]}
    visible_hubs = [hub for hub_id, hub in hubs.items() if hub_id in used_hub_ids]
    hub_order = {"sector": 0, "tag": 1, "manual": 2, "benchmark": 3}
    visible_hubs.sort(key=lambda hub: (hub_order.get(hub["group"], 9), hub["label"]))

    edges: list[dict[str, Any]] = []
    for hub in visible_hubs:
        edges.append(
            {
                "id": f"focus::{hub['id']}",
                "source": f"asset:{owner}",
                "target": hub["id"],
                "type": "taxonomy",
                "score": 100,
                "label": hub["subtitle"],
            }
        )
    for asset in assets:
        by_hub: dict[str, list[dict[str, Any]]] = {}
        for entry in asset["evidence"]:
            if entry["hub_id"] in used_hub_ids:
                by_hub.setdefault(entry["hub_id"], []).append(entry)
        for hub_id, entries in by_hub.items():
            edges.append(
                {
                    "id": f"{hub_id}::asset:{asset['symbol']}",
                    "source": hub_id,
                    "target": f"asset:{asset['symbol']}",
                    "type": entries[0]["kind"],
                    "score": asset["score"],
                    "label": " / ".join(entry["label"] for entry in entries),
                }
            )

    root_name = names.get(owner) or (owner_holding.name if owner_holding else None) or owner
    nodes = [
        {
            "id": f"asset:{owner}",
            "type": "focus",
            "symbol": owner,
            "name": root_name,
            "label": root_name,
            "is_holding": owner in holding_map,
            "is_watching": owner in watching_symbols,
        },
        *visible_hubs,
        *[
            {
                "id": f"asset:{item['symbol']}",
                "type": "asset",
                "label": item["name"],
                **item,
            }
            for item in assets
        ],
    ]
    filter_counts = {
        "all": len(assets),
        "etf": sum(item["asset_type"] == "etf" for item in assets),
        "sector": sum(
            bool({"sector_peer", "sector_etf"} & set(item["relation_types"])) for item in assets
        ),
        "tag": sum("tag_peer" in item["relation_types"] for item in assets),
        "benchmark": sum("market_benchmark" in item["relation_types"] for item in assets),
        "manual": sum(
            any(source.endswith("relationships.local.yaml") for source in item["sources"])
            or "manual_etf" in item["relation_types"]
            for item in assets
        ),
    }
    return {
        "root": nodes[0],
        "nodes": nodes,
        "edges": edges,
        "hubs": visible_hubs,
        "assets": assets,
        "metrics": {
            "candidate_count": len(ranked),
            "displayed_count": len(assets),
            "hidden_count": max(0, len(ranked) - len(assets)),
            "etf_count": sum(item["asset_type"] == "etf" for item in ranked),
            "sector_count": sum(hub["group"] == "sector" for hub in visible_hubs),
            "tag_count": sum(hub["group"] == "tag" for hub in visible_hubs),
        },
        "filter_counts": filter_counts,
        "score_definition": {
            "name": "关联度（证据分）",
            "range": "0–100",
            "tiers": settings["tiers"],
            "note": "衡量已登记语义关系的证据覆盖，不是价格相关系数或上涨概率。",
        },
    }


def search_securities(
    names: Mapping[str, str], query: str, *, limit: int = 12
) -> list[dict[str, str]]:
    normalized_query = query.strip().casefold()
    if not normalized_query:
        return []
    candidates: list[tuple[tuple[Any, ...], dict[str, str]]] = []
    for symbol, name in names.items():
        normalized_symbol = normalize_cn_symbol(symbol)
        normalized_name = str(name).strip()
        symbol_text = normalized_symbol.casefold()
        name_text = normalized_name.casefold()
        if normalized_query not in symbol_text and normalized_query not in name_text:
            continue
        rank = (
            normalized_query not in {symbol_text, symbol_text[2:], name_text},
            not name_text.startswith(normalized_query),
            not symbol_text.endswith(normalized_query),
            len(normalized_name),
            normalized_symbol,
        )
        candidates.append((rank, {"symbol": normalized_symbol, "name": normalized_name}))
    return [item for _, item in sorted(candidates, key=lambda entry: entry[0])[:limit]]
