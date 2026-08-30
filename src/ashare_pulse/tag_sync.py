from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ashare_pulse.config import AppConfig
from ashare_pulse.providers.tencent import normalize_cn_symbol

LOGGER = logging.getLogger(__name__)

GENERATED_TAGS_FILENAME = "tags.generated.json"
_ID_PART = re.compile(r"[^a-z0-9_-]+")
_CSRC_INDUSTRY = re.compile(r"^([A-Z])\s*(.+)$")
_SINA_LIST_URL = "http://money.finance.sina.com.cn/q/view/newFLJK.php"
_SINA_MARKET_INDUSTRY_URL = "http://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
_SINA_COUNT_URL = (
    "http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeStockCount"
)
_SINA_MEMBERS_URL = (
    "http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData"
)
_EASTMONEY_LIST_URLS = (
    "https://79.push2.eastmoney.com/api/qt/clist/get",
    "https://17.push2.eastmoney.com/api/qt/clist/get",
    "https://push2.eastmoney.com/api/qt/clist/get",
)
_EASTMONEY_MEMBER_URLS = (
    "https://29.push2.eastmoney.com/api/qt/clist/get",
    "https://17.push2.eastmoney.com/api/qt/clist/get",
    "https://push2.eastmoney.com/api/qt/clist/get",
)
_THS_MEMBER = re.compile(r"stockpage\.10jqka\.com\.cn/(\d{6})")
_THS_PAGE_COUNT = re.compile(r'class=["\']page_info["\'][^>]*>\s*\d+/(\d+)')


@dataclass(slots=True)
class SourceOutcome:
    source_id: str
    label: str
    tags: list[dict[str, Any]] = field(default_factory=list)
    symbols: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    expected_groups: int = 0
    successful_groups: int = 0
    complete: bool = False
    elapsed_seconds: float = 0.0

    @property
    def status(self) -> str:
        if self.complete and not self.errors:
            return "success"
        if self.tags or self.symbols:
            return "partial"
        return "failed"

    def manifest(self, *, preserved_tag_count: int = 0) -> dict[str, Any]:
        return {
            "id": self.source_id,
            "label": self.label,
            "status": self.status,
            "complete": self.complete,
            "tag_count": len(self.tags),
            "membership_count": sum(len(item.get("members", [])) for item in self.tags),
            "symbol_count": len(self.symbols),
            "expected_groups": self.expected_groups,
            "successful_groups": self.successful_groups,
            "preserved_tag_count": preserved_tag_count,
            "errors": self.errors[:30],
            "elapsed_seconds": round(self.elapsed_seconds, 3),
        }


def generated_catalog_path(config_dir: str | Path) -> Path:
    return Path(config_dir).resolve() / GENERATED_TAGS_FILENAME


def read_generated_catalog(config_dir: str | Path) -> dict[str, Any]:
    path = generated_catalog_path(config_dir)
    if not path.exists():
        return {"schema_version": 1, "tags": [], "sources": [], "symbol_names": {}}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取 {path.name}: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(document.get("tags", []), list):
        raise ValueError(f"{path.name} 格式无效")
    return document


def _write_generated_catalog(config_dir: Path, document: dict[str, Any]) -> Path:
    path = generated_catalog_path(config_dir)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return path


def _safe_id(value: str, *, max_length: int = 48) -> str:
    lowered = value.lower()
    contains_removed_characters = _ID_PART.search(lowered) is not None
    candidate = _ID_PART.sub("_", lowered).strip("_-")
    if not candidate:
        candidate = hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]
        contains_removed_characters = False
    elif contains_removed_characters:
        digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
        candidate = f"{candidate}_{digest}"
    if len(candidate) > max_length:
        digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
        candidate = f"{candidate[: max_length - 11]}_{digest}"
    return candidate


def _tag_id(source_id: str, external_id: str) -> str:
    return f"auto_{_safe_id(source_id, max_length=24)}_{_safe_id(external_id, max_length=32)}"


def _symbol(value: Any) -> str | None:
    raw = str(value or "").strip().lower()
    if raw.endswith(".0") and raw[:-2].isdigit():
        raw = raw[:-2]
    if raw.isdigit():
        raw = raw.zfill(6)
    try:
        normalized = normalize_cn_symbol(raw)
    except ValueError:
        return None
    return normalized if len(normalized) == 8 and normalized[2:].isdigit() else None


