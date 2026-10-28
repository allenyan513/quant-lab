# 量化交易框架 v1 设计文档（草稿）

> 状态：已对齐（2026-10-25），按此实现。
> 框架和研究放在**同一个仓库** `allenyan513/quant-lab`（原 quant-stock-selection，10/25 改名；本地文件夹暂时仍叫 `quant-stock-selection`）。
> 已定：Parquet + DuckDB、先做横截面、包名 `qf`、默认成交 `next_close`、模拟盘账户 100 万美元（10/26 从 10 万改：约 146 只按整数股取整，10 万会剩约 16% 现金，100 万约 0.2%）。

## 0. 一句话

**策略文件只回答"在时刻 t，我想持有什么"；框架负责其余一切：给数据（只给 t 时已知的）、推进时间、把目标组合变成交易、算成本和收益、出报告、记模拟盘账本。** 同一个策略文件，回测、模拟盘、以后的实盘都不用改。

## 1. 四条设计原则

1. **时点正确由框架保证，不靠策略自觉。** 策略拿数据的唯一入口是 `Context`，它只返回 `known_at ≤ as_of` 的行。P6（市值）、P10（公告时点）、P11（冻结的"月度"数据）的教训，全部写进数据层的规则里，而不是每个策略各写一遍。
2. **策略给权重，不给订单。** 横截面选股的自然输出是"目标权重"（140 只等权），订单是框架根据当前持仓算出来的。需要下单级控制的策略（以后的事件驱动）也走同一条路：目标权重可以只改一两只股票。
3. **一个时间模型，三种运行方式。** 回测、模拟盘、实盘共用 `决策时刻 → 目标权重 → 订单 → 成交` 这一条链，差别只在数据从哪来、成交价从哪来、成交记在哪里。
4. **每次运行都能复现、能核对。** 运行 = 策略代码版本 + 参数 + 数据版本。结果落在一个目录里，能重新算出同样的数字；关键结果（P10.5）作为验收测试固定下来。

## 2. 核心概念和时间模型

| 概念 | 含义 |
|---|---|
| **交易日历** | NYSE 交易日（从数据里的实际交易日推出，不用节假日规则猜）。 |
| **决策时刻 `as_of`** | 某个交易日的收盘（16:00 纽约时间）。策略在这一刻做决定。 |
| **`known_at`** | 每一行数据"从什么时候起可以知道"。价格：当天收盘；财报：SEC `acceptedDate`；财报公告信号：按 P10 规则（见下）；评级等事件：发生时刻。 |
| **可见规则** | `known_at ≤ as_of` 才能被策略看到。没有例外。 |
| **成交时点 `fill`** | 决策之后什么时候成交，**必须显式选择**：`same_close`（决策当天收盘成交，研究惯例，P5–P12 全部用这个）、`next_open`、`next_close`（决策后第二天收盘，最接近"收盘后算、第二天下单"的现实流程）。 |
| **时间表 `Schedule`** | 什么时候调用策略：`month_end()`、`week_end()`、`daily()`、`on_event("earnings")`。 |

P10 的公告时点规则，在框架里写成数据集的 `known_at`：公告日 day0 是公告日当天或之后的第一个交易日；SUE 和 EAR 的 `known_at` = day0 后第 **2** 个交易日的收盘。配合"`known_at ≤ as_of`"，这和 P10 的"day0+1 收盘、且严格早于月底最后一个交易日"完全等价。

**成交时点是一个要你拍板的问题（见第 10 节）**：前面所有回测都是 `same_close`，但模拟盘实际只能做到 `next_open` 或 `next_close`。框架会把两种都算出来，报告里并排给出差距。

## 3. 目录结构

