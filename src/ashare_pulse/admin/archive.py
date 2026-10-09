from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import markdown
from markupsafe import escape

from ashare_pulse.reports import SENTIMENT_HISTORY_MARKER

REPORT_SLOTS: tuple[dict[str, Any], ...] = (
    {
        "key": "morning",
        "slug": "0900-us-overnight",
        "time": "09:00",
        "title": "隔夜与开盘前",
        "eyebrow": "OVERNIGHT",
        "expected_action": "先校验昨夜是否开市；开市才检索变化并归档量能与资讯入口",
        "expected_scope": "美股四类指数代理、科技与半导体主题；主题可继续配置扩展",
        "data_cutoff": "北京时间上一自然日确有美股交易时的完整收盘；未开市则跳过",
        "expected_checks": ("指数与主题涨跌", "放量 / 缩量", "新闻检索"),
    },
    {
        "key": "intraday",
        "slug": "1400-intraday",
        "time": "14:00",
        "title": "盘中粗复盘",
        "eyebrow": "INTRADAY",
        "expected_action": "先汇总大盘/指数/板块量能与情绪，再扫描持仓动作和关联响应",
        "expected_scope": "全部持仓、同板块个股、标签标的、主题 ETF 与六类宽基基准",
        "data_cutoff": "截至 14:00 的分钟线；日 K 只到前一完整交易日",
        "expected_checks": (
            "量比与缩放量",
            "1–100连续情绪 / 30日曲线",
            "数字高点",
            "拉升 / 反转 / 领先",
        ),
    },
    {
        "key": "close",
        "slug": "1630-close",
        "time": "16:30",
        "title": "收盘复盘",
        "eyebrow": "CLOSE",
        "expected_action": "按收盘数据重算量能、情绪与事件全链路，并形成可归档结论",
        "expected_scope": "盘中全范围 + 当日完整日 K；周五追加 5 / 20 日级别复盘",
        "data_cutoff": "当日收盘快照、完整分钟线与完整日 K",
        "expected_checks": (
            "收盘量能",
            "1–100连续情绪 / 30日曲线",
            "涨停动作链",
            "日 K 相似 / 周五周度",
        ),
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
    chart_token = "ASHARE_PULSE_SENTIMENT_HISTORY_CHART_SLOT"
    escaped_source = str(escape(source)).replace(str(escape(SENTIMENT_HISTORY_MARKER)), chart_token)
    rendered = markdown.markdown(
        escaped_source,
        extensions=["tables", "fenced_code", "sane_lists"],
        output_format="html5",
    )
    return rendered.replace(
        f"<p>{chart_token}</p>",
        '<div class="sentiment-history-slot" data-sentiment-history-slot></div>',
    )


def _number(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class ReviewArchive:
    def __init__(
        self,
        reports_dir: Path,
        *,
        job_status_dir: Path | None = None,
    ) -> None:
        self.reports_dir = reports_dir
        self.job_status_dir = job_status_dir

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

    def _job_statuses(self) -> dict[str, dict[str, dict[str, Any]]]:
        if self.job_status_dir is None or not self.job_status_dir.exists():
            return {}
        result: dict[str, dict[str, dict[str, Any]]] = {}
        for day_directory in self.job_status_dir.iterdir():
            if not day_directory.is_dir() or not _DATE_DIRECTORY.fullmatch(day_directory.name):
                continue
            for status_path in day_directory.glob("*.json"):
                payload = _safe_json(status_path)
                job_name = str(payload.get("job_name") or status_path.stem)
                if job_name:
                    result.setdefault(day_directory.name, {})[job_name] = payload
        return result

    def _node(
        self,
        directory: Path,
        slot: dict[str, Any],
        *,
        include_body: bool,
        job_status: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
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
        sentiment_history = sentiment.get("history", {}) if isinstance(sentiment, dict) else {}
        sentiment_model = sentiment.get("score_model") if isinstance(sentiment, dict) else None
        markdown_source = ""
        if include_body and markdown_path.exists():
            try:
                markdown_source = markdown_path.read_text(encoding="utf-8")
            except OSError:
                markdown_source = ""
        holdings = payload.get("holdings", [])
        benchmarks = payload.get("benchmarks", [])
        run_status = str((job_status or {}).get("status") or "")
        if exists:
            status = "warning" if warning_count else "success"
        elif run_status == "skipped":
            status = "skipped"
        elif run_status == "failed":
            status = "failed"
        elif run_status == "running":
            status = "running"
        else:
            status = "missing"
        return {
            **slot,
            "exists": exists,
            "accounted": exists or status == "skipped",
            "has_run": job_status is not None,
            "status": status,
            "run_status": run_status or None,
            "run_message": (job_status or {}).get("message"),
            "warning_count": warning_count,
            "errors": errors,
            "audit_status": audit_summary.get("status"),
            "generated_at": generated_at or (job_status or {}).get("started_at"),
            "market_change_pct": _number(market.get("change_pct_median")),
            "sentiment_score": _number(
                sentiment_market.get("emotion_score", sentiment_market.get("score"))
            ),
            "sentiment_label": sentiment_market.get("emotion_label")
            or sentiment_market.get("label"),
            "sentiment_scale_label": (
                "1–100 连续分"
                if sentiment_model == "ma_distance_volatility_v2"
                else "旧版均线广度"
                if sentiment_market
                else None
            ),
            "holding_count": len(holdings) if isinstance(holdings, list) else 0,
            "benchmark_count": len(benchmarks) if isinstance(benchmarks, list) else 0,
            "markdown_path": str(markdown_path) if markdown_path.exists() else None,
            "json_path": str(json_path) if json_path.exists() else None,
            "markdown_source": markdown_source if include_body else None,
            "markdown_html": _render_markdown(markdown_source) if markdown_source else None,
            "sentiment_history": (
                sentiment_history
                if include_body
                and isinstance(sentiment_history, dict)
                and sentiment_history.get("session_count")
                else None
            ),
            "payload": payload if include_body else None,
        }

    def get_day(
        self,
        day: str,
        *,
        include_body: bool = True,
        _statuses: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        validated = self.validate_day(day)
        directory = self.reports_dir / validated
        statuses = _statuses if _statuses is not None else self._job_statuses().get(validated, {})
        if not directory.exists() and not statuses:
            return None
        parsed_date = date.fromisoformat(validated)
        nodes = [
            self._node(
                directory,
                slot,
                include_body=include_body,
                job_status=statuses.get(str(slot["key"])),
            )
            for slot in REPORT_SLOTS
        ]
        existing = [node for node in nodes if node["exists"]]
        run_nodes = [node for node in nodes if node["has_run"]]
        if not existing and not run_nodes:
            return None
        generated_values = [str(node["generated_at"]) for node in nodes if node["generated_at"]]
        representative = next(
            (node for node in nodes if node["key"] == "close" and node["exists"]),
            next(
                (node for node in reversed(nodes) if node["exists"]),
                next((node for node in reversed(nodes) if node["has_run"]), nodes[0]),
            ),
        )
        accounted = [node for node in nodes if node["accounted"]]
        return {
            "date": validated,
            "date_display": f"{parsed_date.month}月{parsed_date.day}日",
            "weekday": f"星期{_WEEKDAY_NAMES[parsed_date.weekday()]}",
            "is_weekend": parsed_date.weekday() >= 5,
            "nodes": nodes,
            "report_count": len(existing),
            "accounted_count": len(accounted),
            "skipped_count": sum(node["status"] == "skipped" for node in nodes),
            "failed_count": sum(node["status"] == "failed" for node in nodes),
            "completion_pct": round(len(accounted) / len(REPORT_SLOTS) * 100),
            "warning_count": sum(int(node["warning_count"]) for node in existing),
            "generated_at": max(generated_values, default=None),
            "market_change_pct": representative.get("market_change_pct"),
            "sentiment_score": representative.get("sentiment_score"),
            "sentiment_label": representative.get("sentiment_label"),
            "sentiment_scale_label": representative.get("sentiment_scale_label"),
            "holding_count": max((int(node["holding_count"]) for node in existing), default=0),
        }

    def list_days(self, *, limit: int = 120, query: str | None = None) -> list[dict[str, Any]]:
        normalized_query = (query or "").strip().lower()
        results: list[dict[str, Any]] = []
        statuses = self._job_statuses()
        day_names = sorted(
            {directory.name for directory in self._day_directories()} | set(statuses),
            reverse=True,
        )
        for day_name in day_names:
            if normalized_query and normalized_query not in day_name.lower():
                continue
            item = self.get_day(
                day_name,
                include_body=False,
                _statuses=statuses.get(day_name, {}),
            )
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