def _deduplicated_members(values: Iterable[Any], universe: set[str] | None = None) -> list[str]:
    members: list[str] = []
    seen: set[str] = set()
    for value in values:
        symbol = _symbol(value)
        if symbol is None or symbol in seen or (universe and symbol not in universe):
            continue
        seen.add(symbol)
        members.append(symbol)
    return sorted(members)


def _analysis_flags(
    category: str,
    member_count: int,
    settings: dict[str, Any],
) -> tuple[bool, bool]:
    if category not in {"industry", "concept", "product"} or member_count < 2:
        return False, False
    relationship_limit = int(
        settings.get(
            (
                "concept_relationship_max_members"
                if category == "concept"
                else "relationship_max_members"
            ),
            120 if category == "concept" else 250,
        )
    )
    sentiment_limit = int(settings.get("sentiment_max_members", 800))
    return member_count <= relationship_limit, member_count <= sentiment_limit


def _make_tag(
    *,
    source_id: str,
    external_id: str,
    name: str,
    category: str,
    taxonomy: str,
    members: Iterable[Any],
    source_url: str,
    confidence: str,
    updated_at: str,
    settings: dict[str, Any],
    universe: set[str] | None = None,
    description: str | None = None,
    relationship_allowed: bool = True,
    sentiment_allowed: bool = True,
) -> dict[str, Any] | None:
    normalized = _deduplicated_members(members, universe)
    if not normalized:
        return None
    relationship_enabled, sentiment_enabled = _analysis_flags(category, len(normalized), settings)
    relationship_enabled = relationship_enabled and relationship_allowed
    sentiment_enabled = sentiment_enabled and sentiment_allowed
    return {
        "id": _tag_id(source_id, external_id),
        "name": str(name).strip(),
        "category": category,
        "taxonomy": taxonomy,
        "description": description or f"{taxonomy}公开分类；成员会随来源更新，仅用于研究分组。",
        "source": source_id,
        "source_url": source_url,
        "external_id": str(external_id),
        "confidence": confidence,
        "updated_at": updated_at,
        "generated": True,
        "enabled": True,
        "relationship_enabled": relationship_enabled,
        "sentiment_enabled": sentiment_enabled,
        "members": normalized,
    }


def _run_source(source_id: str, label: str, fetcher: Callable[[], SourceOutcome]) -> SourceOutcome:
    started = time.monotonic()
    try:
        result = fetcher()
    except Exception as exc:  # noqa: BLE001 - every source must degrade independently
        LOGGER.warning("标签源失败 %s: %s", source_id, exc)
        result = SourceOutcome(source_id=source_id, label=label, errors=[str(exc)])
    result.elapsed_seconds = time.monotonic() - started
    LOGGER.info(
        "标签源 %s: %s, %s 个标签, %s 个成员关系",
        source_id,
        result.status,
        len(result.tags),
        sum(len(item.get("members", [])) for item in result.tags),
    )
    return result


def _fetch_sse_records(stock_type: str, board_name: str) -> list[dict[str, str]]:
    url = "https://query.sse.com.cn/sseQuery/commonQuery.do"
    params = {
        "STOCK_TYPE": stock_type,
        "REG_PROVINCE": "",
        "CSRC_CODE": "",
        "STOCK_CODE": "",
        "sqlId": "COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L",
        "COMPANY_STATUS": "2,4,5,7,8",
        "type": "inParams",
        "isPagination": "true",
        "pageHelp.cacheSize": "1",
        "pageHelp.beginPage": "1",
        "pageHelp.pageSize": "10000",
        "pageHelp.pageNo": "1",
        "pageHelp.endPage": "1",
    }
    headers = {
        "Referer": "https://www.sse.com.cn/assortment/stock/list/share/",
        "User-Agent": "Mozilla/5.0 (A-Share-Pulse tag catalog)",
    }
    response = httpx.get(url, params=params, headers=headers, timeout=30)
    response.raise_for_status()
    rows = response.json().get("result", [])
    return [
        {
            "symbol": str(row.get("A_STOCK_CODE") or ""),
            "name": str(row.get("SEC_NAME_CN") or ""),
            "exchange": "上交所",
            "board": board_name,
            "industry_code": str(row.get("CSRC_CODE") or ""),
            "industry": str(row.get("CSRC_CODE_DESC") or ""),
            "region": str(row.get("AREA_NAME_DESC") or ""),
        }
        for row in rows
    ]


