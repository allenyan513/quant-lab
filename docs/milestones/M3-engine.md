# M3 引擎

| | |
|---|---|
| 版本 | v0.1 草稿 |
| 一句话 | 让策略文件照 QC 的写法写：`QCAlgorithm`、股票池、定时、`history`、基本面对象、回测循环，以及 `QuantBook` |
| 前置 | M0 |
| 开发时不依赖 | M1、M2、M4–M6。数据用假数据（自带 `features` 表）；模型用测试里的假模型 |
| 拥有 | `AlgorithmImports.py`、`quantlab/engine/`、`strategies/`、`tests/m3_engine/` |
| 提供的契约 | K11（`run_algorithm`）；写 K12 的 `run.json`、`log.txt`、`charts/` |
| 规模 | 约 3,000 行代码加测试 |
| 必读 | [CONTRACTS.md](CONTRACTS.md) K4、K7、K8（只看输出格式）、K11、K12、K16；[PRD.md](../PRD.md) 第 6 节；[ARCHITECTURE.md](../ARCHITECTURE.md) 第 6 节 |
| 参考的旧代码 | `legends/qc-lab/quantconnect/04_stock_grades/main.py`、`model_v1.py`、`model_v2.py`、`model_v3.py`（要让它们跑起来）；`legends/Lean/Algorithm.Python/`（QC 官方的 Python 示例，看接口的用法）；`legends/Lean/Common/`（需要确认某个接口的确切行为时查） |

## 1. 范围

不分 A、B：恢复线上不需要引擎，整个 M3 可以和其他里程碑同时做。

### 做

- 第一层接口（PRD 6.2 节）：不下单的算法。
- 回测循环；单日运行（每日生产用）。
- 基本面对象和字段对照表。
- `object_store`、日志、统计、图表、运行目录。
- `QuantBook`。
- 两个策略：
  - `strategies/legacy_stock_grades/`：旧的 `04_stock_grades` 搬过来，尽量不改。**这是兼容层的验收。**
  - `strategies/grades_long/`：用新平台的写法（因子表加模型）写的长期评级算法。**这是以后每日生产跑的。**
- 命令：`ql backtest`、`ql live`。

### 不做

- 第二层（下单、组合、手续费、指标、算法框架）和第三层。调到了抛 `NotSupported`，并在 `quantlab/engine/unsupported.py` 里集中登记这些名字和所属的层。
- 评估（尺子）。引擎只负责把每个评级日的评级存下来，算主指标是 M2 的 `evaluate_run`。
- 在云上跑（M5）。引擎是一个可以被调用的函数。

## 2. 模块

```
AlgorithmImports.py           from quantlab.engine.exports import *
quantlab/engine/
├── api.py                    run_algorithm（契约 K11）
├── exports.py                AlgorithmImports 导出的全部名字
├── algorithm.py              QCAlgorithm
├── loop.py                   Engine：一天一天往前走
├── clock.py                  一天之内的时刻表
├── symbol.py                 Symbol、SecurityIdentifier、SecurityType、Market、Resolution 等枚举
├── securities.py             Security、SecurityManager（self.securities）
├── universe.py               add_universe、UniverseSettings、股票池的变更
├── fundamental.py            Fundamental（属性树）、字段对照表的加载
├── fields.csv                QC 字段名 → 来源
├── schedule.py               ScheduleManager、DateRules、TimeRules
├── history.py                history() 的各种调用方式 → 表
├── slice.py                  Slice、TradeBar
├── objectstore.py            ObjectStore
├── results.py                日志、统计、图表、run.json
├── notify.py                 notify.web 等：只记日志
├── unsupported.py            第二、三层接口的名单和报错
├── quantbook.py              QuantBook
└── cli.py                    ql backtest、ql live
strategies/
├── legacy_stock_grades/      main.py、grades.py、model_v1.py、model_v2.py、model_v3.py
└── grades_long/              main.py
```

## 3. 时间模型

### 3.1 一天之内的顺序

每个交易日 D，引擎依次执行（美东时间）：

