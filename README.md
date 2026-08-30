# A-Share Pulse

A-Share Pulse 是一个面向个人研究的可配置市场复盘项目。它在北京时间每天 09:00 汇总隔夜美股，在 A 股交易日 14:00 和 16:30 生成持仓、关联标的、关注板块的复盘，并把原始快照和报告保存在本地。周五 16:30 的收盘报告会自动追加日 K 级周度复盘。

项目当前只生成数据观察和风险标签，不连接券商、不自动下单，也不把“对子顶/豹子顶”等市场俗称直接解释为买卖信号。

完整口径见 [复盘 SOP](docs/review-sop.md)。项目内“关联标的”统一指同板块个股、板块 ETF 及人工标注的兄弟/产业链标的，并保留各自的关系类型。

## 当前能力

- 09:00 美股隔夜：主要指数、科技/半导体 ETF 涨跌、成交量、量比与放量/缩量。
- 09:00 信息检索：按配置抓取 Google News RSS 标题与链接，不由模型直接生成市场结论。
- 14:00/16:30 A 股复盘：持仓当日涨跌、量比、成本收益、与同板块及关联标的的方向一致性。
- 板块观察：成员上涨占比、中位涨跌、中位量比、与大盘代理 ETF 是否同向。
- 严格数字高点：完整价格须匹配对子顶或豹子顶，且为此前至少 15 个交易日的新高或平高，再统计板块聚集度。
- 关联标的：每次运行根据板块成员和 ETF 自动重建关系，并合并可人工维护的兄弟、竞品或产业链标签。
- 日内事件：按量化阈值识别快速拉升和反转，对比关联曲线、响应时差并找出最先触发者。
- 周五日 K：5/20 日收益、20 日量比、均线/高低点，以及相对板块和关联标的的表现。
- 历史数据：统一下载 A 股或 ETF 的日线/分钟线，保存为本地 Parquet。
- 可审计存储：任务状态、行情快照和美股指标保存在 DuckDB；每次报告同时输出 Markdown 和 JSON。
- 两种部署方式：内置 APScheduler 常驻调度器，或使用系统 cron。

## 数据源与边界

| 数据 | 当前实现 | 边界 |
|---|---|---|
| A 股/ETF 实时快照 | 腾讯公开行情接口 | 非正式商业 API，无 SLA，字段可能变化 |
| A 股行业成员 | AKShare / 东方财富 | 自动发现失败时使用上次成功缓存、配置内成员和 ETF |
| A 股/ETF 历史行情 | AKShare + 腾讯日线兜底 | 日线可按区间下载；公开源字段可能变化 |
| A 股/ETF 日内曲线 | 腾讯公开分钟接口 | 通常仅近 5 个交易日、1 分钟精度、无 Level-2 |
| 美股隔夜行情 | 腾讯全球公开行情 | 提供收盘、成交量与量比；非正式商业 API |
| 新闻检索 | Google News RSS | 只保存标题和链接；网络不可用时提供检索页入口 |

免费数据适合研究、复盘和前向观察。生产交易、长期逐笔或 Level-2 回测应改接券商或有授权的数据源。

## 快速开始

要求 Python 3.11+，推荐使用 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra dev
uv run ashare-pulse doctor
```

单独执行三个任务：

```bash
uv run ashare-pulse run morning
uv run ashare-pulse run intraday
uv run ashare-pulse run close
```

周末调试 A 股复盘可加 `--force`：

```bash
uv run ashare-pulse run intraday --force
```

补跑时报告会同时显示“生成时间”和“行情时间”，并按行情快照所属交易日归档，避免把周五收盘数据误记到周末目录。

报告默认生成在：

```text
data/reports/YYYY-MM-DD/0900-us-overnight.md
data/reports/YYYY-MM-DD/1400-intraday.md
data/reports/YYYY-MM-DD/1630-close.md
```

同目录 JSON 保存完整结构化结果，`data/pulse.duckdb` 保存任务及行情快照。这些运行数据不会提交到 Git。

## 更新持仓

推荐把模板复制为 `config/portfolio.local.yaml` 后编辑，无需修改代码：

```bash
cp config/portfolio.yaml config/portfolio.local.yaml
```

本地文件优先于 `config/portfolio.yaml` 且已加入 `.gitignore`，避免把持仓、成本和数量提交到公开仓库：

```yaml
holdings:
  - symbol: sh600519
    name: 贵州茅台
    cost: 1500.00
    shares: 100
    sectors:
      - baijiu
```

然后在 `config/sectors.yaml` 中定义被引用的板块：

```yaml
sectors:
  - id: baijiu
    name: 白酒
    enabled: true
    auto_discover: true
    eastmoney_board: 酿酒行业
    members: []
    etfs:
      - sh512690
```

`members` 可以手工维护，格式为 `sh600519`、`sz000858`。启用 `auto_discover` 时会先尝试从东方财富行业板块获取成员；成功结果会写入 `data/cache/sectors/`。接口故障时依次使用上次成功缓存、手工成员和板块 ETF，不会中止整次复盘。

系统会从持仓板块自动生成同板块个股和板块 ETF 关系。需要补充兄弟公司、上下游或竞品时，将模板复制为本地配置：

```bash
cp config/relationships.yaml config/relationships.local.yaml
```

```yaml
relationships:
  - owner_symbol: sh600519
    symbol: sz000858
    relation_type: sibling
    label: 五粮液
    tags: [白酒, 人工确认]
    note: 观察板块异动响应顺序
    enabled: true