def _official_exchange_source(
    *,
    updated_at: str,
    settings: dict[str, Any],
) -> SourceOutcome:
    source_id = "official_exchange"
    outcome = SourceOutcome(source_id=source_id, label="沪深北交易所上市公司名单")
    records: list[dict[str, str]] = []
    successes = 0
    expected = 4
    try:
        import akshare as ak

        sz = ak.stock_info_sz_name_code(symbol="A股列表")
        for row in sz.to_dict(orient="records"):
            industry_value = str(row.get("所属行业") or "").strip()
            match = _CSRC_INDUSTRY.match(industry_value)
            records.append(
                {
                    "symbol": str(row.get("A股代码") or ""),
                    "name": str(row.get("A股简称") or ""),
                    "exchange": "深交所",
                    "board": str(row.get("板块") or "深市A股"),
                    "industry_code": match.group(1) if match else "",
                    "industry": match.group(2).strip() if match else industry_value,
                    "region": "",
                }
            )
        successes += 1
    except Exception as exc:  # noqa: BLE001
        outcome.errors.append(f"深交所名单失败: {exc}")

    for stock_type, board_name in (("1", "上证主板"), ("8", "科创板")):
        try:
            records.extend(_fetch_sse_records(stock_type, board_name))
            successes += 1
        except Exception as exc:  # noqa: BLE001
            outcome.errors.append(f"上交所{board_name}名单失败: {exc}")

    try:
        import akshare as ak

        bj = ak.stock_info_bj_name_code()
        for row in bj.to_dict(orient="records"):
            records.append(
                {
                    "symbol": str(row.get("证券代码") or ""),
                    "name": str(row.get("证券简称") or ""),
                    "exchange": "北交所",
                    "board": "北交所",
                    "industry_code": "",
                    "industry": str(row.get("所属行业") or ""),
                    "region": str(row.get("地区") or ""),
                }
            )
        successes += 1
    except Exception as exc:  # noqa: BLE001
        outcome.errors.append(f"北交所名单失败: {exc}")

    clean_records: list[dict[str, str]] = []
    for row in records:
        symbol = _symbol(row["symbol"])
        if symbol is None:
            continue
        clean_records.append({**row, "symbol": symbol})
        outcome.symbols[symbol] = row["name"] or symbol

    universe = set(outcome.symbols)
    group_specs = (
        ("exchange", "交易所", "market", "exchange", "high"),
        ("board", "上市板块", "market", "board", "high"),
        ("region", "注册地域", "region", "region", "high"),
    )
    for field_name, taxonomy, category, id_prefix, confidence in group_specs:
        grouped: dict[str, list[str]] = defaultdict(list)
        for row in clean_records:
            value = row[field_name].strip()
            if value:
                grouped[value].append(row["symbol"])
        for name, members in grouped.items():
            tag = _make_tag(
                source_id=source_id,
                external_id=f"{id_prefix}_{name}",
                name=name,
                category=category,
                taxonomy=taxonomy,
                members=members,
                source_url="https://www.sse.com.cn/assortment/stock/list/share/",
                confidence=confidence,
                updated_at=updated_at,
                settings=settings,
                universe=universe,
                description=f"沪深北交易所公开上市公司名单中的{taxonomy}属性。",
            )
            if tag:
                outcome.tags.append(tag)

    industry_groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in clean_records:
        industry = row["industry"].strip()
        if not industry:
            continue
        code = row["industry_code"].strip()
        industry_groups[(code, industry)].append(row["symbol"])
    for (code, name), members in industry_groups.items():
        tag = _make_tag(
            source_id=source_id,
            external_id=f"csrc_{code}_{name}",
            name=name,
            category="industry",
            taxonomy="交易所披露行业",
            members=members,
            source_url="https://www.szse.cn/market/product/stock/list/index.html",
            confidence="high",
            updated_at=updated_at,
            settings=settings,
            universe=universe,
            description="交易所上市公司名单披露的行业；不同交易所细分层级可能不同。",
        )
        if tag:
            outcome.tags.append(tag)

    outcome.expected_groups = expected
    outcome.successful_groups = successes
    outcome.complete = successes == expected and bool(outcome.symbols)
    return outcome