| 序 | 时刻 | 事件 | 时钟 `self.time` | 数据可见到 |
|---|---|---|---|---|
| 1 | 00:00 | 股票池选择（如果今天该选） | D 00:00 | D−1 收盘 |
| 2 | 00:00 | `on_securities_changed`（有变化时） | D 00:00 | D−1 收盘 |
| 3 | 开盘前的定时事件，按时刻排序 | 登记的函数 | 事件的时刻 | D−1 收盘 |
| 4 | 09:30–16:00 之间的定时事件 | 登记的函数 | 事件的时刻 | D−1 收盘（日线没收盘，看不到当天） |
| 5 | 16:00（半日市 13:00） | `on_data(slice)`，带 D 的日线 | D 16:00 | D 收盘 |
| 6 | 收盘后的定时事件 | 登记的函数 | 事件的时刻 | D 收盘 |
| 7 | 一天结束 | `on_end_of_day(symbol)`（定义了才调） | D 23:59 | D 收盘 |

回测结束时调 `on_end_of_algorithm`。

和 QC 的对应：QC 的日线在收盘时刻交给算法；选股池默认在午夜，用前一天的数据。这张表照这个来。

### 3.2 时钟和数据入口

```python
class Engine:
    def __init__(self, algorithm, store, start, end, live_mode, results, objects_dir):
        self.algo = algorithm
        self.portal = DataPortal(store, as_of=start)          # 之后每个事件前调 at() 换时刻
        self.sessions = sessions_between(start, end)          # 契约 K5；包含未来的日期，每日生产的 D 可能还没到

    def run(self):
        algo = self.algo
        algo._bind(self)                                      # 把 schedule、object_store、securities 等挂上去
        self._set_time(datetime.combine(self.sessions[0], time(0, 0), NY))
        algo.initialize()
        for day in self.sessions:
            for at, kind, call in self._timeline(day):        # 3.1 节的顺序
                self._set_time(at)
                try:
                    call()
                except NotSupported:
                    raise
                except Exception as e:
                    self.results.error(f"{kind} 抛出异常：{e!r}")
                    raise AlgorithmError(kind, at) from e
        self._set_time(datetime.combine(self.sessions[-1], time(23, 59), NY))
        algo.on_end_of_algorithm()

    def _set_time(self, at):
        self.now = at
        self.portal = self.portal.at(at)                      # 时点规则在这里生效：算法拿到的一切都来自这个 portal
```

- 算法对象拿不到 `Store`，只能通过引擎提供的接口取数据，这些接口内部都用 `self.portal`。
- **每日生产（单日运行）**：`start == end == D`，D 是下一个交易日。数据里还没有 D 这一天，所以第 5 步（`on_data`）没有日线可给。规则：`live_mode` 下，如果数据的最后一天早于 D，跳过第 5–7 步，并在日志里写一行说明。评级算法的工作都在第 1–3 步，不受影响。
- `set_start_date` / `set_end_date`：`run_algorithm` 传进来的 `start`、`end` 优先；算法里写的日期只在没传时用。`initialize` 里调它们时如果和传入的不同，记一行日志。

## 4. `QCAlgorithm`

