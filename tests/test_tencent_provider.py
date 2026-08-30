from ashare_pulse.providers.tencent import (
    infer_asset_type,
    normalize_cn_symbol,
    parse_tencent_response,
)


def _payload() -> str:
    fields = [""] * 88
    values = {
        0: "1",
        1: "贵州茅台",
        2: "600519",
        3: "1297.40",
        4: "1292.30",
        5: "1289.00",
        6: "16126",
        30: "20260828161500",
        32: "0.39",
        33: "1297.89",
        34: "1288.00",
        36: "16126",
        38: "0.13",
        47: "1421.53",
        48: "1163.07",
        49: "0.54",
        57: "208600.8422",
    }
    for index, value in values.items():
        fields[index] = value
    return f'v_sh600519="{"~".join(fields)}";'


def test_symbol_normalization_and_asset_type() -> None:
    assert normalize_cn_symbol("600519") == "sh600519"
    assert normalize_cn_symbol("000001.SZ") == "sz000001"
    assert normalize_cn_symbol("510300") == "sh510300"
    assert normalize_cn_symbol("159915") == "sz159915"
    assert infer_asset_type("sh510300") == "etf"
    assert infer_asset_type("sh600519") == "stock"


def test_parse_tencent_quote_fields_and_units() -> None:
    quotes = parse_tencent_response(_payload())
    assert len(quotes) == 1
    quote = quotes[0]
    assert quote.symbol == "sh600519"
    assert quote.name == "贵州茅台"
    assert quote.price == 1297.40
    assert quote.high == 1297.89
    assert quote.change_pct == 0.39
    assert quote.volume_ratio == 0.54
    assert quote.amount_cny == 2_086_008_422.0
    assert quote.upper_limit == 1421.53
    assert quote.lower_limit == 1163.07
    assert quote.quoted_at.isoformat() == "2026-08-28T16:15:00+08:00"
