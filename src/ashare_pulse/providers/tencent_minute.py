from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

from ashare_pulse.providers.base import DataProviderError
from ashare_pulse.providers.tencent import normalize_cn_symbol


class TencentMinuteProvider:
    """Recent five-session one-minute curves from Tencent's public endpoint."""

    endpoint = "https://web.ifzq.gtimg.cn/appstock/app/day/query"

    def __init__(
        self,
        *,
        timezone: str = "Asia/Shanghai",
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.timezone = ZoneInfo(timezone)
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "A-Share-Pulse/0.1 (+personal research)"},
        )

    def _request(self, symbol: str) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self.client.get(self.endpoint, params={"code": symbol})
                response.raise_for_status()
                payload = response.json()
                if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
                    raise DataProviderError(
                        f"腾讯分钟线返回异常 {symbol}: {payload.get('msg') or payload.get('code')}"
                    )
                return payload
            except (httpx.HTTPError, ValueError, DataProviderError) as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(0.3 * (attempt + 1))
        raise DataProviderError(f"腾讯分钟线获取失败 {symbol}: {last_error}")

    def fetch_day(self, symbol: str, *, session_date: date | None = None) -> pd.DataFrame:
        normalized = normalize_cn_symbol(symbol)
        payload = self._request(normalized)
        symbol_data = payload["data"].get(normalized)
        sessions = symbol_data.get("data") if isinstance(symbol_data, dict) else None
        if not isinstance(sessions, list) or not sessions:
            raise DataProviderError(f"腾讯分钟线为空: {normalized}")

        requested = session_date.strftime("%Y%m%d") if session_date else None
        selected = next(
            (item for item in sessions if isinstance(item, dict) and item.get("date") == requested),
            None,
        )
        if selected is None and session_date is None:
            selected = sessions[0]
        if not isinstance(selected, dict) or not isinstance(selected.get("data"), list):
            available = [item.get("date") for item in sessions if isinstance(item, dict)]
            raise DataProviderError(
                f"腾讯分钟线没有 {requested} 数据: {normalized}; 可用日期={available}"
            )

        actual_date = datetime.strptime(str(selected["date"]), "%Y%m%d").date()
        rows: list[dict[str, Any]] = []
        for raw in selected["data"]:
            fields = str(raw).split()
            if len(fields) < 4 or len(fields[0]) != 4:
                continue
            try:
                timestamp = datetime.combine(
                    actual_date,
                    datetime.strptime(fields[0], "%H%M").time(),
                    tzinfo=self.timezone,
                )
                rows.append(
                    {
                        "timestamp": timestamp,
                        "price": float(fields[1]),
                        "cumulative_volume": float(fields[2]),
                        "cumulative_amount": float(fields[3]),
                    }
                )
            except ValueError:
                continue
        if not rows:
            raise DataProviderError(f"腾讯分钟线字段解析为空: {normalized}")
        frame = pd.DataFrame(rows).sort_values("timestamp").reset_index(drop=True)
        frame["volume"] = frame["cumulative_volume"].diff().fillna(frame["cumulative_volume"])
        frame["amount"] = frame["cumulative_amount"].diff().fillna(frame["cumulative_amount"])
        frame["volume"] = frame["volume"].clip(lower=0)
        frame["amount"] = frame["amount"].clip(lower=0)
        frame.attrs["symbol"] = normalized
        frame.attrs["session_date"] = actual_date.isoformat()
        frame.attrs["source"] = "tencent_public_minute"
        return frame

    def fetch_many(
        self,
        symbols: list[str],
        *,
        session_date: date,
        max_workers: int = 8,
    ) -> tuple[dict[str, pd.DataFrame], list[str]]:
        normalized = list(dict.fromkeys(normalize_cn_symbol(item) for item in symbols))
        frames: dict[str, pd.DataFrame] = {}
        errors: list[str] = []
        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
            futures = {
                executor.submit(self.fetch_day, symbol, session_date=session_date): symbol
                for symbol in normalized
            }
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    frames[symbol] = future.result()
                except (DataProviderError, ValueError) as exc:
                    errors.append(str(exc))
        return frames, errors

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> TencentMinuteProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
