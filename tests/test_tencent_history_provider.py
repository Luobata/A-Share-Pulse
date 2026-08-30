import httpx

from ashare_pulse.providers.tencent_history import TencentDailyHistoryProvider


def test_tencent_daily_history_parses_and_sorts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "sh510300%2Cday%2C2026-08-20%2C2026-08-28%2C640%2Cqfq" in str(request.url)
        return httpx.Response(
            200,
            json={
                "code": 0,
                "msg": "",
                "data": {
                    "sh510300": {
                        "qfqday": [
                            ["2026-08-21", "4.64", "4.68", "4.69", "4.63", "727"],
                            ["2026-08-20", "4.67", "4.65", "4.68", "4.62", "748"],
                        ]
                    }
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TencentDailyHistoryProvider(client=client)
    frame = provider.fetch_daily_history(
        "sh510300", start_date="20260820", end_date="20260828", adjust="qfq"
    )

    assert frame["收盘"].tolist() == [4.65, 4.68]
    assert frame.attrs["source"] == "tencent_public_kline"


def test_adjusted_request_falls_back_when_vendor_only_returns_day() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={
                    "code": 0,
                    "msg": "",
                    "data": {
                        "sh688981": {"day": [["2026-08-28", "100", "101", "102", "99", "1000"]]}
                    },
                },
            )
        )
    )
    provider = TencentDailyHistoryProvider(client=client)

    frame = provider.fetch_daily_history(
        "sh688981", start_date="20260828", end_date="20260828", adjust="qfq"
    )

    assert frame["收盘"].tolist() == [101]