```python
class QCAlgorithm:
    """策略的基类。属性和方法的名字、参数和 QC 的 Python 接口一致（snake_case）。"""

    # —— 生命周期：子类覆盖 ——
    def initialize(self): ...
    def on_data(self, slice): ...
    def on_securities_changed(self, changes): ...
    def on_end_of_day(self, symbol=None): ...
    def on_end_of_algorithm(self): ...

    # —— 引擎挂上来的 ——
    time: datetime                    # 当前时刻（美东，不带时区，和 QC 一样）
    utc_time: datetime
    live_mode: bool
    securities: SecurityManager       # self.securities[symbol].price
    schedule: ScheduleManager
    date_rules: DateRules
    time_rules: TimeRules
    universe_settings: UniverseSettings
    object_store: ObjectStore
    notify: Notify
    start_date: datetime
    end_date: datetime

    # —— 设置 ——
    def set_start_date(self, *args): ...            # (年, 月, 日) 或 (datetime)
    def set_end_date(self, *args): ...
    def set_cash(self, *args): ...                  # 记下来，第一层用不到
    def set_benchmark(self, symbol): ...            # 记下来
    def set_time_zone(self, tz): ...                # 只接受 America/New_York，别的抛 NotSupported
    def get_parameter(self, name, default=None): ...        # 返回字符串；没有且没给默认值返回 None

    # —— 证券和股票池 ——
    def add_equity(self, ticker, resolution=Resolution.DAILY, **kwargs) -> Security: ...
    def add_universe(self, *args) -> Universe: ...          # (选择函数) 或 (fundamental 的选择函数)
    def fundamentals(self, symbols) -> list[Fundamental | None]: ...
    def symbol(self, ticker) -> Symbol: ...

    # —— 数据 ——
    def history(self, *args, **kwargs) -> pd.DataFrame: ... # 第 6 节

    # —— 输出 ——
    def log(self, message): ...
    def debug(self, message): ...
    def error(self, message): ...
    def set_runtime_statistic(self, name, value): ...
    def plot(self, chart, series, value): ...

    # —— 平台自己的扩展（QC 没有；名字不和 QC 的冲突）——
    def features(self, symbols=None, names=None) -> pd.DataFrame: ...
        # 当前时刻可见的最新一个评级日的因子表，行索引是 Symbol。symbols=None 取整个股票池
    def model(self, version): ...                           # quantlab.models.get(version)

    # —— 第二、三层：一律报错 ——
    def __getattr__(self, name):
        tier = unsupported.TIER.get(name)
        if tier:
            raise NotSupported(name, tier)
        raise AttributeError(name)
```

`unsupported.py` 里登记的名字（部分）：`set_holdings`、`market_order`、`limit_order`、`liquidate`、`portfolio`、`transactions`、`set_warm_up`、`sma`、`rsi`、`ema`、`add_alpha`、`set_portfolio_construction`、`set_execution`、`add_risk_management`、`emit_insights`、`set_brokerage_model`（第二层）；`add_option`、`add_future`、`add_forex`、`add_crypto`、`add_cfd`（第三层）。`Resolution.MINUTE` 等日线以下的频率传给 `add_equity` 或 `history` 也抛 `NotSupported`。

## 5. 标识

```python
class Symbol:
    """和 QC 一样：.value 是当前的代码，.id 是不随代码变的标识。可以当字典的键，可以比较，str() 是代码。"""
    value: str                 # 对外的写法（BRK.B）
    id: SecurityIdentifier     # 内部是 sid
    security_type: SecurityType

    @staticmethod
    def create(ticker, security_type=SecurityType.EQUITY, market=Market.USA) -> "Symbol": ...
        # 按"当前时刻"的代码表找 sid。引擎运行时由当前的 portal 解析；找不到给一个 sid 为空的 Symbol
        #（旧算法的回退路径会这样用，之后 fundamentals() 对它返回 None）

class SecurityIdentifier:
    sid: int | None
    def __str__(self): ...     # "QL<sid>"，例如 "QL1024"
```

- `Symbol` 的相等和哈希只看 `sid`。改过代码的证券在回测前后是同一个 `Symbol`，`.value` 随时间变。
- 旧算法里用 `f.symbol.value` 当代码、`f.symbol.id` 当键，这两个都要有。
- QC 的代码写法是 `BRK.B`，和我们对外的写法一致，所以 `Symbol.value` 用 `symbol_pub`。

## 6. `history`

支持旧算法和常见写法用到的几种调用方式：

```python
self.history(symbols, 60, Resolution.DAILY)                 # 最近 60 根
self.history(symbol, 60)                                    # 单只；频率默认日线
self.history(symbols, start, end, Resolution.DAILY)         # 起止时间
self.history(symbols, timedelta(days=90), Resolution.DAILY) # 时间跨度
self.history([symbol], 60, Resolution.DAILY, data_normalization_mode=DataNormalizationMode.RAW)
```

返回：

