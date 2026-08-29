from __future__ import annotations


def classify_volume(
    ratio: float | None,
    *,
    shrink_below: float = 0.8,
    expand_above: float = 1.2,
) -> str:
    if ratio is None:
        return "无数据"
    if ratio < shrink_below:
        return "缩量"
    if ratio > expand_above:
        return "放量"
    return "常量"