def _tencent_universe_source(
    *,
    updated_at: str,
    settings: dict[str, Any],
) -> SourceOutcome:
    source_id = "tencent_universe"
    outcome = SourceOutcome(source_id=source_id, label="腾讯沪深京行情股票池")
    import akshare as ak

    frame = ak.stock_zh_a_spot_tx()
    for row in frame.to_dict(orient="records"):
        symbol = _symbol(row.get("code"))
        if symbol:
            outcome.symbols[symbol] = str(row.get("name") or symbol)
    st_members = [symbol for symbol, name in outcome.symbols.items() if "ST" in name.upper()]
    star_st_members = [symbol for symbol, name in outcome.symbols.items() if "*ST" in name.upper()]
    for external_id, name, members in (
        ("st", "ST/风险警示", st_members),
        ("star_st", "*ST", star_st_members),
    ):
        tag = _make_tag(
            source_id=source_id,
            external_id=external_id,
            name=name,
            category="feature",
            taxonomy="证券状态",
            members=members,
            source_url="https://stockapp.finance.qq.com/mstats/",
            confidence="medium",
            updated_at=updated_at,
            settings=settings,
            universe=set(outcome.symbols),
            description="依据腾讯沪深京实时行情股票简称生成的风险警示状态快照。",
        )
        if tag:
            outcome.tags.append(tag)
    outcome.expected_groups = 1
    outcome.successful_groups = 1
    outcome.complete = bool(outcome.symbols)
    return outcome


def _sina_sector_listing(client: httpx.Client, indicator: str) -> list[dict[str, Any]]:
    if indicator == "新浪行业":
        response = client.get(_SINA_MARKET_INDUSTRY_URL)
    else:
        parameter = {"行业": "industry", "概念": "class", "地域": "area"}[indicator]
        response = client.get(_SINA_LIST_URL, params={"param": parameter})
    response.raise_for_status()
    text = response.text
    start = text.find("{")
    if start < 0:
        raise ValueError("板块列表未返回 JSON")
    document = json.loads(text[start:])
    rows: list[dict[str, Any]] = []
    for value in document.values():
        fields = str(value).split(",")
        if len(fields) < 3:
            continue
        rows.append(
            {
                "external_id": fields[0].strip(),
                "name": fields[1].strip(),
                "reported_count": int(float(fields[2])) if fields[2] else 0,
            }
        )
    return rows


def _request_json_with_retries(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, str],
    attempts: int = 3,
) -> Any:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(0.25 * (attempt + 1))
    if last_error:
        raise last_error
    raise RuntimeError("请求失败")


def _sina_sector_members(client: httpx.Client, external_id: str) -> list[str]:
    total = int(
        _request_json_with_retries(
            client,
            _SINA_COUNT_URL,
            params={"node": external_id},
        )
    )
    members: list[str] = []
    for page in range(1, math.ceil(total / 80) + 1):
        rows = _request_json_with_retries(
            client,
            _SINA_MEMBERS_URL,
            params={
                "page": str(page),
                "num": "80",
                "sort": "symbol",
                "asc": "1",
                "node": external_id,
                "symbol": "",
                "_s_r_a": "page",
            },
        )
        members.extend(str(item.get("symbol") or item.get("code") or "") for item in rows)
    return members