- pandas 表，行索引两层 `(symbol, time)`，列 `open`、`high`、`low`、`close`、`volume`。
- `time` 是这根日线的**结束时刻**（收盘那天的 16:00），和 QC 一样。旧算法里有按日期取最后一行的写法，要对得上。
- 行索引里的 `symbol`：QC 返回的是 `Symbol` 对象，打印出来是标识符的字符串。这里也放 `Symbol` 对象。
- 默认是全复权价（QC 的默认）。`DataNormalizationMode.RAW` 给原始价，`SPLIT_ADJUSTED` 只调拆股，`TOTAL_RETURN` 等同全复权。`SCALED_RAW` 抛 `NotSupported`。
- 没有数据返回空表，不抛异常（QC 的行为）。
- "最近 N 根"指每只证券各自最近 N 个有成交的交易日，和 QC 一致。

实现：`self.portal.prices(sids, fields, bars=N, adjust=...)` 再换行索引。**不要自己缓存跨天的价格矩阵去绕过 portal**；要快，去优化 `DataPortal` 里的缓存（那是 M0 的模块，按契约变更流程提）。

## 7. 股票池和基本面对象

### 7.1 选择

```python
self.add_universe(self.select)                    # select(fundamental: list[Fundamental]) -> list[Symbol]
self.universe_settings.resolution = Resolution.DAILY
self.universe_settings.schedule.on(self.date_rules.month_start())      # 改成每月选一次
```

- 默认每个交易日的 00:00 调一次。
- 传给选择函数的是**当时全部有价格的证券**的基本面对象（不只是普通股：旧算法自己筛 `security_type`）。
- 返回的列表决定 `self.securities` 里有哪些证券和 `on_data` 的 `slice` 里有哪些日线。返回 `Universe.UNCHANGED` 表示不变。
- 旧算法的 `_take_qc` 返回空列表（它不订阅任何证券，自己存下 `Symbol`）。这种用法要支持：返回空列表就是一个都不订阅。
- 变化通过 `on_securities_changed(changes)` 通知，`changes.added_securities`、`changes.removed_securities`。

### 7.2 基本面对象

一个 `Fundamental` 是"某只证券在当前时刻的一行数据"的薄包装。属性是惰性的：访问到才算。

```python
class Fundamental:
    def __init__(self, row: "_Row", fields: "FieldMap"): ...
    symbol: Symbol
    # 顶层属性和多层属性都通过 fields.csv 解析：
    #   f.market_cap                                                      -> 一个数
    #   f.financial_statements.income_statement.net_income.twelve_months  -> 一个数
    #   f.security_reference.is_primary_share                             -> 布尔
    def __getattr__(self, name):
        node = self._fields.child((), name)                # 属性树的下一层
        if node is None:
            raise FieldNotMapped(name)                     # 明确报错：对照表里没有这个字段
        return node.resolve(self._row) if node.is_leaf else _Node(self, (name,))
```

底下的 `_Row` 来自一张"当前时刻的横截面"表，引擎在每个需要它的时刻算一次并缓存（同一个时刻多次调用共用）：

```python
def cross_section(portal: DataPortal) -> pd.DataFrame:
    """行索引 sid。列：证券属性、最后一天的原始价和成交额、市值、最近四个季度各科目之和（<科目>_ttm）、
       最近一期各科目（<科目>_q0）、最近一期的接收日期和报告期末。全部来自 portal，所以时点正确。"""
```

### 7.3 字段对照表

`quantlab/engine/fields.csv`。一行一个 QC 字段。

