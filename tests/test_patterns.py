from ashare_pulse.analysis.patterns import detect_price_patterns, normalize_price_digits


def labels(price: float, decimals: int = 2) -> set[str]:
    return {match.label for match in detect_price_patterns(price, decimals=decimals)}


def test_normalize_price_digits_uses_market_precision() -> None:
    assert normalize_price_digits(36.36, 2) == ("36.36", "3636")
    assert normalize_price_digits(1.2344, 3) == ("1.234", "1234")


def test_detects_pair_top_examples() -> None:
    assert "对子顶" in labels(36.36)
    assert "对子顶" in labels(88.99)
    assert "对子顶" in labels(66.22)
    assert "对子顶" in labels(32.32)


def test_strict_patterns_reject_partial_or_decorative_matches() -> None:
    assert labels(444.41).isdisjoint({"对子顶", "豹子顶"})
    assert labels(444.13).isdisjoint({"对子顶", "豹子顶"})
    assert labels(18.99).isdisjoint({"对子顶", "豹子顶"})
    assert labels(27.72).isdisjoint({"对子顶", "豹子顶"})


def test_leopard_takes_precedence_over_pair() -> None:
    result = labels(777.77)
    assert "豹子顶" in result
    assert "对子顶" not in result


def test_detects_round_and_sequence() -> None:
    assert "整数顶" in labels(66.00)
    assert "顺子顶" in labels(12.34)


def test_custom_regex_is_configurable() -> None:
    result = detect_price_patterns(
        12.21,
        custom_regex=[{"name": "mirror", "label": "镜像顶", "regex": r"1221$"}],
    )
    assert any(item.label == "镜像顶" for item in result)


def test_invalid_or_missing_price_has_no_pattern() -> None:
    assert detect_price_patterns(None) == []
    assert detect_price_patterns(0) == []
