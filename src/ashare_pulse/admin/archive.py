from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import markdown
from markupsafe import escape

REPORT_SLOTS: tuple[dict[str, Any], ...] = (
    {
        "key": "morning",
        "slug": "0900-us-overnight",
        "time": "09:00",
        "title": "隔夜与开盘前",
        "eyebrow": "OVERNIGHT",
        "expected_action": "检索隔夜变化，归档量能与资讯入口",
        "expected_scope": "美股四类指数代理、科技与半导体主题；主题可继续配置扩展",
        "data_cutoff": "上一美股交易日完整收盘",
        "expected_checks": ("指数与主题涨跌", "放量 / 缩量", "新闻检索"),
    },
    {
        "key": "intraday",
        "slug": "1400-intraday",
        "time": "14:00",
        "title": "盘中粗复盘",
        "eyebrow": "INTRADAY",
        "expected_action": "扫描持仓动作，比较板块与关联标的响应",
        "expected_scope": "全部持仓、同板块个股、标签标的、主题 ETF 与六类宽基基准",
        "data_cutoff": "截至 14:00 的分钟线；日 K 只到前一完整交易日",
        "expected_checks": ("涨跌与量能", "数字高点", "拉升 / 反转 / 领先", "前日均线情绪"),
    },
    {
        "key": "close",
        "slug": "1630-close",
        "time": "16:30",
        "title": "收盘复盘",
        "eyebrow": "CLOSE",
        "expected_action": "按收盘数据重算全链路，并形成可归档结论",
        "expected_scope": "盘中全范围 + 当日完整日 K；周五追加 5 / 20 日级别复盘",
        "data_cutoff": "当日收盘快照、完整分钟线与完整日 K",
        "expected_checks": ("涨停动作链", "标签与板块情绪", "日 K 相似", "周五周度复盘"),
    },
    {
        "key": "taxonomy_audit",
        "slug": "1630-taxonomy-audit",
        "time": "16:30",
        "title": "标签与图谱巡检",
        "eyebrow": "GOVERNANCE",
        "expected_action": "只读检查标签新鲜度、来源降级与重点标的关系覆盖",
        "expected_scope": "全量标签目录、公开来源、全部持仓与关注、板块、主题ETF及人工关系",
        "data_cutoff": "当前本地配置与最近一次自动标签同步目录",
        "expected_checks": ("目录时效与覆盖率", "来源失败 / 缓存", "标签元数据", "图谱缺口"),
    },
)

_DATE_DIRECTORY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEKDAY_NAMES = "一二三四五六日"


def _safe_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _render_markdown(source: str) -> str:
    # Reports are generated locally, but escaping first keeps future imported notes from
    # injecting scripts while retaining normal Markdown tables and fenced code blocks.
    return markdown.markdown(
        str(escape(source)),
        extensions=["tables", "fenced_code", "sane_lists"],
        output_format="html5",
    )