def _sina_source(
    *,
    source_id: str,
    indicator: str,
    category: str,
    taxonomy: str,
    source_url: str,
    updated_at: str,
    settings: dict[str, Any],
    universe: set[str],
    workers: int,
) -> SourceOutcome:
    outcome = SourceOutcome(source_id=source_id, label=f"新浪财经{taxonomy}")
    headers = {"User-Agent": "Mozilla/5.0 (A-Share-Pulse tag catalog)"}
    with httpx.Client(headers=headers, timeout=25, follow_redirects=True) as client:
        listing = _sina_sector_listing(client, indicator)
        outcome.expected_groups = len(listing)

        def fetch(row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            return row, _sina_sector_members(client, str(row["external_id"]))

        with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            futures = {executor.submit(fetch, row): row for row in listing}
            for index, future in enumerate(as_completed(futures), start=1):
                row = futures[future]
                try:
                    _, members = future.result()
                    tag = _make_tag(
                        source_id=source_id,
                        external_id=str(row["external_id"]),
                        name=str(row["name"]),
                        category=category,
                        taxonomy=taxonomy,
                        members=members,
                        source_url=source_url,
                        confidence="medium" if category != "concept" else "low",
                        updated_at=updated_at,
                        settings=settings,
                        universe=universe or None,
                        description=(
                            f"新浪财经{taxonomy}动态分类；非交易所官方口径，"
                            "概念成员需结合公司披露复核。"
                        ),
                        # This legacy market taxonomy often follows a listed shell's old
                        # business (for example, backdoor listings), so keep it searchable
                        # without allowing it to drive automatic attribution.
                        relationship_allowed=source_id != "sina_industry_market",
                        sentiment_allowed=source_id != "sina_industry_market",
                    )
                    if tag:
                        outcome.tags.append(tag)
                    outcome.successful_groups += 1
                except Exception as exc:  # noqa: BLE001
                    outcome.errors.append(f"{row['name']}({row['external_id']}): {exc}")
                if index % 25 == 0 or index == len(listing):
                    LOGGER.info("%s 进度: %s/%s", source_id, index, len(listing))
    outcome.complete = outcome.successful_groups == outcome.expected_groups
    return outcome


def _ths_page(
    client: httpx.Client,
    *,
    board_type: str,
    code: str,
    page: int,
) -> tuple[list[str], int]:
    path_type = "thshy" if board_type == "industry" else "gn"
    suffix = "" if page == 1 else f"page/{page}/"
    url = f"https://q.10jqka.com.cn/{path_type}/detail/code/{code}/{suffix}"
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = client.get(url)
            response.raise_for_status()
            return _parse_ths_members_page(response.text)
        except (httpx.HTTPError, ValueError) as exc:
            last_error = exc
            if attempt + 1 < 3:
                time.sleep(0.35 * (attempt + 1))
    if last_error:
        raise last_error
    raise RuntimeError("同花顺页面请求失败")


def _parse_ths_members_page(text: str) -> tuple[list[str], int]:
    members = list(dict.fromkeys(_THS_MEMBER.findall(text)))
    page_match = _THS_PAGE_COUNT.search(text)
    page_count = int(page_match.group(1)) if page_match else 1
    if not members:
        raise ValueError("页面未解析到成分股")
    return members, page_count


def _ths_board_members(
    client: httpx.Client,
    *,
    board_type: str,
    code: str,
) -> list[str]:
    members, page_count = _ths_page(
        client,
        board_type=board_type,
        code=code,
        page=1,
    )
    for page in range(2, page_count + 1):
        page_members, _ = _ths_page(
            client,
            board_type=board_type,
            code=code,
            page=page,
        )
        members.extend(page_members)
    return list(dict.fromkeys(members))


def _ths_source(
    *,
    source_id: str,
    board_type: str,
    category: str,
    taxonomy: str,
    updated_at: str,
    settings: dict[str, Any],
    universe: set[str],
    workers: int,
) -> SourceOutcome:
    outcome = SourceOutcome(source_id=source_id, label=taxonomy)
    import akshare as ak

    listing = (
        ak.stock_board_industry_name_ths()
        if board_type == "industry"
        else ak.stock_board_concept_name_ths()
    )
    rows = [
        {"name": str(item.get("name") or ""), "code": str(item.get("code") or "")}
        for item in listing.to_dict(orient="records")
        if item.get("name") and item.get("code")
    ]
    outcome.expected_groups = len(rows)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 Chrome/124 Safari/537.36"
        ),
        "Referer": "https://q.10jqka.com.cn/",
    }
    with httpx.Client(headers=headers, timeout=25, follow_redirects=True) as client:

        def fetch(row: dict[str, str]) -> tuple[dict[str, str], list[str]]:
            return row, _ths_board_members(
                client,
                board_type=board_type,
                code=row["code"],
            )

        with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            futures = {executor.submit(fetch, row): row for row in rows}
            for index, future in enumerate(as_completed(futures), start=1):
                row = futures[future]
                try:
                    _, members = future.result()
                    tag = _make_tag(
                        source_id=source_id,
                        external_id=row["code"],
                        name=row["name"],
                        category=category,
                        taxonomy=taxonomy,
                        members=members,
                        source_url=(
                            "https://q.10jqka.com.cn/thshy/"
                            if board_type == "industry"
                            else "https://q.10jqka.com.cn/gn/"
                        ),
                        confidence="medium" if category == "industry" else "low",
                        updated_at=updated_at,
                        settings=settings,
                        universe=universe or None,
                        description=(
                            f"{taxonomy}动态分类；非交易所官方口径，成员需结合公司披露复核。"
                        ),
                    )
                    if tag:
                        outcome.tags.append(tag)
                    outcome.successful_groups += 1
                except Exception as exc:  # noqa: BLE001
                    outcome.errors.append(f"{row['name']}({row['code']}): {exc}")
                if index % 25 == 0 or index == len(rows):
                    LOGGER.info("%s 进度: %s/%s", source_id, index, len(rows))
    outcome.complete = outcome.successful_groups == outcome.expected_groups
    return outcome


