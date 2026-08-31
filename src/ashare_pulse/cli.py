from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from ashare_pulse.calendar import get_us_overnight_session, is_a_share_session
from ashare_pulse.config import ConfigError, load_config
from ashare_pulse.history import HistoryDownloader
from ashare_pulse.jobs import PulseJobs
from ashare_pulse.providers.tencent import TencentQuoteProvider
from ashare_pulse.providers.tencent_us import TencentUSQuoteProvider
from ashare_pulse.scheduler import build_scheduler, run_scheduler


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ashare-pulse",
        description="A股与美股隔夜数据复盘任务",
    )
    parser.add_argument("--config-dir", default=None, help="配置目录，默认 ./config")
    parser.add_argument("--verbose", action="store_true", help="输出调试日志")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="立即执行一个任务")
    run_parser.add_argument("target", choices=["morning", "intraday", "close", "taxonomy-audit"])
    run_parser.add_argument(
        "--force",
        action="store_true",
        help="非交易日也强制执行A股复盘，便于调试",
    )

    subparsers.add_parser("scheduler", help="启动常驻调度器")
    subparsers.add_parser("show-schedule", help="显示下次计划执行时间")
    subparsers.add_parser("doctor", help="验证配置、交易日历和核心数据接口")
    sync_tags_parser = subparsers.add_parser("sync-tags", help="同步全市场独立标签目录")
    sync_tags_parser.add_argument("--workers", type=int, default=8, help="并发请求数，默认 8")
    sync_tags_parser.add_argument(
        "--skip-eastmoney",
        action="store_true",
        help="跳过东方财富行业/概念源",
    )
    sync_tags_parser.add_argument(
        "--skip-sina",
        action="store_true",
        help="跳过新浪行业/概念/地域源",
    )
    sync_tags_parser.add_argument(
        "--include-ths",
        action="store_true",
        help="额外尝试同花顺细分行业/概念源（可能触发访问限制）",
    )
    sync_tags_parser.add_argument(
        "--skip-shenwan",
        action="store_true",
        help="跳过申万一级/二级行业源",
    )
    subparsers.add_parser("tag-status", help="显示最近一次标签同步覆盖率")

    web_parser = subparsers.add_parser("web", help="启动个人复盘后台")
    web_parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机访问")
    web_parser.add_argument("--port", default=8787, type=int, help="监听端口，默认 8787")

    history_parser = subparsers.add_parser("history", help="下载股票或ETF历史行情")
    history_parser.add_argument("symbols", nargs="+", help="例如 sh600519 sh510300")
    history_parser.add_argument(
        "--interval",
        default="daily",
        choices=["daily", "1", "5", "15", "30", "60"],
        help="daily 或分钟周期",
    )
    history_parser.add_argument("--start", required=True, help="日线 YYYYMMDD；分钟线为日期时间")
    history_parser.add_argument("--end", required=True, help="日线 YYYYMMDD；分钟线为日期时间")
    history_parser.add_argument(
        "--adjust", default="qfq", choices=["", "qfq", "hfq"], help="复权方式"
    )
    return parser


