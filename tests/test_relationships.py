from pathlib import Path

from ashare_pulse.analysis.relationships import build_relationship_catalog
from ashare_pulse.config import load_config


def test_relationship_catalog_merges_system_and_manual_tags(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text(
        "data_dir: data\na_share: {market_etfs: [sh510500, sh512100]}\n",
        encoding="utf-8",
    )
    (config_dir / "portfolio.yaml").write_text(
        "holdings: [{symbol: sh600001, sectors: [tech]}]\n", encoding="utf-8"
    )
    (config_dir / "sectors.yaml").write_text(
        "sectors: [{id: tech, name: 科技, members: [sh600001, sh600002], etfs: [sh510300]}]\n",
        encoding="utf-8",
    )
    (config_dir / "relationships.yaml").write_text(
        """
relationships:
  - owner_symbol: sh600001
    symbol: sh600002
    relation_type: sibling
    tags: [manual]
""",
        encoding="utf-8",
    )
    (config_dir / "tags.yaml").write_text(
        """tags:
  - {id: cpo, name: CPO, members: [sh600001, sh600002]}
  - {id: broad, name: 宽泛标签, relationship_enabled: false, members: [sh600001, sh600003]}
""",
        encoding="utf-8",
    )
    config = load_config(config_dir)

    catalog = build_relationship_catalog(config, {"tech": ["sh600001", "sh600002"]})

    peer = next(item for item in catalog["sh600001"] if item["symbol"] == "sh600002")
    etf = next(item for item in catalog["sh600001"] if item["symbol"] == "sh510300")
    benchmarks = {
        item["symbol"]
        for item in catalog["sh600001"]
        if "market_benchmark" in item["relation_types"]
    }
    assert set(peer["relation_types"]) == {"sector_peer", "tag_peer", "sibling"}
    assert set(peer["sources"]) == {"system", "tag_system", "manual"}
    assert peer["tag_ids"] == ["cpo"]
    assert not any(item["symbol"] == "sh600003" for item in catalog["sh600001"])
    assert etf["relation_types"] == ["sector_etf"]
    assert benchmarks == {"sh510500", "sh512100"}
