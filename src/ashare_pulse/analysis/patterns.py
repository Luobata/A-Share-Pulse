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


def _longest_nonzero_run(digits: str) -> tuple[str, int]:
    best_digit = ""
    best_length = 0
    current_digit = ""
    current_length = 0
    for digit in digits:
        if digit == current_digit:
            current_length += 1
        else:
            current_digit = digit
            current_length = 1
        if digit != "0" and current_length > best_length:
            best_digit = digit
            best_length = current_length
    return best_digit, best_length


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
    repeated_digit, repeated_length = _longest_nonzero_run(digits)

    if "leopard_top" in enabled and repeated_length >= 3:
        matches.append(
            PatternMatch(
                pattern_id="leopard_top",
                label="豹子顶",
                price=price,
                normalized_digits=digits,
                evidence=f"数字 {repeated_digit} 连续出现 {repeated_length} 次（{formatted}）",
            )
        )

    suffix_pair = len(digits) >= 2 and digits[-1] == digits[-2] and digits[-1] != "0"
    abab = len(digits) >= 4 and digits[-4] == digits[-2] and digits[-3] == digits[-1]
    palindrome = len(digits) >= 4 and digits[-4:] == digits[-4:][::-1]
    if "pair_top" in enabled and repeated_length < 3 and (suffix_pair or abab or palindrome):
        evidence_type = "尾数对子" if suffix_pair else "ABAB/对称组合"
        matches.append(
            PatternMatch(
                pattern_id="pair_top",
                label="对子顶",
                price=price,
                normalized_digits=digits,
                evidence=f"{evidence_type}（{formatted}）",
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