def _number(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class ReviewArchive:
    def __init__(self, reports_dir: Path) -> None:
        self.reports_dir = reports_dir

    @staticmethod
    def validate_day(day: str) -> str:
        if not _DATE_DIRECTORY.fullmatch(day):
            raise ValueError("复盘日期必须是 YYYY-MM-DD")
        try:
            return date.fromisoformat(day).isoformat()
        except ValueError as exc:
            raise ValueError("复盘日期无效") from exc

    def _day_directories(self) -> list[Path]:
        if not self.reports_dir.exists():
            return []
        return sorted(
            (
                path
                for path in self.reports_dir.iterdir()
                if path.is_dir() and _DATE_DIRECTORY.fullmatch(path.name)
            ),
            key=lambda path: path.name,
            reverse=True,
        )

    def _node(self, directory: Path, slot: dict[str, Any], *, include_body: bool) -> dict[str, Any]:
        markdown_path = directory / f"{slot['slug']}.md"
        json_path = directory / f"{slot['slug']}.json"
        exists = markdown_path.exists() or json_path.exists()
        payload = _safe_json(json_path) if exists else {}
        errors = payload.get("errors", [])
        if not isinstance(errors, list):
            errors = [str(errors)]
        audit_summary = payload.get("audit_summary", {})
        if not isinstance(audit_summary, dict):
            audit_summary = {}
        audit_issue_count = int(audit_summary.get("critical_count") or 0) + int(
            audit_summary.get("warning_count") or 0
        )
        warning_count = len(errors) + audit_issue_count
        generated_at = payload.get("generated_at")
        market = payload.get("market", {}) if isinstance(payload.get("market"), dict) else {}
        sentiment = payload.get("daily_sentiment", {})
        sentiment_market = (
            sentiment.get("market", {}).get("aggregate", {}) if isinstance(sentiment, dict) else {}
        )
        markdown_source = ""
        if include_body and markdown_path.exists():
            try:
                markdown_source = markdown_path.read_text(encoding="utf-8")
            except OSError:
                markdown_source = ""
        holdings = payload.get("holdings", [])
        benchmarks = payload.get("benchmarks", [])
        return {
            **slot,
            "exists": exists,
            "status": (
                "warning" if exists and warning_count else ("success" if exists else "missing")
            ),
            "warning_count": warning_count,
            "errors": errors,
            "audit_status": audit_summary.get("status"),
            "generated_at": generated_at,
            "market_change_pct": _number(market.get("change_pct_median")),
            "sentiment_score": _number(sentiment_market.get("score")),
            "sentiment_label": sentiment_market.get("label"),
            "holding_count": len(holdings) if isinstance(holdings, list) else 0,
            "benchmark_count": len(benchmarks) if isinstance(benchmarks, list) else 0,
            "markdown_path": str(markdown_path) if markdown_path.exists() else None,
            "json_path": str(json_path) if json_path.exists() else None,
            "markdown_source": markdown_source if include_body else None,
            "markdown_html": _render_markdown(markdown_source) if markdown_source else None,
            "payload": payload if include_body else None,
        }

    def get_day(self, day: str, *, include_body: bool = True) -> dict[str, Any] | None:
        validated = self.validate_day(day)
        directory = self.reports_dir / validated
        if not directory.exists():
            return None
        parsed_date = date.fromisoformat(validated)
        nodes = [self._node(directory, slot, include_body=include_body) for slot in REPORT_SLOTS]
        existing = [node for node in nodes if node["exists"]]
        if not existing:
            return None
        generated_values = [str(node["generated_at"]) for node in existing if node["generated_at"]]
        close_or_latest = next(
            (node for node in nodes if node["key"] == "close" and node["exists"]),
            next((node for node in reversed(nodes) if node["exists"]), existing[-1]),
        )
        return {
            "date": validated,
            "date_display": f"{parsed_date.month}月{parsed_date.day}日",
            "weekday": f"星期{_WEEKDAY_NAMES[parsed_date.weekday()]}",
            "is_weekend": parsed_date.weekday() >= 5,
            "nodes": nodes,
            "report_count": len(existing),
            "completion_pct": round(len(existing) / len(REPORT_SLOTS) * 100),
            "warning_count": sum(int(node["warning_count"]) for node in existing),
            "generated_at": max(generated_values, default=None),
            "market_change_pct": close_or_latest.get("market_change_pct"),
            "sentiment_score": close_or_latest.get("sentiment_score"),
            "sentiment_label": close_or_latest.get("sentiment_label"),
            "holding_count": max((int(node["holding_count"]) for node in existing), default=0),
        }

    def list_days(self, *, limit: int = 120, query: str | None = None) -> list[dict[str, Any]]:
        normalized_query = (query or "").strip().lower()
        results: list[dict[str, Any]] = []
        for directory in self._day_directories():
            if normalized_query and normalized_query not in directory.name.lower():
                continue
            item = self.get_day(directory.name, include_body=False)
            if item:
                results.append(item)
            if len(results) >= max(1, min(limit, 1000)):
                break
        return results

    def combined_markdown(self, day: str) -> str:
        review_day = self.get_day(day, include_body=True)
        if review_day is None:
            raise FileNotFoundError(day)
        sections = [
            f"# {review_day['date']} 每日复盘合辑",
            "",
            "> 由个人研究台从当日各节点原始报告自动聚合；各章节口径以原报告为准。",
        ]
        for node in review_day["nodes"]:
            if not node["exists"] or not node["markdown_source"]:
                continue
            sections.extend(
                [
                    "",
                    "---",
                    "",
                    f"## {node['time']} · {node['title']}",
                    "",
                    str(node["markdown_source"]),
                ]
            )
        sections.append("")
        return "\n".join(sections)

    def latest_generated_at(self) -> datetime | None:
        days = self.list_days(limit=1)
        if not days or not days[0].get("generated_at"):
            return None
        try:
            return datetime.fromisoformat(str(days[0]["generated_at"]))
        except ValueError:
            return None
