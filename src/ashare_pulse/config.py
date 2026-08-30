from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    """Raised when configuration cannot be loaded or validated."""


@dataclass(frozen=True, slots=True)
class HoldingConfig:
    symbol: str
    name: str | None = None
    cost: float | None = None
    shares: float | None = None
    sectors: tuple[str, ...] = ()
    related_etfs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SectorConfig:
    id: str
    name: str
    enabled: bool = True
    auto_discover: bool = False
    eastmoney_board: str | None = None
    members: tuple[str, ...] = ()
    etfs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RelationshipConfig:
    owner_symbol: str
    symbol: str
    relation_type: str = "manual"
    label: str | None = None
    tags: tuple[str, ...] = ()
    note: str | None = None
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class AppConfig:
    config_dir: Path
    data_dir: Path
    timezone: str
    settings: dict[str, Any] = field(compare=False)
    holdings: tuple[HoldingConfig, ...] = ()
    sectors: tuple[SectorConfig, ...] = ()
    manual_relationships: tuple[RelationshipConfig, ...] = ()

    @property
    def database_path(self) -> Path:
        return self.data_dir / "pulse.duckdb"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    def sector_map(self) -> dict[str, SectorConfig]:
        return {sector.id: sector for sector in self.sectors if sector.enabled}


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"缺少配置文件: {path}")
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 格式错误 {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigError(f"配置文件顶层必须是对象: {path}")
    return value


def _as_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f"期望列表，实际为: {type(value).__name__}")
    return tuple(str(item).strip() for item in value if str(item).strip())


def load_config(config_dir: str | Path | None = None) -> AppConfig:
    resolved_config_dir = (
        Path(config_dir or os.getenv("PULSE_CONFIG_DIR", "config")).expanduser().resolve()
    )
    settings = _load_yaml(resolved_config_dir / "settings.yaml")
    local_portfolio_path = resolved_config_dir / "portfolio.local.yaml"
    portfolio_path = (
        local_portfolio_path
        if local_portfolio_path.exists()
        else resolved_config_dir / "portfolio.yaml"
    )
    portfolio = _load_yaml(portfolio_path)
    sectors_document = _load_yaml(resolved_config_dir / "sectors.yaml")
    local_relationships_path = resolved_config_dir / "relationships.local.yaml"
    relationships_path = (
        local_relationships_path
        if local_relationships_path.exists()
        else resolved_config_dir / "relationships.yaml"
    )
    relationships_document = (
        _load_yaml(relationships_path) if relationships_path.exists() else {"relationships": []}
    )

    timezone = str(settings.get("timezone", "Asia/Shanghai"))
    configured_data_dir = os.getenv("PULSE_DATA_DIR") or settings.get("data_dir", "data")
    data_dir = Path(str(configured_data_dir)).expanduser()
    if not data_dir.is_absolute():
        data_dir = resolved_config_dir.parent / data_dir
    data_dir = data_dir.resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    holdings: list[HoldingConfig] = []
    for index, item in enumerate(portfolio.get("holdings", [])):
        if not isinstance(item, dict) or not item.get("symbol"):
            raise ConfigError(f"{portfolio_path.name} holdings[{index}] 缺少 symbol")
        holdings.append(
            HoldingConfig(
                symbol=str(item["symbol"]).strip(),
                name=str(item["name"]).strip() if item.get("name") else None,
                cost=float(item["cost"]) if item.get("cost") is not None else None,
                shares=float(item["shares"]) if item.get("shares") is not None else None,
                sectors=_as_tuple(item.get("sectors")),
                related_etfs=_as_tuple(item.get("related_etfs")),
            )
        )

    sectors: list[SectorConfig] = []
    seen_sector_ids: set[str] = set()
    for index, item in enumerate(sectors_document.get("sectors", [])):
        if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
            raise ConfigError(f"sectors.yaml sectors[{index}] 缺少 id 或 name")
        sector_id = str(item["id"]).strip()
        if sector_id in seen_sector_ids:
            raise ConfigError(f"板块 id 重复: {sector_id}")
        seen_sector_ids.add(sector_id)
        sectors.append(
            SectorConfig(
                id=sector_id,
                name=str(item["name"]).strip(),
                enabled=bool(item.get("enabled", True)),
                auto_discover=bool(item.get("auto_discover", False)),
                eastmoney_board=(
                    str(item["eastmoney_board"]).strip() if item.get("eastmoney_board") else None
                ),
                members=_as_tuple(item.get("members")),
                etfs=_as_tuple(item.get("etfs")),
            )
        )

    referenced_sector_ids = {sector_id for holding in holdings for sector_id in holding.sectors}
    unknown = referenced_sector_ids - seen_sector_ids
    if unknown:
        raise ConfigError(f"持仓引用了不存在的板块: {', '.join(sorted(unknown))}")

    manual_relationships: list[RelationshipConfig] = []
    for index, item in enumerate(relationships_document.get("relationships", [])):
        if not isinstance(item, dict) or not item.get("owner_symbol") or not item.get("symbol"):
            raise ConfigError(
                f"{relationships_path.name} relationships[{index}] 缺少 owner_symbol 或 symbol"
            )
        manual_relationships.append(
            RelationshipConfig(
                owner_symbol=str(item["owner_symbol"]).strip(),
                symbol=str(item["symbol"]).strip(),
                relation_type=str(item.get("relation_type", "manual")).strip(),
                label=str(item["label"]).strip() if item.get("label") else None,
                tags=_as_tuple(item.get("tags")),
                note=str(item["note"]).strip() if item.get("note") else None,
                enabled=bool(item.get("enabled", True)),
            )
        )

    return AppConfig(
        config_dir=resolved_config_dir,
        data_dir=data_dir,
        timezone=timezone,
        settings=settings,
        holdings=tuple(holdings),
        sectors=tuple(sectors),
        manual_relationships=tuple(manual_relationships),
    )
