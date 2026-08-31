import asyncio
import json
from pathlib import Path

import httpx

from ashare_pulse.admin.app import create_app


def _app_fixture(tmp_path: Path) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.yaml").write_text(
        """timezone: Asia/Shanghai
data_dir: data
sop_version: '1.5.0'
a_share:
  market_etfs: [sh510300]
  asset_names: {sh510300: 沪深300ETF, sh512480: 半导体ETF国联安}
""",
        encoding="utf-8",
    )
    (config_dir / "portfolio.yaml").write_text(
        "holdings: [{symbol: sh600001, name: 持仓样本, sectors: [semiconductor]}]\n",
        encoding="utf-8",
    )
    (config_dir / "sectors.yaml").write_text(
        """sectors:
  - {id: semiconductor, name: 半导体, members: [sh600001, sz002558], etfs: [sh512480]}
""",
        encoding="utf-8",
    )
    (config_dir / "relationships.yaml").write_text("relationships: []\n", encoding="utf-8")
    (config_dir / "tags.yaml").write_text(
        """tags:
  - id: semiconductor
    name: 半导体
    category: industry
    members: [sh600001, sz002558]
""",
        encoding="utf-8",
    )
    (config_dir / "tags.generated.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "symbol_names": {"sh600001": "持仓样本", "sz002558": "巨人网络"},
                "tags": [],
                "sources": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    output = tmp_path / "data" / "reports" / "2026-08-28"
    output.mkdir(parents=True)
    (output / "1630-close.md").write_text(
        "# 收盘复盘\n\n正常归档。\n\n<!-- ashare-pulse:sentiment-history-chart -->",
        encoding="utf-8",
    )
    (output / "1630-close.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-08-28T16:30:00+08:00",
                "errors": [],
                "daily_sentiment": {
                    "history": {
                        "session_count": 1,
                        "dates": ["2026-08-28"],
                        "groups": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return config_dir


def test_admin_pages_and_personal_crud(tmp_path: Path) -> None:
    app = create_app(_app_fixture(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/")).status_code == 200
            dashboard = (await client.get("/")).text
            assert "研究总览" in dashboard
            assert "每个节点要做什么、看到哪里" in dashboard
            assert "截至 14:00 的分钟线" in dashboard
            assert "/ 4 节点" in dashboard
            assert "标签与图谱巡检" in dashboard
            assert (await client.get("/reviews")).status_code == 200
            detail = await client.get("/reviews/2026-08-28")
            assert detail.status_code == 200
            assert "data-sentiment-history-slot" in detail.text
            assert "data-sentiment-history-data" in detail.text
            assert 'aria-pressed="true"' in detail.text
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
            watchlist_page = (await client.get("/watchlist")).text
            assert "巨人网络" in watchlist_page
            assert "持仓样本" in watchlist_page
            assert "半导体" in watchlist_page

            tag_members = await client.get("/api/tags/semiconductor/members")
            assert tag_members.status_code == 200
            assert tag_members.json()["items"][0]["is_holding"] is True
            searched_members = await client.get(
                "/api/tags/semiconductor/members", params={"q": "巨人"}
            )
            assert searched_members.json()["items"] == [
                {
                    "symbol": "sz002558",
                    "name": "巨人网络",
                    "is_holding": False,
                    "is_watching": True,
                }
            ]
            tag_page = (await client.get("/tags", params={"q": "半导体"})).text
            assert "查看个股" in tag_page
            assert "巨人网络" in tag_page
            tag_status = (await client.get("/api/tags/status")).json()
            assert "symbol_names" not in tag_status

            graph_page = await client.get("/relations/sh600001")
            assert graph_page.status_code == 200
            assert "关联度是证据分" in graph_page.text
            assert "半导体ETF国联安" in graph_page.text
            graph = (await client.get("/api/relations/sh600001")).json()
            graph_assets = {item["symbol"]: item for item in graph["assets"]}
            assert graph["root"]["name"] == "持仓样本"
            assert graph_assets["sz002558"]["score"] == 72
            assert graph_assets["sh512480"]["score"] == 68
            assert graph_assets["sh510300"]["score"] == 18
            security_search = await client.get("/api/securities/search", params={"q": "巨人"})
            assert security_search.json()["items"][0] == {
                "symbol": "sz002558",
                "name": "巨人网络",
            }
            graph_redirect = await client.get("/relations", params={"q": "持仓样本"})
            assert graph_redirect.status_code == 303
            assert graph_redirect.headers["location"] == "/relations/sh600001"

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
            assert (await client.get("/relations/not-a-symbol")).status_code == 422

    asyncio.run(scenario())