```
quant-lab/                       # 研究 + 框架，一个仓库
  pyproject.toml                 # 把 qf 声明成包，装进现有 .venv（uv pip install -e .）
  requirements.txt               # 版本锁定（已有）
  README.md
  docs/
    framework-design.md          # 本文档
  research/                      # 研究记录 p00-data-eda/ … p12-press-releases/，和博客图表脚本 blog/
  data/                          # 数据（不进 git）；框架的数据仓库在 data/qf/
  qf/                            # 框架本体
    __init__.py                  # 对外 API：Strategy、Schedule、run_backtest、paper_run ...
    calendar.py                  # 交易日历、月底 / 周末、N 个交易日之后
    data/
      store.py                   # DataStore：数据集目录、读写 Parquet、DuckDB 查询、数据版本号
      schema.py                  # 每个数据集的字段、主键、known_at 规则
      context.py                 # Context：某个 as_of 时刻的只读数据视图（策略的唯一数据入口）
      universe.py                # 股票池：在 as_of 时 eligible、市值门槛、交易所、行业
      importers/
        quant_stock_selection.py # 一次性导入 P6 面板、日线价格缓存、P10 公告、French 因子
        fmp.py                   # 增量更新（模拟盘用）：新价格、新公告、新财报、新上市 / 退市
    strategy/
      base.py                    # Strategy 基类
      signals.py                 # 打分工具：行业内排序、缩尾、z 分数、合成
      construct.py               # 组合构建：取前 N% / 前 K 只、等权 / 市值加权、单只上限、换手限制
    sim/
      engine.py                  # 回测主循环：按交易日推进，按时间表调用策略
      account.py                 # 账户：持仓权重（或股数）、现金、随收益漂移、退市处理
      execution.py               # 目标权重 → 订单 → 成交（按 fill 时点取价格）
      costs.py                   # 成本模型：按市值分档（P5 的表）、做空借券费
    analytics/
      performance.py             # 收益、回撤、换手、逐年表现、对多个基准的超额
      stats.py                   # Newey-West、HAC 回归、自助法（来自 P8 / P9）
      factors.py                 # 对 Fama-French 5 因子 + 动量回归
      report.py                  # 生成一份 Markdown（以后可加 HTML）报告
    research/
      ic.py                      # IC、分组收益、IC 衰减（P8 的工具）
      walk_forward.py            # 按时间切分、purge / embargo（P9 的工具）
    live/
      runner.py                  # 模拟盘 / 实盘：对一个决策日跑一次
      ledger.py                  # 只追加的账本：每期目标、订单、成交、实际收益
      broker.py                  # Broker 接口；PaperBroker、OrderListBroker（以后 IbkrBroker）
    runs.py                      # 实验登记：每次回测 / 因子研究一条记录（registry/），报告按版本数算 Deflated Sharpe
    cli.py                       # qf data import / qf data update / qf backtest / qf paper / qf report
  strategies/                    # 示例策略（真正的研究策略可以放在别的仓库）
    buy_universe.py              # 基准：等权或市值加权持有整个股票池
    sue_large_caps.py            # P10.5：100 亿以上、SUE 行业内前 20%、等权、月度
    roc_large_caps_vw.py         # P10.5：100 亿以上、投入资本回报率、市值加权
  tests/
    test_calendar.py
    test_context_pit.py          # 时点规则：每个数据集的 known_at 边界
    test_lookahead.py            # 改动 as_of 之后的数据，决定不能变（对所有示例策略自动跑）
    test_account.py              # 记账：漂移、再平衡、成本、退市
    test_reproduce_p10.py        # 验收：复现 P10.5 的数字
  runs/                          # 回测结果（不进 git）
  ledger/                        # 模拟盘账本（进 git：提交时间就是"事先登记"的证据）
```

数据仓库 `data/qf/`（不进 git，可用环境变量 `QF_DATA_DIR` 改位置）：由 `qf data import` 从同一个 `data/` 里的 P6 / P10 结果导入，之后用 `qf data update` 增量更新。原始缓存保持不动。它不进 git，备份靠 `qf/data/backup.py`：update 之前在 `data/qf_backup/` 打本地快照（APFS 克隆，保留修改时间，所以数据版本不变），`qf data backup` 再传一份到 Cloudflare R2，恢复时校验 sha256 和数据版本。

**依赖只能单向**：研究阶段（P13 起）可以 `import qf`；`qf` 绝不 import `research/` 里的代码。需要的规则（Newey-West、成本表、公告时点）在 `qf` 里各保留一份干净的实现，p 目录里的旧版本只用来对照验收。

## 4. 数据层

### 4.1 数据集

| 数据集 | 主键 | 主要字段 | `known` | 策略可见 | 来源 |
|---|---|---|---|---|---|
| `calendar` | `date` | 交易日 | 当天 | 是 | 日线里有 500 家以上公司有价格的日子（2015-01-02 起，2,953 个） |
| `securities` | `sid` | 名称、ticker、行业、交易所（**今天的**值，FMP 没有历史） | 静态 | 是 | P6 |
| `listings` | `sid, month` | 这个月由哪个 ticker 代表这家公司 | 月底 | 是 | P6 第 3 步 |
| `prices_daily` | `sid, date` | 复权（含分红）的开 / 高 / 低 / 收、成交量、当天收益 `ret` | 当天收盘 | 是 | P6 日线缓存（2015 起，1,270 万行；缓存里只有复权价） |
| `monthly` | `sid, month` | P6 面板去掉未来字段：真实股价、市值、按月底已知的 TTM 财报、18 个因子、规模组，加 qf 自己的 `eligible` | 月底收盘 | 是 | P6 |
| `statements` | `sid, kind, period_end` | 季报 / 年报原始字段 | SEC 接收时间之后的第一个收盘（16:00 以后接收 = 下一个交易日） | 是 | P6 |
| `earnings` | `sid, announced` | EPS / 营收的实际和预期、SUE、营收意外、EAR | day0 后第 2 个交易日收盘 | 是 | P10 |
| `delistings` | `sid` | 退市类型（收购 / 被迫）、退市收益（−30% / 0） | 最后交易日 | **否** | P6 |
| `p6_legacy` | `sid, month` | P6 的 eligible、glitch、下月收益（带未来信息，见 10b） | 月底 | **否** | P6 |
| `french` | `month` | FF5 + 动量 + 无风险利率 | 静态 | **否** | P7 |

