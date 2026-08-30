from pathlib import Path

import yaml

from ashare_pulse.admin.personal import PersonalConfigStore


def _config_dir(tmp_path: Path) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text(
        "timezone: Asia/Shanghai\ndata_dir: data\n",
        encoding="utf-8",
    )
    (config_dir / "portfolio.yaml").write_text("holdings: []\n", encoding="utf-8")
    (config_dir / "sectors.yaml").write_text("sectors: []\n", encoding="utf-8")
    (config_dir / "relationships.yaml").write_text("relationships: []\n", encoding="utf-8")
    (config_dir / "tags.yaml").write_text(
        """tags:
  - id: base_tag
    name: 公共标签
    category: concept
    source: public_seed
    enabled: true
    members: [sh600001]
""",
        encoding="utf-8",
    )
    return config_dir


def test_personal_store_syncs_watchlist_and_tag_members(tmp_path: Path) -> None:
    config_dir = _config_dir(tmp_path)
    store = PersonalConfigStore(config_dir)
    store.upsert_tag(
        None,
        {
            "id": "focus_game",
            "name": "游戏观察",
            "category": "personal",
            "members": [],
            "enabled": True,
        },
    )

    item = store.upsert_watchlist(
        {
            "symbol": "002558",
            "name": "巨人网络",
            "note": "观察游戏板块联动",
            "tags": ["base_tag", "focus_game"],
            "enabled": True,
        }
    )
    assert item["symbol"] == "sz002558"
    tag_map = {tag["id"]: tag for tag in store.list_tags()}
    assert "sz002558" in tag_map["base_tag"]["members"]
    assert "sz002558" in tag_map["focus_game"]["members"]

    updated = store.upsert_watchlist(
        {
            "symbol": "002602",
            "name": "世纪华通",
            "tags": ["focus_game"],
            "enabled": True,
        },
        original_symbol="sz002558",
    )
    assert updated["symbol"] == "sz002602"
    tag_map = {tag["id"]: tag for tag in store.list_tags()}
    assert "sz002558" not in tag_map["base_tag"]["members"]
    assert "sz002558" not in tag_map["focus_game"]["members"]
    assert "sz002602" in tag_map["focus_game"]["members"]

    store.delete_watchlist("002602")
    assert store.list_watchlist() == []
    tag_map = {tag["id"]: tag for tag in store.list_tags()}
    assert "sz002602" not in tag_map["focus_game"]["members"]


def test_public_tag_edits_are_saved_as_local_deltas(tmp_path: Path) -> None:
    config_dir = _config_dir(tmp_path)
    store = PersonalConfigStore(config_dir)

    result = store.upsert_tag(
        "base_tag",
        {
            "name": "公共标签",
            "category": "concept",
            "description": "本地修订",
            "source": "public_seed",
            "members": ["600002"],
            "enabled": True,
        },
    )
    assert result["members"] == ["sh600002"]
    local = yaml.safe_load((config_dir / "tags.local.yaml").read_text(encoding="utf-8"))
    override = local["tags"][0]
    assert override["add_members"] == ["sh600002"]
    assert override["remove_members"] == ["sh600001"]
    assert "members" not in override

    store.delete_tag("base_tag")
    disabled = next(tag for tag in store.list_tags() if tag["id"] == "base_tag")
    assert disabled["enabled"] is False


def test_removing_watchlist_preserves_preexisting_public_tag_member(tmp_path: Path) -> None:
    config_dir = _config_dir(tmp_path)
    store = PersonalConfigStore(config_dir)
    store.upsert_watchlist(
        {
            "symbol": "600001",
            "name": "公共成员",
            "tags": ["base_tag"],
            "enabled": True,
        }
    )

    item = store.list_watchlist()[0]
    assert item["managed_tags"] == []
    store.delete_watchlist("sh600001")

    base_tag = next(tag for tag in store.list_tags() if tag["id"] == "base_tag")
    assert base_tag["members"] == ["sh600001"]