def _run_doctor(config_dir: str | None) -> int:
    config = load_config(config_dir)
    print(f"配置目录: {config.config_dir}")
    print(f"数据目录: {config.data_dir}")
    print(f"时区: {config.timezone}")
    print(f"持仓数: {len(config.holdings)}，启用板块数: {len(config.sector_map())}")
    now = datetime.now(ZoneInfo(config.timezone))
    us_session = get_us_overnight_session(now, review_timezone=config.timezone)
    print(f"今天是否A股交易日: {is_a_share_session(now.date())}")
    print(f"昨夜美股目标日: {us_session.session_date.isoformat()}，是否开市: {us_session.is_open}")

    market_etfs = config.settings.get("a_share", {}).get("market_etfs", [])
    if market_etfs:
        with TencentQuoteProvider(timezone=config.timezone) as provider:
            quote = next(iter(provider.fetch_quotes(market_etfs[:1]).values()))
        print(
            f"腾讯行情: OK ({quote.symbol} {quote.name} {quote.price}, "
            f"行情时间 {quote.quoted_at.isoformat()})"
        )

    us_settings = config.settings.get("us_overnight", {})
    benchmarks = us_settings.get("benchmarks", [])
    if benchmarks:
        volume = config.settings.get("analysis", {}).get("volume", {})
        with TencentUSQuoteProvider() as provider:
            metric = provider.fetch_metrics(
                benchmarks[:1],
                lookback_days=int(volume.get("lookback_days", 20)),
                shrink_below=float(volume.get("shrink_below", 0.8)),
                expand_above=float(volume.get("expand_above", 1.2)),
            )[0]
        if metric.error:
            print(f"腾讯全球行情: FAILED ({metric.error})")
            return 1
        print(f"腾讯全球行情: OK ({metric.symbol} {metric.close}, 交易日 {metric.session_date})")
    print("Doctor 检查完成。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    try:
        if args.command == "doctor":
            return _run_doctor(args.config_dir)
        if args.command == "web":
            import uvicorn

            from ashare_pulse.admin.app import create_app

            uvicorn.run(
                create_app(args.config_dir),
                host=args.host,
                port=args.port,
                log_level="debug" if args.verbose else "info",
            )
            return 0
        config = load_config(args.config_dir)
        if args.command == "sync-tags":
            from ashare_pulse.tag_sync import sync_tag_catalog

            logging.getLogger("httpx").setLevel(logging.WARNING)
            result = sync_tag_catalog(
                config,
                workers=max(1, args.workers),
                include_eastmoney=not args.skip_eastmoney,
                include_sina=not args.skip_sina,
                include_ths=args.include_ths,
                include_shenwan=not args.skip_shenwan,
            )
            metrics = result["metrics"]
            print(f"标签目录: {result['output_path']}")
            print(
                f"标签数: {metrics['tag_count']}，成员关系: {metrics['membership_count']}，"
                f"全A覆盖: {metrics['tagged_symbol_count']}/"
                f"{metrics['universe_symbol_count']} ({metrics['tagged_coverage_pct']}%)"
            )
            for source in result["sources"]:
                print(
                    f"- {source['label']}: {source['status']}，"
                    f"{source['tag_count']} 标签，保留缓存 {source['preserved_tag_count']}"
                )
                for error in source["errors"][:3]:
                    print(f"  {error}")
            return 0
        if args.command == "tag-status":
            from ashare_pulse.tag_sync import read_generated_catalog

            result = read_generated_catalog(config.config_dir)
            metrics = result.get("metrics", {})
            print(f"最近同步: {result.get('generated_at') or '尚未同步'}")
            print(
                f"标签数: {metrics.get('tag_count', 0)}，"
                f"全A覆盖率: {metrics.get('tagged_coverage_pct', '—')}%"
            )
            for source in result.get("sources", []):
                print(f"- {source.get('label')}: {source.get('status')}")
            return 0
        if args.command == "scheduler":
            run_scheduler(config)
            return 0
        if args.command == "show-schedule":
            scheduler = build_scheduler(config)
            for job in scheduler.get_jobs():
                print(f"{job.id}: {job.trigger}")
            return 0
        if args.command == "history":
            if args.interval == "1" and args.adjust:
                logging.getLogger(__name__).warning(
                    "免费1分钟数据仅近5个交易日且不复权，已改为原始价格"
                )
                args.adjust = ""
            results = HistoryDownloader(config).download(
                args.symbols,
                interval=args.interval,
                start=args.start,
                end=args.end,
                adjust=args.adjust,
            )
            for result in results:
                print(
                    f"{result.symbol}: {result.rows} 行 ({result.interval}) -> {result.output_path}"
                )
            return 0
        jobs = PulseJobs(config)
        if args.target == "morning":
            result = jobs.run_morning()
        elif args.target == "taxonomy-audit":
            result = jobs.run_taxonomy_audit()
        else:
            result = jobs.run_review(args.target, force=args.force)
        print(f"任务: {result.job_name}")
        print(f"状态: {result.status}")
        if result.report_path:
            print(f"报告: {result.report_path}")
        if result.message:
            print(result.message)
        return 0 if result.status in {"success", "skipped"} else 1
    except (ConfigError, ValueError, RuntimeError) as exc:
        logging.getLogger(__name__).error("%s", exc)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