`sid` = 证券编号，沿用 P6 的 CIK（无 CIK 时用 `SYM-<ticker>`），不用 ticker：ticker 会变、会被复用。

以后加新数据（新闻稿语气、13F、内部人交易）只需要：新建一个数据集，在 `schema.py` 里写清楚它的 `known_at` 规则。策略侧不用改框架代码。

### 4.2 Context：策略唯一的数据入口

```python
class Context:
    as_of: pd.Timestamp                      # 决策时刻（某交易日收盘）
    portfolio: pd.Series                     # 当前持仓权重（sid → 权重），已按收益漂移

    def universe(self, min_mcap=None, exchanges=None, sectors=None) -> pd.Index: ...
    def prices(self, sids, field="adj_close", lookback=252) -> pd.DataFrame: ...   # 日期 × sid
    def returns(self, sids, lookback=252) -> pd.DataFrame: ...
    def mcap(self, sids) -> pd.Series: ...
    def sector(self, sids) -> pd.Series: ...
    def latest(self, dataset, sids, fields, max_age_days=None) -> pd.DataFrame: ...  # 每只股票最新一行
    def history(self, dataset, sids, fields, start=None) -> pd.DataFrame: ...       # 多行（已知的部分）
```

- 所有方法内部都带着 `known_at ≤ as_of` 的过滤，策略没有办法绕开。
- 回测时 Context 背后是 DuckDB 对 Parquet 的查询，加一层按 `as_of` 的缓存；同一个回测里只查一次全量，后面切片。
- `test_lookahead.py` 的做法：在某个 `as_of` 跑一次策略，再把所有 `known_at > as_of` 的行打乱或删掉，重跑一次，目标权重必须一模一样。

## 5. 策略接口

```python
class Strategy:
    name: str
    schedule: Schedule = Schedule.month_end()
    fill: str = "next_close"               # same_close | next_open | next_close
    params: dict = {}                      # 写进运行记录

    def universe(self, ctx: Context) -> pd.Index: ...
    def scores(self, ctx: Context, sids: pd.Index) -> pd.Series: ...      # 越大越好；NaN = 没有意见
    def target(self, ctx: Context, scores: pd.Series) -> pd.Series | None: ...  # 目标权重；None = 不调仓
```

框架每到时间表上的一个时刻，依次调用 `universe → scores → target`，然后把目标权重交给执行层。三步分开，是为了：研究工具（IC、分组）可以直接调用 `scores`，和回测用的是同一份代码；组合构建方法可以换，不动打分逻辑。

示例：P10.5 的主策略，用框架写出来大约这样：

```python
from qf import Strategy, Schedule, signals as S, construct as C

class SueLargeCaps(Strategy):
    name = "sue_large_caps"
    schedule = Schedule.month_end()
    params = {"min_mcap": 10e9, "top": 0.2, "max_age_days": 120}

    def universe(self, ctx):
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def scores(self, ctx, sids):
        sue = ctx.latest("earnings", sids, ["sue"], max_age_days=self.params["max_age_days"])["sue"]
        return S.sector_rank(sue, ctx.sector(sids))

    def target(self, ctx, scores):
        picks = C.top_fraction(scores, self.params["top"], within=ctx.sector(scores.index))
        return C.equal_weight(picks)
```

`construct.py` 里准备好的积木：`top_fraction`、`top_k`、`equal_weight`、`cap_weight`、`max_weight`（单只上限）、`topk_dropout`（每期最多换 N 只，借鉴 Qlib）、`long_short`（以后）。

事件驱动的策略（以后）：`schedule = Schedule.daily()`，`target` 在没有新事件时返回 `None`，有事件时只改动相关的几只。框架不用为它另写一套。

## 6. 回测引擎

```python
run = qf.run_backtest(
    SueLargeCaps(),
    start="2023-01-31", end="2026-09-30",
    costs=qf.costs.SizeTier(),            # P5 的表：100 亿以上单边 0.05%、20 亿以上 0.15% ...
    benchmarks=["ew_universe", "cw_universe", "SPY"],
    fill="same_close",                    # 覆盖策略的默认值（复现 P10 时用）
)
run.summary()        # 年化、超额、t 值、回撤、换手、成本
run.report()         # 写 runs/<run_id>/report.md
```

主循环（按交易日推进）：

