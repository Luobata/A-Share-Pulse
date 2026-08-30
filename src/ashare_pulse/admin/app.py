from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from ashare_pulse.admin.archive import ReviewArchive
from ashare_pulse.admin.personal import PersonalConfigStore
from ashare_pulse.config import load_config

PACKAGE_DIR = Path(__file__).resolve().parent


class WatchlistPayload(BaseModel):
    symbol: str
    name: str | None = None
    note: str = ""
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True


class TagPayload(BaseModel):
    id: str | None = None
    name: str
    category: str = "feature"
    description: str = ""
    source: str = "personal_admin"
    members: list[str] = Field(default_factory=list)
    enabled: bool = True
    relationship_enabled: bool = True
    sentiment_enabled: bool = True


def _pct(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{number:+.{digits}f}%"


def _number_class(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "is-flat"
    return "is-up" if number > 0 else ("is-down" if number < 0 else "is-flat")


def create_app(config_dir: str | Path | None = None) -> FastAPI:
    initial_config = load_config(config_dir)
    resolved_config_dir = initial_config.config_dir
    archive = ReviewArchive(initial_config.reports_dir)
    personal = PersonalConfigStore(resolved_config_dir)
    templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))
    templates.env.filters["pct"] = _pct
    templates.env.filters["number_class"] = _number_class

    app = FastAPI(
        title="A-Share Pulse Personal Desk",
        version="0.1.0",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.mount("/static", StaticFiles(directory=str(PACKAGE_DIR / "static")), name="static")
    app.state.config_dir = resolved_config_dir
    app.state.archive = archive
    app.state.personal = personal

    def page_context(request: Request, *, active: str, title: str, **values: Any) -> dict[str, Any]:
        config = load_config(resolved_config_dir)
        return {
            "request": request,
            "active": active,
            "page_title": title,
            "sop_version": str(config.settings.get("sop_version", "—")),
            "timezone": config.timezone,
            **values,
        }

    def enriched_watchlist() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        tags = personal.list_tags()
        tag_map = {item["id"]: item for item in tags}
        watchlist = []
        for item in personal.list_watchlist():
            watchlist.append(
                {
                    **item,
                    "tag_details": [
                        tag_map[tag_id] for tag_id in item["tags"] if tag_id in tag_map
                    ],
                }
            )
        return watchlist, tags

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": str(exc), "path": request.url.path},
        )

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        days = archive.list_days(limit=8)
        latest = days[0] if days else None
        watchlist, tags = enriched_watchlist()
        config = load_config(resolved_config_dir)
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            page_context(
                request,
                active="dashboard",
                title="研究总览",
                days=days,
                latest=latest,
                watchlist=watchlist,
                tags=[tag for tag in tags if tag["enabled"]],
                holdings=list(config.holdings),
            ),
        )

    @app.get("/reviews", response_class=HTMLResponse)
    def review_history(request: Request, q: str | None = None) -> HTMLResponse:
        days = archive.list_days(limit=500, query=q)
        return templates.TemplateResponse(
            request,
            "reviews.html",
            page_context(
                request,
                active="reviews",
                title="历史复盘",
                days=days,
                query=q or "",
            ),
        )

    @app.get("/reviews/{day}", response_class=HTMLResponse)
    def review_detail(request: Request, day: str) -> HTMLResponse:
        review_day = archive.get_day(day, include_body=True)
        if review_day is None:
            raise HTTPException(status_code=404, detail="未找到该日复盘")
        all_days = archive.list_days(limit=1000)
        day_names = [item["date"] for item in all_days]
        current_index = day_names.index(review_day["date"])
        newer_day = all_days[current_index - 1] if current_index > 0 else None
        older_day = all_days[current_index + 1] if current_index + 1 < len(all_days) else None
        return templates.TemplateResponse(
            request,
            "review_detail.html",
            page_context(
                request,
                active="reviews",
                title=f"{review_day['date']} 复盘",
                day=review_day,
                newer_day=newer_day,
                older_day=older_day,
            ),
        )

    @app.get("/reviews/{day}/combined.md", response_class=PlainTextResponse)
    def download_combined(day: str) -> PlainTextResponse:
        try:
            document = archive.combined_markdown(day)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="未找到该日复盘") from exc
        return PlainTextResponse(
            document,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{day}-pulse-review.md"'},
        )

    @app.get("/watchlist", response_class=HTMLResponse)
    def watchlist_page(request: Request) -> HTMLResponse:
        watchlist, tags = enriched_watchlist()
        config = load_config(resolved_config_dir)
        return templates.TemplateResponse(
            request,
            "watchlist.html",
            page_context(
                request,
                active="watchlist",
                title="关注与持仓",
                watchlist=watchlist,
                holdings=list(config.holdings),
                tags=[tag for tag in tags if tag["enabled"]],
            ),
        )

    @app.get("/tags", response_class=HTMLResponse)
    def tags_page(
        request: Request,
        q: str = "",
        category: str = "",
        origin: str = "",
        page: int = 1,
    ) -> HTMLResponse:
        watchlist, tags = enriched_watchlist()
        watch_counts: dict[str, int] = {}
        for item in watchlist:
            for tag_id in item["tags"]:
                watch_counts[tag_id] = watch_counts.get(tag_id, 0) + 1
        query = q.strip().lower()
        filtered_tags = [
            tag
            for tag in tags
            if (not category or tag["category"] == category)
            and (not origin or tag["origin"] == origin)
            and (
                not query
                or query in tag["id"].lower()
                or query in tag["name"].lower()
                or query in tag["taxonomy"].lower()
                or query in tag["source"].lower()
                or query in {member.lower() for member in tag["members"]}
            )
        ]
        page_size = 30
        page_count = max(1, math.ceil(len(filtered_tags) / page_size))
        current_page = min(max(1, page), page_count)
        start = (current_page - 1) * page_size
        visible_tags = filtered_tags[start : start + page_size]
        sync_status = personal.tag_sync_status()
        return templates.TemplateResponse(
            request,
            "tags.html",
            page_context(
                request,
                active="tags",
                title="标签体系",
                tags=visible_tags,
                all_tag_count=len(tags),
                filtered_tag_count=len(filtered_tags),
                category_options=sorted({tag["category"] for tag in tags}),
                origin_options=["公共基线", "自动同步", "私人标签"],
                filters={"q": q, "category": category, "origin": origin},
                page=current_page,
                page_count=page_count,
                tag_stats={
                    "enabled": sum(tag["enabled"] for tag in tags),
                    "relationship": sum(
                        tag["enabled"] and tag["relationship_enabled"] for tag in tags
                    ),
                    "sentiment": sum(tag["enabled"] and tag["sentiment_enabled"] for tag in tags),
                },
                sync_status=sync_status,
                watch_counts=watch_counts,
            ),
        )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        days = archive.list_days(limit=1)
        return {
            "status": "ok",
            "latest_review_date": days[0]["date"] if days else None,
            "config_dir": str(resolved_config_dir),
        }

    @app.get("/api/reviews")
    def api_reviews(limit: int = 120) -> dict[str, Any]:
        items = archive.list_days(limit=limit)
        return {"items": items, "count": len(items)}

    @app.get("/api/reviews/{day}")
    def api_review(day: str) -> dict[str, Any]:
        item = archive.get_day(day, include_body=False)
        if item is None:
            raise HTTPException(status_code=404, detail="未找到该日复盘")
        return item

    @app.get("/api/watchlist")
    def api_watchlist() -> dict[str, Any]:
        items = personal.list_watchlist()
        return {"items": items, "count": len(items)}

    @app.post("/api/watchlist", status_code=status.HTTP_201_CREATED)
    def create_watchlist(payload: WatchlistPayload) -> dict[str, Any]:
        item = personal.upsert_watchlist(payload.model_dump())
        return {"item": item}

    @app.put("/api/watchlist/{symbol}")
    def update_watchlist(symbol: str, payload: WatchlistPayload) -> dict[str, Any]:
        item = personal.upsert_watchlist(payload.model_dump(), original_symbol=symbol)
        return {"item": item}

    @app.delete("/api/watchlist/{symbol}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_watchlist(symbol: str) -> None:
        try:
            personal.delete_watchlist(symbol)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="关注标的不存在") from exc

    @app.get("/api/tags")
    def api_tags() -> dict[str, Any]:
        items = personal.list_tags()
        return {"items": items, "count": len(items)}

    @app.get("/api/tags/status")
    def api_tag_status() -> dict[str, Any]:
        return personal.tag_sync_status()

    @app.get("/api/tags/{tag_id}")
    def api_tag(tag_id: str) -> dict[str, Any]:
        item = next((item for item in personal.list_tags() if item["id"] == tag_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail="标签不存在")
        return {"item": item}

    @app.post("/api/tags", status_code=status.HTTP_201_CREATED)
    def create_tag(payload: TagPayload) -> dict[str, Any]:
        item = personal.upsert_tag(None, payload.model_dump())
        return {"item": item}

    @app.put("/api/tags/{tag_id}")
    def update_tag(tag_id: str, payload: TagPayload) -> dict[str, Any]:
        item = personal.upsert_tag(tag_id, payload.model_dump())
        return {"item": item}

    @app.delete("/api/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_tag(tag_id: str) -> None:
        try:
            personal.delete_tag(tag_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="标签不存在") from exc

    return app