```csv
path,kind,source,note
symbol,special,symbol,
price,number,price,最后一个交易日的原始收盘价
dollar_volume,number,dollar_volume,最后一个交易日的收盘价 × 成交量
market_cap,number,market_cap,
has_fundamental_data,bool,has_statements,有至少一期可见的财报
security_reference.security_type,special,security_type,common -> ST00000001（QC 的普通股代码），其余给别的代码
security_reference.is_depositary_receipt,bool,is_adr,
security_reference.is_primary_share,bool,is_primary_share,同一家公司里最后一天成交额最大的那只为真
company_reference.company_id,string,company_id,
company_reference.primary_exchange_id,string,exchange,
financial_statements.file_date,date,accepted_date,最近一期季报的接收日期（QC 是 10-Q/10-K 的申报日）
financial_statements.period_ending_date,date,period_end_q0,
financial_statements.income_statement.operating_income.twelve_months,number,operating_income_ttm,
financial_statements.income_statement.operating_income.three_months,number,operating_income_q0,
financial_statements.income_statement.net_income.twelve_months,number,net_income_ttm,
financial_statements.income_statement.net_income.three_months,number,net_income_q0,
financial_statements.income_statement.total_revenue.twelve_months,number,revenue_ttm,
financial_statements.income_statement.gross_profit.twelve_months,number,gross_profit_ttm,
financial_statements.balance_sheet.invested_capital.value,number,invested_capital_q0,total_debt + total_equity；Morningstar 的口径含融资租赁
financial_statements.balance_sheet.total_assets.value,number,total_assets_q0,
financial_statements.balance_sheet.total_equity.value,number,total_equity_q0,
financial_statements.balance_sheet.total_debt.value,number,total_debt_q0,
valuation_ratios.earning_yield,number,earning_yield,net_income_ttm ÷ market_cap
operation_ratios.roic.one_year,number,roic,operating_income_ttm ÷ invested_capital_q0
earning_reports.basic_eps.three_months,number,eps_q0,
asset_classification.morningstar_sector_code,special,sector_code,按行业名映射到 Morningstar 的行业代码；没有历史
```

- 第一版只放旧算法和九个旧因子用得到的字段，约 40 行。加字段就是加一行，`source` 指向 `cross_section` 的一列或一个登记过的小函数。
- **测试守着这张表**：每一行的 `source` 都能解析；`legacy_stock_grades` 里出现的每个 `f.…` 路径都在表里（用正则从源码里抽出来对）。
- `.three_months` / `.twelve_months` / `.value` 这些后缀照 QC 的习惯：流量项有 `three_months` 和 `twelve_months`，存量项用 `.value`。
- QC 里缺值是 `nan` 或 0，旧模型代码用 `_num()` 处理。我们缺值一律给 `float("nan")`。

## 8. 定时

```python
self.schedule.on(self.date_rules.every_day(self.spy),
                 self.time_rules.before_market_open(self.spy, 30),
                 self.grade)
```

| 日期规则 | 含义 |
|---|---|
| `every_day(symbol=None)` | 每个交易日 |
| `every(DayOfWeek.MONDAY, …)` | 每周的某几天（是交易日的） |
| `week_start(symbol=None, days_offset=0)`、`week_end(...)` | 每周第一个 / 最后一个交易日，可偏移 |
| `month_start(symbol=None, days_offset=0)`、`month_end(...)` | 每月第一个 / 最后一个交易日，可偏移 |
| `on(年, 月, 日)` | 指定日期 |

| 时间规则 | 含义 |
|---|---|
| `at(时, 分)` | 指定时刻 |
| `before_market_open(symbol, 分钟=0)`、`after_market_open(symbol, 分钟=0)` | 相对 09:30 |
| `before_market_close(symbol, 分钟=0)`、`after_market_close(symbol, 分钟=0)` | 相对 16:00（半日市 13:00） |
| `midnight` | 00:00 |
| `every(timedelta)` | 一天之内每隔一段时间。旧算法用它每分钟检查一个测试用的键；回测里间隔小于 30 分钟的按 30 分钟算，并在日志里说明一次 |

`symbol` 参数只用来确定"哪个市场的交易日"，我们只有美股，所以接受并忽略。

## 9. 输出

### 9.1 `object_store`

```python
self.object_store.save(key, text_or_bytes) -> bool
self.object_store.read(key) -> str
self.object_store.read_bytes(key) -> bytes
self.object_store.contains_key(key) -> bool
self.object_store.delete(key) -> bool
self.object_store.get_file_path(key) -> str
self.object_store.keys -> list[str]
```

- 文件放在 `objects_dir/<key>`。键里的 `/` 就是子目录。
- 回测里写的东西**放在这次运行自己的目录**（`run_dir/objects/`），读的时候先找运行目录、再找项目的公共目录。这样回测不会弄脏每日生产用的键，也不会互相干扰。`live_mode` 下直接读写项目的公共目录。
- 没有容量限制。