1. 用当天的收益更新持仓权重（漂移）；遇到退市，按退市收益结清，转成现金。
2. 如果今天在时间表上：建 `Context(as_of=今天收盘)`，调用策略，得到目标权重。
3. 执行层把"当前权重 → 目标权重"的差变成订单，按 `fill` 选成交价格，扣成本（换手 × 该股所在市值档的成本）。
4. 记录：每日净值、每期持仓、订单、成本。

**用权重而不是股数记账**：研究阶段快，而且和 P5–P12 的算法一致（所以能复现）。模拟盘 / 实盘阶段，`live/` 把目标权重乘上账户金额、除以真实价格，换成整数股数。

**基准也是策略**：`ew_universe` / `cw_universe` 就是 `strategies/buy_universe.py` 用同一个引擎跑出来的，所以和策略的口径（股票池、退市、成本）天然一致。这是对 P10"基准陷阱"的结构性回答：报告里永远并排给出等权和市值加权两个基准。

**主基准跟着策略的加权方式走**（10/28）：标题里的超额、风格暴露、行业主动权重、Brinson 归因都只对第一个基准算。以前第一个总是等权；现在 `params` 里写了 `weighting` 的策略，用同样加权的那个当第一个（`backtest.main_first`）。原因：投入资本回报率是市值加权的，2023-01..2026-10 对等权 +1.02%/月，对市值加权只有 +0.46%/月；多出来的一半是"市值加权本身"在巨头领涨的几年赚的，不是选股。

**SPY 是参考线，不是基准**（10/28）：`etf_daily` 存 SPY 的分红调整日线（`qf data update` 第 9 步每次整段重取）。`run_backtest(etfs=("SPY",))` 把它画在两个股票池基准后面：从策略第一次成交起买入持有、不扣成本。它持有的公司和股票池不一样，所以只回答"跑赢大盘没有"，不用来算暴露和归因。

## 7. 结果和报告

每次运行写一个目录 `runs/<run_id>/`：

| 文件 | 内容 |
|---|---|
| `run.json` | 策略名、参数、代码版本（git commit + 是否有未提交改动）、数据版本、成交时点、成本模型 |
| `daily.parquet` | 每日净值、各基准净值、现金比例 |
| `holdings.parquet` | 每期目标权重和实际权重 |
| `trades.parquet` | 订单、成交价、成本 |
| `report.md` | 摘要表、逐年表、回撤、换手和成本、对 FF5 + 动量的回归、和每个基准的超额及 Newey-West t 值 |

数据版本 = 各数据集文件的大小和修改时间的哈希；导入或更新数据后版本号会变，旧的运行结果能看出来是用哪一版数据算的。

## 8. 研究工具

`research/ic.py` 接受任何"打分函数"（`ctx, sids → Series`），也接受策略（用它的 `scores`）：

```python
from qf.research.ic import study

def sue(ctx, sids):
    return ctx.latest("earnings", sids, ["sue"], max_age_days=120)["sue"]

s = study(sue, "2021-01-01", "2026-08-31", horizons=(1, 3, 6, 12))
s.table()      # 全部 / 大盘 / 中盘 / 小盘：行业内 Rank IC、Newey-West t
s.table(universes=("all", "$10B+"))   # 或者 P8–P12 的美元门槛（$300M+ / $1B+ / $10B+）
s.by_year()    # 逐年，和 2023 年以后
s.fifths()     # 行业中性五分组：下月平均收益、Q5 − Q1
s.decay()      # 1 / 3 / 6 / 12 个月的 IC
```

**规模分组按排名，不按金额（10/28）**：每个月把股票池按市值从大到小排，第 1–500 名是大盘，501–1500 名中盘，1501–3000 名小盘，3000 名以后只算在"全部"里（同 Russell / 标普的切法）。固定金额的门槛会随整体估值上涨变宽：第 500 名的市值 2021-01 是 125 亿美元，2026-07 是 167 亿。排名在当月整个股票池里算，不管这个因子有没有分数，所以因子的覆盖率不影响分组边界。P8–P12 用的是美元门槛（3 亿 / 10 亿 / 100 亿以上，每一档包含更大的公司），留在 `CUTS` 里给复现测试和 100 亿以上的交易池用。分档规则只写一次，在 `qf/data/sizes.py`：因子研究、公司页（"大盘 · 第 123 名"）和数据更新日志（每个月底打印三档的边界市值）都用它。数据里存的 `size_group` 列仍是 P6 的金额分组（3 亿 / 20 亿 / 100 亿），这样 `monthly` 的每个月都是同一套口径。

标签（未来收益）是研究里唯一看未来的地方：`research/labels.py` 从模拟器的数据算，从不经过 `Context`，打分函数看不到。

输出和 P8 一样的表：行业内 Rank IC、Newey-West t、逐年、分组收益、IC 衰减。因为和回测共用 `Context` 和 `scores`，"研究说有效、回测却对不上"只可能是组合构建或成本造成的，不会是两套数据不一致。

