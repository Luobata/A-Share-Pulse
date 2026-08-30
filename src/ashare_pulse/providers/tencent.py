from __future__ import annotations

import re
import time
from collections.abc import Iterable, Iterator
from datetime import datetime
from itertools import islice
from zoneinfo import ZoneInfo

import httpx

from ashare_pulse.models import Quote
from ashare_pulse.providers.base import DataProviderError

_QUOTE_PATTERN = re.compile(r'v_([a-zA-Z0-9]+)="([^"]*)";?')


def normalize_cn_symbol(symbol: str) -> str:
    value = symbol.strip().lower().replace(" ", "")
    if not value:
        raise ValueError("证券代码不能为空")
    if value.startswith(("sh", "sz", "bj")) and value[2:].isdigit():
        return value
    if "." in value:
        code, suffix = value.split(".", maxsplit=1)
        suffix_map = {"sh": "sh", "ss": "sh", "sz": "sz", "bj": "bj"}
        if code.isdigit() and suffix in suffix_map:
            return f"{suffix_map[suffix]}{code}"
    if not value.isdigit():
        raise ValueError(f"无法识别证券代码: {symbol}")
    if value.startswith(("4", "8", "92")):
        return f"bj{value}"
    if value.startswith(("5", "6", "9")):
        return f"sh{value}"
    return f"sz{value}"


def infer_asset_type(symbol: str) -> str:
    normalized = normalize_cn_symbol(symbol)
    code = normalized[2:]
    if normalized.startswith("sh") and code.startswith("5"):
        return "etf"
    if normalized.startswith("sz") and code.startswith(("15", "16")):
        return "etf"
    return "stock"


def _number(value: str | None) -> float | None:
    if value is None or value.strip() in {"", "-", "--"}:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _field(fields: list[str], index: int) -> str | None:
    return fields[index] if index < len(fields) else None


def _parse_timestamp(value: str | None, timezone: str) -> datetime:
    tz = ZoneInfo(timezone)
    if value:
        try:
            return datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=tz)
        except ValueError:
            pass
    return datetime.now(tz)


def parse_tencent_quote(symbol: str, payload: str, timezone: str = "Asia/Shanghai") -> Quote:
    fields = payload.split("~")
    if len(fields) < 35:
        raise DataProviderError(f"腾讯行情字段数量不足: {symbol}, fields={len(fields)}")
    normalized = normalize_cn_symbol(symbol)
    amount_10k = _number(_field(fields, 57)) or _number(_field(fields, 37))
    return Quote(
        symbol=normalized,
        name=_field(fields, 1) or normalized,
        price=_number(_field(fields, 3)),
        previous_close=_number(_field(fields, 4)),
        open=_number(_field(fields, 5)),
        high=_number(_field(fields, 33)),
        low=_number(_field(fields, 34)),
        volume=_number(_field(fields, 36)) or _number(_field(fields, 6)),
        amount_cny=round(amount_10k * 10_000, 2) if amount_10k is not None else None,
        change_pct=_number(_field(fields, 32)),
        volume_ratio=_number(_field(fields, 49)),
        turnover_rate=_number(_field(fields, 38)),
        quoted_at=_parse_timestamp(_field(fields, 30), timezone),
        source="tencent_public_quote",
        asset_type=infer_asset_type(normalized),
        upper_limit=_number(_field(fields, 47)),
        lower_limit=_number(_field(fields, 48)),
        raw={"fields": fields},
    )


def parse_tencent_response(text: str, timezone: str = "Asia/Shanghai") -> list[Quote]:
    quotes: list[Quote] = []
    for match in _QUOTE_PATTERN.finditer(text):
        quotes.append(parse_tencent_quote(match.group(1), match.group(2), timezone))
    return quotes


def _batched(items: Iterable[str], size: int) -> Iterator[list[str]]:
    iterator = iter(items)
    while batch := list(islice(iterator, size)):
        yield batch


class TencentQuoteProvider:
    endpoint = "https://qt.gtimg.cn/"

    def __init__(
        self,
        *,
        timezone: str = "Asia/Shanghai",
        batch_size: int = 60,
        timeout: float = 12.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.timezone = timezone
        self.batch_size = batch_size
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "A-Share-Pulse/0.1 (+personal research)"},
        )

    def fetch_quotes(self, symbols: Iterable[str]) -> dict[str, Quote]:
        normalized = list(dict.fromkeys(normalize_cn_symbol(item) for item in symbols))
        if not normalized:
            return {}
        result: dict[str, Quote] = {}
        errors: list[str] = []
        for batch in _batched(normalized, self.batch_size):
            for attempt in range(3):
                try:
                    response = self.client.get(self.endpoint, params={"q": ",".join(batch)})
                    response.raise_for_status()
                    text = response.content.decode("gb18030", errors="replace")
                    parsed = parse_tencent_response(text, self.timezone)
                    result.update({quote.symbol: quote for quote in parsed})
                    missing = set(batch) - {quote.symbol for quote in parsed}
                    if missing:
                        errors.append(f"批次缺失: {', '.join(sorted(missing))}")
                    break
                except (httpx.HTTPError, DataProviderError) as exc:
                    if attempt == 2:
                        errors.append(f"{','.join(batch)}: {exc}")
                    else:
                        time.sleep(0.4 * (attempt + 1))
        if not result:
            detail = "; ".join(errors) or "无返回数据"
            raise DataProviderError(f"腾讯行情获取失败: {detail}")
        return result

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> TencentQuoteProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
