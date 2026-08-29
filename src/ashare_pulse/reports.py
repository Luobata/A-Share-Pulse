from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _fmt_number(value: object, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return _cell(value)


def _fmt_pct(value: object) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):+.2f}%"
    except (TypeError, ValueError):
        return _cell(value)


def _fmt_ratio(value: object) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.2f}x"
    except (TypeError, ValueError):
        return _cell(value)


def _markdown_table(headers: list[str], rows: list[list[object]]) -> list[str]:
    if not rows:
        return ["暂无数据。"]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows)
    return lines


def render_us_report(payload: dict[str, Any]) -> str:
    lines = [
        "# 09:00 美股隔夜数据",
        "",
        f"生成时间：{payload['generated_at']}",
        "",
        "> 本报告只汇总行情、量能和信息检索结果，不自动生成买卖结论。",
        "",
        "## 主要指数",
        "",
    ]
    benchmark_rows = [
        [
            item.get("name"),
            item.get("symbol"),
            item.get("session_date") or "—",
            _fmt_number(item.get("close")),
            _fmt_pct(item.get("change_pct")),
            _fmt_ratio(item.get("volume_ratio")),
            item.get("volume_state"),
        ]
        for item in payload.get("benchmarks", [])
    ]
    lines.extend(
        _markdown_table(
            ["名称", "代码", "交易日", "收盘", "涨跌", "量比", "量能"],
            benchmark_rows,
        )
    )
    for group in payload.get("groups", []):
        lines.extend(
            [
                "",
                f"## {group.get('name')}",
                "",
                (
                    f"组内中位涨跌：{_fmt_pct(group.get('median_change_pct'))}；"
                    f"中位量比：{_fmt_ratio(group.get('median_volume_ratio'))}；"
                    f"量能判断：{group.get('volume_state')}。"
                ),
                "",
            ]
        )
        group_rows = [
            [
                item.get("name"),
                item.get("symbol"),
                item.get("session_date") or "—",
                _fmt_number(item.get("close")),
                _fmt_pct(item.get("change_pct")),
                _fmt_ratio(item.get("volume_ratio")),
                item.get("volume_state"),
            ]
            for item in group.get("assets", [])
        ]
        lines.extend(
            _markdown_table(
                ["名称", "代码", "交易日", "收盘", "涨跌", "量比", "量能"],
                group_rows,
            )
        )
    lines.extend(["", "## 隔夜信息检索", ""])
    news = payload.get("news", [])
    if news:
        for item in news:
            source = f" · {item['source']}" if item.get("source") else ""
            published = f" · {item['published_at']}" if item.get("published_at") else ""
            lines.append(
                f"- [{_cell(item['title'])}]({item['url']}) — "
                f"`{_cell(item['query'])}`{source}{published}"
            )
    else:
        lines.append("暂无检索结果。")
    if payload.get("errors"):
        lines.extend(["", "## 数据异常", ""])
        lines.extend(f"- {_cell(error)}" for error in payload["errors"])
    lines.append("")
    return "\n".join(lines)


