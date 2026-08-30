from pathlib import Path

from ashare_pulse.admin.relationship_graph import (
    build_relationship_graph,
    search_securities,
)
from ashare_pulse.config import load_config


def _graph_config(tmp_path: Path) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text(
        """data_dir: data
a_share:
  market_etfs: [sh510500]
  asset_names: {sh510300: 科技ETF, sh510500: 中证500ETF}
""",
        encoding="utf-8",
    )
    (config_dir / "portfolio.yaml").write_text(
        "holdings: [{symbol: sh600001, name: 中心股票, sectors: [tech]}]\n",
        encoding="utf-8",
    )
    (config_dir / "sectors.yaml").write_text(
        "sectors: [{id: tech, name: 科技, members: [sh600001, sh600002], etfs: [sh510300]}]\n",
        encoding="utf-8",
    )
    (config_dir / "relationships.yaml").write_text(
        """relationships:
  - owner_symbol: sh600001
    symbol: sh600002
    relation_type: sibling
    note: 人工复核过的兄弟标的
""",
        encoding="utf-8",
    )
    (config_dir / "tags.yaml").write_text("tags: []\n", encoding="utf-8")
    return config_dir


def test_relationship_graph_scores_and_keeps_evidence(tmp_path: Path) -> None:
    config = load_config(_graph_config(tmp_path))
    tags = [
        {
            "id": "industry_tech",
            "name": "科技",
            "category": "industry",
            "source": "source_a",
            "confidence": "high",
            "enabled": True,
            "relationship_enabled": True,
            "members": ["sh600001", "sh600002"],
        },
        {
            "id": "concept_compute",
            "name": "算力",
            "category": "concept",
            "source": "source_b",
            "enabled": True,
            "relationship_enabled": True,
            "members": ["sh600001", "sh600002"],
        },
        {
            "id": "industry_tech_second_source",
            "name": "科技",
            "category": "industry",
            "source": "source_c",
            "confidence": "medium",
            "enabled": True,
            "relationship_enabled": True,
            "members": ["sh600001", "sh600002"],
        },
    ]
    names = {
        "sh600001": "中心股票",
        "sh600002": "兄弟股票",
        "sh510300": "科技ETF",
        "sh510500": "中证500ETF",
    }

    graph = build_relationship_graph(config, "sh600001", names=names, tags=tags)

    assets = {item["symbol"]: item for item in graph["assets"]}
    assert assets["sh600002"]["score"] == 100
    assert set(assets["sh600002"]["relation_types"]) == {
        "sector_peer",
        "tag_peer",
        "sibling",
    }
    assert any(item["label"] == "人工确认 · 兄弟标的" for item in assets["sh600002"]["evidence"])
    tag_evidence = {
        item["label"]: item["points"]
        for item in assets["sh600002"]["evidence"]
        if item["kind"] == "tag_peer"
    }
    assert tag_evidence == {
        "共享行业标签 · 科技": 34.0,
        "共享概念标签 · 算力": 9.0,
    }
    assert assets["sh510300"]["score"] == 68
    assert assets["sh510300"]["score_label"] == "强关联"
    assert assets["sh510500"]["score"] == 18
    assert assets["sh510500"]["score_label"] == "观察基准"
    assert graph["score_definition"]["note"].startswith("衡量已登记语义关系")
    assert graph["filter_counts"]["etf"] == 2


def test_relationship_graph_works_for_non_holding_sector_member(tmp_path: Path) -> None:
    config = load_config(_graph_config(tmp_path))
    graph = build_relationship_graph(
        config,
        "sh600002",
        names={"sh600001": "中心股票", "sh600002": "兄弟股票"},
        tags=[],
    )

    assert graph["root"]["name"] == "兄弟股票"
    assert any(item["symbol"] == "sh600001" for item in graph["assets"])
    assert any(hub["label"] == "科技" for hub in graph["hubs"])


def test_security_search_prioritizes_exact_name_and_code() -> None:
    names = {"sh600001": "中心股票", "sz000001": "中心银行"}

    assert search_securities(names, "中心股票")[0]["symbol"] == "sh600001"
    assert search_securities(names, "000001")[0]["symbol"] == "sz000001"