`research/walk_forward.py`：P9 的按时间切分（purge / embargo），给"需要训练的打分"（Ridge、LightGBM）用：策略的 `scores` 里调用一个按时间训练好的模型，框架保证训练数据只到 `as_of` 之前。

## 9. 模拟盘和实盘

```bash
qf data update                                   # 增量更新到最近一个交易日
qf paper run strategies/sue_large_caps.py        # 对最近的决策日跑一次
qf paper mark                                    # 用最新价格算各期的实际收益
```

`qf paper run` 做的事：

1. 检查数据已经更新到决策日；
2. 建 `Context(as_of=决策日收盘)`，调用策略，得到目标权重；
3. 和账本里的当前持仓比较，生成订单清单；
4. 交给 Broker：
   - `PaperBroker`：按 `fill` 时点的真实价格记成交（第二天数据到了以后补记）；
   - `OrderListBroker`：把订单写成 CSV，供你自己在券商里下单；
   - `IbkrBroker`（以后）：接口留好，由你决定要不要接、怎么接。**我不会替你下单。**
5. 写进 `ledger/<strategy>/`（目标、订单、成交、当期收益），由你检查后提交到 git。

**一致性检查**：上线前，用模拟盘流程对过去几个决策日（比如 2026-06 到 09）重跑，持仓必须和回测一致。对不上，说明增量更新的数据和导入的历史数据有差别，要先修好再记账。

**M4 的实现（10/26）**：
- FMP 套餐里没有批量接口（`eod-bulk`、`batch-quote` 返回 402），价格和市值只能逐家请求：每月约 9–10k 次、约 75 分钟（每分钟 120 次，额度和业务共用）、10–20 MB。财报用 `earnings-calendar`，一次拿到所有公司。
- 新股息会让 FMP 的整段复权价重新定基：更新时把库里这家公司的旧价格按重叠日的比例重新缩放，收益只在同一次下载的序列内计算。
- 账本里的持仓记成**金额**，每天按总收益增长（股息再投资），股数只在下单时按价格换算。
- 基本面（10/26 加上）：每月只向"在最新一份季报之后又发布了业绩"或"4 个月没有新季报"的公司要季报 / 年报（约四分之一的公司，约 4–5k 次请求），已存的期间保留第一次看到的数字（不被后来的重述覆盖）。每个新月底用 `qf/data/fundamentals.py` 算 TTM 和 18 个因子——导入时也用同一份代码重算了全部历史，所以历史和新月份口径一致。整个月度更新约 2 小时。
- 和 P6 的对照：基本面和因子 98.3–99.2% 完全相同；不同的部分几乎全部（只剩 0.026% 的公司-月无法归因）来自四条有意的规则：按"SEC 接收后的第一个收盘"计时（两个方向都有）、合并只差几天的重复期间、平局时取最新的期间（P6 的排序不稳定，结果取决于行的顺序）、过期的年报不再填补空白的 TTM（P6 曾用 2007 年的年报填 2021 年）。P6 的原值放在 `p6_legacy`，`universe="p6"` 时换回，P10.5 的复现不变。
- 一致性检查：把仓库截到 2026-08-31，用更新流程从 FMP 重建 9 月，和 P6 / P10 建的版本逐项对比（`qf.data.update.truncate`）。

## 10. 已定的选择（2026-10-25）

1. **仓库和包名**：一个仓库 `quant-lab`，包名 `qf`。
2. **默认成交时点**：`next_close`；复现 P5–P12 时显式写 `same_close`，报告里并排给出两者的差距。
3. **数据仓库位置**：`data/qf/`。
4. **模拟盘账户**：100 万美元（`qf.live.paper.ACCOUNT`，第一次 `paper run` 登记时用，`--account` 可改），用来把权重换成整数股数。原来定的 10 万在约 146 只股票上按整数股向下取整会剩约 16% 现金，2026-10-26 改成 100 万（约 0.2%）。

## 10b. 实现时发现的问题：P6 的 `eligible` 带一点未来信息

P6 的 `eligible` 要求"有下个月的收益"（`ret_next` 不缺），而 `glitch`（数据错误）的规则之一是"这个月 +300%、下个月 −75%"，也要看下个月。P8–P12 的股票池都用了这个标记。影响多半很小（主要是去掉了当月就停止交易的公司和少数异常值），但框架不能沿用：

- 框架自己的 `eligible`：月底真实股价 ≥ 1 美元、有市值、有行业、最近 5 个交易日内有交易、价格不离谱，全部只用当时已知的数据。
- P6 的原标记放进只给模拟器用的 `p6_legacy` 表，复现旧结果时显式选用，并在 M2 量化两者的差别。

## 10c. 9 月重放发现的数据问题（10/26）

把仓库截到 8 月底、用实盘更新流程从 FMP 重建 9 月，和 P6 / P10 建的版本对比，查出三件事：

