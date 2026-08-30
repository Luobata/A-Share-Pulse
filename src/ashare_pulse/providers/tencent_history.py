from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pandas as pd

from ashare_pulse.providers.base import DataProviderError
from ashare_pulse.providers.tencent import normalize_cn_symbol


def _parse_date(value: str, field_name: str) -> date:
    normalized = value.strip().replace("-", "")
    try:
        return datetime.strptime(normalized, "%Y%m%d").date()
    except ValueError as exc:
        raise ValueError(f"{field_name} 必须是 YYYYMMDD，收到: {value}") from exc


class TencentDailyHistoryProvider:
    """Tencent's public adjusted daily K-line endpoint.

    The endpoint caps a response at roughly 640 bars, so long ranges are split into
    calendar chunks and de-duplicated before returning.
    """

    endpoint = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "A-Share-Pulse/0.1 (+personal research)"},
        )

    def _fetch_chunk(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        adjust: str,
    ) -> list[list[Any]]:
        adjustment_key = f"{adjust}day" if adjust else "day"
        parameter = f"{symbol},day,{start_date.isoformat()},{end_date.isoformat()},640,{adjust}"
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self.client.get(self.endpoint, params={"param": parameter})
                response.raise_for_status()
                payload = response.json()
                data = payload.get("data")
                if payload.get("msg") == "param error" or not isinstance(data, dict):
                    raise DataProviderError(f"腾讯日线参数或返回格式异常: {payload.get('msg')}")
                symbol_data = data.get(symbol)
                if not isinstance(symbol_data, dict):
                    raise DataProviderError(f"腾讯日线缺少证券数据: {symbol}")
                rows = symbol_data.get(adjustment_key, [])
                if adjust and not rows:
                    # Tencent omits qfqday/hfqday when no adjustment factor exists.
                    rows = symbol_data.get("day", [])
                if not isinstance(rows, list):
                    raise DataProviderError(f"腾讯日线字段变化: {symbol}/{adjustment_key}")
                return rows
            except (httpx.HTTPError, ValueError, DataProviderError) as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(0.4 * (attempt + 1))
        raise DataProviderError(f"腾讯历史日线获取失败 {symbol}: {last_error}")

    def fetch_daily_history(
        self,
        symbol: str,
        *,
        start_date: str,
        end_date: str,
        adjust: str = "qfq",
    ) -> pd.DataFrame:
        if adjust not in {"", "qfq", "hfq"}:
            raise ValueError(f"不支持的复权方式: {adjust}")
        normalized = normalize_cn_symbol(symbol)
        start = _parse_date(start_date, "start_date")
        end = _parse_date(end_date, "end_date")
        if start > end:
            raise ValueError("start_date 不能晚于 end_date")

        rows: list[list[Any]] = []
        chunk_start = start
        while chunk_start <= end:
            # 700 calendar days contain fewer than the endpoint's 640 trading-bar cap.
            chunk_end = min(chunk_start + timedelta(days=699), end)
            rows.extend(self._fetch_chunk(normalized, chunk_start, chunk_end, adjust))
            chunk_start = chunk_end + timedelta(days=1)

        normalized_rows = [item[:6] for item in rows if isinstance(item, list) and len(item) >= 6]
        if not normalized_rows:
            raise DataProviderError(f"腾讯历史日线为空: {normalized}")
        frame = pd.DataFrame(
            normalized_rows,
            columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"],
        )
        frame["日期"] = pd.to_datetime(frame["日期"], errors="coerce")
        for column in ["开盘", "收盘", "最高", "最低", "成交量"]:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        frame = (
            frame.dropna(subset=["日期"])
            .drop_duplicates(subset=["日期"], keep="last")
            .sort_values("日期")
            .reset_index(drop=True)
        )
        frame = frame[
            (frame["日期"].dt.date >= start) & (frame["日期"].dt.date <= end)
        ].reset_index(drop=True)
        if frame.empty:
            raise DataProviderError(f"腾讯历史日线为空: {normalized}")
        frame.attrs["source"] = "tencent_public_kline"
        return frame

    def fetch_many(
        self,
        symbols: list[str],
        *,
        start_date: str,
        end_date: str,
        adjust: str = "qfq",
        max_workers: int = 8,
    ) -> tuple[dict[str, pd.DataFrame], list[str]]:
        normalized = list(dict.fromkeys(normalize_cn_symbol(item) for item in symbols))
        frames: dict[str, pd.DataFrame] = {}
        errors: list[str] = []
        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
            futures = {
                executor.submit(
                    self.fetch_daily_history,
                    symbol,
                    start_date=start_date,
                    end_date=end_date,
                    adjust=adjust,
                ): symbol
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

    def __enter__(self) -> TencentDailyHistoryProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