### 9.2 日志、统计、图表

`results.py` 负责写契约 K12 的目录：

- `log.txt`：`log` / `debug` / `error` 各一行，前面是算法时钟的时刻和级别。
- `run.json`：开始时写 `status: "running"`，结束时写 `completed` 或 `failed`、统计、用时。
- `charts/<图名>.json`：`plot(chart, series, value)` 攒起来，结束时写出。
- 引擎自己加的统计：评级日数量、用时、内存峰值。

### 9.3 评级怎么交出去

约定（旧算法已经这么做）：算法把一天的评级内容存进 `object_store`：

- 每日生产：`stock_grades/daily/<as_of>.json`
- 回测：`stock_grades/backtest/<as_of>.json`

引擎结束时，如果运行目录的 `objects/stock_grades/backtest/` 下有文件，把它们复制到 `run_dir/grades/<日期>.json`（契约 K12），供 M2 的评估器用。这一步是引擎对"评级类算法"的唯一特殊照顾。

## 10. 两个策略

### 10.1 `strategies/legacy_stock_grades/`：兼容层的验收

从 `legends/qc-lab/quantconnect/04_stock_grades/` 复制 `main.py`、`grades.py`、`model_v1.py`、`model_v2.py`、`model_v3.py`。

- `grades.py`：一个字不改。
- 模型文件：不改。`model_v3.py` 要读数据仓库的 `profit_stability`，它通过旧的 `store.py` 读；这里提供一个同名的 `store.py`，里面的 `read` 转到 `self.features()`。
- `main.py`：只改和 QC 平台本身有关的部分，目标是改动不超过 20% 的行。预计要改的：
  - 回测里只在最后一天存结果 → 每个评级日都存（供评估）。
  - 内存规避的写法（分块重新取基本面对象）可以留着，它在新平台上只是多绕一圈。
  - `notify.web`：留着，新平台上只记日志。
  - 回测结束时自己算各档收益的那段：删掉（评估器做）。
- 改了什么，在文件头用一个表逐条列出。

**验收**：`ql backtest legacy_stock_grades --param model=2 --start … --end …` 在假数据上跑通；I3 时在真实数据上，它的 `v2` 评级和 `grades_long` 的 `v4` 评级对账（同一天：覆盖 ≥ 99%，同档 ≥ 99%）。两者定义相同、数据相同，对不上就说明字段对照表或时点处理有错。

### 10.2 `strategies/grades_long/`：以后每日生产跑的

```python
from AlgorithmImports import *
from quantlab.contracts import grades as contract      # 输出格式（和网站的约定）


class GradesLong(QCAlgorithm):
    """长期评级。每个评级日开盘前，用因子表和模型给股票池打分，分档，存下结果。不下单。
       参数：model（默认 v5，主模型，决定 D1）；grid（M = 每月第一个交易日，回测用；D = 每天，每日生产用）；role。"""

    def initialize(self):
        self.set_start_date(2008, 1, 1)
        self.set_cash(1_000_000)
        self._model = self.model(self.get_parameter("model", "v5"))
        self._role = self.get_parameter("role") or None
        grid = self.get_parameter("grid", "D" if self.live_mode else "M")
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        days = self.date_rules.every_day(spy) if grid == "D" else self.date_rules.month_start(spy)
        self.schedule.on(days, self.time_rules.at(9, 0), self.grade)

    def grade(self):
        as_of = self.time.date()
        x = self.features(names=self._model.FEATURES)                  # 行索引 Symbol；只有股票池里的
        if x.empty:
            self.error(f"{as_of}：因子表里没有这一天")
            return
        scores, reasons = self._model.score(x.set_axis([s.id.sid for s in x.index]))
        tickers = {s.id.sid: s.value for s in x.index}
        graded = contract.assign(scores.rename(tickers), schema=self._model.SCHEMA)
        body = contract.payload(as_of, x["known_date"].iloc[0], self._model.VERSION, self._model.UNIVERSE,
                                list(tickers.values()), graded, {tickers[k]: v for k, v in reasons.items()},
                                schema=self._model.SCHEMA, role=self._role)
        where = "daily" if self.live_mode else "backtest"
        self.object_store.save(f"stock_grades/{where}/{as_of}.json", json.dumps(body, separators=(",", ":")))
        self.set_runtime_statistic("最近评级日", str(as_of))
        self.plot("评级数量", "已评级", sum(body["counts"][g] for g in "SABCD"))
```