1. **更新流程的错（已修）**：同一家公司的优先股、小额债券、单位（AT&T 的 TBB、Southern 的 SOJF）和母公司共用 CIK，"新代码 + 已知 CIK"被当成了改名，134 家公司被错换成了这些证券。现在只有在公司原来的代码已经不在交易时才算改名，否则跳过。
2. **P6 漏掉的公司（未修，影响很小）**：P6 只保留 FMP 列表里"报告货币 = USD"的公司，但 ConocoPhillips、EastGroup 等 139 个代码的报告货币是空的，于是从 2015 到 2026 一个月都没进过研究数据。今天在 100 亿以上的只有 3 个，10 亿以上 17 个，对 P8–P12 的结论影响很小；实盘更新会把它们当成新公司加进来。重建 P6 时应该改成"不是其他货币"而不是"必须是 USD"。
3. **市值口径不同（如实保留；DDS、FORM、DY 的差别后来查明是 P6 的错，见 10e，已修）**：P6 的市值来自季度股数 × 真实股价（加上拆股修正），实盘用 FMP 的每日市值；大公司的中位差 0.35%，但在 100 亿门槛附近会让少数公司进出股票池（9 月：DDS、FORM、DY）。
4. **新公司的过滤（已修）**：实盘的新公司里有 231 个是 SPAC 空壳。现在沿用 P6 的过滤：不要空壳公司，名字里带 warrant / preferred / units / notes 等的也不要。

**一致性检查的结论（修完以后）**：9 月日收益 99.3% 相同，SUE 99.5% 相同，季报 / 年报和因子 99.5–100% 相同；SUE 组合 141 只里 138 只相同（95%）。剩下的差异全部来自上面第 3 点：把实盘流程的 100 亿以上名单换成回测用的那份，选出来的组合 141 只完全一样。也就是说，数据和规则都对上了，只有市值的来源不同。

## 10d. 假的大市值（10/26）

P14 发现 P6 的市值有一部分是错的，错到让小公司看起来超过 100 亿（DGLY 1,700 亿、NAKA 3,050 亿）：用了后来的股数、拆股调整后的价格，或者把优先股 / 小额债券的价格当成普通股。FMP 自己的历史市值对反向拆股的公司也一样错，所以不能用来核对。

- **没有干净的规则**：试过 5 条规则（市值 > 3 倍"报告股数 × 股价"、换手 < 0.1%/天、两者组合、"报告股数 × 股价 < 100 亿"），抓到 24–31 / 35 家，同时误伤 21–113 家真公司：股数滞后（SIRI、NLY、GE 反向拆股后，新上市公司）、多类股只报一类（IBKR、SYM），或流通盘很小（BRK-A、CQP、CNA、IEP、UHAL）。
- **所以按人工判定**：`qf/data/cap_reviews.csv`（进 git）。`wrong` 的公司在区间内 `eligible = False`（只在 `universe="qf"` 时；`p6` 不变，P10.5 的复现不受影响）；`real` 的公司在区间内不再被股数检查提示。现有 41 家 `wrong`（P14 的 35 家 + 2019–2020 年复查出的 ARTH、ENSC、VBHI、SRGA、PTN、BIORQ，P14 名单里公司的 2019–2020 年月份也补上了）、18 家 `real`。
- **每月提示，不自动剔除**：`qf data update` 每个新月底打印没有判定的可疑公司（`qf/data/caps.py`）：股数检查（市值 > 3 倍报告股数 × 股价，且换手 < 1%/天）和跳变检查（市值涨幅比当月收益多 1.5 倍以上，换股并购和刚上市的月份也会触发）。`python -m qf data check-caps --month YYYY-MM` 可以查任何一个月。判定后写进 csv。`real` 判定让股数检查在整个区间不再提示；跳变检查只在"看过"的月份不再提示：闭区间的每个月，开区间只有第一个月（之后的月份写判定时还没发生，SPCX 2026-09 的跳变照样提示）。2026-10-26 起网页的数据质量页（`/data-quality`）也能写判定，用 `caps.add` 写出和手写一样的一行，检查 `git diff` 后提交。
- **影响很小**：SUE 100 亿以上，2023-01..2026-08 超额 +0.49 → +0.48%/月（t 2.83 → 2.76），2019-06..2026-08 +0.22%/月不变；原来策略在 2021 年买进过 29 次假公司。假公司同时拉低策略和基准（全区间各约 0.4 个百分点/年），所以超额几乎不变。
- **还没判定的**：SPCX 2026-09 的市值从 1.44 万亿跳到 3.09 万亿（股价只涨 5%），很可能是 FMP 的每日市值把股数算重了；它是真公司，所以没有剔除，只影响市值加权基准。
- **下一步（设计稿，10/28）**：向 SEC 封面股数、IBKR 等独立来源取证，投票给出判定建议，用已有判定校准，页面上一键接受；判定仍由人做。见 `docs/data-quality-voting.md`。

