import httpx

from ashare_pulse.providers.tencent_us import TencentUSQuoteProvider


def _response() -> str:
    fields = [""] * 71
    values = {
        0: "200",
        1: "纳指100ETF-Invesco",
        2: "QQQ.OQ",
        3: "716.43",
        4: "721.11",
        6: "34105374",
        30: "2026-08-28 16:00:01",
        32: "-0.65",
        36: "34105374",
        64: "1.19",
    }
    for index, value in values.items():
        fields[index] = value
    return f'v_usQQQ="{"~".join(fields)}";'


def test_tencent_us_metrics_use_vendor_volume_ratio() -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=_response().encode("gb18030"))
    )
    with httpx.Client(transport=transport) as client:
        provider = TencentUSQuoteProvider(client=client)
        metric = provider.fetch_metrics(
            [{"symbol": "QQQ", "name": "纳指100ETF"}],
            lookback_days=20,
            shrink_below=0.8,
            expand_above=1.2,
        )[0]

    assert metric.session_date == "2026-08-28"
    assert metric.close == 716.43
    assert metric.change_pct == -0.65
    assert metric.volume == 34_105_374
    assert metric.volume_ratio == 1.19
    assert metric.volume_state == "常量"