def _shenwan_source(
    *,
    source_id: str,
    level: str,
    taxonomy: str,
    updated_at: str,
    settings: dict[str, Any],
    universe: set[str],
    workers: int,
) -> SourceOutcome:
    outcome = SourceOutcome(source_id=source_id, label=taxonomy)
    import akshare as ak

    listing = ak.index_realtime_sw(symbol=level)
    rows = [
        {
            "code": str(item.get("指数代码") or ""),
            "name": str(item.get("指数名称") or ""),
        }
        for item in listing.to_dict(orient="records")
        if item.get("指数代码") and item.get("指数名称")
    ]
    outcome.expected_groups = len(rows)

    def fetch(row: dict[str, str]) -> tuple[dict[str, str], list[str]]:
        members = ak.index_component_sw(symbol=row["code"])
        return row, [str(value) for value in members.get("证券代码", [])]

    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(fetch, row): row for row in rows}
        for index, future in enumerate(as_completed(futures), start=1):
            row = futures[future]
            try:
                _, members = future.result()
                tag = _make_tag(
                    source_id=source_id,
                    external_id=row["code"],
                    name=row["name"],
                    category="industry",
                    taxonomy=taxonomy,
                    members=members,
                    source_url="https://www.swsresearch.com/institute_sw/allIndex/releasedIndex",
                    confidence="high",
                    updated_at=updated_at,
                    settings=settings,
                    universe=universe or None,
                    description=f"申万宏源研究发布的{taxonomy}指数当前成分。",
                )
                if tag:
                    outcome.tags.append(tag)
                outcome.successful_groups += 1
            except Exception as exc:  # noqa: BLE001
                outcome.errors.append(f"{row['name']}({row['code']}): {exc}")
            if index % 25 == 0 or index == len(rows):
                LOGGER.info("%s 进度: %s/%s", source_id, index, len(rows))
    outcome.complete = outcome.successful_groups == outcome.expected_groups
    return outcome


def _eastmoney_json(
    client: httpx.Client,
    urls: tuple[str, ...],
    params: dict[str, str],
) -> dict[str, Any]:
    errors: list[str] = []
    for url in urls:
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            document = response.json()
            if document.get("data") is not None:
                return document
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            errors.append(f"{url}: {exc}")
    raise RuntimeError("；".join(errors))