## 10e. P6 季度市值的基准价（10/26）

10d 的跳变检查在 2026-07 提示了 DELL、SNDK、ON：市值翻倍，当月收益却是负的。查下去是 P6 `prices.py` 里 `market_cap()` 的错：每月市值 = 季度市值 × 复权价从"季度末"到月底的涨幅，而"季度末"的价格取的是季度末所在月份的**月底价**。季度不在月底结束的公司（52/53 周财年），季度末到月底之间的涨跌一直留在市值里，直到下一个季度（DELL 2026-06：1,400 亿，实际约 2,800 亿）。

- **修法**（在 P6 里修，不在 qf 里另写一份）：取离季度末最近的交易日的收盘价（周六取周五、周日取周一，和 FMP 的 stockPrice 一致），重跑 P6 的 `prices.py`、`panel.py` 和 `qf data import`。股价（`price`）用同一个基准，也一起修正。
- **验证**：和 FMP 的每日市值对照，100 亿以上偏差超过 5% 的公司-月从 6.75% 降到 3.64%；受影响最大的 613 个公司-月，中位误差从 14.7% 降到 0.5%。9 月重放里实盘和回测唯一的差别（DDS、FORM、DY 在 100 亿门槛两边）也来自这个错：修正后三家都和 FMP 的每日市值一致。
- **影响**：100 亿以上 eligible 的公司-月 54,568 → 54,601（117 个进、84 个出）；6 家微型股的退市类型变了（看真实股价是否低于 1 美元）。SUE 100 亿以上：2023-01..2026-08 超额 +0.48%/月（t 2.76 → 2.81），2019-06..2026-08 +0.22 → +0.21%/月。
- **复现不受影响**：修正前的面板保存为 `data/p6/monthly_panel_v1.parquet`；导入时 `p6_legacy` 从它读，并且多存了旧的 `mcap` 和 `price`，所以 `universe="p6"` 仍然是 P5–P12 当时用的数据，P10.5 的复现不变。P7–P14 没有重跑。
- **实盘不受影响**：`qf data update` 新的月份直接用 FMP 的每日市值，没有这个问题。

## 11. 从旧项目借什么

| 来自 | 借什么 | 不借什么 |
|---|---|---|
| `quant-researcher/engine` | 分层的思路；手续费 / 滑点模型的接口；策略文件单独加载；每次运行存档；模拟盘和实盘共用执行接口 | 按 K 线序号推进的主循环（多只股票会错位）；只有"买多少股"的订单接口；Postgres 依赖 |
| `quant-stock-selection` | P6 的数据（含退市、时点正确的财报）；P5 的成本表；P8 的 IC 和 Newey-West；P9 的 walk-forward；P10 的公告时点规则 | 每个阶段一份脚本的写法（框架里只保留一份实现） |
| Qlib | `TopkDropout` 的换手控制；"数据集 + 表达式"的数据层思路 | 日线 + A 股的默认设定；它的数据格式 |
| QuantConnect LEAN | 选股池 → 打分 → 组合构建 → 执行 这几层的分工 | C# 内核、云端数据 |

## 12. 里程碑和验收

| 里程碑 | 内容 | 验收 |
|---|---|---|
| **M1 数据层** ✅ | `DataStore`、`schema`、`Context`、交易日历、从研究仓库导入 | 已通过（10/26，19 个测试）：日线复合 = P6 月收益 99.95%；SUE = P10 99.77%；2026-08 的 100 亿以上 706 = 706；打乱未来数据后 Context 的回答不变 |
| **M2 回测** ✅ | 引擎、记账、成本、退市、基准策略、运行登记、报告 | 已通过（10/26，31 个测试）：SUE 100 亿以上等权 +0.50%/月（t 2.9；P10.5 +0.51）；投入资本回报率市值加权 +0.51%/月（t 2.2，与 P10.5 相同）；年化、基准、领先月份、换手都在误差内。换成 qf 的时点正确股票池：结果不变；换成 `next_close`：超额只少 0.01 个百分点 |
| **M3 研究工具** ✅ | IC、分组、衰减、walk-forward | 已通过（10/26，39 个测试）：SUE 四个规模的 IC 和 t、逐年 IC 与 P10 一致；投入资本回报率与 P11 一致；qf 自己的下月收益 = P6 的 ret_next 99.46%；walk-forward 从不用还不知道的标签训练 |
| **M4 模拟盘** | FMP 增量更新、账本、订单清单、`PaperBroker` | 对过去 4 个决策日重跑，持仓和回测一致；第一期账本提交 |
| **M5 报告和打磨** | HTML 报告、CLI 文档、示例策略 | 一个新策略从写好文件到出报告不超过 10 分钟 |

M1–M2 是框架的地基，做完就能用它回测你接下来研究的任何因子；M4 等你选定策略时再上线，不急。

