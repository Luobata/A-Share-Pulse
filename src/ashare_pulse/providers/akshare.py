from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd

from ashare_pulse.providers.base import DataProviderError
from ashare_pulse.providers.tencent import infer_asset_type, normalize_cn_symbol
from ashare_pulse.providers.tencent_history import TencentDailyHistoryProvider


class AkshareProvider:
    """Thin, lazy adapter around AKShare public web-data functions."""

    @staticmethod
    def _akshare() -> Any:
        try:
            import akshare as ak
        except ImportError as exc:  # pragma: no cover - packaging guards this
            raise DataProviderError("未安装 akshare") from exc
        return ak

    def discover_sector_members(self, board_name: str) -> list[dict[str, str]]:
        try:
            frame = self._akshare().stock_board_industry_cons_em(symbol=board_name)
        except Exception as exc:  # upstream error types change frequently
            raise DataProviderError(f"板块成员获取失败 {board_name}: {exc}") from exc
        if frame is None or frame.empty or "代码" not in frame.columns:
            raise DataProviderError(f"板块成员返回为空或字段变化: {board_name}")
        name_column = "名称" if "名称" in frame.columns else None
        members: list[dict[str, str]] = []
        for _, row in frame.iterrows():
            try:
                symbol = normalize_cn_symbol(str(row["代码"]).zfill(6))
            except ValueError:
                continue
            members.append(
                {
                    "symbol": symbol,
                    "name": str(row[name_column]) if name_column else symbol,
                }
            )
        return members

    def fetch_daily_history(
        self,
        symbol: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        adjust: str = "qfq",
    ) -> pd.DataFrame:
        normalized = normalize_cn_symbol(symbol)
        code = normalized[2:]
        end = end_date or date.today().strftime("%Y%m%d")
        start = start_date or (date.today() - timedelta(days=120)).strftime("%Y%m%d")
        primary_error: Exception | None = None
        try:
            if infer_asset_type(normalized) == "etf":
                frame = self._akshare().fund_etf_hist_em(
                    symbol=code,
                    period="daily",
                    start_date=start,
                    end_date=end,
                    adjust=adjust,
                )
            else:
                frame = self._akshare().stock_zh_a_hist(
                    symbol=code,
                    period="daily",
                    start_date=start,
                    end_date=end,
                    adjust=adjust,
                )
            if frame is None or frame.empty:
                raise DataProviderError(f"AKShare 历史日线为空: {normalized}")
            result = frame.copy()
            result.attrs["source"] = "akshare_eastmoney"
            return result
        except Exception as exc:
            primary_error = exc

        try:
            with TencentDailyHistoryProvider() as fallback:
                result = fallback.fetch_daily_history(
                    normalized,
                    start_date=start,
                    end_date=end,
                    adjust=adjust,
                )
            result.attrs["primary_error"] = str(primary_error)
            return result
        except Exception as fallback_error:
            raise DataProviderError(
                f"历史日线获取失败 {normalized}; "
                f"AKShare/东方财富: {primary_error}; 腾讯: {fallback_error}"
            ) from fallback_error

    def fetch_minute_history(
        self,
        symbol: str,
        *,
        period: str = "1",
        start_date: str = "1979-09-01 09:30:00",
        end_date: str = "2222-01-01 15:00:00",
        adjust: str = "",
    ) -> pd.DataFrame:
        normalized = normalize_cn_symbol(symbol)
        code = normalized[2:]
        try:
            if infer_asset_type(normalized) == "etf":
                frame = self._akshare().fund_etf_hist_min_em(
                    symbol=code,
                    period=period,
                    start_date=start_date,
                    end_date=end_date,
                    adjust=adjust,
                )
            else:
                frame = self._akshare().stock_zh_a_hist_min_em(
                    symbol=code,
                    period=period,
                    start_date=start_date,
                    end_date=end_date,
                    adjust=adjust,
                )
        except Exception as exc:
            raise DataProviderError(f"历史分钟线获取失败 {normalized}: {exc}") from exc
        if frame is None or frame.empty:
            raise DataProviderError(f"历史分钟线为空: {normalized}")
        return frame.copy()
