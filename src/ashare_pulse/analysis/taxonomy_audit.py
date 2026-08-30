from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any

from ashare_pulse.config import AppConfig, TagConfig
from ashare_pulse.providers.tencent import normalize_cn_symbol

DEFAULT_AUDIT_SETTINGS: dict[str, Any] = {
    "generated_catalog_max_age_days": 7,
    "manual_tag_max_age_days": 120,
    "minimum_catalog_coverage_pct": 98.0,
    "minimum_name_coverage_pct": 95.0,
    "minimum_relationship_tags_per_focus": 1,
    "minimum_theme_peers_per_focus": 3,
    "minimum_sector_etfs_per_focus": 1,
    "max_examples_per_finding": 8,
}


def _symbol(value: object) -> str:
    return normalize_cn_symbol(str(value))


def _parse_datetime(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_date(value: object) -> date | None:
    if not value:
        return None
    parsed = _parse_datetime(value)
    if parsed is not None:
        return parsed.date()
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _settings(config: AppConfig) -> dict[str, Any]:
    configured = config.settings.get("analysis", {}).get("taxonomy_audit", {})
    return {**DEFAULT_AUDIT_SETTINGS, **configured}


def _finding(
    severity: str,
    code: str,
    scope: str,
    title: str,
    detail: str,
    action: str,
    *,
    examples: Iterable[str] = (),
) -> dict[str, Any]:
    return {
        "severity": severity,
        "code": code,
        "scope": scope,
        "title": title,
        "detail": detail,
        "action": action,
        "examples": list(examples),
    }


def _name_map(config: AppConfig, catalog: Mapping[str, Any]) -> dict[str, str]:
    names: dict[str, str] = {}
    for symbol, name in catalog.get("symbol_names", {}).items():
        if symbol and str(name).strip():
            names[_symbol(symbol)] = str(name).strip()
    for symbol, name in config.settings.get("a_share", {}).get("asset_names", {}).items():
        if symbol and str(name).strip():
            names[_symbol(symbol)] = str(name).strip()
    for holding in config.holdings:
        if holding.name:
            names[_symbol(holding.symbol)] = holding.name
    return names


def _tag_examples(tags: Iterable[TagConfig], maximum: int) -> list[str]:
    return [f"{tag.name}（{tag.id}）" for tag in list(tags)[:maximum]]


def audit_taxonomy_and_graph(
    config: AppConfig,
    *,
    generated_catalog: Mapping[str, Any],
    watchlist: Iterable[Mapping[str, Any]] = (),
    generated_at: datetime,
) -> dict[str, Any]:
    """Read-only audit of tag freshness and relationship-graph coverage."""
    settings = _settings(config)
    maximum = int(settings["max_examples_per_finding"])
    findings: list[dict[str, Any]] = []
    names = _name_map(config, generated_catalog)
    enabled_tags = [tag for tag in config.tags if tag.enabled]
    relationship_tags = [tag for tag in enabled_tags if tag.relationship_enabled]

    catalog_generated_at = _parse_datetime(generated_catalog.get("generated_at"))
    catalog_age_days = (
        (generated_at.date() - catalog_generated_at.date()).days
        if catalog_generated_at is not None
        else None
    )
    generated_tags = generated_catalog.get("tags", [])
    metrics = dict(generated_catalog.get("metrics", {}))
    universe_count = int(metrics.get("universe_symbol_count") or 0)
    tagged_count = int(metrics.get("tagged_symbol_count") or 0)
    coverage_pct = (
        float(metrics.get("tagged_coverage_pct"))
        if metrics.get("tagged_coverage_pct") is not None
        else (tagged_count / universe_count * 100 if universe_count else 0.0)
    )
    name_count = len(generated_catalog.get("symbol_names", {}))
    name_coverage_pct = name_count / universe_count * 100 if universe_count else 0.0

    if not generated_tags or catalog_generated_at is None:
        findings.append(
            _finding(
                "critical",
                "catalog_missing",
                "标签目录",
                "自动标签目录缺失或尚未成功生成",
                "没有可审计的完整同步时间与自动标签集合。",
                "执行 `uv run ashare-pulse sync-tags`，成功后再复核来源状态。",
            )
        )
    elif catalog_age_days is not None and catalog_age_days > int(
        settings["generated_catalog_max_age_days"]
    ):
        findings.append(
            _finding(
                "warning",
                "catalog_stale",
                "标签目录",
                "自动标签目录已超过更新时限",
                f"最近同步距今 {catalog_age_days} 天，阈值为 "
                f"{int(settings['generated_catalog_max_age_days'])} 天。",
                "执行 `uv run ashare-pulse sync-tags` 并检查失败来源。",
            )
        )
    elif catalog_age_days is not None and catalog_age_days < -1:
        findings.append(
            _finding(
                "warning",
                "catalog_future_timestamp",
                "标签目录",
                "自动标签目录时间晚于巡检时间",
                f"目录时间为 {catalog_generated_at.isoformat()}。",
                "检查系统时区与标签同步主机时间。",
            )
        )

    if generated_tags and coverage_pct < float(settings["minimum_catalog_coverage_pct"]):
        findings.append(
            _finding(
                "critical",
                "catalog_coverage_low",
                "标签目录",
                "全市场标签覆盖率低于阈值",
                f"当前覆盖 {coverage_pct:.2f}%，阈值为 "
                f"{float(settings['minimum_catalog_coverage_pct']):.2f}%。",
                "重新同步标签，并定位缺失交易所或行情股票池来源。",
            )
        )
    if generated_tags and name_coverage_pct < float(settings["minimum_name_coverage_pct"]):
        findings.append(
            _finding(
                "warning",
                "name_coverage_low",
                "证券名称",
                "证券名称索引覆盖率低于阈值",
                f"当前覆盖 {name_coverage_pct:.2f}%，阈值为 "
                f"{float(settings['minimum_name_coverage_pct']):.2f}%。",
                "重新同步交易所名单与行情股票池，避免图谱只显示证券代码。",
            )
        )

    source_rows: list[dict[str, Any]] = []
    unhealthy_sources: list[str] = []
    for source in generated_catalog.get("sources", []):
        status = str(source.get("status") or "unknown")
        errors = [str(value) for value in source.get("errors", []) if value]
        row = {
            "id": str(source.get("id") or "unknown"),
            "label": str(source.get("label") or source.get("id") or "未知来源"),
            "status": status,
            "complete": bool(source.get("complete", False)),
            "tag_count": int(source.get("tag_count") or 0),
            "membership_count": int(source.get("membership_count") or 0),
            "preserved_tag_count": int(source.get("preserved_tag_count") or 0),
            "error_count": len(errors),
            "error_samples": errors[:2],
        }
        source_rows.append(row)
        if status not in {"success"}:
            unhealthy_sources.append(f"{row['label']}（{status}）")
    if generated_tags and not source_rows:
        findings.append(
            _finding(
                "warning",
                "source_manifest_missing",
                "数据来源",
                "标签目录缺少来源清单",
                "无法判断各公开来源本次同步是成功、降级还是使用缓存。",
                "使用当前版本重新执行标签同步，保留来源状态与错误证据。",
            )
        )
    elif unhealthy_sources:
        findings.append(
            _finding(
                "warning",
                "source_degraded",
                "数据来源",
                "部分标签来源同步失败或使用缓存",
                f"共 {len(unhealthy_sources)} 个来源不是完整成功状态。",
                "检查来源错误；在其他来源覆盖充分时保留缓存，不要直接清空旧标签。",
                examples=unhealthy_sources[:maximum],
            )
        )

    empty_tags = [tag for tag in enabled_tags if not tag.members]
    if empty_tags:
        findings.append(
            _finding(
                "warning",
                "empty_tags",
                "标签定义",
                "启用标签没有成员",
                f"共 {len(empty_tags)} 个启用标签为空，不能参与关联图谱或情绪分组。",
                "在标签后台补充成员，或暂时关闭无效标签。",
                examples=_tag_examples(empty_tags, maximum),
            )
        )

    incomplete_tags = [tag for tag in enabled_tags if not tag.source or not tag.updated_at]
    if incomplete_tags:
        findings.append(
            _finding(
                "warning",
                "tag_provenance_incomplete",
                "标签定义",
                "标签缺少来源或更新时间",
                f"共 {len(incomplete_tags)} 个标签的可追溯元数据不完整。",
                "补充 source 与 updated_at；无法确认来源时降低置信度。",
                examples=_tag_examples(incomplete_tags, maximum),
            )
        )

    stale_manual_tags: list[TagConfig] = []
    for tag in enabled_tags:
        if tag.generated:
            continue
        updated_at = _parse_date(tag.updated_at)
        if updated_at is None:
            continue
        age_days = (generated_at.date() - updated_at).days
        if age_days > int(settings["manual_tag_max_age_days"]):
            stale_manual_tags.append(tag)
    if stale_manual_tags:
        findings.append(
            _finding(
                "warning",
                "manual_tags_stale",
                "标签定义",
                "人工标签已超过复核时限",
                f"共 {len(stale_manual_tags)} 个非自动标签超过 "
                f"{int(settings['manual_tag_max_age_days'])} 天未更新。",
                "逐项核对公司业务与主题归属，确认后更新 updated_at。",
                examples=_tag_examples(stale_manual_tags, maximum),
            )
        )

    tag_catalog_settings = config.settings.get("tag_catalog", {})
    relationship_limit = int(tag_catalog_settings.get("relationship_max_members", 250))
    concept_limit = int(tag_catalog_settings.get("concept_relationship_max_members", 120))
    overwide_tags = [
        tag
        for tag in relationship_tags
        if len(tag.members) > (concept_limit if tag.category == "concept" else relationship_limit)
    ]
    if overwide_tags:
        findings.append(
            _finding(
                "warning",
                "relationship_tags_too_wide",
                "关系图谱",
                "过宽标签仍被允许生成关联标的",
                f"共 {len(overwide_tags)} 个标签超过成员上限，会稀释关联解释。",
                "关闭这些标签的 relationship_enabled，或拆分为更窄的业务标签。",
                examples=_tag_examples(overwide_tags, maximum),
            )
        )

    sector_by_symbol: dict[str, list[Any]] = {}
    for sector in config.sector_map().values():
        for member in sector.members:
            sector_by_symbol.setdefault(_symbol(member), []).append(sector)
    tags_by_symbol: dict[str, list[TagConfig]] = {}
    for tag in relationship_tags:
        for member in tag.members:
            tags_by_symbol.setdefault(_symbol(member), []).append(tag)

    holding_map = {_symbol(item.symbol): item for item in config.holdings}
    focus: dict[str, dict[str, Any]] = {}
    for symbol, holding in holding_map.items():
        focus[symbol] = {
            "symbol": symbol,
            "name": holding.name or names.get(symbol, symbol),
            "is_holding": True,
            "is_watching": False,
        }
    for item in watchlist:
        if not item.get("enabled", True) or not item.get("symbol"):
            continue
        symbol = _symbol(item["symbol"])
        row = focus.setdefault(
            symbol,
            {
                "symbol": symbol,
                "name": str(item.get("name") or names.get(symbol, symbol)),
                "is_holding": False,
                "is_watching": True,
            },
        )
        row["is_watching"] = True
        if row["name"] == symbol and item.get("name"):
            row["name"] = str(item["name"])

    benchmark_symbols = {
        _symbol(symbol) for symbol in config.settings.get("a_share", {}).get("market_etfs", [])
    }
    focus_rows: list[dict[str, Any]] = []
    for symbol in sorted(focus):
        base = focus[symbol]
        holding = holding_map.get(symbol)
        sectors = list(sector_by_symbol.get(symbol, []))
        if holding:
            known_ids = {sector.id for sector in sectors}
            sectors.extend(
                sector
                for sector_id in holding.sectors
                if (sector := config.sector_map().get(sector_id)) is not None
                and sector.id not in known_ids
            )
        tags = tags_by_symbol.get(symbol, [])
        peers: set[str] = set()
        theme_etfs: set[str] = set()
        for sector in sectors:
            peers.update(_symbol(member) for member in sector.members)
            theme_etfs.update(_symbol(etf) for etf in sector.etfs)
        for tag in tags:
            peers.update(_symbol(member) for member in tag.members)
        if holding:
            theme_etfs.update(_symbol(etf) for etf in holding.related_etfs)

        manual_count = 0
        for relation in config.manual_relationships:
            if not relation.enabled or _symbol(relation.owner_symbol) != symbol:
                continue
            target = _symbol(relation.symbol)
            manual_count += 1
            if "etf" in relation.relation_type.lower():
                theme_etfs.add(target)
            else:
                peers.add(target)
        peers.discard(symbol)
        peers.difference_update(theme_etfs)
        peers.difference_update(benchmark_symbols)

        issues: list[str] = []
        if not sectors:
            issues.append("未配置行业/板块")
        if len(tags) < int(settings["minimum_relationship_tags_per_focus"]):
            issues.append("缺少可生成关系的标签")
        if len(theme_etfs) < int(settings["minimum_sector_etfs_per_focus"]):
            issues.append("缺少主题ETF")
        if len(peers) < int(settings["minimum_theme_peers_per_focus"]):
            issues.append("同行/同标签标的过少")
        if base["name"] == symbol:
            issues.append("缺少证券名称")
        roles = []
        if base["is_holding"]:
            roles.append("持仓")
        if base["is_watching"]:
            roles.append("关注")
        focus_rows.append(
            {
                **base,
                "role": "+".join(roles),
                "status": "needs_update" if issues else "healthy",
                "sector_ids": [sector.id for sector in sectors],
                "sector_names": [sector.name for sector in sectors],
                "relationship_tag_count": len(tags),
                "relationship_tag_names": [tag.name for tag in tags[:maximum]],
                "theme_etf_count": len(theme_etfs),
                "theme_etfs": sorted(theme_etfs),
                "peer_count": len(peers),
                "manual_relationship_count": manual_count,
                "issue_count": len(issues),
                "issues": issues,
            }
        )

    incomplete_focus = [row for row in focus_rows if row["issues"]]
    if incomplete_focus:
        examples = [
            f"{row['name']}（{row['symbol']}）：{'、'.join(row['issues'])}"
            for row in incomplete_focus[:maximum]
        ]
        findings.append(
            _finding(
                "warning",
                "focus_graph_incomplete",
                "关注/持仓图谱",
                "部分关注或持仓标的的关系覆盖不完整",
                f"共 {len(incomplete_focus)}/{len(focus_rows)} 个重点标的需要补充。",
                "优先补全板块与主题ETF；再通过私人标签或人工关系修正业务关联。",
                examples=examples,
            )
        )

    sectors_without_etf = [sector for sector in config.sector_map().values() if not sector.etfs]
    if sectors_without_etf:
        findings.append(
            _finding(
                "warning",
                "sector_etf_missing",
                "关系图谱",
                "启用板块没有配置主题ETF",
                f"共 {len(sectors_without_etf)} 个板块缺少ETF映射。",
                "在 sectors.yaml 补充ETF；若确实没有合适ETF，保留说明并人工标注替代基准。",
                examples=[sector.name for sector in sectors_without_etf[:maximum]],
            )
        )

    referenced_etfs = set(benchmark_symbols)
    referenced_etfs.update(
        _symbol(etf) for sector in config.sector_map().values() for etf in sector.etfs
    )
    referenced_etfs.update(
        _symbol(etf) for holding in config.holdings for etf in holding.related_etfs
    )
    referenced_etfs.update(
        _symbol(relation.symbol)
        for relation in config.manual_relationships
        if relation.enabled and "etf" in relation.relation_type.lower()
    )
    missing_etf_names = sorted(symbol for symbol in referenced_etfs if symbol not in names)
    if missing_etf_names:
        findings.append(
            _finding(
                "warning",
                "etf_names_missing",
                "关系图谱",
                "部分ETF缺少展示名称",
                f"共 {len(missing_etf_names)} 只已配置ETF只能显示代码。",
                "在 a_share.asset_names 补充名称，或通过标签同步名称索引覆盖。",
                examples=missing_etf_names[:maximum],
            )
        )

    severity_counts = {
        severity: sum(1 for item in findings if item["severity"] == severity)
        for severity in ("critical", "warning", "info")
    }
    needs_update = severity_counts["critical"] + severity_counts["warning"] > 0
    recommended_actions: list[dict[str, str]] = []
    finding_codes = {item["code"] for item in findings}
    if finding_codes & {
        "catalog_missing",
        "catalog_stale",
        "catalog_coverage_low",
        "name_coverage_low",
        "source_manifest_missing",
    }:
        recommended_actions.append(
            {
                "priority": "P0" if severity_counts["critical"] else "P1",
                "title": "刷新自动标签目录",
                "detail": "执行 `uv run ashare-pulse sync-tags`；失败来源应保留旧缓存并记录原因。",
            }
        )
    if "source_degraded" in finding_codes:
        recommended_actions.append(
            {
                "priority": "P1",
                "title": "复核降级来源",
                "detail": (
                    "先查看来源错误和现有多源覆盖；确需刷新时再执行 "
                    "`uv run ashare-pulse sync-tags`，不得清空有效缓存。"
                ),
            }
        )
    if finding_codes & {
        "empty_tags",
        "tag_provenance_incomplete",
        "manual_tags_stale",
        "relationship_tags_too_wide",
    }:
        recommended_actions.append(
            {
                "priority": "P1",
                "title": "复核标签定义",
                "detail": "在标签后台处理成员、来源、更新时间与是否参与关系图谱。",
            }
        )
    if finding_codes & {
        "focus_graph_incomplete",
        "sector_etf_missing",
        "etf_names_missing",
    }:
        recommended_actions.append(
            {
                "priority": "P1",
                "title": "补齐重点标的图谱",
                "detail": (
                    "检查板块、主题ETF、同标签标的与人工关系；宽基指数只作基准，不替代主题ETF。"
                ),
            }
        )
    if not recommended_actions:
        recommended_actions.append(
            {
                "priority": "P2",
                "title": "保持当前配置",
                "detail": "本次未发现达到阈值的更新项，下一次巡检继续复核。",
            }
        )

    return {
        "job": "taxonomy_audit",
        "generated_at": generated_at.isoformat(),
        "as_of_date": generated_at.date().isoformat(),
        "sop_version": config.settings.get("sop_version", "unversioned"),
        "audit_summary": {
            "status": "needs_update" if needs_update else "healthy",
            "critical_count": severity_counts["critical"],
            "warning_count": severity_counts["warning"],
            "info_count": severity_counts["info"],
            "finding_count": len(findings),
            "focus_count": len(focus_rows),
            "focus_needs_update_count": len(incomplete_focus),
            "source_count": len(source_rows),
            "source_degraded_count": len(unhealthy_sources),
        },
        "catalog": {
            "generated_at": generated_catalog.get("generated_at"),
            "age_days": catalog_age_days,
            "tag_count": int(metrics.get("tag_count") or len(generated_tags)),
            "effective_enabled_tag_count": len(enabled_tags),
            "membership_count": int(metrics.get("membership_count") or 0),
            "universe_symbol_count": universe_count,
            "tagged_symbol_count": tagged_count,
            "tagged_coverage_pct": round(coverage_pct, 2),
            "name_count": name_count,
            "name_coverage_pct": round(name_coverage_pct, 2),
            "relationship_enabled_tag_count": len(relationship_tags),
        },
        "sources": source_rows,
        "focus_assets": focus_rows,
        "findings": findings,
        "recommended_actions": recommended_actions,
        "methodology": {
            "mode": "只读巡检，不自动修改标签、板块、ETF或人工关系",
            "catalog_max_age_days": int(settings["generated_catalog_max_age_days"]),
            "manual_tag_max_age_days": int(settings["manual_tag_max_age_days"]),
            "minimum_catalog_coverage_pct": float(settings["minimum_catalog_coverage_pct"]),
            "minimum_name_coverage_pct": float(settings["minimum_name_coverage_pct"]),
            "minimum_relationship_tags_per_focus": int(
                settings["minimum_relationship_tags_per_focus"]
            ),
            "minimum_theme_peers_per_focus": int(settings["minimum_theme_peers_per_focus"]),
            "minimum_sector_etfs_per_focus": int(settings["minimum_sector_etfs_per_focus"]),
        },
        "errors": [],
    }
