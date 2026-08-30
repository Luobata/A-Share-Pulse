from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ashare_pulse.models import PatternMatch


def normalize_price_digits(price: float, decimals: int) -> tuple[str, str]:
    quantum = Decimal(1).scaleb(-decimals)
    decimal_price = Decimal(str(price)).quantize(quantum, rounding=ROUND_HALF_UP)
    formatted = format(decimal_price, f".{decimals}f")
    return formatted, formatted.replace(".", "")


def _strict_pair_type(digits: str) -> str | None:
    """Return the whole-price pair layout; partial suffix matches are rejected."""
    if len(digits) != 4:
        return None
    first, second, third, fourth = digits
    if first != "0" and third != "0" and first == second and third == fourth and first != third:
        return "AABB"
    if first != "0" and first == third and second == fourth and first != second:
        return "ABAB"
    return None


def _is_strict_leopard(digits: str) -> bool:
    return len(digits) >= 4 and digits[0] != "0" and len(set(digits)) == 1


def _has_sequence(digits: str, minimum: int = 4) -> bool:
    if len(digits) < minimum:
        return False
    for start in range(len(digits) - minimum + 1):
        chunk = digits[start : start + minimum]
        values = [int(item) for item in chunk]
        pairs = list(zip(values, values[1:], strict=False))
        ascending = all(right - left == 1 for left, right in pairs)
        descending = all(right - left == -1 for left, right in pairs)
        if ascending or descending:
            return True
    return False


def detect_price_patterns(
    price: float | None,
    *,
    decimals: int = 2,
    enabled_types: list[str] | tuple[str, ...] | None = None,
    custom_regex: list[dict[str, Any]] | None = None,
) -> list[PatternMatch]:
    if price is None or price <= 0:
        return []
    enabled = set(enabled_types or ("pair_top", "leopard_top", "round_top", "sequence_top"))
    formatted, digits = normalize_price_digits(price, decimals)
    matches: list[PatternMatch] = []

    strict_leopard = _is_strict_leopard(digits)
    if "leopard_top" in enabled and strict_leopard:
        matches.append(
            PatternMatch(
                pattern_id="leopard_top",
                label="豹子顶",
                price=price,
                normalized_digits=digits,
                evidence=f"完整价格数字全部相同（{formatted}）",
            )
        )

    pair_type = _strict_pair_type(digits)
    if "pair_top" in enabled and not strict_leopard and pair_type:
        matches.append(
            PatternMatch(
                pattern_id="pair_top",
                label="对子顶",
                price=price,
                normalized_digits=digits,
                evidence=f"完整价格符合 {pair_type} 结构（{formatted}）",
            )
        )

    if "round_top" in enabled and formatted.split(".", maxsplit=1)[1] == "0" * decimals:
        matches.append(
            PatternMatch(
                pattern_id="round_top",
                label="整数顶",
                price=price,
                normalized_digits=digits,
                evidence=f"小数位全为 0（{formatted}）",
            )
        )

    if "sequence_top" in enabled and _has_sequence(digits):
        matches.append(
            PatternMatch(
                pattern_id="sequence_top",
                label="顺子顶",
                price=price,
                normalized_digits=digits,
                evidence=f"包含连续递增或递减数字（{formatted}）",
            )
        )

    for custom in custom_regex or []:
        name = str(custom.get("name") or "custom_top")
        expression = custom.get("regex")
        if expression and re.search(str(expression), digits):
            matches.append(
                PatternMatch(
                    pattern_id=name,
                    label=str(custom.get("label") or name),
                    price=price,
                    normalized_digits=digits,
                    evidence=f"匹配自定义规则 {expression}（{formatted}）",
                )
            )
    return matches