- 它和 M4 的 `grade_day`（因子表 → 模型 → 分档 → 内容）做的是同一件事，只是套在算法的外壳里。I3 的对账就是比这两者。
- `self.model(version)` 内部是 `quantlab.models.get(version)`（M2）。M3 开发时 M2 还没有，测试里往 `sys.modules` 注入一个假的 `quantlab.models`（里面有一个用 `roic` 排序的假模型 `t1`），所以 `grades_long` 的测试不依赖 M2。
- `self.features()` 在回测里读的是数据里已经建好的 `features` 表（M2 的 `ql features build --grid M`）。表里没有那一天就是空，算法报错并跳过。**引擎不在回测中途现算因子**：因子表是数据的一部分，先建好再回测。

## 11. `QuantBook`

`quantlab/engine/quantbook.py`。研究环境里的 QC 写法。

```python
from AlgorithmImports import *
qb = QuantBook()                                 # 默认打开 Settings.data_root 的当前版本，全部可见
spy = qb.add_equity("SPY").symbol
qb.history(spy, 252, Resolution.DAILY)           # 和算法里同一个实现
qb.history([spy], datetime(2020, 1, 1), datetime(2021, 1, 1))
qb.fundamentals([spy])
qb.set_start_date(2021, 6, 30)                   # 把"现在"拨到这一天收盘：之后的 history 只到这一天
qb.portal                                        # 扩展：底下的 DataPortal
qb.store                                         # 扩展：底下的 Store
```

- `QuantBook` 继承 `QCAlgorithm`，没有引擎循环，时钟默认在数据最后一天收盘之后。
- `qb.universe_history(universe, start, end)`：对每个交易日跑一次选择函数，返回 QC 那样的结果。只支持基本面股票池。
- 研究里更常用的是 M2 的 `read` 和 `load_panel`（直接读表，快）。`QuantBook` 的意义是让熟悉 QC 的写法能直接用，以及调试策略文件。

## 12. `run_algorithm` 和命令

```python
def run_algorithm(project, *, store, start, end, params=None, live_mode=False,
                  run_dir=None, objects_dir=None, run_id=None) -> RunResult:
    project_dir = _resolve(project)                           # 文件夹，或 strategies/ 下的名字
    run_id = run_id or new_run_id()
    run_dir = run_dir or store.root / "runs" / run_id
    params = {**_config_params(project_dir), **(params or {})}        # config.json 里的 parameters，命令行的优先
    results = Results(run_dir, kind="live" if live_mode else "backtest", name=project_dir.name, params=params,
                      start=start, end=end, data_version=store.version)
    cls = _load_algorithm_class(project_dir)                  # 把策略文件夹放到 sys.path 最前面，导入 main，找 QCAlgorithm 的子类
    try:
        Engine(cls(), store, start, end, live_mode, results, objects_dir or ...).run()
        return results.finish("completed")
    except NotSupported:
        raise                                                 # 这是写策略的人要改的，不吞
    except Exception as e:
        return results.finish("failed", error=repr(e))
    finally:
        _unload(project_dir)                                  # 把策略的模块从 sys.modules 里清掉，下一次运行重新加载
```

- 加载策略时把它的文件夹放到 `sys.path` 最前面，所以同一个文件夹里的 `import grades` 能用（QC 的规则）。运行结束清掉，避免两个策略的同名模块互相污染。
- 同一个进程里连续跑两个不同的策略，互不影响（有测试）。

命令：

```
ql backtest <策略> --start 2008-01-01 --end 2026-11-01 [--param k=v …] [--evaluate 12]
ql live <策略> --date 2026-11-19 [--param k=v …]          单日运行，不发布，结果在运行目录里
```

