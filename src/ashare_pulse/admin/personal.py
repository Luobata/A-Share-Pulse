from __future__ import annotations

import re
import threading
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from ashare_pulse.config import TagConfig, load_config
from ashare_pulse.providers.tencent import normalize_cn_symbol
from ashare_pulse.tag_sync import read_generated_catalog

_TAG_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_SYMBOL = re.compile(r"^(sh|sz|bj)\d{6}$")


def _document(path: Path, root_key: str) -> dict[str, Any]:
    if not path.exists():
        return {root_key: []}
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"无法读取 {path.name}: {exc}") from exc
    if not isinstance(value, dict) or not isinstance(value.get(root_key, []), list):
        raise ValueError(f"{path.name} 的 {root_key} 必须是列表")
    return value


def _write_document(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    temporary.replace(path)


def _normalized_symbol(value: str) -> str:
    normalized = normalize_cn_symbol(value)
    if not _SYMBOL.fullmatch(normalized):
        raise ValueError("证券代码必须包含 6 位数字")
    return normalized


def _tag_to_dict(tag: TagConfig) -> dict[str, Any]:
    return {
        "id": tag.id,
        "name": tag.name,
        "category": tag.category,
        "description": tag.description or "",
        "members": list(tag.members),
        "member_count": len(tag.members),
        "source": tag.source or "",
        "source_url": tag.source_url or "",
        "external_id": tag.external_id or "",
        "taxonomy": tag.taxonomy or "",
        "confidence": tag.confidence or "",
        "updated_at": tag.updated_at or "",
        "generated": tag.generated,
        "enabled": tag.enabled,
        "relationship_enabled": tag.relationship_enabled,
        "sentiment_enabled": tag.sentiment_enabled,
    }


class PersonalConfigStore:
    """Atomic, local-only persistence for watchlist items and tag overrides."""

    def __init__(self, config_dir: Path) -> None:
        self.config_dir = config_dir.resolve()
        self.watchlist_path = self.config_dir / "watchlist.local.yaml"
        self.base_tags_path = self.config_dir / "tags.yaml"
        self.local_tags_path = self.config_dir / "tags.local.yaml"
        self._lock = threading.RLock()

    def _public_tag_map(self) -> dict[str, dict[str, Any]]:
        document = _document(self.base_tags_path, "tags")
        return {
            str(item["id"]): item
            for item in document.get("tags", [])
            if isinstance(item, dict) and item.get("id")
        }

    def _generated_tag_map(self) -> dict[str, dict[str, Any]]:
        document = read_generated_catalog(self.config_dir)
        return {
            str(item["id"]): item
            for item in document.get("tags", [])
            if isinstance(item, dict) and item.get("id")
        }

    def _base_tag_map(self) -> dict[str, dict[str, Any]]:
        return {**self._generated_tag_map(), **self._public_tag_map()}

    def _local_tag_document(self) -> dict[str, Any]:
        return _document(self.local_tags_path, "tags")

    def list_tags(self) -> list[dict[str, Any]]:
        config = load_config(self.config_dir)
        public_ids = set(self._public_tag_map())
        generated_ids = set(self._generated_tag_map())
        local_ids = {
            str(item["id"])
            for item in self._local_tag_document().get("tags", [])
            if isinstance(item, dict) and item.get("id")
        }
        return [
            {
                **_tag_to_dict(tag),
                "origin": (
                    "公共基线"
                    if tag.id in public_ids
                    else ("自动同步" if tag.id in generated_ids else "私人标签")
                ),
                "has_local_override": tag.id in local_ids,
            }
            for tag in config.tags
        ]

    def security_name_map(self) -> dict[str, str]:
        document = read_generated_catalog(self.config_dir)
        names = {
            _normalized_symbol(symbol): str(name).strip()
            for symbol, name in document.get("symbol_names", {}).items()
            if symbol and str(name).strip()
        }
        config = load_config(self.config_dir)
        names.update(
            {
                _normalized_symbol(symbol): str(name).strip()
                for symbol, name in config.settings.get("a_share", {})
                .get("asset_names", {})
                .items()
                if symbol and str(name).strip()
            }
        )
        for holding in config.holdings:
            if holding.name:
                names[_normalized_symbol(holding.symbol)] = holding.name
        for item in self.list_watchlist():
            if item.get("name"):
                names[item["symbol"]] = str(item["name"])
        return names

    def _effective_tag(self, tag_id: str) -> dict[str, Any] | None:
        return next((tag for tag in self.list_tags() if tag["id"] == tag_id), None)

    def _write_effective_tag(self, desired: dict[str, Any]) -> None:
        tag_id = str(desired["id"])
        base = self._base_tag_map().get(tag_id)
        local_document = self._local_tag_document()
        entries = [
            item
            for item in local_document.get("tags", [])
            if not isinstance(item, dict) or str(item.get("id")) != tag_id
        ]
        desired_members = list(
            dict.fromkeys(_normalized_symbol(value) for value in desired.get("members", []))
        )
        if base is None:
            override = {
                "id": tag_id,
                "name": str(desired["name"]).strip(),
                "category": str(desired.get("category") or "feature").strip(),
                "description": str(desired.get("description") or "").strip(),
                "source": str(desired.get("source") or "personal_admin").strip(),
                "updated_at": str(desired.get("updated_at") or date.today().isoformat()),
                "enabled": bool(desired.get("enabled", True)),
                "relationship_enabled": bool(desired.get("relationship_enabled", True)),
                "sentiment_enabled": bool(desired.get("sentiment_enabled", True)),
                "members": desired_members,
            }
            entries.append(override)
        else:
            base_members = {_normalized_symbol(value) for value in base.get("members", []) if value}
            desired_set = set(desired_members)
            override: dict[str, Any] = {"id": tag_id}
            scalar_defaults = {
                "name": str(base.get("name") or ""),
                "category": str(base.get("category") or "feature"),
                "description": str(base.get("description") or ""),
                "source": str(base.get("source") or ""),
                "enabled": bool(base.get("enabled", True)),
                "relationship_enabled": bool(base.get("relationship_enabled", True)),
                "sentiment_enabled": bool(base.get("sentiment_enabled", True)),
            }
            for key, default in scalar_defaults.items():
                value = desired.get(key, default)
                if value != default:
                    override[key] = value
            additions = sorted(desired_set - base_members)
            removals = sorted(base_members - desired_set)
            if additions:
                override["add_members"] = additions
            if removals:
                override["remove_members"] = removals
            if len(override) > 1:
                override["updated_at"] = str(desired.get("updated_at") or date.today().isoformat())
                entries.append(override)
        _write_document(self.local_tags_path, {"tags": entries})

    def upsert_tag(self, tag_id: str | None, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            resolved_id = str(tag_id or payload.get("id") or "").strip().lower()
            if not _TAG_ID.fullmatch(resolved_id):
                raise ValueError("标签 ID 只能使用小写字母、数字、下划线或连字符")
            name = str(payload.get("name") or "").strip()
            if not name:
                raise ValueError("标签名称不能为空")
            existing = self._effective_tag(resolved_id)
            if tag_id is None and existing is not None:
                raise ValueError("标签 ID 已存在")
            members = payload.get("members", existing.get("members", []) if existing else [])
            if not isinstance(members, list):
                raise ValueError("标签成员必须是列表")
            desired = {
                "id": resolved_id,
                "name": name,
                "category": str(payload.get("category") or "feature").strip(),
                "description": str(payload.get("description") or "").strip(),
                "source": str(payload.get("source") or "personal_admin").strip(),
                "updated_at": date.today().isoformat(),
                "enabled": bool(payload.get("enabled", True)),
                "relationship_enabled": bool(
                    payload.get(
                        "relationship_enabled",
                        existing.get("relationship_enabled", True) if existing else True,
                    )
                ),
                "sentiment_enabled": bool(
                    payload.get(
                        "sentiment_enabled",
                        existing.get("sentiment_enabled", True) if existing else True,
                    )
                ),
                "members": members,
            }
            self._write_effective_tag(desired)
            result = self._effective_tag(resolved_id)
            if result is None:
                raise RuntimeError("标签写入后未能重新载入")
            return result

    def delete_tag(self, tag_id: str) -> None:
        with self._lock:
            existing = self._effective_tag(tag_id)
            if existing is None:
                raise KeyError(tag_id)
            if tag_id in self._base_tag_map():
                self._write_effective_tag({**existing, "enabled": False})
            else:
                local_document = self._local_tag_document()
                remaining = [
                    item
                    for item in local_document.get("tags", [])
                    if not isinstance(item, dict) or str(item.get("id")) != tag_id
                ]
                _write_document(self.local_tags_path, {"tags": remaining})
            watchlist = self.list_watchlist()
            changed = False
            for item in watchlist:
                if tag_id in item.get("tags", []):
                    item["tags"] = [value for value in item["tags"] if value != tag_id]
                    item["managed_tags"] = [
                        value for value in item.get("managed_tags", []) if value != tag_id
                    ]
                    changed = True
            if changed:
                _write_document(self.watchlist_path, {"watchlist": watchlist})

    def list_watchlist(self) -> list[dict[str, Any]]:
        document = _document(self.watchlist_path, "watchlist")
        rows: list[dict[str, Any]] = []
        for item in document.get("watchlist", []):
            if not isinstance(item, dict) or not item.get("symbol"):
                continue
            try:
                symbol = _normalized_symbol(str(item["symbol"]))
            except ValueError:
                continue
            rows.append(
                {
                    "symbol": symbol,
                    "name": str(item.get("name") or symbol),
                    "note": str(item.get("note") or ""),
                    "tags": list(dict.fromkeys(str(value) for value in item.get("tags", []))),
                    "managed_tags": list(
                        dict.fromkeys(str(value) for value in item.get("managed_tags", []))
                    ),
                    "enabled": bool(item.get("enabled", True)),
                    "added_at": str(item.get("added_at") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                }
            )
        return sorted(
            rows,
            key=lambda item: (not item["enabled"], item["added_at"], item["symbol"]),
        )

    def upsert_watchlist(
        self,
        payload: dict[str, Any],
        *,
        original_symbol: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            symbol = _normalized_symbol(str(payload.get("symbol") or ""))
            original = _normalized_symbol(original_symbol) if original_symbol else symbol
            tags = list(dict.fromkeys(str(value).strip() for value in payload.get("tags", [])))
            known_tags = {item["id"] for item in self.list_tags() if item["enabled"]}
            unknown = set(tags) - known_tags
            if unknown:
                raise ValueError(f"未知或已停用标签: {', '.join(sorted(unknown))}")
            rows = self.list_watchlist()
            existing = next((item for item in rows if item["symbol"] == original), None)
            if original != symbol and any(item["symbol"] == symbol for item in rows):
                raise ValueError("该证券已在关注列表中")
            now = date.today().isoformat()
            old_tags = set(existing.get("tags", [])) if existing else set()
            old_managed = set(existing.get("managed_tags", [])) if existing else set()
            new_managed: set[str] = set()
            for tag_id in old_tags | set(tags):
                tag = self._effective_tag(tag_id)
                if tag is None:
                    continue
                members = set(tag["members"])
                if tag_id in old_managed and (tag_id not in tags or original != symbol):
                    members.discard(original)
                if tag_id in tags:
                    if original == symbol and tag_id in old_managed:
                        new_managed.add(tag_id)
                    elif symbol not in members:
                        members.add(symbol)
                        new_managed.add(tag_id)
                self._write_effective_tag({**tag, "members": sorted(members)})

            row = {
                "symbol": symbol,
                "name": str(payload.get("name") or symbol).strip(),
                "note": str(payload.get("note") or "").strip(),
                "tags": tags,
                "managed_tags": sorted(new_managed),
                "enabled": bool(payload.get("enabled", True)),
                "added_at": existing.get("added_at") if existing else now,
                "updated_at": now,
            }
            rows = [item for item in rows if item["symbol"] != original]
            rows.append(row)
            _write_document(self.watchlist_path, {"watchlist": rows})
            return row

    def delete_watchlist(self, symbol: str) -> None:
        with self._lock:
            normalized = _normalized_symbol(symbol)
            rows = self.list_watchlist()
            existing = next((item for item in rows if item["symbol"] == normalized), None)
            if existing is None:
                raise KeyError(normalized)
            remaining = [item for item in rows if item["symbol"] != normalized]
            _write_document(self.watchlist_path, {"watchlist": remaining})
            for tag_id in existing.get("managed_tags", []):
                tag = self._effective_tag(tag_id)
                if tag is None:
                    continue
                members = [value for value in tag["members"] if value != normalized]
                self._write_effective_tag({**tag, "members": members})

    def tag_sync_status(self) -> dict[str, Any]:
        document = read_generated_catalog(self.config_dir)
        return {
            key: value for key, value in document.items() if key not in {"tags", "symbol_names"}
        }
