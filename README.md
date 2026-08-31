# A-Share Pulse

A-Share Pulse 是一个面向个人研究的可配置市场复盘项目。它在北京时间每天 09:00 检查昨夜美股是否开市，开市才汇总隔夜行情；在 A 股交易日 14:00 和 16:30 生成持仓、关联标的、关注板块的复盘，并在每天 16:30 独立巡检标签与关系图谱。原始快照和报告都保存在本地；周五 16:30 的收盘报告会自动追加日 K 级周度复盘。

项目当前只生成数据观察和风险标签，不连接券商、不自动下单，也不把“对子顶/豹子顶”等市场俗称直接解释为买卖信号。

完整口径见 [复盘 SOP](docs/review-sop.md)。项目内“关联标的”统一指同板块个股、同标签证券、板块 ETF、宽基指数代理及人工标注的兄弟/产业链标的，并保留各自的关系类型。

## 当前能力

- 09:00 美股隔夜：仅当北京时间上一自然日为美股交易日时，汇总主要指数、科技/半导体 ETF 涨跌、成交量、量比与放量/缩量；周末和美股节假日不回溯旧行情。
- 09:00 信息检索：按配置抓取 Google News RSS 标题与链接，不由模型直接生成市场结论。
- 14:00/16:30 A 股复盘：持仓当日涨跌、量比、成本收益、与同板块及关联标的的方向一致性。
- 板块观察：成员上涨占比、中位涨跌、中位量比、与大盘代理 ETF 是否同向。
- 严格数字高点：完整价格须匹配对子顶或豹子顶，且为此前至少 15 个交易日的新高或平高，再统计板块聚集度。
- 独立标签：证券可同时拥有行业、概念、产品和特征标签；同标签成员自动成为 `tag_peer` 关联标的，并支持不提交 Git 的本地增删。
- 关联标的：每次运行根据板块成员、独立标签和 ETF 自动重建关系，并合并可人工维护的兄弟、竞品或产业链关系。
- 默认指数基准：每只持仓自动关联上证50、沪深300、中证500、中证1000、创业板和科创50 ETF，关系类型为 `market_benchmark`。
- 当日动作：记录上涨、快速拉升、涨停、炸板、炸板后回封和反转，对比关联标的的相同/相似响应、分钟时差和最先触发者；另将主题/行业 ETF 与宽基指数代理分开判断是否同趋势，以及个股、ETF 或指数代理谁先达到可比动作阈值。
- 每日情绪广度：分别统计大盘代理、行业/关注板块和独立标签板块位于 MA5/10/20/30 上方、下方，以及当日上穿、下破的数量和净广度。
- 日 K 分段相似：滚动查找持仓与关联标的的相似收益曲线，显示两段日期及谁领先几个交易日。
- 周五日 K：5/20 日收益、20 日量比、均线/高低点，以及相对板块和关联标的的表现。
- 标签与图谱巡检：每天检查自动目录时效、覆盖率、来源降级、标签可追溯性，以及全部持仓/关注的板块、主题 ETF 和关系缺口；只生成建议，不自动改配置。
- 历史数据：统一下载 A 股或 ETF 的日线/分钟线，保存为本地 Parquet。
- 可审计存储：任务状态、行情快照和美股指标保存在 DuckDB；每次报告同时输出 Markdown 和 JSON。
- 两种部署方式：内置 APScheduler 常驻调度器，或使用系统 cron。

## 数据源与边界

| 数据 | 当前实现 | 边界 |
|---|---|---|
| A 股/ETF 实时快照 | 腾讯公开行情接口 | 包含当日涨跌停价字段；非正式商业 API，无 SLA，字段可能变化 |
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

单独执行四个任务：

```bash
uv run ashare-pulse run morning
uv run ashare-pulse run intraday
uv run ashare-pulse run close
uv run ashare-pulse run taxonomy-audit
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
data/reports/YYYY-MM-DD/1630-taxonomy-audit.md
```

同目录 JSON 保存完整结构化结果，`data/pulse.duckdb` 保存任务及行情快照。这些运行数据不会提交到 Git。

## 个人复盘后台

项目内置一个本地个人研究台，将同一日期的隔夜、盘中、收盘和标签/图谱巡检四个节点聚合成一份可浏览、可导出的日档，同时提供关注列表和标签管理：