## 13. 扩展（2026-10-26 起）

| 项 | 内容 | 验收 |
|---|---|---|
| **实验登记** ✅ | `qf/runs.py`：每次回测和 `study()` 自动在 `registry/` 写一条（进 git）；同一策略类 + 源代码 + 参数 + 成交 + 成本 + 股票池 + 区间 = 一个版本；报告 Trials 一节给出试过的版本数、PSR、Deflated Sharpe | DSR 复现 Bailey & López de Prado (2014) 第 4 节的例子（0.9004）；重跑不增加版本数 |
| **冲击成本和容量** ✅ | `costs.Impact(aum=...)`：固定部分（半个价差 + 佣金，按市值分档）+ 平方根冲击 `k × 日波动 × √(成交额 / 日均成交额)`，日均成交额取过去 21 天成交额的中位数，全部按决策时已知；`sim/capacity.py` 在 10 万到 100 亿美元几档上重跑，给出超额减半和归零的规模；`run_backtest(..., capacity=True)` 写进报告。默认成本仍是 P5 的分档表（保证复现） | 手算的玩具市场：成本 = 0.02% + σ√(Q/ADV)；SUE 100 亿以上的超额约 7 亿美元减半、约 26 亿归零；投入资本回报率（换手低）到 100 亿还在 |
| **分析和 HTML 报告** ✅ | `analytics/exposures.py`（每个决策日的行业权重、6 个风格的加权 z 分数，减去基准 = 主动暴露）、`attribution.py`（Brinson-Fachler：行业配置 / 选股 / 交互，加一张从"归因的毛超额"到"实际净超额"的对账表）、`performance.rolling`（滚动 12 个月）、`performance.confidence`（3 个月一块的自助法，90% 区间）；`runs/<id>/report.html`：自带 SVG 图表（净值、回撤、滚动超额、风格暴露小图、行业主动权重热力图），离线可开、深浅色都有、每张图下有数据表。模拟盘看板等 M4 合并后再做 | 玩具数据上：Brinson 三项之和 = 主动收益；风格暴露手算一致。SUE 100 亿以上：归因毛超额 +0.54%/月，扣成本 0.03%、时点和漂移 0.01% 后 = 实际 +0.49% |
| **速度** ✅ | 月底快照在 `Data` 里按月缓存（每日调仓的策略一个月问 21 次同一张快照）、分档成本改成 numpy；`sim/fast.py`：`simulate_fast` 用稠密数组记账，和 `simulate` 逐日净值差 < 1e-12，`run_backtest(engine="fast")`；`simulate_weights(权重表)` 不经过 Strategy，权重可以整块算好再交易 | 每日调仓、全部 eligible 股票（约 3,800 只）、2016–2025：原来 12.5 秒 → 7.0 秒（参考引擎）/ 6.7 秒（fast）/ 整块权重 1.4 + 3.5 秒；剩下的时间一半是策略自己的打分 |
| **机器学习打分** ✅ | `strategy/model.py` 的 `ModelScore`：每个决策日自动建训练集——每个过去月底的特征用那个月底的 Context 算（缓存），标签用策略自己看得到的日收益复合，只用"m + h + embargo ≤ 最后一个已收盘的月"的样本（和 `walk_forward` 同一条规则），可选滚动窗口、每 N 期重训；默认是 P9 的设定（18 个因子行业内排序、标签行业内排序、Ridge、至少 24 个月），覆盖 `make_model()` 就能换 LightGBM 等。示例 `strategies/ridge_factors.py` | 复现 P9.2 的 Ridge：IC +0.0965（P9 +0.0970）、t 5.9（5.9）；打乱未来数据后决策不变；h=3、embargo=1 时最后一个训练月 = M − 4 |
| **多空 / 市场中性** ✅ | `sim/financing.py`：每个交易日按持仓计融券费（按市值分档，100 亿以上 0.3%/年 … 微盘 5%/年）、负现金付融资利差；Reg T 保证金：目标总敞口超过 2 倍权益就按比例缩小，维持保证金（多 25% / 空 30%）不够时强制减仓并标记 `margin_call`；`rf=True` 时现金和借款按 French 的 RF 计息（默认关，只看超额收益，只做多的结果不变）。`strategy/optimize.py`：线性规划（HiGHS）最大化 α − 交易成本，约束净敞口、总敞口、单只上限、行业中性、beta 中性、换手上限（不可行时自动放宽并警告）；`construct.long_short`；示例 `strategies/sue_market_neutral.py` | 玩具数据手算融券费；保证金超限缩放、暴跌触发追保；两个引擎多空结果一致；优化器的每条约束都在 1e-9 内成立。SUE 100 亿以上市场中性：+8.0%/年、波动 7.1%、对市场 beta 0.04（t 0.5），换手 361%（简单五分组多空 716%），融券费 0.33%/年 |
