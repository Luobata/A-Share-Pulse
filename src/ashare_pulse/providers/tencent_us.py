from __future__ import annotations

import re
from collections.abc import Iterable

import httpx

from ashare_pulse.analysis.volume import classify_volume
from ashare_pulse.models import USAssetMetric
from ashare_pulse.providers.base import DataProviderError

_US_QUOTE_PATTERN = re.compile(r'v_([a-zA-Z0-9]+)="([^"]*)";?')
_TENCENT_SYMBOL_MAP = {
    "^GSPC": "usINX",
    "^IXIC": "usIXIC",
    "^DJI": "usDJI",
}


def _number(value: str | None) -> float | None:
    if value is None or value.strip() in {"", "-", "--"}:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _field(fields: list[str], index: int) -> str | None:
    return fields[index] if index < len(fields) else None


def _to_tencent_symbol(symbol: str) -> str:
    canonical = symbol.strip().upper()
    return _TENCENT_SYMBOL_MAP.get(canonical, f"us{canonical}")


class TencentUSQuoteProvider:
    endpoint = "https://qt.gtimg.cn/"

    def __init__(self, client: httpx.Client | None = None, timeout: float = 12.0) -> None:
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "A-Share-Pulse/0.1 (+personal research)"},
        )

    def fetch_metrics(
        self,
        assets: Iterable[dict[str, str]],
        *,
        lookback_days: int,
        shrink_below: float,
        expand_above: float,
    ) -> list[USAssetMetric]:
        del lookback_days  # Tencent returns its own volume-ratio field.
        asset_list = list(assets)
        requested = {_to_tencent_symbol(str(asset["symbol"])): asset for asset in asset_list}
        try:
            response = self.client.get(self.endpoint, params={"q": ",".join(requested.keys())})
            response.raise_for_status()
            text = response.content.decode("gb18030", errors="replace")
        except httpx.HTTPError as exc:
            raise DataProviderError(f"腾讯美股行情获取失败: {exc}") from exc

        parsed: dict[str, USAssetMetric] = {}
        for match in _US_QUOTE_PATTERN.finditer(text):
            tencent_symbol = match.group(1)
            asset = requested.get(tencent_symbol)
            if asset is None:
                continue
            fields = match.group(2).split("~")
            if len(fields) < 38:
                continue
            symbol = str(asset["symbol"])
            name = str(asset.get("name") or _field(fields, 1) or symbol)
            volume = _number(_field(fields, 36)) or _number(_field(fields, 6))
            volume_ratio = _number(_field(fields, 64))
            average_volume = (
                volume / volume_ratio
                if volume is not None and volume_ratio not in {None, 0}
                else None
            )
            timestamp = _field(fields, 30)
            parsed[tencent_symbol] = USAssetMetric(
                symbol=symbol,
                name=name,
                session_date=timestamp[:10] if timestamp else None,
                close=_number(_field(fields, 3)),
                change_pct=_number(_field(fields, 32)),
                volume=volume,
                average_volume=average_volume,
                volume_ratio=volume_ratio,
                volume_state=classify_volume(
                    volume_ratio,
                    shrink_below=shrink_below,
                    expand_above=expand_above,
                ),
            )

        metrics: list[USAssetMetric] = []
        for asset in asset_list:
            tencent_symbol = _to_tencent_symbol(str(asset["symbol"]))
            if tencent_symbol in parsed:
                metrics.append(parsed[tencent_symbol])
            else:
                symbol = str(asset["symbol"])
                metrics.append(
                    USAssetMetric(
                        symbol=symbol,
                        name=str(asset.get("name") or symbol),
                        session_date=None,
                        close=None,
                        change_pct=None,
                        volume=None,
                        average_volume=None,
                        volume_ratio=None,
                        volume_state="获取失败",
                        error="腾讯行情未返回该代码",
                    )
                )
        return metrics

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> TencentUSQuoteProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