```bash
uv run ashare-pulse web
```

浏览器打开 [http://127.0.0.1:8787](http://127.0.0.1:8787)。后台包括：

- 研究总览：最新复盘节点、归档完整度，以及隔夜、盘中、收盘、标签/图谱巡检各节点预计执行动作、覆盖范围和数据截止边界。
- 历史复盘：按日期检索历史报告，查看节点是否齐全及数据提示数量。
- 休市审计：任务在 DuckDB 保留完整记录，并向 `data/job-status/` 写轻量状态镜像供后台区分“休市跳过”“执行失败”和“尚未执行”；跳过节点不生成复盘文件，但会计入当日节点处理进度，后台读取不会与调度器争抢数据库写锁。
- 当日合辑：按时间轴整合隔夜、盘中、收盘和标签/图谱巡检 Markdown，可导出单份合辑文件。
- 关注与持仓：持仓按行业/概念优先展示当前有效标签；关注标的可保存研究备注并分配标签。
- 标签体系：检索全市场自动标签、查看来源与同步状态，在成分股抽屉中按名称/代码查找个股，新建私人标签，或以本地增量方式修订成员及分析开关。
- 关联图谱：以任一股票为中心展开行业/板块、ETF、宽基指数、共享标签、同类个股和人工关系；使用可展开证据的 0–100 关联度排序，并支持逐只切换中心标的。

关注列表写入 `config/watchlist.local.yaml`，后台产生的私人标签变更写入 `config/tags.local.yaml`，两者均已加入 `.gitignore`。给关注标的分配标签后，该证券会在下一次复盘中进入对应标签板块的成员集合和情绪统计；不会静默改写历史报告。

关联图谱中的“关联度”是静态语义证据分，不是价格相关系数或上涨概率。分数权重、等级和画布节点上限在 `config/settings.yaml` 的 `analysis.relationship_graph` 中配置，完整口径见 `docs/review-sop.md`。

后台目前没有登录认证，命令默认只监听 `127.0.0.1`。不要用 `--host 0.0.0.0` 直接暴露到公网；远程使用时应在前面增加带认证和 HTTPS 的反向代理。

后台是单进程本地服务，不需要 Docker、Node.js 前端构建或独立数据库服务；按 `Ctrl+C` 即可停止。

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

所有持仓还会自动关联 `config/settings.yaml` → `a_share.market_etfs` 中的宽基指数 ETF。宽基关系参与分钟响应和日 K 曲线比较，但不会混入主题关联标的的中位涨跌。游戏板块默认配置两只游戏 ETF；半导体及半导体洁净工程默认配置半导体、芯片和半导体设备 ETF，可继续在对应板块的 `etfs` 列表中扩展。

## 维护独立标签

`config/tags.yaml` 是可提交的公共标签基线。标签与板块彼此独立，同一证券可以同时属于多个标签；只要持仓和另一证券共享标签，系统就会自动生成 `tag_peer` 关联关系。默认已提供 CPO、光模块、光器件/光芯片和光纤光缆的人工种子，概念归类应结合最新公司披露定期复核。

全市场自动标签通过以下命令同步：

```bash
uv run ashare-pulse sync-tags
uv run ashare-pulse tag-status
```

同步目录写入被 Git 忽略的 `config/tags.generated.json`，不会把数万条动态成员关系提交进代码仓库。当前同步链路包括：

- 沪深北交易所上市公司名单：交易所、上市板块、披露行业及可取得的地域，标记为高置信度。
- 申万一级/二级行业指数成分：补充半导体、游戏、通信设备等可比较的细分行业。
- 新浪行业、市场行业、概念和地域板块：补充动态第三方标签；概念不冒充官方行业分类，其中可能沿用借壳前主营的“市场行业”仅供检索，默认不参与关联归因和情绪统计。
- 腾讯沪深京行情股票池：校验当前全 A 股票池，并生成风险警示状态快照。
- 东方财富行业/概念：尽力获取；网络限制或字段故障时保留上次成功缓存，不覆盖为空。
- 同花顺行业/概念：访问限制较严格，默认不请求；需要额外尝试时使用 `--include-ths`。

每个自动标签保留 `taxonomy`、`source`、`source_url`、`external_id`、`confidence`、`updated_at` 及证券代码—名称索引。同步是按来源原子降级的：完整成功会替换该来源，部分或全部失败会保留未更新的旧分组，并在后台显示 `partial`、`failed` 或 `cached`。

每天 16:30 的 `taxonomy-audit` 会读取当前目录和私人配置，检查目录是否过期、全 A/名称覆盖率、来源失败或缓存、空标签/旧标签/过宽标签，以及每只持仓和启用关注是否具有板块、主题 ETF、同标签标的和名称。状态 `needs_update` 代表需要人工治理，不代表任务失败；巡检不会静默改写任何标签或关系。

为了防止“制造业”“融资融券”等过宽标签把几千只证券都变成关联标的，自动标签另有两个独立开关：

- `relationship_enabled`：是否生成 `tag_peer` 关联标的。
- `sentiment_enabled`：是否参与标签板块 MA5/10/20/30 情绪统计。

同步时按 `config/settings.yaml` → `tag_catalog` 的成员数上限自动设置开关；后台可逐个人工覆盖。复盘只加载与当前持仓相交且开关启用的自动标签，不会因为全市场目录扩大而无差别下载全部证券历史数据。

私人增补或纠错写入已忽略的 `config/tags.local.yaml`。已有标签可增删成员：

```yaml
tags:
  - id: cpo
    add_members: [sh600000]
    remove_members: [sz300000]
```

也可以创建自己的标签：

```yaml
tags:
  - id: custom_ai_hardware
    name: AI硬件自选
    category: feature
    description: 个人研究用标签
    source: manual
    updated_at: "2026-08-30"
    members: [sz300308, sz300502]
```

对已有标签写 `members` 会全量替换公共成员；只想调整少量成员时优先使用 `add_members` 和 `remove_members`。标签变更在下一次任务运行时自动重建关联关系，无需改代码。

## 每日均线情绪口径

每日情绪使用前复权日 K 收盘价，分别计算 MA5、MA10、MA20、MA30：

- 收盘价高于/低于均线分别统计为“上方/下方”。
- 今日由均线下方或持平转为上方记“上穿”，反向记“下破”。
- 每个周期净广度为 `(上方数-下方数)/有效样本数×100`，四个周期等权平均得到综合分。
- 大盘使用配置的六只宽基 ETF；行业/关注板块使用 `sectors.yaml` 成员；独立标签板块使用 `tags.yaml` 成员。
- 14:00 使用前一完整交易日，16:30 才纳入当日收盘；停牌或数据未更新的证券从有效样本排除。

阈值和窗口位于 `config/settings.yaml` → `analysis.daily_sentiment`。报告始终展示有效样本数，避免把两三只证券的极端比例误读为整个行业情绪。

## 配置关注板块和美股主题

- A 股板块：编辑 `config/sectors.yaml`。
- 美股指数、科技或其他主题：编辑 `config/settings.yaml` 中的 `us_overnight`。
- 量能、板块偏离、严格数字高点、当日动作、每日均线情绪、日 K 分段相似、周五日 K 与标签/图谱巡检阈值：编辑 `analysis`。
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

- 每天 09:00：触发美股隔夜任务；上一自然日未开市则记为跳过，不抓数据、不生成报告；
- 周一至周五 14:00：盘中复盘，任务先校验上交所交易日历，休市则跳过；
- 周一至周五 16:30：收盘复盘，同样先校验交易日历，休市则跳过；
- 每天 16:30：标签与图谱只读巡检，周末也归档。

若收盘行情所属交易日是周五，收盘任务会在同一份报告内自动追加日 K 周度复盘，无需独立的周度定时任务。

APScheduler 开启了错过任务补跑窗口和单实例保护，并使用单工作线程串行处理同为 16:30 的收盘与巡检，避免并发写本地数据库。电脑休眠或关机期间无法执行；本机常驻时直接保持 `uv run ashare-pulse scheduler` 运行，需要开机自启时可配置系统 `launchd` 或 cron。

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
├── analysis/       # 量能、严格形态、标签关系、日内事件、日K相似与周度复盘
├── providers/      # 腾讯快照/日线/分钟线、AKShare、新闻检索适配器
├── calendar.py     # A股与隔夜美股交易日校验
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
