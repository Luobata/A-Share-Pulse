from datetime import date

import httpx

from ashare_pulse.providers.tencent_minute import TencentMinuteProvider


def test_tencent_minute_provider_parses_cumulative_fields() -> None:
    payload = {
        "code": 0,
        "msg": "",
        "data": {
            "sh600001": {
                "data": [
                    {
                        "date": "20260828",
                        "data": [
                            "0930 10.00 100 100000.00",
                            "0931 10.10 160 160600.00",
                            "0932 10.20 220 221800.00",
                        ],
                    }
                ]
            }
        },
    }
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    )
    provider = TencentMinuteProvider(client=client)

    frame = provider.fetch_day("sh600001", session_date=date(2026, 8, 28))

    assert frame["price"].tolist() == [10.0, 10.1, 10.2]
    assert frame["volume"].tolist() == [100.0, 60.0, 60.0]
    assert frame.attrs["session_date"] == "2026-08-28"