```

`relationships.local.yaml` 同样已加入 `.gitignore`。系统关系会随板块成员每次自动更新，人工关系与系统关系会合并而不是互相覆盖。

## 配置关注板块和美股主题

- A 股板块：编辑 `config/sectors.yaml`。
- 美股指数、科技或其他主题：编辑 `config/settings.yaml` 中的 `us_overnight`。
- 量能、板块偏离、严格数字高点、日内事件与周五日 K 阈值：编辑 `analysis`。
- 调度时间：编辑 `scheduler`。

默认美股科技组包含 QQQ、XLK、SMH、SOXX。新增配置示例：

```yaml
groups:
  - id: ai_infrastructure
    name: AI基础设施
    symbols:
      - symbol: NVDA
        name: 英伟达
      - symbol: AVGO
        name: 博通
```

## 历史数据下载

A 股股票和 ETF 使用同一命令，代码前缀会帮助系统区分市场和 ETF：

```bash
# A股日线
uv run ashare-pulse history sh600519 \
  --interval daily --start 20150101 --end 20260828 --adjust qfq

# ETF日线
uv run ashare-pulse history sh510300 sz159915 \
  --interval daily --start 20150101 --end 20260828 --adjust qfq

# 近期1分钟线（免费源通常只提供近5个交易日且不复权）
uv run ashare-pulse history sh600519 sh510300 \
  --interval 1 \
  --start "2026-08-24 09:30:00" \
  --end "2026-08-28 15:00:00" \
  --adjust ""
```

输出位置为 `data/history/<symbol>/<interval>-<adjust>.parquet`，旁边的 JSON 记录实际来源、请求区间、行数和下载时间。日线默认尝试 AKShare/东方财富，失败会自动切换腾讯日线；分钟线目前仍依赖 AKShare。

注意：如果要回测“14:00 产生信号、14:01 执行”，不能使用当天收盘后才知道的完整日 K 线。需要使用截至 14:00 的分钟线，并明确下一分钟或后续 VWAP 作为模拟成交价。

## 调度运行

### 内置调度器

```bash
uv run ashare-pulse show-schedule
uv run ashare-pulse scheduler
```

默认时区为 `Asia/Shanghai`：

- 每天 09:00：美股隔夜任务；
- 周一至周五 14:00：盘中复盘，任务内部再校验上交所交易日历；
- 周一至周五 16:30：收盘复盘，同样校验交易日历。

若收盘行情所属交易日是周五，16:30 任务在同一份报告内自动追加日 K 周度复盘，无需配置第四个定时任务。

APScheduler 开启了错过任务补跑窗口和单实例保护。电脑休眠或关机期间无法执行，长期运行建议使用常开主机或容器：

```bash
docker compose up -d --build
```

### 系统 cron

参考 `deploy/crontab.example`，替换其中绝对路径后导入 crontab。不要同时启用 cron 和内置调度器，否则任务会重复执行。

## 数字高点口径

项目检测的是“当日截至任务时刻的最高价数字”，不是经典的双重顶/三重顶 K 线形态。默认生产口径有两道门：完整价格严格匹配，并且当日最高价不低于此前 15 个完整交易日的最高价。

- 对子顶：完整数字串恰好为 `AABB` 或 `ABAB`，例如 `88.99`、`66.22`、`32.32`、`36.36`。
- 豹子顶：完整数字串全部为同一非零数字且至少四位，例如 `44.44`、`77.77`、`111.11`、`777.77`。
- 明确排除：`444.41`、`444.13`、`18.99`、`27.72` 等局部重复或其他宽松结构。
- 历史不足 15 个交易日或日线获取失败时不打标签，只记录未确认原因。
- 整数顶、顺子顶实现保留为可选研究功能，但默认关闭；自定义正则应锚定完整数字串。

报告同时提供板块成员数、形态数量和聚集比例，便于后续用历史数据检验，而不是预设其有效。精确定义、板块聚集和防未来数据泄漏要求见 [复盘 SOP](docs/review-sop.md)。

## 开发

```bash
make install
make lint
make test
```

核心目录：

```text
src/ashare_pulse/
├── analysis/       # 量能、严格形态、关联关系、日内事件与周度复盘
├── providers/      # 腾讯快照/日线/分钟线、AKShare、新闻检索适配器
├── calendar.py     # A股交易日校验
├── history.py      # 股票/ETF历史行情下载
├── jobs.py         # 三类任务编排与落库
├── reports.py      # Markdown/JSON报告
├── scheduler.py    # 定时调度
└── storage.py      # DuckDB存储

docs/
└── review-sop.md   # 可版本化、持续扩展的复盘口径
```

## 风险说明

本项目仅供个人数据研究。公开网页数据可能错误、延迟、中断或调整字段；数字形态和量价指标也不构成投资建议。任何实际交易前都应独立核验数据，并先进行足够长时间的模拟运行。
