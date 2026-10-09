from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

SENTIMENT_HISTORY_MARKER = "<!-- ashare-pulse:sentiment-history-chart -->"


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


def _fmt_pp(value: object) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):+.2f}个百分点"
    except (TypeError, ValueError):
        return _cell(value)


def _sentiment_window_cell(group: dict[str, Any], window: int) -> str:
    row = group.get("windows", {}).get(str(window), {})
    if not row.get("valid_count"):
        return "—"
    net = row.get("net_breadth_pct")
    net_text = f"{float(net):+g}" if net is not None else "—"
    return (
        f"上{row.get('above_count', 0)}/下{row.get('below_count', 0)}"
        f"/平{row.get('equal_count', 0)}；"
        f"上穿{row.get('crossed_above_count', 0)}/下破{row.get('crossed_below_count', 0)}；"
        f"净{net_text}"
    )


def _sentiment_asset_cell(asset: dict[str, Any], window: int) -> str:
    row = asset.get("windows", {}).get(str(window), {})
    if not row.get("valid"):
        return "—"
    position = {"above": "上方", "below": "下方", "equal": "持平"}.get(row.get("position"), "—")
    if row.get("crossed_above"):
        position += "/上穿"
    elif row.get("crossed_below"):
        position += "/下破"
    if row.get("distance_pct") is not None:
        score = row.get("emotion_score")
        score_text = f"{float(score):.1f}分" if score is not None else "无评分基线"
        position += f"（偏离{_fmt_pct(row['distance_pct'])}；{score_text}）"
    return position


def _emotion_score(item: dict[str, Any]) -> float | None:
    value = item.get("emotion_score")
    if "emotion_score" in item and value is None:
        return None
    if value is not None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    legacy = item.get("score")
    if legacy is not None:
        try:
            return (float(legacy) + 100) / 2
        except (TypeError, ValueError):
            return None
    position_scores = {"above": 100.0, "equal": 50.0, "below": 0.0}
    scores = [
        position_scores[row["position"]]
        for row in item.get("windows", {}).values()
        if row.get("valid") and row.get("position") in position_scores
    ]
    return sum(scores) / len(scores) if scores else None


def _emotion_label(item: dict[str, Any]) -> str:
    return str(item.get("emotion_label") or item.get("label") or "无数据")


def _emotion_group_window_cell(group: dict[str, Any], window: int) -> str:
    row = group.get("windows", {}).get(str(window), {})
    if not row.get("valid_count"):
        return "—"
    score = row.get("emotion_score")
    if "emotion_score" not in row and row.get("net_breadth_pct") is not None:
        score = (float(row["net_breadth_pct"]) + 100) / 2
    score_text = f"{float(score):.1f}" if score is not None else "—"
    return (
        f"{score_text}（上{row.get('above_count', 0)}/下{row.get('below_count', 0)}"
        f"/平{row.get('equal_count', 0)}）"
    )


def _sentiment_group_rows(groups: list[dict[str, Any]], windows: list[int]) -> list[list[object]]:
    rows: list[list[object]] = []
    for group in groups:
        score = _emotion_score(group)
        rows.append(
            [
                group.get("name"),
                (
                    f"{group.get('available_member_count', 0)}/"
                    f"{group.get('configured_member_count', 0)}"
                ),
                (
                    f"{group.get('scored_member_count', group.get('available_member_count', 0))}/"
                    f"{group.get('configured_member_count', 0)}"
                ),
                *[_sentiment_window_cell(group, window) for window in windows],
                (
                    f"{float(score):.1f} / {_emotion_label(group)}"
                    if score is not None
                    else _emotion_label(group)
                ),
            ]
        )
    return rows


