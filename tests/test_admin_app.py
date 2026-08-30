import asyncio
import json
from pathlib import Path

import httpx

from ashare_pulse.admin.app import create_app


def _app_fixture(tmp_path: Path) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text(
        "timezone: Asia/Shanghai\ndata_dir: data\nsop_version: '1.2.0'\n",
        encoding="utf-8",
    )
    (config_dir / "portfolio.yaml").write_text("holdings: []\n", encoding="utf-8")
    (config_dir / "sectors.yaml").write_text("sectors: []\n", encoding="utf-8")
    (config_dir / "relationships.yaml").write_text("relationships: []\n", encoding="utf-8")
    (config_dir / "tags.yaml").write_text("tags: []\n", encoding="utf-8")
    output = tmp_path / "data" / "reports" / "2026-08-28"
    output.mkdir(parents=True)
    (output / "1630-close.md").write_text("# 收盘复盘\n\n正常归档。", encoding="utf-8")
    (output / "1630-close.json").write_text(
        json.dumps({"generated_at": "2026-08-28T16:30:00+08:00", "errors": []}),
        encoding="utf-8",
    )
    return config_dir


def test_admin_pages_and_personal_crud(tmp_path: Path) -> None:
    app = create_app(_app_fixture(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/")).status_code == 200
            assert "研究总览" in (await client.get("/")).text
            assert (await client.get("/reviews")).status_code == 200
            assert (await client.get("/reviews/2026-08-28")).status_code == 200
            combined = await client.get("/reviews/2026-08-28/combined.md")
            assert combined.status_code == 200
            assert "每日复盘合辑" in combined.text

            tag = await client.post(
                "/api/tags",
                json={
                    "id": "personal_game",
                    "name": "个人游戏",
                    "category": "personal",
                    "members": [],
                },
            )
            assert tag.status_code == 201
            watch = await client.post(
                "/api/watchlist",
                json={
                    "symbol": "002558",
                    "name": "巨人网络",
                    "tags": ["personal_game"],
                    "note": "测试关注",
                },
            )
            assert watch.status_code == 201
            assert watch.json()["item"]["symbol"] == "sz002558"
            assert (await client.get("/api/watchlist")).json()["count"] == 1
            assert "巨人网络" in (await client.get("/watchlist")).text

            removed = await client.delete("/api/watchlist/sz002558")
            assert removed.status_code == 204
            assert (await client.get("/api/watchlist")).json()["count"] == 0

    asyncio.run(scenario())


def test_admin_rejects_invalid_symbols_and_dates(tmp_path: Path) -> None:
    app = create_app(_app_fixture(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            invalid_symbol = await client.post(
                "/api/watchlist",
                json={"symbol": "not-a-symbol", "name": "错误代码", "tags": []},
            )
            assert invalid_symbol.status_code == 422
            assert (await client.get("/api/reviews/not-a-date")).status_code == 422

    asyncio.run(scenario())
