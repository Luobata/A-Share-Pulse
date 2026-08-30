import json
from pathlib import Path

import pytest

from ashare_pulse.config import ConfigError, load_config


def _write_config(root: Path, sector_reference: str = "technology") -> Path:
    config = root / "config"
    config.mkdir()
    (config / "settings.yaml").write_text(
        "timezone: Asia/Shanghai\ndata_dir: runtime-data\n", encoding="utf-8"
    )
    (config / "portfolio.yaml").write_text(
        f"""
holdings:
  - symbol: sh600519
    cost: 1000
    sectors: [{sector_reference}]
    related_etfs: [sh510300]
""",
        encoding="utf-8",
    )
    (config / "sectors.yaml").write_text(
        """
sectors:
  - id: technology
    name: 科技
    enabled: true
    members: [sh688981]
    etfs: [sh512480]
""",
        encoding="utf-8",
    )
    return config


def test_load_config_resolves_paths_and_relations(tmp_path: Path) -> None:
    config = load_config(_write_config(tmp_path))
    assert config.data_dir == (tmp_path / "runtime-data").resolve()
    assert config.holdings[0].symbol == "sh600519"
    assert config.holdings[0].sectors == ("technology",)
    assert config.sector_map()["technology"].members == ("sh688981",)


def test_unknown_sector_reference_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="不存在的板块"):
        load_config(_write_config(tmp_path, sector_reference="missing"))


def test_local_portfolio_overrides_tracked_template(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path)
    (config_dir / "portfolio.local.yaml").write_text(
        "holdings: [{symbol: sz000001, sectors: [technology]}]\n", encoding="utf-8"
    )

    config = load_config(config_dir)

    assert [item.symbol for item in config.holdings] == ["sz000001"]


def test_manual_relationships_are_loaded(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path)
    (config_dir / "relationships.yaml").write_text(
        """
relationships:
  - owner_symbol: sh600519
    symbol: sh601318
    relation_type: sibling
    tags: [manual]
""",
        encoding="utf-8",
    )

    config = load_config(config_dir)

    assert config.manual_relationships[0].relation_type == "sibling"
    assert config.manual_relationships[0].tags == ("manual",)


def test_independent_tags_merge_local_additions_and_removals(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path)
    (config_dir / "tags.yaml").write_text(
        "tags: [{id: cpo, name: CPO, category: concept, members: [sh600519, sh688981]}]\n",
        encoding="utf-8",
    )
    (config_dir / "tags.local.yaml").write_text(
        "tags: [{id: cpo, add_members: [sz000001], remove_members: [sh688981]}]\n",
        encoding="utf-8",
    )

    config = load_config(config_dir)

    assert config.tag_map()["cpo"].members == ("sh600519", "sz000001")


def test_generated_tags_load_before_local_overrides(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path)
    (config_dir / "tags.yaml").write_text("tags: []\n", encoding="utf-8")
    (config_dir / "tags.generated.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "generated_at": "2026-08-30T12:00:00+08:00",
                "metrics": {"tag_count": 1},
                "tags": [
                    {
                        "id": "auto_sina_concept_game",
                        "name": "网络游戏",
                        "category": "concept",
                        "source": "sina_concept",
                        "generated": True,
                        "relationship_enabled": True,
                        "sentiment_enabled": True,
                        "members": ["sz002558", "sz002602"],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (config_dir / "tags.local.yaml").write_text(
        """tags:
  - id: auto_sina_concept_game
    remove_members: [sz002602]
    relationship_enabled: false
""",
        encoding="utf-8",
    )

    config = load_config(config_dir)
    tag = config.tag_map()["auto_sina_concept_game"]

    assert tag.generated is True
    assert tag.members == ("sz002558",)
    assert tag.relationship_enabled is False
    assert config.tag_catalog_metadata["metrics"]["tag_count"] == 1