def _daily_review_lines(payload: dict[str, Any]) -> list[str]:
    market = payload.get("market", {})
    sectors = payload.get("sectors", [])
    daily_sentiment = payload.get("daily_sentiment", {})
    lines = ["## 当日复盘", ""]
    if market.get("data_as_of"):
        lines.extend([f"行情量能截至：{market.get('data_as_of')}。", ""])

    volume_rows: list[list[object]] = []
    market_etfs = market.get("etfs", [])
    if market_etfs:
        market_sample_count = market.get("volume_sample_count")
        if market_sample_count is None:
            market_sample_count = sum(item.get("volume_ratio") is not None for item in market_etfs)
        volume_rows.append(
            [
                "大盘",
                "宽基ETF综合",
                market.get("volume_reference") or "配置宽基指数ETF量比中位数",
                _fmt_ratio(market.get("volume_ratio_median")),
                market.get("volume_state") or "—",
                f"{market_sample_count}/{market.get('configured_etf_count', len(market_etfs))}",
            ]
        )
    volume_rows.extend(
        [
            "指数",
            item.get("name") or item.get("symbol"),
            "单只宽基ETF代理",
            _fmt_ratio(item.get("volume_ratio")),
            item.get("volume_state") or "—",
            "1/1" if item.get("volume_ratio") is not None else "0/1",
        ]
        for item in market_etfs
    )
    volume_rows.extend(
        [
            "板块",
            item.get("name"),
            item.get("volume_reference") or "板块成分量比中位数",
            _fmt_ratio(item.get("volume_ratio_median")),
            item.get("volume_state") or "—",
            (
                f"{item.get('volume_sample_count', item.get('member_count', 0))}/"
                f"{item.get('member_count', 0)}"
            ),
        ]
        for item in sectors
    )
    lines.extend(["### 当日量能", ""])
    lines.extend(
        _markdown_table(
            ["范围", "名称", "取值口径", "量比", "缩量/放量", "有效/配置"],
            volume_rows,
        )
    )
    lines.extend(
        [
            "",
            f"量能口径：{payload.get('methodology', {}).get('volume') or '—'}",
            "",
        ]
    )

    if not daily_sentiment.get("enabled"):
        lines.extend(["### 情绪指标", "", "本节点未启用日 K 情绪计算。", ""])
        return lines

    windows = [int(value) for value in daily_sentiment.get("windows", [5, 10, 20, 30])]
    actual_cutoff = daily_sentiment.get("as_of_date")
    requested_cutoff = daily_sentiment.get("requested_cutoff")
    cutoff_text = f"日 K 情绪实际截至：{actual_cutoff or '—'}"
    if requested_cutoff and requested_cutoff != actual_cutoff:
        cutoff_text += f"（请求截止 {requested_cutoff}，已回落到最近完整交易日）"
    emotion_rows: list[list[object]] = []
    aggregate = daily_sentiment.get("market", {}).get("aggregate")
    if aggregate:
        scored_count = aggregate.get(
            "scored_member_count", aggregate.get("available_member_count", 0)
        )
        emotion_rows.append(
            [
                "大盘",
                aggregate.get("name"),
                f"{scored_count}/{aggregate.get('configured_member_count', 0)}",
                *[_emotion_group_window_cell(aggregate, window) for window in windows],
                (
                    f"{_emotion_score(aggregate):.1f} / {_emotion_label(aggregate)}"
                    if _emotion_score(aggregate) is not None
                    else "无数据"
                ),
            ]
        )
    emotion_rows.extend(
        [
            "指数",
            item.get("name") or item.get("symbol"),
            (
                f"{item.get('valid_score_window_count', item.get('valid_window_count', 0))}/"
                f"{len(windows)}周期"
            ),
            *[_sentiment_asset_cell(item, window) for window in windows],
            (
                f"{_emotion_score(item):.1f} / {_emotion_label(item)}"
                if _emotion_score(item) is not None
                else "无数据"
            ),
        ]
        for item in daily_sentiment.get("market", {}).get("assets", [])
    )
    emotion_rows.extend(
        [
            "板块",
            item.get("name"),
            (
                f"{item.get('scored_member_count', item.get('available_member_count', 0))}/"
                f"{item.get('configured_member_count', 0)}"
            ),
            *[_emotion_group_window_cell(item, window) for window in windows],
            (
                f"{_emotion_score(item):.1f} / {_emotion_label(item)}"
                if _emotion_score(item) is not None
                else "无数据"
            ),
        ]
        for item in daily_sentiment.get("industry_groups", [])
    )
    score_range = daily_sentiment.get("score_range", [0, 100])
    score_title = (
        f"{score_range[0]}–{score_range[1]} 连续情绪评分"
        if daily_sentiment.get("score_model")
        else "0–100 情绪评分（旧版均线广度）"
    )
    lines.extend(
        [
            f"### {score_title}",
            "",
            cutoff_text + "。",
            "",
            f"评分口径：{daily_sentiment.get('score_methodology') or '—'}。",
            "",
        ]
    )
    lines.extend(
        _markdown_table(
            ["范围", "名称", "可评分样本", *(f"MA{window}" for window in windows), "情绪分"],
            emotion_rows,
        )
    )
    history = daily_sentiment.get("history", {})
    if history.get("session_count"):
        lines.extend(
            [
                "",
                "### 过去30个交易日情绪分曲线",
                "",
                (
                    f"实际覆盖 {history.get('session_count')} 个交易日；"
                    f"{history.get('methodology') or '完整点位保存在同目录 JSON'}。"
                ),
                "",
                SENTIMENT_HISTORY_MARKER,
                "",
            ]
        )
    return lines