def _eastmoney_source(
    *,
    source_id: str,
    board_type: str,
    category: str,
    taxonomy: str,
    updated_at: str,
    settings: dict[str, Any],
    universe: set[str],
    workers: int,
) -> SourceOutcome:
    outcome = SourceOutcome(source_id=source_id, label=f"东方财富{taxonomy}")
    board_filter = "m:90 t:2 f:!50" if board_type == "industry" else "m:90 t:3 f:!50"
    common = {
        "pn": "1",
        "pz": "1000",
        "po": "1",
        "np": "1",
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": "2",
        "invt": "2",
        "fid": "f12",
        "fields": "f12,f14",
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (A-Share-Pulse tag catalog)",
        "Referer": "https://quote.eastmoney.com/center/boardlist.html",
    }
    with httpx.Client(headers=headers, timeout=15, follow_redirects=True) as client:
        listing_document = _eastmoney_json(
            client,
            _EASTMONEY_LIST_URLS,
            {**common, "fs": board_filter},
        )
        listing = listing_document.get("data", {}).get("diff", []) or []
        outcome.expected_groups = len(listing)

        def fetch(board: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            code = str(board.get("f12") or "")
            params = {**common, "pz": "10000", "fs": f"b:{code} f:!50"}
            document = _eastmoney_json(client, _EASTMONEY_MEMBER_URLS, params)
            rows = document.get("data", {}).get("diff", []) or []
            return board, [str(item.get("f12") or "") for item in rows]

        with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            futures = {executor.submit(fetch, board): board for board in listing}
            for future in as_completed(futures):
                board = futures[future]
                try:
                    _, members = future.result()
                    tag = _make_tag(
                        source_id=source_id,
                        external_id=str(board.get("f12") or ""),
                        name=str(board.get("f14") or ""),
                        category=category,
                        taxonomy=taxonomy,
                        members=members,
                        source_url="https://quote.eastmoney.com/center/boardlist.html",
                        confidence="medium",
                        updated_at=updated_at,
                        settings=settings,
                        universe=universe or None,
                        description=(
                            f"东方财富{taxonomy}动态分类；非交易所官方口径，成员需定期复核。"
                        ),
                    )
                    if tag:
                        outcome.tags.append(tag)
                    outcome.successful_groups += 1
                except Exception as exc:  # noqa: BLE001
                    outcome.errors.append(f"{board.get('f14')}({board.get('f12')}): {exc}")
    outcome.complete = outcome.successful_groups == outcome.expected_groups
    return outcome


def _merge_source_tags(
    previous_tags: list[dict[str, Any]],
    outcomes: list[SourceOutcome],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    merged = {
        str(item["id"]): item for item in previous_tags if isinstance(item, dict) and item.get("id")
    }
    preserved_counts: dict[str, int] = {}
    for outcome in outcomes:
        previous_source_ids = {
            tag_id
            for tag_id, item in merged.items()
            if str(item.get("source") or "") == outcome.source_id
        }
        if outcome.complete:
            for tag_id in previous_source_ids:
                merged.pop(tag_id, None)
            preserved_counts[outcome.source_id] = 0
        else:
            fetched_ids = {str(item["id"]) for item in outcome.tags}
            preserved_counts[outcome.source_id] = len(previous_source_ids - fetched_ids)
        for item in outcome.tags:
            merged[str(item["id"])] = item
    return sorted(
        merged.values(),
        key=lambda item: (
            str(item.get("category") or ""),
            str(item.get("source") or ""),
            str(item.get("name") or ""),
            str(item.get("id") or ""),
        ),
    ), preserved_counts


def _catalog_metrics(tags: list[dict[str, Any]], universe: set[str]) -> dict[str, Any]:
    all_members: set[str] = set()
    relationship_members: set[str] = set()
    membership_count = 0
    categories: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    for tag in tags:
        members = set(str(item) for item in tag.get("members", []))
        all_members.update(members)
        membership_count += len(members)
        if tag.get("relationship_enabled"):
            relationship_members.update(members)
        categories[str(tag.get("category") or "unknown")] += 1
        sources[str(tag.get("source") or "unknown")] += 1
    denominator = len(universe)
    tagged_universe = all_members & universe if universe else all_members
    return {
        "tag_count": len(tags),
        "membership_count": membership_count,
        "category_counts": dict(sorted(categories.items())),
        "source_counts": dict(sorted(sources.items())),
        "universe_symbol_count": denominator,
        "tagged_symbol_count": len(tagged_universe),
        "tagged_coverage_pct": round(len(tagged_universe) / denominator * 100, 2)
        if denominator
        else None,
        "relationship_eligible_symbol_count": len(relationship_members & universe)
        if universe
        else len(relationship_members),
        "relationship_enabled_tag_count": sum(
            bool(item.get("relationship_enabled")) for item in tags
        ),
        "sentiment_enabled_tag_count": sum(bool(item.get("sentiment_enabled")) for item in tags),
    }


def sync_tag_catalog(
    config: AppConfig,
    *,
    workers: int = 8,
    include_eastmoney: bool = True,
    include_sina: bool = True,
    include_ths: bool = False,
    include_shenwan: bool = True,
) -> dict[str, Any]:
    """Synchronize an auditable, generated A-share tag catalog with source fallbacks."""
    now = datetime.now(ZoneInfo(config.timezone))
    updated_at = now.date().isoformat()
    settings = config.settings.get("tag_catalog", {})
    previous = read_generated_catalog(config.config_dir)

    outcomes: list[SourceOutcome] = []
    official = _run_source(
        "official_exchange",
        "沪深北交易所上市公司名单",
        lambda: _official_exchange_source(updated_at=updated_at, settings=settings),
    )
    outcomes.append(official)
    tencent = _run_source(
        "tencent_universe",
        "腾讯沪深京行情股票池",
        lambda: _tencent_universe_source(updated_at=updated_at, settings=settings),
    )
    outcomes.append(tencent)
    fetched_universe_names = {**tencent.symbols, **official.symbols}
    previous_universe_names = {
        str(symbol): str(name)
        for symbol, name in previous.get("symbol_names", {}).items()
        if symbol and name
    }
    universe_names = (
        fetched_universe_names
        if official.complete and tencent.complete
        else {**previous_universe_names, **fetched_universe_names}
    )
    universe = set(universe_names)

    if include_sina:
        sina_specs = (
            (
                "sina_industry_standard",
                "行业",
                "industry",
                "新浪行业分类",
                "http://finance.sina.com.cn/stock/sl/",
            ),
            (
                "sina_industry_market",
                "新浪行业",
                "industry",
                "新浪市场行业",
                "http://finance.sina.com.cn/stock/sl/",
            ),
            (
                "sina_concept",
                "概念",
                "concept",
                "新浪概念板块",
                "http://finance.sina.com.cn/stock/sl/",
            ),
            (
                "sina_region",
                "地域",
                "region",
                "新浪地域板块",
                "http://finance.sina.com.cn/stock/sl/",
            ),
        )
        for source_id, indicator, category, taxonomy, source_url in sina_specs:
            fetcher = partial(
                _sina_source,
                source_id=source_id,
                indicator=indicator,
                category=category,
                taxonomy=taxonomy,
                source_url=source_url,
                updated_at=updated_at,
                settings=settings,
                universe=universe,
                workers=workers,
            )
            outcomes.append(
                _run_source(
                    source_id,
                    f"新浪财经{taxonomy}",
                    fetcher,
                )
            )

    if include_shenwan:
        for source_id, level, taxonomy in (
            ("shenwan_level1", "一级行业", "申万一级行业"),
            ("shenwan_level2", "二级行业", "申万二级行业"),
        ):
            fetcher = partial(
                _shenwan_source,
                source_id=source_id,
                level=level,
                taxonomy=taxonomy,
                updated_at=updated_at,
                settings=settings,
                universe=universe,
                workers=workers,
            )
            outcomes.append(_run_source(source_id, taxonomy, fetcher))

    if include_ths:
        for source_id, board_type, category, taxonomy in (
            ("ths_industry", "industry", "industry", "同花顺细分行业"),
            ("ths_concept", "concept", "concept", "同花顺概念板块"),
        ):
            fetcher = partial(
                _ths_source,
                source_id=source_id,
                board_type=board_type,
                category=category,
                taxonomy=taxonomy,
                updated_at=updated_at,
                settings=settings,
                universe=universe,
                workers=workers,
            )
            outcomes.append(_run_source(source_id, taxonomy, fetcher))

    if include_eastmoney:
        for source_id, board_type, category, taxonomy in (
            ("eastmoney_industry", "industry", "industry", "东方财富行业板块"),
            ("eastmoney_concept", "concept", "concept", "东方财富概念板块"),
        ):
            fetcher = partial(
                _eastmoney_source,
                source_id=source_id,
                board_type=board_type,
                category=category,
                taxonomy=taxonomy,
                updated_at=updated_at,
                settings=settings,
                universe=universe,
                workers=workers,
            )
            outcomes.append(
                _run_source(
                    source_id,
                    taxonomy,
                    fetcher,
                )
            )

    tags, preserved_counts = _merge_source_tags(previous.get("tags", []), outcomes)
    metrics = _catalog_metrics(tags, universe)
    source_manifests = [
        outcome.manifest(preserved_tag_count=preserved_counts.get(outcome.source_id, 0))
        for outcome in outcomes
    ]
    current_source_ids = {outcome.source_id for outcome in outcomes}
    retained_source_ids = {
        str(item.get("source") or "") for item in tags if item.get("source")
    } - current_source_ids
    previous_sources = {
        str(item.get("id")): item
        for item in previous.get("sources", [])
        if isinstance(item, dict) and item.get("id")
    }
    for source_id in sorted(retained_source_ids):
        if source_id not in previous_sources:
            continue
        retained = dict(previous_sources[source_id])
        retained["last_status"] = retained.get("status")
        retained["status"] = "cached"
        retained["complete"] = False
        retained["preserved_tag_count"] = sum(
            str(item.get("source") or "") == source_id for item in tags
        )
        source_manifests.append(retained)

    document = {
        "schema_version": 1,
        "generated_at": now.isoformat(),
        "as_of_date": updated_at,
        "methodology": {
            "relationship_max_members": int(settings.get("relationship_max_members", 250)),
            "concept_relationship_max_members": int(
                settings.get("concept_relationship_max_members", 120)
            ),
            "sentiment_max_members": int(settings.get("sentiment_max_members", 800)),
            "note": (
                "行业、概念、地域和证券属性并存；第三方概念不是交易所官方分类。"
                "过宽标签默认不生成关联标的，可在本地覆盖中人工调整。"
            ),
        },
        "metrics": metrics,
        "sources": source_manifests,
        "symbol_names": dict(sorted(universe_names.items())),
        "tags": tags,
    }
    path = _write_generated_catalog(config.config_dir, document)
    return {**document, "output_path": str(path)}