def render_a_share_report(payload: dict[str, Any]) -> str:
    phase = payload.get("job")
    title = "14:00 粗复盘" if phase == "intraday" else "16:30 收盘复盘"
    lines = [
        f"# {title}",
        "",
        f"生成时间：{payload['generated_at']}",
        "",
        "> 数字顶形态仅是对当日最高价的可审计标签，不等同于见顶或交易建议。",
        "",
        "## 大盘代理ETF",
        "",
    ]
    market_rows = [
        [
            item.get("name"),
            item.get("symbol"),
            _fmt_number(item.get("price"), 3),
            _fmt_pct(item.get("change_pct")),
            _fmt_ratio(item.get("volume_ratio")),
        ]
        for item in payload.get("market", {}).get("etfs", [])
    ]
    lines.extend(_markdown_table(["名称", "代码", "价格", "涨跌", "量比"], market_rows))
    lines.extend(["", "## 持仓复盘", ""])
    holding_rows = []
    for item in payload.get("holdings", []):
        patterns = "、".join(pattern["label"] for pattern in item.get("patterns", [])) or "—"
        if item.get("error"):
            holding_rows.append(
                [item.get("name"), item.get("symbol"), "—", "—", "—", "—", "—", item["error"]]
            )
            continue
        flags = []
        if item.get("sector_divergence_alert"):
            flags.append("板块偏离较大")
        if item.get("sector_pattern_cluster"):
            flags.append("板块数字顶聚集")
        holding_rows.append(
            [
                item.get("name"),
                item.get("symbol"),
                _fmt_number(item.get("price"), 3),
                _fmt_pct(item.get("change_pct")),
                f"{item.get('volume_state')} / {_fmt_ratio(item.get('volume_ratio'))}",
                f"{item.get('sector_alignment')} / {_fmt_pct(item.get('sector_change_pct'))}",
                f"{item.get('etf_alignment')} / {_fmt_pct(item.get('related_etf_change_pct'))}",
                "；".join([patterns, *flags]) if flags else patterns,
            ]
        )
    lines.extend(
        _markdown_table(
            ["名称", "代码", "价格", "涨跌", "量能", "同板块", "相关ETF", "形态/提示"],
            holding_rows,
        )
    )
    if not payload.get("holdings"):
        lines.append("")
        lines.append("尚未配置持仓，请编辑 `config/portfolio.local.yaml`。")

    lines.extend(["", "## 关注板块", ""])
    sector_rows = [
        [
            item.get("name"),
            item.get("member_source"),
            item.get("member_count"),
            _fmt_pct(item.get("change_pct_median")),
            _fmt_pct(item.get("etf_change_pct_median")),
            (
                f"{float(item['advancer_ratio']) * 100:.1f}%"
                if item.get("advancer_ratio") is not None
                else "—"
            ),
            f"{item.get('volume_state')} / {_fmt_ratio(item.get('volume_ratio_median'))}",
            item.get("market_alignment"),
            (
                f"{item.get('pattern_symbol_count')}只 / "
                f"{float(item.get('pattern_ratio', 0)) * 100:.1f}%"
                + ("（聚集）" if item.get("pattern_cluster") else "")
            ),
        ]
        for item in payload.get("sectors", [])
    ]
    lines.extend(
        _markdown_table(
            [
                "板块",
                "成分来源",
                "成分数",
                "成分中位涨跌",
                "ETF中位涨跌",
                "上涨占比",
                "量能",
                "与大盘",
                "数字顶",
            ],
            sector_rows,
        )
    )
    for sector in payload.get("sectors", []):
        events = sector.get("pattern_events", [])
        if not events:
            continue
        lines.extend(["", f"### {sector.get('name')}数字高点明细", ""])
        event_rows = [
            [
                item.get("name"),
                item.get("symbol"),
                _fmt_number(item.get("high"), 3),
                _fmt_pct(item.get("change_pct")),
                item.get("label"),
                item.get("evidence"),
            ]
            for item in events[:50]
        ]
        lines.extend(
            _markdown_table(["名称", "代码", "最高价", "涨跌", "标签", "匹配依据"], event_rows)
        )
        if len(events) > 50:
            lines.append("")
            lines.append(f"仅展示前50条，完整结果见同目录 JSON（共{len(events)}条）。")
    if payload.get("errors"):
        lines.extend(["", "## 数据异常", ""])
        lines.extend(f"- {_cell(error)}" for error in payload["errors"])
    lines.extend(
        [
            "",
            "## 口径",
            "",
            f"- 量能：{payload['methodology']['volume']}",
            f"- 数字形态：{payload['methodology']['patterns']}",
            f"- 一致性：{payload['methodology']['alignment']}",
            "",
        ]
    )
    return "\n".join(lines)


class ReportWriter:
    def __init__(self, reports_dir: Path) -> None:
        self.reports_dir = reports_dir

    def write(
        self,
        *,
        slug: str,
        generated_at: datetime,
        markdown: str,
        payload: dict[str, Any],
    ) -> tuple[Path, Path]:
        output_dir = self.reports_dir / generated_at.strftime("%Y-%m-%d")
        output_dir.mkdir(parents=True, exist_ok=True)
        markdown_path = output_dir / f"{slug}.md"
        json_path = output_dir / f"{slug}.json"
        markdown_path.write_text(markdown, encoding="utf-8")
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return markdown_path, json_path