def _intraday_trend_cell(comparisons: list[dict[str, Any]], reference_type: str) -> str:
    references = [item for item in comparisons if item.get("reference_type") == reference_type]
    if not references:
        return "未配置"

    similar = [item for item in references if item.get("trend_state") == "similar"]
    comparable = [item for item in references if item.get("correlation") is not None]
    unavailable_count = len(references) - len(comparable)
    if not similar:
        if not comparable:
            return f"数据不足（已配置{len(references)}只）"
        best = max(comparable, key=lambda item: float(item["correlation"]))
        unavailable_text = f"；{unavailable_count}只数据不足" if unavailable_count else ""
        return (
            f"否（可比{len(comparable)}/{len(references)}只，"
            f"最高{best.get('name')} r={float(best['correlation']):.2f}{unavailable_text}）"
        )

    related_actor = "ETF" if reference_type == "sector_etf" else "指数代理"
    details = []
    for item in sorted(
        similar,
        key=lambda value: (
            value.get("lead_order") == "undetermined",
            -float(value.get("correlation") or 0),
            value.get("name") or "",
        ),
    ):
        lead_order = item.get("lead_order")
        lead_minutes = float(item.get("lead_minutes") or 0)
        if lead_order == "holding_leads":
            lead_text = f"个股先{lead_minutes:g}分钟"
        elif lead_order == "related_leads":
            lead_text = f"{related_actor}先{lead_minutes:g}分钟"
        elif lead_order == "synchronous":
            lead_text = "同步"
        else:
            lead_text = "无法判先后（无可比动作）"
        matching_event = item.get("matching_event") or {}
        matching_text = (
            f"，对照动作{matching_event.get('label')}"
            if matching_event and lead_order != "undetermined"
            else ""
        )
        details.append(
            f"{item.get('name')}：是(r={float(item['correlation']):.2f})，"
            f"{lead_text}{matching_text}"
        )

    not_similar_count = sum(item.get("trend_state") == "not_similar" for item in references)
    if not_similar_count:
        details.append(f"另{not_similar_count}只未达同趋势阈值")
    if unavailable_count:
        details.append(f"{unavailable_count}只数据不足")
    return "；".join(details)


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
    market_session = payload.get("market_session", {})
    lines = [
        "# 09:00 美股隔夜数据",
        "",
        f"生成时间：{payload['generated_at']}",
        "",
        f"目标美股交易日：{market_session.get('target_session_date', '未知')}",
        "",
        f"SOP版本：{payload.get('sop_version', 'unversioned')}",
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
        f"SOP版本：{payload.get('sop_version', 'unversioned')}",
        "",
        f"行情时间：{payload.get('market', {}).get('data_as_of') or '—'}",
        "",
        "> 数字顶形态仅是对当日最高价的可审计标签，不等同于见顶或交易建议。",
        "",
    ]
    if payload.get("market", {}).get("is_stale"):
        lines.extend(
            [
                "> 注意：本次运行时间与行情交易日不同，报告使用最近一次可获得的行情快照。",
                "",
            ]
        )
    lines.extend(_daily_review_lines(payload))
    summary = payload.get("portfolio_summary", {})
    if summary.get("holding_count"):
        strongest = "、".join(
            f"{item.get('name')}（{_fmt_pct(item.get('change_pct'))}）"
            for item in summary.get("strongest", [])
        )
        weakest = "、".join(
            f"{item.get('name')}（{_fmt_pct(item.get('change_pct'))}）"
            for item in summary.get("weakest", [])
        )
        clusters = "、".join(summary.get("pattern_cluster_sectors", [])) or "无"
        lines.extend(
            [
                "## 组合概览",
                "",
                (
                    f"- 共 {summary.get('holding_count')} 只，取得行情 "
                    f"{summary.get('quoted_count')} 只；上涨 {summary.get('advancing_count')} 只，"
                    f"下跌 {summary.get('declining_count')} 只，"
                    f"平盘 {summary.get('flat_count')} 只。"
                ),
                f"- 标的涨跌中位数：{_fmt_pct(summary.get('median_change_pct'))}。",
                (
                    f"- 放量 {summary.get('expanded_volume_count')} 只，"
                    f"缩量 {summary.get('contracted_volume_count')} 只；"
                    f"相对板块偏离告警 {summary.get('sector_divergence_alert_count')} 只。"
                ),
                (
                    f"- 出现数字高点标签 {summary.get('patterned_holding_count')} 只；"
                    f"板块级聚集：{clusters}。"
                ),
                f"- 相对较强：{strongest or '—'}。",
                f"- 相对较弱：{weakest or '—'}。",
                f"- 统计说明：{summary.get('weighting_note')}",
                "",
            ]
        )
    lines.extend(["## 大盘代理ETF", ""])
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
            relative = item.get("sector_relative_pct")
            direction = "跑赢" if relative is not None and float(relative) > 0 else "跑输"
            flags.append(f"{direction}板块 {_fmt_pp(relative)}")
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
                (
                    f"{item.get('related_asset_alignment')} / "
                    f"{_fmt_pct(item.get('related_asset_change_pct'))}"
                ),
                "；".join([patterns, *flags]) if flags else patterns,
            ]
        )
    lines.extend(
        _markdown_table(
            ["名称", "代码", "价格", "涨跌", "量能", "同板块", "关联标的", "形态/提示"],
            holding_rows,
        )
    )
    if not payload.get("holdings"):
        lines.append("")
        lines.append("尚未配置持仓，请编辑 `config/portfolio.local.yaml`。")

    if payload.get("holdings"):
        lines.extend(["", "## 独立标签与关联标的", ""])
        relationship_rows = []
        for item in payload.get("holdings", []):
            counts = item.get("relationship_type_counts", {})
            tag_names = "、".join(tag.get("name", "") for tag in item.get("asset_tags", [])) or "—"
            relationship_rows.append(
                [
                    item.get("name"),
                    tag_names,
                    counts.get("sector_peer", 0),
                    counts.get("tag_peer", 0),
                    counts.get("sector_etf", 0),
                    counts.get("market_benchmark", 0),
                    sum(
                        value
                        for key, value in counts.items()
                        if key
                        not in {
                            "sector_peer",
                            "tag_peer",
                            "sector_etf",
                            "market_benchmark",
                        }
                    ),
                ]
            )
        lines.extend(
            _markdown_table(
                [
                    "持仓",
                    "证券标签",
                    "同板块标的",
                    "同标签标的",
                    "板块ETF",
                    "大盘基准",
                    "人工/其他关系",
                ],
                relationship_rows,
            )
        )
        lines.extend(
            [
                "",
                "同标签成员自动形成 `tag_peer` 关联标的；标签可在 `config/tags.local.yaml` "
                "增删，人工关系可在 `config/relationships.local.yaml` 维护。",
            ]
        )

    intraday_analysis = payload.get("intraday_analysis", {})
    if intraday_analysis.get("enabled"):
        lines.extend(["", "## 当日动作归因", ""])
        action_rows = [
            [
                item.get("name"),
                "是" if item.get("daily_rise") else "否",
                item.get("rapid_rise_count", 0),
                "是" if item.get("touched_limit_up") else "否",
                item.get("limit_status"),
                item.get("limit_break_count", 0),
                item.get("limit_reseal_count", 0),
            ]
            for item in intraday_analysis.get("holding_actions", [])
        ]
        lines.extend(
            _markdown_table(
                ["持仓", "当日上涨", "快速拉升", "触及涨停", "涨停状态", "炸板", "回封"],
                action_rows,
            )
        )
        lines.extend(["", "## 日内事件与领先响应", ""])
        definitions = intraday_analysis.get("definitions", {})
        if definitions:
            lines.extend(
                [
                    f"- 当日上涨：{definitions.get('daily_rise')}。",
                    f"- 快速拉升：{definitions.get('rapid_rise')}。",
                    f"- 涨停/炸板：{definitions.get('limit_actions')}。",
                    f"- 反转：{definitions.get('reversal')}。",
                    f"- 相似曲线：{definitions.get('similarity')}。",
                ]
            )
            if definitions.get("etf_index_trend"):
                lines.append(f"- ETF/指数联动：{definitions.get('etf_index_trend')}。")
            lines.append("")
        event_rows = []
        for item in intraday_analysis.get("holding_events", []):
            event = item.get("event", {})
            leader = item.get("leader", {})
            leaders = item.get("leaders", [leader])
            related = sorted(
                item.get("responses", []),
                key=lambda response: (
                    response.get("lag_minutes") is None,
                    abs(float(response.get("lag_minutes") or 0)),
                ),
            )
            response_text = (
                "、".join(
                    (
                        f"{response.get('name')}"
                        + (
                            f"/{response.get('matching_event', {}).get('label')}"
                            if response.get("matching_event")
                            else ""
                        )
                        + (
                            f"({float(response['lag_minutes']):+g}分钟)"
                            if response.get("lag_minutes") is not None
                            else f"(相关{float(response['correlation']):.2f})"
                        )
                    )
                    for response in related[:4]
                )
                or "无匹配"
            )
            leader_text = "、".join(
                f"{candidate.get('name')}/{candidate.get('event_label')}" for candidate in leaders
            )
            event_rows.append(
                [
                    item.get("name"),
                    event.get("label"),
                    str(event.get("timestamp", ""))[11:16] or "—",
                    _fmt_pct(event.get("move_pct")),
                    (
                        "不适用"
                        if event.get("event_type") != "rapid_rise"
                        else "是"
                        if event.get("volume_confirmed") is True
                        else "否"
                        if event.get("volume_confirmed") is False
                        else "基线不足"
                    ),
                    (
                        leader_text
                        + (
                            "（并列最先）"
                            if item.get("joint_leader")
                            else f"（领先{float(item.get('leader_lead_minutes', 0)):g}分钟）"
                        )
                    ),
                    response_text,
                ]
            )
        lines.extend(
            _markdown_table(
                ["持仓", "事件", "时间", "幅度", "量能确认", "最先响应", "相似/同类响应"],
                event_rows,
            )
        )
        if not event_rows:
            lines.append("")
            lines.append("当前配置阈值下，持仓未触发上涨、快速拉升、涨停或反转事件。")

        lines.extend(["", "### ETF 与宽基指数趋势联动", ""])
        lines.append(
            "同趋势沿用上述事件窗口内的一分钟收益相关阈值；只有同趋势且双方存在可比动作，"
            "才判断个股、ETF 或指数代理谁先达到各自阈值。"
        )
        lines.append("")
        trend_rows = []
        for item in intraday_analysis.get("holding_events", []):
            event = item.get("event", {})
            comparisons = item.get("trend_comparisons", [])
            trend_rows.append(
                [
                    item.get("name"),
                    event.get("label"),
                    str(event.get("timestamp", ""))[11:16] or "—",
                    _intraday_trend_cell(comparisons, "sector_etf"),
                    _intraday_trend_cell(comparisons, "market_benchmark"),
                ]
            )
        lines.extend(
            _markdown_table(
                [
                    "持仓",
                    "事件",
                    "时间",
                    "主题/行业 ETF（同趋势与先后）",
                    "宽基指数代理（同趋势与先后）",
                ],
                trend_rows,
            )
        )

    daily_sentiment = payload.get("daily_sentiment", {})
    if daily_sentiment.get("enabled"):
        windows = [int(value) for value in daily_sentiment.get("windows", [5, 10, 20, 30])]
        actual_cutoff = daily_sentiment.get("as_of_date")
        requested_cutoff = daily_sentiment.get("requested_cutoff")
        cutoff_text = f"数据实际截至：{actual_cutoff or '—'}"
        if requested_cutoff and requested_cutoff != actual_cutoff:
            cutoff_text += f"（请求截止 {requested_cutoff}，已自动回落到最近交易日）"
        lines.extend(
            [
                "",
                "## 每日均线情绪广度",
                "",
                cutoff_text + "。",
                "",
                f"口径：{daily_sentiment.get('methodology') or '—'}。",
                "",
                f"综合分：{daily_sentiment.get('score_methodology') or '—'}。",
                "",
                "### 大盘代理",
                "",
            ]
        )
        headers = [
            "范围",
            "广度有效/配置",
            "情绪可评分/配置",
            *(f"MA{window}" for window in windows),
            "情绪分",
        ]
        market = daily_sentiment.get("market", {})
        aggregate = market.get("aggregate")
        lines.extend(
            _markdown_table(
                headers,
                _sentiment_group_rows([aggregate], windows) if aggregate else [],
            )
        )
        lines.extend(["", "#### 大盘指数ETF明细", ""])
        market_asset_rows = [
            [
                item.get("name"),
                item.get("symbol"),
                item.get("session_date") or "—",
                _fmt_number(item.get("close"), 3),
                *[_sentiment_asset_cell(item, window) for window in windows],
                (
                    f"{_emotion_score(item):.1f} / {_emotion_label(item)}"
                    if _emotion_score(item) is not None
                    else "无数据"
                ),
            ]
            for item in market.get("assets", [])
        ]
        lines.extend(
            _markdown_table(
                [
                    "指数代理",
                    "代码",
                    "交易日",
                    "收盘",
                    *(f"MA{window}" for window in windows),
                    "情绪分",
                ],
                market_asset_rows,
            )
        )
        lines.extend(["", "### 行业/关注板块", ""])
        lines.extend(
            _markdown_table(
                headers,
                _sentiment_group_rows(daily_sentiment.get("industry_groups", []), windows),
            )
        )
        lines.extend(["", "### 独立标签板块", ""])
        lines.extend(
            _markdown_table(
                headers,
                _sentiment_group_rows(daily_sentiment.get("sector_groups", []), windows),
            )
        )

    daily_similarity = payload.get("daily_curve_similarity", {})
    if daily_similarity.get("enabled"):
        requested_cutoff = daily_similarity.get("requested_cutoff")
        actual_cutoff = daily_similarity.get("as_of_date")
        cutoff_text = f"数据实际截至：{actual_cutoff or '—'}"
        if requested_cutoff and requested_cutoff != actual_cutoff:
            cutoff_text += f"（请求截止 {requested_cutoff}，已自动回落到最近交易日）"
        cutoff_text += "。"
        lines.extend(
            [
                "",
                "## 日K分段曲线相似与先后",
                "",
                cutoff_text,
                "",
                f"口径：{daily_similarity.get('methodology') or '—'}。",
                "",
            ]
        )
        daily_match_rows = []
        for holding in daily_similarity.get("holdings", []):
            for match in holding.get("matches", []):
                if match.get("order") == "holding_leads":
                    order = f"{holding.get('name')}领先{match.get('lead_sessions')}日"
                elif match.get("order") == "related_leads":
                    order = f"{match.get('related_name')}领先{match.get('lead_sessions')}日"
                else:
                    order = "同步"
                relation = "、".join(
                    [
                        *match.get("relation_types", []),
                        *(f"tag:{tag_id}" for tag_id in match.get("tag_ids", [])),
                    ]
                )
                holding_segment = match.get("holding_segment", {})
                related_segment = match.get("related_segment", {})
                daily_match_rows.append(
                    [
                        holding.get("name"),
                        match.get("related_name"),
                        relation or "—",
                        f"{float(match.get('correlation', 0)):.2f}",
                        (
                            f"{holding_segment.get('start')}~{holding_segment.get('end')} / "
                            f"{related_segment.get('start')}~{related_segment.get('end')}"
                        ),
                        order,
                    ]
                )
        lines.extend(
            _markdown_table(
                ["持仓", "关联标的", "关系/标签", "相关系数", "持仓段 / 关联段", "先后"],
                daily_match_rows,
            )
        )
        if not daily_match_rows:
            lines.append("")
            lines.append("当前严格阈值下未找到显著的日 K 分段曲线相似关系。")

    weekly = payload.get("weekly_daily_review", {})
    if weekly.get("enabled"):
        summary = weekly.get("summary", {})
        lines.extend(
            [
                "",
                "## 周五日K级复盘",
                "",
                f"复盘交易日：{weekly.get('session_date')}。",
                "",
                (
                    f"持仓5日收益中位数 {_fmt_pct(summary.get('median_return_5d_pct'))}，"
                    f"20日收益中位数 {_fmt_pct(summary.get('median_return_20d_pct'))}；"
                    f"站上MA20共 {summary.get('above_ma20_count', 0)} 只，"
                    f"20日口径放量共 {summary.get('expanded_volume_count', 0)} 只。"
                ),
                "",
            ]
        )
        weekly_rows = []
        for item in weekly.get("holdings", []):
            if item.get("error"):
                weekly_rows.append(
                    [item.get("name"), item.get("symbol"), "—", "—", "—", "—", item["error"]]
                )
                continue
            weekly_rows.append(
                [
                    item.get("name"),
                    item.get("symbol"),
                    _fmt_pct(item.get("return_5d_pct")),
                    _fmt_pct(item.get("return_20d_pct")),
                    _fmt_ratio(item.get("volume_ratio_20d")),
                    item.get("trend"),
                    (
                        f"板块{_fmt_pp(item.get('relative_to_sector_5d_pct'))} / "
                        f"关联{_fmt_pp(item.get('relative_to_related_5d_pct'))}"
                    ),
                ]
            )
        lines.extend(
            _markdown_table(
                ["名称", "代码", "5日", "20日", "20日量比", "日K趋势", "5日相对表现"],
                weekly_rows,
            )
        )
        lines.extend(["", "### 关注板块周度表现", ""])
        weekly_sector_rows = [
            [
                item.get("name"),
                item.get("member_count", 0),
                _fmt_pct(item.get("median_return_5d_pct")),
                _fmt_pct(item.get("median_return_20d_pct")),
                _fmt_ratio(item.get("median_volume_ratio_20d")),
                _fmt_pct(item.get("etf_median_return_5d_pct")),
            ]
            for item in weekly.get("sectors", [])
        ]
        lines.extend(
            _markdown_table(
                ["板块", "成分数", "5日中位", "20日中位", "20日量比", "ETF 5日中位"],
                weekly_sector_rows,
            )
        )
        lines.extend(["", f"口径：{weekly.get('methodology')}"])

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
            f"- 标签：{payload['methodology'].get('tags', '—')}",
            "",
        ]
    )
    return "\n".join(lines)