`--evaluate` 在跑完后调 M2 的 `evaluate_run`（能导入就调，导入不了提示"评估需要 M2"）。这是 M3 里唯一一处碰别的里程碑的代码，而且是可选的。

## 13. 性能

目标（PRD 8.1 节）：`grades_long` 2008 年至今的月度回测 10 分钟内。

- 约 230 个评级日 × 每天几次 `portal.at()` 和一次 `features()`：瓶颈在 `features()` 读表。优化：`features` 表按年分区，`DataPortal` 一次读一年并缓存。
- `legacy_stock_grades` 每个评级日要对 6,000 只证券建基本面对象并逐个访问属性，慢得多（每个评级日几秒）。可以接受：它是验收用的，不是生产路径。`cross_section` 一个时刻只算一次；`Fundamental` 的属性访问是字典查找。
- 每个交易日都有时间线要走（即使这天没有事件）。没有事件的日子直接跳过 `portal.at()`。

## 14. 测试

全部在 `tests/m3_engine/`，用假数据。

- **时间线**：一个把每次回调的（时刻、名字、`history` 最后一行的日期）记下来的算法，断言顺序和 3.1 节的表一致；09:00 的事件里看不到当天的价格；`on_data` 里看得到。
- **截断测试**：同一个算法，用完整数据跑到某一天，和用截到那一天的数据跑，存下的全部产物逐字节相同。
- **定时**：每种日期规则和时间规则各一个测试；`month_start` 遇到假日；半日市的 `before_market_close`。
- **`history`**：四种调用方式；返回的行索引和列；`SPLIT_4_FOR_1` 在默认模式下连续、在 `RAW` 下有跳变；空结果是空表；时刻拨到拆股前，拆股前的价格不变。
- **股票池**：选择函数返回的集合决定 `securities` 和 `slice`；`on_securities_changed` 的增减；返回空列表；`RENAMED` 在改代码前后是同一个 `Symbol`，`.value` 不同；`DELISTED` 退市后不再出现在基本面对象里。
- **基本面对象**：`fields.csv` 每一行可解析；手算两家公司的 `twelve_months`；`RESTATED` 在重述前后的值；访问没登记的字段抛 `FieldNotMapped`，报错里有字段的完整路径；`CLASS_A` 的 `is_primary_share` 为假。
- **`object_store`**：回测写的不落到公共目录；读的时候运行目录优先；`live_mode` 读写公共目录。
- **不支持的接口**：`set_holdings`、`add_option`、`Resolution.MINUTE` 各抛 `NotSupported`，报错里有名字和层。
- **隔离**：同一进程连跑两个有同名模块（都叫 `model.py`）的策略，各用各的。
- **`legacy_stock_grades`**：在假数据上用 `model=1`、`2`、`3` 各跑一个月度回测，每个评级日都存了结果，格式通过 `contract` 的校验。
- **`grades_long`**：在假数据上跑月度回测和一次单日运行（`live_mode`）；单日运行的结果和回测里同一天的结果，除 `generated_at` 外相同。
- **`QuantBook`**：`history` 和算法里结果相同；`set_start_date` 之后看不到之后的数据。

## 15. 验收

- [ ] 第一层接口（PRD 6.2 节的清单加旧算法实际用到的）全部实现，各有测试。
- [ ] 截断测试通过。
- [ ] `legacy_stock_grades` 在假数据上跑通三个模型；`main.py` 的改动在文件头逐条列出，改动行数不超过 20%；`grades.py` 和三个模型文件与旧文件逐字节相同（有测试对比，`legends/` 不在时跳过）。
- [ ] `grades_long` 在假数据上跑通回测和单日运行。
- [ ] 调第二、三层接口得到明确的中文报错。
- [ ] `run_algorithm` 写出的目录符合契约 K12。
- [ ] `ql backtest`、`ql live` 可用。
- [ ] 集成 I3 时：真实数据上 `grades_long` 2008 年至今的月度回测在 10 分钟内；`legacy_stock_grades`（v2）和 `grades_long`（v4）对账通过；`grades_long` 的单日运行和 M4 的 `grade_day` 对账通过。
