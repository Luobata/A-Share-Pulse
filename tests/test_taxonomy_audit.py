from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ashare_pulse.analysis.taxonomy_audit import audit_taxonomy_and_graph
from ashare_pulse.config import AppConfig, HoldingConfig, SectorConfig, TagConfig

NOW = datetime(2026, 8, 30, 16, 30, tzinfo=ZoneInfo("Asia/Shanghai"))


def _config(tmp_path: Path, *, complete: bool) -> AppConfig:
    if complete:
        holdings = (HoldingConfig("sh600001", "持仓样本", sectors=("chips",)),)
        sectors = (
            SectorConfig(
                id="chips",
                name="芯片",
                members=("sh600001", "sh600002", "sh600003", "sh600004"),
                etfs=("sh512480",),
            ),
        )
        tags = (
            TagConfig(
                id="chip_product",
                name="芯片产品",
                category="product",
                source="manual_seed",
                updated_at="2026-08-30",
                members=("sh600001", "sh600002", "sh600003", "sh600004"),
            ),
        )
    else:
        holdings = (HoldingConfig("sh600001", "持仓样本"),)
        sectors = ()
        tags = (TagConfig(id="empty", name="空标签"),)
    return AppConfig(
        config_dir=tmp_path,
        data_dir=tmp_path / "data",
        timezone="Asia/Shanghai",
        settings={
            "sop_version": "1.5.0",
            "a_share": {
                "market_etfs": ["sh510300"],
                "asset_names": {
                    "sh510300": "沪深300ETF",
                    "sh512480": "半导体ETF",
                },
            },
            "tag_catalog": {
                "relationship_max_members": 250,
                "concept_relationship_max_members": 120,
            },
            "analysis": {"taxonomy_audit": {"generated_catalog_max_age_days": 7}},
        },
        holdings=holdings,
        sectors=sectors,
        tags=tags,
    )


def _healthy_catalog() -> dict[str, object]:
    names = {f"sh60000{value}": f"样本{value}" for value in range(1, 5)}
    return {
        "generated_at": "2026-08-30T16:00:00+08:00",
        "tags": [{"id": "auto_sample", "members": list(names)}],
        "symbol_names": names,
        "metrics": {
            "tag_count": 1,
            "membership_count": 4,
            "universe_symbol_count": 4,
            "tagged_symbol_count": 4,
            "tagged_coverage_pct": 100,
        },
        "sources": [
            {
                "id": "official_exchange",
                "label": "交易所名单",
                "status": "success",
                "complete": True,
                "tag_count": 1,
                "membership_count": 4,
                "errors": [],
            }
        ],
    }


def test_taxonomy_audit_is_healthy_when_catalog_and_focus_graph_are_complete(
    tmp_path: Path,
) -> None:
    result = audit_taxonomy_and_graph(
        _config(tmp_path, complete=True),
        generated_catalog=_healthy_catalog(),
        generated_at=NOW,
    )

    assert result["audit_summary"]["status"] == "healthy"
    assert result["findings"] == []
    assert result["focus_assets"][0]["theme_etf_count"] == 1
    assert result["focus_assets"][0]["peer_count"] == 3
    assert result["recommended_actions"][0]["title"] == "保持当前配置"


def test_taxonomy_audit_flags_stale_degraded_catalog_and_graph_gaps(tmp_path: Path) -> None:
    catalog = _healthy_catalog()
    catalog["generated_at"] = "2026-08-10T16:00:00+08:00"
    catalog["symbol_names"] = {"sh600001": "持仓样本"}
    catalog["metrics"] = {
        "tag_count": 1,
        "membership_count": 1,
        "universe_symbol_count": 4,
        "tagged_symbol_count": 2,
        "tagged_coverage_pct": 50,
    }
    catalog["sources"] = [
        {
            "id": "third_party",
            "label": "第三方概念",
            "status": "cached",
            "complete": False,
            "tag_count": 1,
            "preserved_tag_count": 1,
            "errors": ["访问受限"],
        }
    ]

    result = audit_taxonomy_and_graph(
        _config(tmp_path, complete=False),
        generated_catalog=catalog,
        watchlist=[{"symbol": "sz000002", "name": "关注样本", "enabled": True}],
        generated_at=NOW,
    )
    codes = {item["code"] for item in result["findings"]}

    assert result["audit_summary"]["status"] == "needs_update"
    assert {
        "catalog_stale",
        "catalog_coverage_low",
        "name_coverage_low",
        "source_degraded",
        "empty_tags",
        "tag_provenance_incomplete",
        "focus_graph_incomplete",
    } <= codes
    assert result["audit_summary"]["focus_needs_update_count"] == 2
    assert {item["title"] for item in result["recommended_actions"]} == {
        "刷新自动标签目录",
        "复核降级来源",
        "复核标签定义",
        "补齐重点标的图谱",
    }