def render_taxonomy_audit_report(payload: dict[str, Any]) -> str:
    summary = payload.get("audit_summary", {})
    catalog = payload.get("catalog", {})
    status_label = "需要更新" if summary.get("status") == "needs_update" else "正常"
    lines = [
        "# 16:30 标签与图谱巡检",
        "",
        f"生成时间：{payload.get('generated_at', '—')}",
        "",
        f"SOP版本：{payload.get('sop_version', 'unversioned')}",
        "",
        "> 本任务只读检查标签和关联图谱，不会自动覆盖人工标签、板块、ETF或人工关系。",
        "",
        "## 巡检结论",
        "",
        f"- 状态：**{status_label}**。",
        (
            f"- 发现严重问题 {summary.get('critical_count', 0)} 项，"
            f"一般问题 {summary.get('warning_count', 0)} 项。"
        ),
        (
            f"- 重点标的 {summary.get('focus_count', 0)} 只，其中 "
            f"{summary.get('focus_needs_update_count', 0)} 只关系覆盖需要补充。"
        ),
        (
            f"- 标签来源 {summary.get('source_count', 0)} 个，其中 "
            f"{summary.get('source_degraded_count', 0)} 个失败、降级或使用缓存。"
        ),
        "",
        "## 建议动作",
        "",
    ]
    actions = payload.get("recommended_actions", [])
    if actions:
        lines.extend(
            f"- **{item.get('priority', 'P2')} · {_cell(item.get('title', ''))}**："
            f"{_cell(item.get('detail', ''))}"
            for item in actions
        )
    else:
        lines.append("暂无建议动作。")

    lines.extend(["", "## 重点标的关系覆盖", ""])
    focus_rows = [
        [
            item.get("name"),
            item.get("symbol"),
            item.get("role"),
            "需更新" if item.get("status") == "needs_update" else "正常",
            "、".join(item.get("sector_names", [])) or "—",
            item.get("relationship_tag_count", 0),
            item.get("theme_etf_count", 0),
            item.get("peer_count", 0),
            "、".join(item.get("issues", [])) or "—",
        ]
        for item in payload.get("focus_assets", [])
    ]
    lines.extend(
        _markdown_table(
            ["名称", "代码", "身份", "状态", "板块", "关联标签", "主题ETF", "同行标的", "问题"],
            focus_rows,
        )
    )

    lines.extend(
        [
            "",
            "## 标签目录",
            "",
            (
                f"- 最近同步：{catalog.get('generated_at') or '尚未同步'}；距巡检日 "
                f"{catalog.get('age_days') if catalog.get('age_days') is not None else '—'} 天。"
            ),
            (
                f"- 自动标签 {catalog.get('tag_count', 0)} 个；当前启用标签 "
                f"{catalog.get('effective_enabled_tag_count', 0)} 个；允许生成关系的标签 "
                f"{catalog.get('relationship_enabled_tag_count', 0)} 个。"
            ),
            (
                f"- 全A标签覆盖：{catalog.get('tagged_symbol_count', 0)}/"
                f"{catalog.get('universe_symbol_count', 0)} "
                f"（{_fmt_number(catalog.get('tagged_coverage_pct'))}%）；"
                f"名称覆盖 {_fmt_number(catalog.get('name_coverage_pct'))}%。"
            ),
            "",
            "## 来源状态",
            "",
        ]
    )
    source_rows = [
        [
            item.get("label"),
            item.get("status"),
            "是" if item.get("complete") else "否",
            item.get("tag_count", 0),
            item.get("membership_count", 0),
            item.get("preserved_tag_count", 0),
            item.get("error_count", 0),
        ]
        for item in payload.get("sources", [])
    ]
    lines.extend(
        _markdown_table(
            ["来源", "状态", "完整", "标签", "成员关系", "保留缓存", "错误"],
            source_rows,
        )
    )

    lines.extend(["", "## 发现项", ""])
    severity_labels = {"critical": "严重", "warning": "一般", "info": "提示"}
    finding_rows = [
        [
            severity_labels.get(item.get("severity"), item.get("severity", "—")),
            item.get("scope"),
            item.get("title"),
            item.get("detail"),
            "；".join(item.get("examples", [])) or "—",
            item.get("action"),
        ]
        for item in payload.get("findings", [])
    ]
    lines.extend(
        _markdown_table(["级别", "范围", "问题", "详情", "示例", "处理建议"], finding_rows)
    )

    methodology = payload.get("methodology", {})
    lines.extend(
        [
            "",
            "## 巡检口径",
            "",
            f"- 运行方式：{methodology.get('mode', '只读巡检')}。",
            (
                f"- 自动目录最长 {methodology.get('catalog_max_age_days', '—')} 天；"
                f"人工标签最长 {methodology.get('manual_tag_max_age_days', '—')} 天未复核。"
            ),
            (
                f"- 全A标签覆盖率至少 {methodology.get('minimum_catalog_coverage_pct', '—')}%；"
                f"名称覆盖率至少 {methodology.get('minimum_name_coverage_pct', '—')}%。"
            ),
            (
                "- 每只重点标的至少 "
                f"{methodology.get('minimum_relationship_tags_per_focus', '—')} 个可关联标签、"
                f"{methodology.get('minimum_theme_peers_per_focus', '—')} 个同行/同标签标的、"
                f"{methodology.get('minimum_sector_etfs_per_focus', '—')} 只主题ETF。"
            ),
            "- 宽基指数是对照基准，不计入主题ETF数量。",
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
        output_date: date | None = None,
    ) -> tuple[Path, Path]:
        report_date = output_date or generated_at.date()
        output_dir = self.reports_dir / report_date.isoformat()
        output_dir.mkdir(parents=True, exist_ok=True)
        markdown_path = output_dir / f"{slug}.md"
        json_path = output_dir / f"{slug}.json"
        markdown_path.write_text(markdown, encoding="utf-8")
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return markdown_path, json_path
