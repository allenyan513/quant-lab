# 契约：所有里程碑共同遵守的接口

| | |
|---|---|
| 版本 | v1.0。M0 已经把它落成代码（2026-11-18）。**和代码不一致时以代码为准**，并请指出来 |
| 日期 | 2026-11-18 |
| 地位 | 接口的说明书。并行开发时它是各里程碑共同的基础；**2026-11-20 起顺序开发**：改了接口就在同一个 PR 里改这里、在变更记录加一条（[README.md](README.md) 第 0 节） |
| 落地 | M0 把本文档写成代码（`quantlab/contracts/` 和 M0 拥有的模块），并提供符合本文档的假数据 |
| 约定 | 文中 `contract` 都指 `quantlab.contracts.grades`（和网站约定的输出格式） |

每条契约标了**谁实现**和**谁使用**。实现方保证行为符合这里的描述，使用方只依赖这里写出来的东西。

目录：K1 配置 · K2 表结构 · K3 存储 · K4 时点读取 · K5 日历 · K6 股票池和因子表 · K7 模型 · K8 评级的生成和发布 · K9 运行记录 · K10 数据更新和检查 · K11 引擎 · K12 运行产物 · K13 任务启动 · K14 数据库 · K15 命令行和服务的装配 · K16 错误类型 · K17 假数据

---

## K1 配置

**实现**：M0（`quantlab/core/settings.py`）。**使用**：所有。

环境变量只在这一个文件里读，别处不碰 `os.environ`。

```python
@dataclass(frozen=True)
class Settings:
    data_root: Path                  # QUANTLAB_DATA；默认 <仓库>/data。云上是挂载桶的路径
    data_bucket: str | None = None   # QUANTLAB_DATA_BUCKET；有值 = 数据目录是挂载的存储桶，写入走存储接口（M5）
    database_url: str | None         # QCLAB_DATABASE_URL（沿用线上服务已经配好的变量名）
    api_token: str | None            # QCLAB_API_TOKEN（同上）；没配 = 本地不校验
    fmp_api_key: str | None          # FMP_API_KEY
    fmp_rate: int = 120              # QUANTLAB_FMP_RATE，每分钟最多调用次数
    fmp_budget_gb: float = 10.0      # QUANTLAB_FMP_BUDGET_GB，30 天流量上限，超了就停
    code_version: str = "dev"        # QUANTLAB_CODE_VERSION；没配（或是镜像的默认值 dev）时云上取 K_REVISION（Cloud Run 的修订版本名），本地取 git
    execution: str | None = None     # CLOUD_RUN_EXECUTION（Cloud Run 自动设置）
    gcp_project: str | None = None   # QUANTLAB_GCP_PROJECT；没配 = 本地模式，任务用子进程跑
    gcp_region: str = "us-east1"
    console: str = "auto"            # QUANTLAB_CONSOLE；legacy = 即使有新界面也挂旧控制台（回退用）
    env_file: Path | None = None     # 这次配置读了哪个 .env 文件；没读就是空（2026-11-21 加）
    admin_email: str | None = None   # QUANTLAB_ADMIN_EMAIL；后台登录的邮箱（2026-11-22 加）
    admin_password: str | None = None  # QUANTLAB_ADMIN_PASSWORD；后台登录的密码

def load(environ=None) -> Settings: ...
def read_env_file(path: Path) -> dict[str, str]: ...
```

**`.env` 文件**（2026-11-21 加）：`load()` 不带参数时，先读一个 `.env` 文件垫底，再读真正的环境变量；两边都有的以环境变量为准（它不是空的话）。

- 读哪个文件由 `QUANTLAB_ENV_FILE` 定：没设 = `<仓库>/.env`（没有这个文件就不读）；设成空 = 不读；设成路径 = 读它，文件不在就报错。
- `load(字典)` 只用字典，从不读文件。
- **测试一律不读**：`tests/conftest.py` 在最上面把 `QUANTLAB_ENV_FILE` 设成空。本机的 `.env` 可能指着线上库，测试不能碰到它。
- 云上没有这个文件（镜像是白名单，`.env` 不在里面），全靠服务的环境变量。
- 文件的写法：每行 `名字=值`；空行和 `#` 开头的行跳过；行首的 `export ` 去掉；值两边成对的引号去掉；不做变量替换。变量的清单和说明在仓库根目录的 `.env.example`。

时区：凡是说"评级日""截止时间"，都是美东（`America/New_York`）的日期和时间。常量 `NY = ZoneInfo("America/New_York")` 在 `quantlab/core/__init__.py`。

---

## K2 表结构

**实现**：M0 定义（`quantlab/contracts/schemas.py`）；M1 写入 core 层；M2 写入 features 层。**使用**：所有。

### 通用规则

- 每张表有一个 `TableSpec`：名字、所在层、主键、列和类型、分区方式、算法是否可见。写表时校验，不符合就报错。
- `sid`：`int32`，平台发的证券编号，永不重用。
- `known_date`：`date`，一定是交易日，含义是"这一行在这个交易日收盘后可知"。除 `calendar` 外每张表都有。
- 日期列都是 `date`（不带时间）。金额和价格是 `float64`。缺失用空值，不用 0 或 -1。
- **DataFrame 里的约定**：写入时日期列接受 `datetime.date`、`datetime64` 和 ISO 写法的字符串（`2024-01-02`）；读出来一律是 `datetime64[ns]`（零点）。函数的日期参数用 `datetime.date`。整数列没有空值时读出来是 `int32`，有空值时是 pandas 的可空整数 `Int32`。字符串列的空值是 `None`。
- 列只能加，不能删、不能改名、不能改含义。

```python
@dataclass(frozen=True)
class TableSpec:
    name: str
    layer: Literal["core", "features"]
    key: tuple[str, ...]
    columns: dict[str, str]          # 列名 -> pyarrow 类型名
    date_col: str | None = None      # 这张表的"日期"是哪一列：用来记日期范围，也用来分区
    by_year: bool = False            # True = 按 date_col 的年份分区；False = 整表一个分区
    open_columns: bool = False       # True = 允许出现 columns 以外的 float64 列（features 的因子列）
    visible: bool = True             # False = 只给评估和模拟用，算法和因子读不到

TABLES: dict[str, TableSpec]
```

### core 层

| 表 | 主键 | 列 | 说明 |
|---|---|---|---|
| `securities` | `sid` | `company_id` str、`name` str、`exchange` str、`security_type` str、`is_adr` bool、`share_class` str?、`cik` str?、`first_date` date、`last_date` date?、`known_date` | `security_type` 取值：`common`、`etf`、`preferred`、`fund`、`other`。`company_id` 有 CIK 就是 CIK，没有就是 `"S<sid>"`。`last_date` 为空 = 还在交易 |
| `symbols` | `sid`, `start_date` | `end_date` date?、`symbol_fmp` str、`symbol_pub` str、`known_date` | 一只证券每个时期的代码。`symbol_fmp` 是 FMP 的写法（`BRK-B`），`symbol_pub` 是对外的写法（`BRK.B`）。`end_date` 为空 = 现在在用 |
| `sectors` | `sid`, `date` | `sector` str?、`industry` str?、`known_date` | 只在值变化时写一行（第一行是首次看到的值） |
| `calendar` | `date` | `is_half_day` bool | 已经发生的交易日 |
| `prices_daily` | `sid`, `date` | `open`、`high`、`low`、`close`、`volume`、`known_date` | **原始价**，不复权。按 `date` 的年份分区。ETF 和基准（SPY 等）也在这张表里，有自己的 `sid` |
| `splits` | `sid`, `date` | `ratio` float、`known_date` | `ratio` = 拆股后股数 ÷ 拆股前股数（1 拆 4 是 4.0，10 合 1 是 0.1）。`date` 是生效日 |
| `dividends` | `sid`, `ex_date` | `amount` float、`known_date` | 每股现金分红，除息日 |
| `delistings` | `sid` | `last_date` date、`kind` str、`known_date` | `kind`：`acquired`、`delisted`、`unknown`。`visible=False` |
| `market_cap` | `sid`, `date` | `market_cap` float、`shares` float?、`known_date` | 按年分区 |
| `fx_daily` | `currency`, `date` | `usd_per_unit` float、`known_date` | 汇率：1 单位这种货币值多少美元（`currency` 是 ISO 代码，如 `CAD`）。只存纽交所开市的日子；`known_date` = `date`（当天收盘可知）。不存美元（固定是 1）。覆盖 `statements` 里出现过的全部币种，从 2006 年起。整表一个分区。2026-11-19 加 |
| `ff_factors` | `freq`, `date`, `version` | `mkt_rf`、`smb`、`hml`、`rmw`、`cma`、`mom`、`rf`（float，小数）、`known_date` | Ken French 数据库的 Fama-French 五因子（2×3）、动量、无风险利率，**唯一不来自 FMP 的表**。`freq`：`M`（`date` 是月末，不一定是交易日）或 `D`（交易日）。从 1963-07 起。`version`：French 改写了某一行就加 n+1，`known_date` 是发现那天，旧版本不删。**`visible=False`**：只给研究和评估用（`quantlab.research.ff`）。整表一个分区。2026-11-20 加 |
| `statements` | `sid`, `freq`, `period_end`, `version` | 见下 | 一行 = 一个财报期的三张表合在一起 |
| `earnings` | `sid`, `announce_date` | `period_end` date?、`when` str?、`eps_actual`、`eps_estimate`、`revenue_actual`、`revenue_estimate`、`known_date` | `when`：`bmo`（盘前）、`amc`（盘后）或空。`known_date` = 公告日后第 2 个交易日 |
| `estimates` | `sid`, `date`, `freq`, `period_end` | `eps_avg`、`eps_high`、`eps_low`、`revenue_avg`、`n_analysts` int?、`known_date` | `date` = 我们抓到这份预期的那天 |
| `ratings` | `sid`, `date`, `firm` | `action` str、`from_grade` str?、`to_grade` str?、`known_date` | |

`statements` 的列：

| 类别 | 列 |
|---|---|
| 标识 | `sid`、`freq`（`Q` 或 `A`）、`period_end`、`version` int（1 = 第一次看到的值）、`fiscal_year` int、`fiscal_period` str（`Q1`–`Q4`、`FY`）、`currency` str |
| 时点 | `accepted_at` timestamp?（三张表里最晚的 SEC 接收时间）、`known_date`、`known_imputed` bool（接收时间是占位值，`known_date` 是推算的） |
| 利润表 | `revenue`、`cost_of_revenue`、`gross_profit`、`operating_income`、`pretax_income`、`income_tax`、`net_income`、`ebitda`、`interest_expense`、`rd_expense`、`sga_expense`、`eps_diluted`、`shares_diluted` |
| 资产负债表 | `total_assets`、`total_current_assets`、`cash_and_equivalents`、`receivables`、`inventory`、`goodwill_intangibles`、`total_liabilities`、`total_current_liabilities`、`short_term_debt`、`long_term_debt`、`total_debt`、`total_equity`、`minority_interest`、`retained_earnings` |
| 现金流量表 | `cfo`、`capex`、`fcf`、`depreciation`、`stock_comp`、`dividends_paid`、`buybacks` |

- 季度行的流量项（收入、利润、现金流）是**单季度**的数，不是年初至今累计。
- 版本规则：同一个 (`sid`, `freq`, `period_end`) 第一次入库是版本 1。之后 FMP 的数字变了，加一行版本 n+1，`known_date` 是发现变化那天。旧版本永不删改。
- 币种：`statements` 的金额是报表的币种（`currency` 列，可能不是美元）。`prices_daily`、`market_cap` 是美元。要把两者放在一起算（比如盈利收益率），用 `fx_daily` 换算。

### features 层

| 表 | 主键 | 列 | 说明 |
|---|---|---|---|
| `features` | `sid`, `date`, `grid` | `symbol` str、`company_id` str、`price`、`market_cap`、`adv_60d`、`universe_rank` int?、`in_universe` bool、`stmt_age_days` int?、各个因子列（float）、`known_date` | `date` 是评级日 D。`grid`：`M`（每月第一个交易日）或 `D`（每天）。`known_date` = D 的前一个交易日（D 这天的因子只用到 D−1 收盘为止的数据）。按 `date` 的年份分区 |

- `symbol` 是**对外的写法**（`symbols.symbol_pub`）。
- `stmt_age_days`：D 距离这只证券可见的最新一期季报的报告期末有多少天；没有财报为空。
- `price`、`market_cap` 是 D−1 收盘的原始价和市值。`adv_60d` 是 D 之前 60 个交易日"收盘价 × 成交量"的中位数，成交不足 20 天为空。
- 表里有一行的条件：这只证券在 D−1 是普通股、不是 ADR、是它公司里成交最多的那一只、D−1 有收盘价。`in_universe` 是这些行里通过了股票池规则的。
- 因子列的名字就是因子的名字（K6）。第一批：`roic`、`earnings_yield`、`profit_stability`、`gross_profitability`、`low_volatility`、`momentum_12_1`、`reversal_1m`、`sue`。加因子就是加列。
- 2026-11-22 加的 18 个是短期交易信号的原料（`quantlab/factors/technical.py`）：`ret_1d`、`ret_3d`、`ret_5d`、`ret_10d`、`ret_63d`、`rsi_14`、`rsi_5`、`ma_20`、`ma_50`、`ma_200`、`high_52w`、`range_20d`、`vol_20d`、`vol_60d`、`volume_1d`、`volume_5d`、`down_volume_10d`、`log_cap`。**这些列不是“越大越好”**，方向由模型学，不要单独拿来排名。这一天之前写的行里这些列是空的。

---

## K3 存储

**实现**：M0（`quantlab/data/store.py`）。**使用**：M1、M2 写；所有人读（上层通过 K4 读）。

数据目录的布局见架构文档 4.2 节。

```python
class Store:
    def __init__(self, root: str | Path, version: str | None = None):
        """打开数据目录的一个版本。version=None 读 CURRENT 指向的那个。打开之后这个对象永远看到同一个版本。"""

    root: Path
    version: str                                  # 清单的名字，例如 "2026-11-18T2331Z-a1b2c3"

    def tables(self) -> list[str]: ...
    def has(self, table: str) -> bool: ...
    def info(self, table: str) -> dict: ...       # {"rows": int, "min_date": date?, "max_date": date?, "files": int}
    def read(self, table: str, columns: Sequence[str] | None = None,
             where: str | None = None, params: Sequence | None = None) -> pd.DataFrame:
        """读一张表。where 是 SQL 条件（DuckDB 语法），params 填它的占位符。不做时点过滤，那是 K4 的事。"""
    def sql(self, query: str, params: Sequence | None = None) -> pd.DataFrame:
        """任意 SQL。每张表是一个同名的视图。"""
    def begin(self, note: str = "") -> "Txn": ...

    @staticmethod
    def init(root: str | Path) -> "Store":        # 建一个空的数据目录（第一份清单里没有表）
        ...
    @staticmethod
    def versions(root: str | Path) -> list[dict]: # 所有清单，新的在前：[{"version", "created_at", "note", "parent"}]
        ...
    @staticmethod
    def rollback(root: str | Path, version: str) -> None: ...


class Txn:
    def write(self, table: str, df: pd.DataFrame, partition: str | None = None, replace_table: bool = False) -> None:
        """整个替换一张表的一个分区。partition=None 且表按年分区时，按年拆开各自替换 df 里出现的年份。
        写之前按 TableSpec 校验：列齐全、类型对、主键不重复、known_date 不为空。"""
    def append(self, table: str, df: pd.DataFrame) -> None:
        """读出受影响的分区，按主键合并（新行覆盖旧行），再整个替换。小表和每日增量用这个。"""
    def raw(self, endpoint: str, lines: Iterable[dict], source: str = "fmp") -> None:
        """把一批原始响应写进 raw 层：raw/<source>/<endpoint>/<运行时刻>.jsonl.gz。不进清单的表，只登记文件。
        source 默认 fmp；Fama-French 是 french。"""
    def preview(self) -> Store:
        """假如现在提交，数据会是什么样：一个只读的 Store。提交前的检查（M1 的 update）用它。"""
    def commit(self) -> str:
        """写新清单，切换 CURRENT，返回新版本名。打开之后 CURRENT 被别人改过则抛 StoreConflict，什么都不改。"""
    def abort(self) -> None: ...
```

保证：

- `commit` 之前，别的 `Store` 对象看不到任何变化。
- `commit` 要么完整生效，要么不生效。
- 已提交的版本里的文件永不改变。
- 一次只有一个写的人。这一条 `Store` 自己不保证，靠调用方（每日任务）在数据库里加锁（K9 的 `advisory_lock`）。

---

## K4 时点读取

**实现**：M0（`quantlab/data/portal.py`）。**使用**：M2、M3（M4、M5、M6 不直接用）。

**读 core 和 features 层数据的唯一入口。** 除了 M1（写数据的一方）和 `Store` 自己的测试，任何代码都不直接 `Store.read`。

```python
class DataPortal:
    def __init__(self, store: Store, as_of: datetime | date | None = None, reviews: "Reviews | None" = None):
        """as_of：现在是什么时候（美东）。
           - datetime：这个时刻。16:00 之前，当天的数据不可见。
           - date：这一天的 00:00（开盘前），所以当天的数据不可见。
           - None：数据的最后一天收盘之后，全部可见（研究用）。
           reviews：人工复核的判决（K10）；给了就在读市值和价格时剔除判为"错"的值。"""

    store: Store
    as_of: datetime
    visible_through: date                # 最后一个可见的交易日。一行可见 ⟺ known_date <= visible_through

    def at(self, as_of) -> "DataPortal": # 换一个时刻，共用底下的缓存。引擎每天调一次

    # —— 日历 ——
    def sessions(self, first: date | None = None, last: date | None = None) -> list[date]   # 只到 visible_through
    def session_offset(self, d: date, n: int) -> date        # d 往前（n<0）或往后（n>0）第 n 个交易日；未来的用 K5

    # —— 证券 ——
    def securities(self) -> pd.DataFrame                     # 行索引 sid；含当前生效的 symbol_fmp、symbol_pub
    def symbols(self, sids, kind: Literal["pub", "fmp"] = "pub") -> pd.Series   # sid -> 当时的代码
    def sids(self, symbols: Sequence[str], kind="pub") -> pd.Series             # 代码 -> sid（找不到的不在结果里）

    # —— 价格 ——
    def prices(self, sids: Sequence[int] | None = None, fields: Sequence[str] = ("close",),
               first: date | None = None, last: date | None = None, bars: int | None = None,
               adjust: Literal["raw", "split", "total"] = "total") -> pd.DataFrame:
        """长表：行索引 (sid, date)，列是 fields。first/last 或 bars（最近 N 根）二选一。
           adjust：raw 原始价；split 只调拆股；total 调拆股和分红（用它算收益）。
           复权只用 visible_through 及以前的公司行为，基准点是 visible_through 那天。成交量在 split/total 下按拆股反向调整。"""
    def price_matrix(self, field: str = "close", first=None, last=None,
                     adjust="total") -> pd.DataFrame          # 宽表：行是 date，列是 sid
    def market_cap(self, sids=None, on: date | None = None) -> pd.DataFrame   # on=None 取最新可见的一天；列 market_cap、shares

    # —— 财报 ——
    def statements(self, sids=None, freq: Literal["Q", "A"] = "Q", last: int = 8,
                   columns: Sequence[str] | None = None) -> pd.DataFrame:
        """每只证券最近 last 个财报期，每期取可见的最新版本。
           长表，列：sid、period_end、q（0 = 最近一期，1 = 上一期…）、known_date、accepted_at、known_imputed、各科目。"""
    def earnings(self, sids=None, first=None, last=None) -> pd.DataFrame
    def estimates(self, sids=None, on: date | None = None) -> pd.DataFrame    # on 那天可见的最新一份
    def ratings(self, sids=None, first=None, last=None) -> pd.DataFrame
    def sectors(self, sids=None) -> pd.DataFrame

    # —— 因子表 ——
    def features(self, names: Sequence[str] | None = None, on: date | None = None,
                 grid: Literal["M", "D"] = "M", only_universe: bool = True) -> pd.DataFrame:
        """on 那个评级日的因子表，行索引 sid。on=None 取可见的最新一个评级日。
           names 只限制返回哪些因子列；基础列（symbol、company_id、price、market_cap、adv_60d、universe_rank、
           in_universe、stmt_age_days、date、known_date）总是返回。那一天不在表里：返回空表。"""

    # —— 通用 ——
    def table(self, name: str, columns=None, where: str | None = None, params=None, order: str | None = None) -> pd.DataFrame:
        """读任意一张 visible=True 的表，自动加 known_date <= visible_through。读 visible=False 的表抛 NotVisible。"""
```

保证：

- 返回的每一行 `known_date <= visible_through`。
- 同一个 `store.version` 和 `as_of`，同样的调用永远返回同样的结果。
- `at()` 得到的对象和重新构造一个的行为完全一样。

评估和模拟要看未来（比如算 12 个月后的收益）时，用 `DataPortal(store, as_of=None)`，并且这种代码只能出现在 `quantlab/research/` 和 `quantlab/engine/evaluate*` 里。因子、模型、算法里不允许。

---

## K5 日历

**实现**：M0（`quantlab/data/calendar.py`）。**使用**：M4、M5 和 K4 内部。

```python
def is_session(d: date) -> bool                      # 纽交所这天开不开市（含未来的日期）
def next_session(d: date) -> date                    # d 之后的第一个交易日（不含 d）
def prev_session(d: date) -> date
def sessions_between(first: date, last: date) -> list[date]
def grading_day(now: datetime | None = None) -> date:
    """每日任务该给哪一天评级：现在（美东）之后的下一个交易日。
       交易日 16:00 之后是下一个交易日；16:00 之前是今天（今天是交易日时）或下一个交易日。"""
```

未来的日期来自 `exchange_calendars` 的纽交所日历。不读数据仓库，所以不需要 `Store`。

---

## K6 股票池和因子表

**实现**：M2（`quantlab/factors/`）。**使用**：M5（流水线）、M3（引擎的扩展接口）、M2 自己的研究。

```python
# quantlab/factors/api.py
UNIVERSE_NAME = "us_top3000_adv1m"

def build_features(portal: DataPortal, dates: Sequence[date], grid: Literal["M", "D"] = "D",
                   names: Sequence[str] | None = None) -> pd.DataFrame:
    """算出这些评级日的因子表，列符合 K2 的 features。names=None 算全部登记的因子。
       每个评级日 D 内部用 portal.at(D)（即 D 的 00:00），所以只用到 D−1 收盘为止的数据。
       portal 传进来时的 as_of 不影响结果，但 dates 不能晚于数据最后一天的下一个交易日。"""

def write_features(store: Store, df: pd.DataFrame, note: str = "") -> str:
    """把因子表并入 features（按主键合并），提交，返回新版本名。"""

def factor_names() -> list[str]                       # 全部登记的因子
def month_starts(portal: DataPortal, first: date, last: date) -> list[date]   # 每月第一个交易日
```

股票池规则（PRD 4.1 节）和各因子的定义都在 M2 的文档里。这里只规定输入输出。

---

## K7 模型

**实现**：M2（`quantlab/models/`）。**使用**：M4（`grade_day`）、M3（策略文件）、M5（流水线）、M2 的研究。

一个模型是一个模块：

```python
# quantlab/models/long_v4.py
VERSION = "v4"                       # 对外的 model_version，全局唯一
PRODUCT = "grades"                   # "grades"（长期）或 "grades_short"（短期）
SCHEMA = 2                           # 输出格式的版本（grades.py）
UNIVERSE = "us_top3000_adv1m"
FEATURES = ["roic", "earnings_yield"]
DESCRIPTION = "ROIC 和盈利收益率各自排百分位后等权平均；没有 ROIC 的不评级。v2 的定义，数据换成 FMP"

def score(x: pd.DataFrame) -> tuple[pd.Series, dict[int, str]]:
    """x：一个评级日的因子表，行索引 sid，只含 in_universe 的行，至少有 FEATURES 这几列。
       返回 (分数, 原因)。分数：行索引 sid，越大越好，算不出为空。
       原因：算不出的 sid -> "missing_data" 等（取值见 K8）。
       纯函数：不读数据、不看时间、不依赖调用顺序。"""
```

### 训练出来的模型（2026-11-22 加）

长期评级的模型是几行公式。短期交易信号的模型是训练出来的（一堆决策树），树放在文件里：

```
<数据目录>/models/<版本>/model.json.gz
```

```python
# quantlab/models/short_v1.py —— 多两个属性
HORIZON_DAYS = 7                     # 学的是未来几个交易日
MODEL_SHA256 = "…"                   # 模型文件的 sha256；读的时候核对

# quantlab/models/_trained.py
def path(root, version) -> Path
def pack(version, features, dumps, meta=None) -> dict       # LightGBM 的 dump_model() → 文件内容
def save(root, version, content) -> tuple[Path, str]         # 返回（路径，sha256）。已有且内容不同：FileExistsError
def load(version, expect_sha256, root=None) -> Model         # 一个进程只读一次；root 默认是配置里的数据目录
def score(x, version, features, expect_sha256, root=None) -> tuple[pd.Series, dict]   # 模型模块的 score 调它
class Model: features, boosters, meta; predict(x: ndarray) -> ndarray
```

规矩（Allen 2026-11-22 定）：

- **一个版本一个文件，写了就不再改。** 重新训练 = 新的版本号（`short_v2`……）加一个新的模型模块。这样"发布出去的评级不再变"照样成立。
- 模型模块里写死文件的 sha256，对不上（文件被换过）或文件不在：抛 `GradeError`，这个模型这一天记成失败，不影响别的模型。
- 这类模型的 `score` **会读文件**，是"纯函数"那一条的例外；文件不可变，所以同样的输入仍然永远得到同样的分数。
- 打分不依赖 LightGBM（numpy 走树，测试里和 LightGBM 的预测逐个对答案），线上的镜像不用加依赖。
- 文件不进 git。训练在本机做（`ql study short-train <版本>`，要研究环境的 LightGBM），再把 `models/<版本>/` 传到云上的桶里。目前手动、大约每季度一次。
- 文件内容：`format`（现在是 1）、`version`、`features`（顺序就是训练时的顺序）、`boosters`（几个模型取平均）、`meta`（训练参数、数据版本、训练用到哪一天；只是记录）、`trees`（所有树的节点摊平成等长的数组）。

```python
# quantlab/models/__init__.py
def get(version: str) -> ModuleType        # 找不到抛 KeyError
def all_versions(product: str | None = None) -> list[str]
```

---

## K8 评级的生成和发布

**实现**：输出格式在 M0（`quantlab/contracts/grades.py`）；其余在 M4（`quantlab/products/grades/`）。**使用**：M5（流水线）、M3（策略文件用输出格式）、M6（界面）。

### 输出格式

`quantlab/contracts/grades.py` 是 `legends/qc-lab/quantconnect/04_stock_grades/grades.py` 的**原样复制**，代码一个字不改（只在文件头加一段说明来源的注释）。它是和网站之间的约定，放在 M0 的契约目录里，这样 M3 和 M4 都能用而不互相依赖。对外暴露：

```python
from quantlab.contracts import grades as contract
contract.assign(scores: pd.Series, schema: int) -> pd.DataFrame            # 行索引是代码；列 rank、percentile、grade
contract.payload(as_of, data_through, model_version, universe_name, tickers, graded, reasons,
                 generated_at=None, schema=1, role=None) -> dict
contract.REASONS   # ("not_found", "missing_data")
contract.ROLES     # ("primary", "shadow", "test")
```

### 产品

```python
# quantlab/products/registry.py —— 交易策略（产品）的登记表（2026-11-22）
@dataclass(frozen=True)
class Product:
    key: str; title: str; horizon: str; summary: str
    needs_primary: bool              # True = 已上线：每天必须有主模型按时发布
    max_daily_changed: float         # 发布前检查：换档比例的上限
    v1_prefix: str | None = None     # 给网站的接口挂在哪；None = 还没对外
    studies: tuple[str, ...] = ()    # 研究登记的名字以这些开头的算它的研究
    algorithms: tuple[str, ...] = () # strategies/ 下属于它的算法

PRODUCTS: dict[str, Product]         # grades（长期评级）、grades_short（短期信号）
def get(key) -> Product; def keys() -> tuple[str, ...]; def describe() -> list[dict]; def of_study(name) -> str | None

# quantlab/products/grades/__init__.py
PRODUCTS = registry.keys()           # ("grades", "grades_short")
```

### 生成一天的评级

```python
# quantlab/products/grades/daily.py
def grade_day(features: pd.DataFrame, model: ModuleType, as_of: date, data_through: date,
              role: str | None = None, generated_at: datetime | None = None) -> dict:
    """features：K2 的 features 表里 as_of 这一天的行（行索引 sid，含 symbol 和 in_universe）。
       做的事：取 in_universe 的行 → model.score → 把 sid 换成 symbol → contract.assign → contract.payload。
       纯函数，不碰数据库和文件。返回 schema 2 的内容（dict）。
       symbol 有重复、或股票池为空时抛 GradeError。"""

def validate(body: dict, previous: dict | None = None, max_changed: float = 0.4) -> list[str]:
    """发布前的检查，返回问题列表（空 = 通过）：档位数量和比例、代码不重复、股票池大小在 1,500–3,500 之间、
       和 previous（同一模型上一个评级日）相比换档的比例不超过 max_changed。
       各产品的上限在 MAX_DAILY_CHANGED_BY_PRODUCT：grades 40%，grades_short 60%（2026-11-22）；run_model 按产品传。"""
```

### 发布

```python
# quantlab/products/grades/publish.py
@dataclass(frozen=True)
class Published:
    state: Literal["published", "duplicate", "conflict"]
    seq: int | None                  # 发布序号；只有 published 有
    payload_hash: str

def publish(conn, product: str, body: dict, run_id: UUID) -> Published:
    """在调用方的事务里：算内容哈希 → 同一个 (product, as_of, model_version) 已发布过则比较哈希，
       相同记 duplicate，不同记 conflict，都不再发布 → 否则写内容原文、每只股票的评级行，取下一个发布序号。
       同时把 run_id 这一行运行记录改成对应的状态。"""

# 这两个函数在 quantlab/contracts/payload.py（M0）：哈希的算法是和网站的约定。publish.py 从那里导入
def payload_hash(body: dict) -> str     # 去掉 generated_at 的规范 JSON 的 sha256，算法和网站一致
def to_text(body: dict) -> str          # 存储和对外返回的写法：紧凑 JSON，键的顺序不变
```

### 给一个模型算一天并发布

流水线（M5）调的就是这两个函数。

```python
# quantlab/products/grades/job.py
@dataclass
class Step:
    model_version: str
    role: str
    state: Literal["published", "duplicate", "conflict", "failed", "skipped"]
    detail: str = ""
    seq: int | None = None

def plan(conn, product: str, as_of: date, models: Sequence[str] | None = None, test: bool = False) -> list[dict]:
    """这一天要跑哪些模型，主模型在前：[{"model_version", "role"}]。
       test=True：角色记成 test，版本号加 -test 后缀（不进网站的拉取列表）。"""

def run_model(connect, product: str, spec: dict, as_of: date, features: pd.DataFrame, data_through: date, *,
              code_version: str, data_version: str, execution: str | None = None, force: bool = False) -> Step:
    """记运行记录 → grade_day → validate → publish。任何错误都记进运行记录并返回 failed，不抛出。
       connect：() -> 数据库连接的上下文管理器。features：as_of 这一天的因子表（行索引 sid）。
       已经发布过且 force=False：返回 skipped。"""
```

### 模型登记和角色

```python
# quantlab/products/grades/admin.py —— 每个函数第一个参数是数据库连接
def add_model(conn, model_version, product, schema_version, universe, description, model_file) -> None
def set_primary(conn, model_version, effective_from: date, set_by: str, note: str = "") -> None
def add_shadow(conn, model_version, effective_from: date, set_by: str, note: str = "") -> None
def end_role(conn, model_version, last_day: date) -> None
def describe(conn, product: str | None = None) -> list[dict]
def on_day(conn, product: str, as_of: date) -> list[dict]
    # 这一天有角色的模型，主模型在前：[{"model_version", "role", "schema_version", "universe"}]
class AdminError(Exception): ...
```

---

## K9 运行记录

**实现**：M0（`quantlab/core/runs.py`、`quantlab/core/db.py`，从 `qclab` 搬）。**使用**：M4、M5、M6、M2（实验登记另有表）。

表是原来的 `job_runs`，加了两列（K14）。

```python
# quantlab/core/db.py
def connect(url: str) -> ContextManager[Connection]   # 一个事务：正常结束提交，异常回滚。行是 dict
def migrate(url: str, sql_dir: Path = SQL_DIR) -> list[int]
    # 执行还没执行过的迁移（按编号从小到大，中间有空号没关系），加锁保证只有一个在执行
@contextmanager
def advisory_lock(conn, key: int, wait: bool = False, keepalive: float | None = 60.0): ...   # 拿着锁时每 keepalive 秒发一次 select 1（2026-11-21）
    # 会话级的锁。wait=False 时抢不到就给 False，不等

# quantlab/core/runs.py
def start(conn, product: str, as_of: date, model_version: str, role: str, *,
          code_version: str, data_version: str | None = None, execution: str | None = None,
          started_at: datetime | None = None) -> tuple[UUID, int]            # (run_id, 第几次尝试)
def note(conn, run_id, **fields) -> None        # 可填：data_through、universe_name、universe_size、counts、schema_version、payload_hash、data_version
def succeed(conn, run_id) -> None               # 成功但不发布东西（数据更新、算因子）
def finish(conn, run_id, status: str, error_kind: str | None = None, error: str | None = None) -> None
    # status：failed / closed / conflict / duplicate
def published(conn, product, as_of, model_version, with_payload=False) -> dict | None
def latest_published(conn, product, role, with_payload=False) -> dict | None
def last_run(conn, product, as_of, model_version) -> dict | None
def feed(conn, product, after: int, roles: Sequence[str], limit: int) -> list[dict]
def search(conn, product, first=None, last=None, model_version=None, status=None, limit=100, before=None) -> list[dict]
def board(conn, product, first: date) -> list[dict]
```

`product` 的取值：

| 值 | 是什么 | `model_version` 填什么 | `role` |
|---|---|---|---|
| `grades` | 长期评级的一次运行 | 模型版本 | `primary` / `shadow` / `test` |
| `grades_short` | 短期评级的一次运行 | 模型版本 | 同上 |
| `data` | 一次数据更新 | `-` | `primary` |
| `features` | 一次算因子 | `-` | `primary` |

`error_kind` 的取值：`fmp_error`、`data_not_ready`、`data_check_failed`、`model_error`、`validate_failed`、`timeout`、`internal`（旧记录里还有 QC 时期的几种，保留）。

---

## K10 数据更新和检查

**实现**：M1（`quantlab/data/update.py`、`quality.py`）。**使用**：M5（流水线）、M6（数据页和复核）。

```python
# quantlab/data/update.py
@dataclass(frozen=True)
class UpdateReport:
    day: date                        # 更新到哪个交易日
    version: str                     # 提交后的数据版本
    rows: dict[str, int]             # 每张表新增或改动的行数
    checks: list["CheckResult"]
    fmp_calls: int
    fmp_bytes: int
    issues: list[dict]               # 要人看的问题（新证券、推断的代码变更）：[{"kind", "sid", "detail"}]。调用方写进 data_issues

def update(store: Store, day: date, settings: Settings, reviews: "Reviews | None" = None, *,
           fmp=None, now: datetime | None = None, log=print, discover: bool = True,
           french_get=None) -> UpdateReport:
    """把数据更新到 day 这个交易日的收盘（架构文档 4.7 节的十步）。
       成功：提交一个新版本并返回报告。
       FMP 还没有 day 的数据：抛 DataNotReady，不提交。
       阻断级检查不过：抛 DataCheckFailed（带检查结果），不提交。
       store 里已经更新到 day 或更晚：不做事，返回当前版本的报告（幂等）。
       每周第一个交易日（或 ff_factors 还没有时）顺带取一次 Fama-French；取不到只记问题 ff_fetch_failed，不拦更新。
       french_get：下载 French 文件的函数；不传时用真 FMP 就真下载，传了假的 fmp 就不取（测试不连网）。"""

def updated_through(store: Store) -> date | None      # 数据更新到了哪个交易日（calendar 的最后一天）
```

```python
# quantlab/data/quality.py
@dataclass(frozen=True)
class CheckResult:
    name: str                        # 例如 "prices.coverage"
    level: Literal["block", "warn"]
    ok: bool
    detail: str                      # 一句中文说明，带关键数字

def run_checks(store: Store, day: date, failed: int = 0, tracked: int = 0, restated: int = 0, *,
               reviews: Reviews | None = None, adjust: CheckResult | None = None,
               open_issues: int | None = None) -> list[CheckResult]
    # failed、tracked、restated 只有更新过程知道（取不到的证券数、该取的证券数、被 FMP 改过的行数）；单独跑检查时不传
    # reviews：可疑值的提醒只算没判过的；adjust：复权核对的结果（要调 FMP，更新过程算好传进来）；
    # open_issues：data_issues 里没处理的数量（调用方从数据库查好传进来，不给就不出这一项）
def blocking_failures(checks) -> list[CheckResult]      # 没通过的阻断级检查

class Reviews(Protocol):             # 人工复核的判决。M1 提供数据库实现和内存实现
    def verdicts(self, kind: Literal["cap", "price"]) -> pd.DataFrame      # 列 sid、date、verdict（"real"/"wrong"）
class MemoryReviews: ...            # 内存实现（测试、没有数据库时）
class DbReviews:                     # 数据库实现（data_reviews 表）。DbReviews(connect)，connect：() -> 连接的上下文管理器
def suspects(store: Store, kind: Literal["cap", "price"], reviews: Reviews, *,
             first: date | None = None, last: date | None = None) -> pd.DataFrame
    # 还没有判决的可疑值：列 sid、symbol、date、value、reason，外加 last_date、days
    # 连着几个交易日都可疑的算一段、出一行：date 是第一天，last_date 是最后一天，days 是天数
def set_verdict(conn, kind, sid: int, day: date, verdict: Literal["real", "wrong"], by: str, note: str = "") -> None
def set_verdict_range(conn, kind, sid, first: date, last: date, verdict, by, note="") -> int   # 一段日子的每个交易日
def record_checks(conn, day: date, checks, data_version: str | None = None) -> None      # 写 data_checks（M5 调）
def record_issues(conn, issues: list[dict]) -> int                                         # 写 data_issues（M5 调）
def open_issues(conn) -> int
```

---

## K11 引擎

**实现**：M3（`quantlab/engine/`）。**使用**：M5（回测任务、I3 之后的每日评级）、M6（间接，通过 K13）。

```python
# quantlab/engine/api.py
@dataclass(frozen=True)
class RunResult:
    run_id: str
    status: Literal["completed", "failed"]
    statistics: dict[str, str]       # set_runtime_statistic 设的值，加引擎自己的（用时、内存峰值、评级日数量）
    run_dir: Path                    # K12 的目录
    error: str | None = None

def run_algorithm(project: str | Path, *, store: Store, start: date, end: date,
                  params: dict[str, str] | None = None, live_mode: bool = False,
                  run_dir: Path | None = None, objects_dir: Path | None = None,
                  run_id: str | None = None) -> RunResult:
    """跑一个 QC 写法的策略。project：策略文件夹（里面有 main.py）或它的名字（在 strategies/ 下找）。
       start、end：算法时钟走过的第一个和最后一个交易日。每日生产是 start == end == 评级日，live_mode=True。
       run_dir 默认 <data_root>/runs/<run_id>/；objects_dir 默认 <data_root>/objects/<项目名>/。
       算法抛异常：status="failed"，error 里是异常信息，已经写出的产物保留。"""
```

策略文件能用哪些 QC 接口见 M3 的文档。调用没实现的接口抛 `NotSupported`（K16）。

---

## K12 运行产物

**写**：M3（引擎）、M2（评估器）、M5（任务包装）。**读**：M6（界面）、M2（实验登记）。

每次回测或研究一个目录：

```
<data_root>/runs/<run_id>/
├── run.json            这次运行的元信息（下面的格式）
├── log.txt             日志，一行一条："2024-03-01 09:00:00 [LOG] ..."
├── grades/<日期>.json  回测里每个评级日的评级内容（schema 2），由评估器从算法的 object_store 里收集过来
├── evaluation.json     尺子的结果（下面的格式）；没有评估就没有这个文件
└── charts/<名字>.json  算法 plot() 画的序列：{"series": {"名字": [[日期, 数值], ...]}}
```

`run_id` 的格式：`<UTC 时间>-<6 位随机>`，例如 `20261118T233105-9f3a2c`。

```jsonc
// run.json
{
  "run_id": "20261118T233105-9f3a2c",
  "kind": "backtest",                  // backtest / study / live
  "name": "grades_long",               // 策略名或研究名
  "params": {"model": "v4"},
  "start": "2008-01-02", "end": "2026-11-17",
  "code_version": "a1b2c3d", "data_version": "2026-11-18T2331Z-a1b2c3",
  "where": "cloud",                    // local / cloud
  "status": "completed",               // queued / running / completed / failed
  "started_at": "2026-11-18T23:31:05Z", "finished_at": "2026-11-18T23:38:40Z",
  "statistics": {"评级日": "227", "用时": "455 秒"},
  "error": null
}
```

```jsonc
// evaluation.json
{
  "horizon": 12,                       // 几个月
  "grid": "M",
  "summary": {                         // 一行总结，界面的列表和对比用
    "main": 3.1, "main_t": 2.8,        // 主指标（百分点）和 Newey-West t
    "main_2008_2020": 2.9, "main_2021": 3.4,
    "s_d": 6.0, "s_d_t": 3.1,
    "ex_s_t": 1.2,                     // 护栏：S 档平均超额收益的 t
    "changed": 11.5,                   // 护栏：每月换档的比例（%）
    "coverage": 85.0,                  // 评级覆盖率（%）
    "passed": true, "checks": {"main>0,t>=2": true, "两段都>0": true, "ex_s_t>-2": true, "changed<25": true}
  },
  "monthly": [                         // 每个评级日一行
    {"date": "2008-01-02", "base": 44.1, "S": 47.0, "A": 45.2, "B": 44.0, "C": 43.1, "D": 40.9,
     "main": 2.9, "s_d": 6.1, "n": 2610, "changed": 10.2}
  ],
  "yearly": [{"year": 2008, "main": 1.2, "s_d": 3.4}]
}
```

---

## K13 任务启动

**实现**：M5（`quantlab/jobs/launch.py`）。**使用**：M6（界面上的按钮）、命令行。

```python
def launch(kind: Literal["daily", "backtest", "maintenance"], args: Sequence[str], settings: Settings) -> str:
    """启动一个任务，立刻返回它的执行名。
       云上（settings.gcp_project 有值）：调 Cloud Run 的接口启动对应的 Job，args 作为命令行参数传入。
       本地：起一个子进程跑 `python -m quantlab.jobs <kind> <args...>`。"""

def status(execution: str, settings: Settings) -> Literal["queued", "running", "succeeded", "failed", "unknown"]
```

任务的命令行（M5 实现，别人只通过 `launch` 调）：

```
python -m quantlab.jobs daily [--as-of YYYY-MM-DD] [--product grades] [--models v4,v5] [--test] [--force]
python -m quantlab.jobs backtest --run-id ID --project NAME --start D --end D [--param k=v ...] [--evaluate 12]
python -m quantlab.jobs maintenance <backfill|features|gc> [...]
python -m quantlab.jobs watchdog                    截止检查：该发布的没发布就告警
```

`backtest` 任务开始时把 `run.json` 的状态写成 `running`，结束时写成 `completed` 或 `failed`，并在数据库的 `experiments` 表里更新同一个 `run_id` 的行（K14）。

---

## K14 数据库

Neon 上原来的 `qclab` 库。迁移只新增，不修改已有文件。

### 编号段和归属

| 号段 | 归属 | 内容 |
|---|---|---|
| 001–004 | 原样从 `legends/qc-lab/sql/` 复制 | 现有的表 |
| 005–009 | M0 | `job_runs` 的改动 |
| 010–019 | M4 | `grades_*` 的改动 |
| 020–029 | M2 | `experiments` |
| 030–039 | M1 | `data_checks`、`data_reviews`、`data_issues` |
| 040–049 | M5 | 需要时用 |
| 050–059 | M6 | 需要时用 |

### M0：005

```sql
-- 005_job_runs_platform.sql：平台自己算评级，不再有 QC 的项目号；加可追溯的两列；加新的失败种类
alter table job_runs alter column qc_project_id drop not null;
alter table job_runs add column code_version text;
alter table job_runs add column data_version text;
alter table job_runs drop constraint job_runs_error_kind_check;
alter table job_runs add constraint job_runs_error_kind_check check (error_kind in (
  'compile', 'node_busy', 'backtest_error', 'timeout', 'log_incomplete', 'verify_mismatch', 'internal', 'data_not_ready',
  'fmp_error', 'data_check_failed', 'model_error', 'validate_failed'));
```

### M4：010 起

`grades_models` 和 `grades_role_assignments` 各加 `product text not null default 'grades'`；`grades_models` 加 `model_file text`；"每天只有一个主模型"的排他约束改成按 `product`。SQL 在 M4 的文档里。

### M2：020

```sql
create table experiments (
  run_id        text primary key,                   -- K12 的 run_id
  kind          text not null check (kind in ('backtest', 'study', 'live')),
  name          text not null,                      -- 策略名或研究名
  params        jsonb not null default '{}',
  code_version  text not null,
  data_version  text,
  place         text not null check (place in ('local', 'cloud')),
  status        text not null check (status in ('queued', 'running', 'completed', 'failed')),
  execution     text,                               -- 云上的执行名
  summary       jsonb,                              -- evaluation.json 的 summary，或研究自己的主要数字
  error         text,
  started_at    timestamptz not null default now(),
  finished_at   timestamptz
);
create index experiments_by_name on experiments (name, started_at desc);
```

读写函数在 `quantlab/research/experiments.py`（M2）：

```python
def record_start(conn, run: dict) -> None           # run 是 run.json 的内容
def record_finish(conn, run_id: str, status: str, summary: dict | None = None, error: str | None = None) -> None
def find(conn, kind=None, name=None, status=None, limit=100, before=None) -> list[dict]
def get(conn, run_id: str) -> dict | None
def trials(conn, name: str) -> int                  # 这个名字一共试过多少个不同的参数组合
```

### M1：030

```sql
create table data_checks (
  id          bigserial primary key,
  day         date not null,                        -- 更新到的交易日
  data_version text,                                -- 提交成功才有
  name        text not null,
  level       text not null check (level in ('block', 'warn')),
  ok          boolean not null,
  detail      text not null,
  checked_at  timestamptz not null default now()
);
create index data_checks_by_day on data_checks (day desc, name);

create table data_reviews (
  kind        text not null check (kind in ('cap', 'price')),
  sid         int not null,
  day         date not null,
  verdict     text not null check (verdict in ('real', 'wrong')),
  set_by      text not null,
  note        text not null default '',
  set_at      timestamptz not null default now(),
  primary key (kind, sid, day)
);

create table data_issues (                          -- 证券对照的复核队列
  id          bigserial primary key,
  kind        text not null,                        -- new_security / symbol_change / cik_conflict / ...
  sid         int,
  detail      jsonb not null,
  status      text not null default 'open' check (status in ('open', 'resolved', 'ignored')),
  created_at  timestamptz not null default now(),
  resolved_at timestamptz,
  resolved_by text
);
```

---

## K15 命令行和服务的装配

**实现**：M0（分发器）、M4（`app.py`）。**使用**：每个里程碑挂自己的部分。

### 命令行

`quantlab/cli.py`（M0）是分发器，入口命令 `ql`。它依次尝试导入下面这些模块，存在的就调它的 `register`：

```python
SUBCOMMANDS = ["quantlab.core.cli",              # M0：ql store、ql fixtures
               "quantlab.data.cli",              # M1：ql data ...
               "quantlab.factors.cli",           # M2：ql features ...
               "quantlab.research.cli",          # M2：ql study ...
               "quantlab.engine.cli",            # M3：ql backtest / ql live
               "quantlab.products.grades.cli",   # M4：ql grades / ql admin
               "quantlab.jobs.cli",              # M5：ql job ...
               "quantlab.api.cli"]               # M4：ql web

# 每个模块提供：
def register(subparsers: argparse._SubParsersAction) -> None:
    """加自己的子命令。每个子命令 set_defaults(func=处理函数)，处理函数签名 (args, settings) -> int（退出码）。"""
```

### 服务

`quantlab/api/app.py`（M4）的 `create_app(settings=None, connect=None, migrate=True) -> FastAPI`：

- 挂 `/v1`（M4）、`/health`、旧控制台 `/console`（M4）。
- 如果能导入 `quantlab.api.internal`（M6）而且 `settings.console != "legacy"`，调它的 `mount(app, settings, connect)`，不再挂旧控制台。M6 在里面挂 `/api/*`，并用新界面的静态文件接管 `/console`。
- 鉴权函数 `require_token(settings)` 在 `quantlab/api/auth.py`（M4），M6 复用。

---

## K16 错误类型

**实现**：M0（`quantlab/contracts/errors.py`）。

```python
class QuantLabError(Exception): ...

class StoreConflict(QuantLabError): ...           # 提交时 CURRENT 已经被别人改了
class SchemaError(QuantLabError): ...             # 写入的表不符合 TableSpec
class NotVisible(QuantLabError): ...              # 通过 DataPortal 读了 visible=False 的表
class DataNotReady(QuantLabError): ...            # FMP 还没有当天的数据。流水线：下次触发再试
class DataCheckFailed(QuantLabError):             # 阻断级检查不过
    checks: list
class GradeError(QuantLabError): ...              # 生成评级时的错误（股票池为空、代码重复）
class NotSupported(QuantLabError):                # 调了还没实现的 QC 接口
    def __init__(self, name: str, tier: int): ...
    # 报错信息："set_holdings 属于第二层接口（下单和组合），当前版本还没有实现"
```

---

## K17 假数据

**实现**：M0（`quantlab/testing/`）。**使用**：所有里程碑的测试，M6 的本地开发。

```python
# quantlab/testing/fixtures.py
def make_store(root: Path, *, companies: int = 80, first: date = date(2019, 1, 2),
               last: date = date(2024, 12, 31), seed: int = 0, with_features: bool = True) -> Store:
    """在 root 下生成一个符合 K2 的假数据目录，返回打开的 Store。同样的参数永远生成同样的数据。"""

def make_runs(store: Store, n: int = 3) -> list[str]         # 造几个符合 K12 的回测目录，返回 run_id（最后一个是失败的）
def seed_database(conn, store: Store | None = None, days: int = 30) -> dict
    # 往空库里造模型（v4 主、v5 影子）、角色、已发布的评级、运行记录、实验登记（表存在时）。库里已有模型就不动
def fake_payload(store: Store, as_of: date, model_version: str = "v4", role: str | None = None,
                 factor: str = "roic", grid: str = "D") -> dict
    # 用假数据的 features 表按一个因子打分，走真的输出格式，得到一天的评级内容。测试里要一份合法的内容时用它
```

`tests/conftest.py` 提供的 pytest 夹具：

| 夹具 | 是什么 |
|---|---|
| `store` | `make_store(tmp_path)`，每个测试会话生成一次，只读 |
| `fresh_store` | 每个测试一份可写的副本 |
| `portal` | `DataPortal(store)` |
| `pg` | 一个迁移到最新的空数据库的地址 |
| `connect` | `() -> 数据库连接的上下文管理器`（`core.db.connect` 绑好了地址）。要多个连接或多个事务时用它 |
| `db` | 一个打开的数据库连接（一个事务），测试结束时提交 |
| `empty_pg` | 一个还没做任何迁移的空数据库的地址。测迁移本身用 |

数据库从哪来：有环境变量 `QUANTLAB_TEST_DATABASE_URL`（一个能建库的服务器，CI 用服务容器）就用它；没有就用本机的 `initdb` 临时起一个 Postgres；两样都没有时，用到数据库的测试跳过。

假数据的规模：默认 84 只证券（4 只 ETF 加 80 家公司）、2019-01-02 到 2024-12-31。`features` 表有月度网格（2020 年起每月第一个交易日）和每日网格（最后 30 个交易日），两个网格都包含 **2025-01-02**（数据最后一天之后的下一个交易日），所以"给明天评级"的测试有因子可读。`features` 表用真的 `build_features`（K6）在假数据上建，有全部登记的因子（2026-11-20 起；以前是三个因子的简化占位实现）。
| `settings` | 指向 `tmp_path` 的 `Settings` |

假数据里**特意放进去**的情况，写测试时可以直接用（每一个都有固定的 `sid`，在 `quantlab.testing.cases` 里有常量）：

| 常量 | 情况 |
|---|---|
| `SPY` | 基准 ETF，有分红 |
| `SPLIT_4_FOR_1` | 2022 年年中 1 拆 4 |
| `REVERSE_SPLIT` | 10 合 1，合股前股价低于 $1 |
| `DIVIDEND_PAYER` | 每季度分红 |
| `DELISTED` | 2023 年退市（被收购），之后没有价格 |
| `RENAMED` | 2021 年改过代码 |
| `CLASS_A`、`CLASS_B` | 同一家公司的两类股票，B 成交更多；B 的代码带点（对外 `XYZ.B`，FMP `XYZ-B`） |
| `ADR` | 一只 ADR |
| `PENNY` | 股价一直低于 $1 |
| `ILLIQUID` | 市值够大但每天成交不到 $100 万 |
| `LATE_FILER` | 有一期财报在某个月第一个交易日之后才公布 |
| `RESTATED` | 有一期财报有版本 2 |
| `PLACEHOLDER` | 有一期财报的接收时间是占位值（`known_imputed` 为真） |
| `NEGATIVE_CAPITAL` | 投入资本为负 |
| `NO_STATEMENTS` | 有价格没有财报 |
| `IPO` | 2023 年才上市，历史不足 |
| `FOREIGN` | 财报一直用加元报告（价格和市值照常是美元） |
| `CURRENCY_SWITCH` | 财报 2021 年底以前用欧元，2022 年一季度起改用美元 |

每种情况涉及的日期也有常量（`SPLIT_DATE`、`REVERSE_SPLIT_DATE`、`DELIST_DATE`、`RENAME_DATE`、`IPO_DATE`、`LATE_PERIOD`、`LATE_KNOWN`、`RESTATED_PERIOD`、`RESTATED_KNOWN`、`PLACEHOLDER_PERIOD`）和固定的代码（`SYMBOLS`、`OLD_SYMBOL`），都在 `quantlab/testing/cases.py`。另有 `SWITCH_PERIOD`（`CURRENCY_SWITCH` 第一期美元报表）和 `FX_CURRENCIES`（`fx_daily` 里有的货币：加元、欧元）。因子表里财报金额换成美元的规则见 M2 文档 11.1 节。

---

## 变更记录

| 日期 | 改了什么 | 为什么 | 影响 |
|---|---|---|---|
| 2026-11-18 | 初稿 | — | — |
| 2026-11-18 | M0 落地时的调整，都是只加不改：K1 加 `data_bucket`、`console`；K2 的 `TableSpec` 用 `date_col` / `by_year` / `open_columns` 表达分区和开放列，`features` 的 `late_filing` 换成 `stmt_age_days`，写明 DataFrame 里日期和整数的类型；K3 加 `Txn.preview()`、`write(replace_table=)`；K4 的 `table()` 加 `order`，`features()` 的基础列总是返回；K8 的输出格式和内容哈希放进 `quantlab/contracts/`；K15 的分发器加 `quantlab.core.cli`；K17 加 `fake_payload`、`pg` / `connect` / `empty_pg` 夹具，`seed_database` 多一个 `store` 参数 | 实现时发现需要 | 都还没有别的里程碑开工，无影响 |
| 2026-11-18 | M1 A 阶段落地时的调整：`statements`、`estimates` 改成按年分区（表会长到几十万行，整表一个文件每次追加都要重写；改的时候还没有真实数据）；K5 的日历往前延到 1960 年（老公司的上市日期要用）；K10 的 `update` 加了只能用关键字传的 `fmp`、`now`、`log`、`discover`，`UpdateReport` 加 `issues`，`run_checks` 加三个可选参数，新增 `blocking_failures` | 实现时发现需要 | 都是只加不改。M5 的流水线按 K10 原来的四个位置参数调用不受影响 |
| 2026-11-18 | M1 B 阶段落地时的调整，都是只加不改：K10 的 `run_checks` 加只能用关键字传的 `reviews`、`adjust`、`open_issues`；`suspects` 加 `first`、`last`，结果多两列 `last_date`、`days`（连着几天的可疑值合成一段）；新增 `MemoryReviews`、`DbReviews`、`set_verdict_range`、`record_checks`、`record_issues`、`open_issues` | 实现时发现需要：一段错的市值常常连着几个月，一天一天判太累；检查结果和问题的落库由 M5 调，SQL 放在表的主人这里 | 只加不改。M5 照 K10 原来的写法调用不受影响；M6 的复核页可以用 `last_date` 一次判一段 |
| 2026-11-19 | K2 的 core 层加一张汇率表 `fx_daily`（主键 `currency`、`date`；列 `usd_per_unit`、`known_date`），并写明 `statements` 的金额是报表币种、价格和市值是美元。**Allen 2026-11-19 确认**。同一天先提的"K4 的 `statements()` 返回里加 `currency` 列"撤回：M2 已经用 `portal.table` 按同样的时点规则读到币种，不需要改 K4 | 真实数据里约 3% 的股票池公司以非美元报告财报（20 种币种，275 只证券），`earnings_yield` 是"报表币种的净利润 ÷ 美元市值"，币种没对齐，有几只的数值荒谬。M2 先把这些公司的 `earnings_yield` 置空（PR #107），有了汇率表再换算 | 只加不改。**M0**：`TABLES` 加表；假数据造两种货币的汇率、把两三家公司的报表改成加元（`cases.py` 给编号），占位因子表按同样的规则换算。**M1**：用 FMP 的 `USD×××` 外汇日线取倒数（`×××USD` 对小币种只有两位有效数字），从 2006 年回填，每天重取最近 5 个交易日，只取收盘以后的；检查（提醒级）：用到的币种 5 个交易日内有汇率、单日变动超过 15% 的进人工复核。**M2**：评级日 D 的所有财报金额按 D−1 当天或之前最近（最多 10 天）的汇率换成美元；美元公司和单一币种的比率不变，换过币种的公司也一并修好；去掉 PR #107 的置空。规则和验证见 M2 文档第 11 节 |
| 2026-11-19 | **（M5 提议，待总设计师确认）** K13 的任务命令行加两个：`python -m quantlab.jobs probe [--write] [--days N]`（在真实的桶上验证读的用时和提交、冲突、回退，只写 `_probe/`）、`python -m quantlab.jobs rollback <版本>`（和 `ql store rollback` 一样，但在桶上走存储接口、拿着流水线的锁）。另外 M0 的 `store.py` 里 `_put` 按 M5 文档 6.1 留的边界加了一个可装的写入器 `_writer` 和切换 CURRENT 用的 `_swap`（K3 的签名不变） | 集成 I1 的验收要在真实的桶上验证写入路径；数据检查出事时要能在云上安全地回退数据版本 | 只加不改。别的里程碑不受影响；`ql store rollback` 照旧（本地用） |
| 2026-11-19 | **（M5，Allen 当天定的部署方式）** 不用 Cloud Run Job 和 Cloud Scheduler：服务 `api-qc-lab` 加 `POST /tasks/daily`、`/tasks/watchdog`、`/tasks/probe`、`/tasks/rollback`（要令牌，在 `quantlab/jobs/http.py`），由 GitHub Actions 定时调。为此在 M4 的 `quantlab/api/app.py` 里加了一行挂上这个路由。K13 的 `launch`、`status`（B 阶段）到时候改成本地子进程或调这些接口 | Allen 不想用 Cloud Run Job 和 Cloud Scheduler | M4：`app.py` 多挂一个路由，`/v1` 不变。M6：B 阶段的"发起任务"按钮改调这些接口 |
| 2026-11-20 | **（Allen 2026-11-20 确认，PR #137）** K2 的 core 层加一张表 `ff_factors`：Ken French 数据库的 Fama-French 五因子（2×3）、动量和无风险利率。`TableSpec("ff_factors", "core", ("freq", "date", "version"), {"freq": S, "date": D, "version": INT, "mkt_rf": F, "smb": F, "hml": F, "rmw": F, "cma": F, "mom": F, "rf": F, "known_date": D}, date_col="date", visible=False)`。`freq`：`M`（`date` 是那个月的最后一天，不一定是交易日）或 `D`（`date` 是交易日）。数值是小数，不是 French 原文的百分比。`version`：同一个 (`freq`, `date`) 第一次入库是 1，之后 French 改写了这一行就加 n+1，`known_date` 是发现变化那天，旧版本永不删改（和 `statements` 一样）。`known_date` = 我们下载到它的那个交易日；回填的历史统一是回填那天。**`visible=False`**：DataPortal 读不到，因子、模型和算法用不了；研究和评估用 `Store.read`。从 1963-07 起（五因子从这里开始），整表一个分区，约 1.6 万行。同时 PRD 5.1 节加一条"只用 FMP"的例外、5.2 节加一行 | 多数论文的结论是"扣掉 Fama-French 因子以后还有 alpha"。2026-11-20 复现 Li (2025) 时（PR #136），论文最强的证据（INTAN 因子对 FF5 的截距 0.6% / 月，t 15）是临时读 `legends/` 里旧项目下载的文件才测出来的；我们自己的模型也该能回答"赢在哪些因子上"。FMP 没有这份数据；用 FMP 自己搭只有前 3000 只、口径和论文对不上。French 晚 3–4 周发布、每年改写历史，所以只给研究和评估用 | 只加不改。**M0**：`TABLES` 加表；假数据造一段月度和日度的因子，`cases.py` 加一个"改写历史"的例子（同一个月两个版本）。**M1**：`quantlab/data/ingest/french.py`。下载 4 个文件（五因子和动量，各有月度和日度），原样存 `raw/french/<文件名>/<运行日期>.zip`；解析时只留 6 位（月）或 8 位（日）日期的行，百分比除以 100，把五因子和动量按日期合成一行；和每个 (`freq`, `date`) 当前的最新版本比，数值有任何不同就写新版本。从 1963-07 回填。每日更新里每周第一个交易日下载一次，内容哈希和上一份相同就跳过；不需要密钥，网址写在模块里。检查都是提醒级，不拦评级发布：最新一个月离今天超过 75 天（`ff_stale`）；一次改写超过 5% 的历史行（`ff_revised`，进人工复核）。**M2**：`quantlab/research/` 加读表函数（默认每个日期取最新版本，可以指定"截至某天可知的版本"）和回归函数（一串月收益 → alpha、各因子系数、普通 t 和 Newey-West t、R²），研究里不再读 `legends/` 的文件。**M5**：不用改，跟着每日更新走。M3、M4、M6 不受影响 |
| 2026-11-20 | **（Allen 当天定）改成顺序开发**：不再分里程碑并行，契约改动和代码在同一个 PR 里做（README 第 0 节）。K17：`make_store(with_features=True)` 的 `features` 表改用真的 `build_features` 建，删掉"三个因子的简化占位实现"；`ff_factors` 按顺序开发在一个 PR 里做完（表 → 接入 → 研究函数），上一条"影响"里按 M0、M1、M2 分的步骤照做，只是不再分开提 | 七块都做完了，并行的规矩（目录归属、先改契约和假数据再跟）只剩下理解成本。占位因子是为了 M2 做完之前别人有东西可读，现在真的有了 | 假数据的 `features` 从 3 个因子变成全部 8 个，值改由真代码算（规则一样）。删了两个只测占位实现的测试（`test_placeholder_features_convert_to_usd`：换算美元已由 M2 的测试覆盖；`test_same_as_fixture_placeholder`：两份实现的对照）。其余测试不变 |
| 2026-11-20 | **`ff_factors` 落地**（按顺序开发一个 PR 做完）。K2：表如上，K2 表格加一行。K3：`Txn.raw` 加可选参数 `source`（默认 `fmp`），French 的原始 CSV 留档在 `raw/french/ken-french/`。K10：`update` 加只能用关键字传的 `french_get`；检查加提醒级 `ff.fresh`（月度最新一个月的月末离今天超过 75 天）；问题加 `ff_revised`（一次改写超过 5% 的已有行）、`ff_fetch_failed`。命令 `ql data french`。和上一条写的"内容哈希相同就跳过"效果一样，但做法是逐行和表里的最新版本比：没有变化就不写、不留档。研究：`quantlab/research/ff.py` 的 `ff_factors(store, freq, known_by)`、`alpha(returns, factors, model, subtract_rf, nw_lags)`。K17：假数据有一份随机的 `ff_factors`（只有版本 1） | 2026-11-20 确认的那条 | 都是只加不改。线上第一次跑每日更新时表还没有，会自动回填一次（约 1 MB 下载） |
| 2026-11-21 | **K1：`load()` 会读 `.env` 文件了**。`load()` 不带参数时先读 `<仓库>/.env` 垫底，再读环境变量（环境变量不是空就以它为准）。新环境变量 `QUANTLAB_ENV_FILE`：没设读 `.env`，设成空不读，设成路径读那个文件。`Settings` 加一个字段 `env_file`（这次读了哪个文件）。新函数 `read_env_file(path)`。`load(字典)` 的行为不变。测试一律不读（`tests/conftest.py` 把 `QUANTLAB_ENV_FILE` 设成空）。仓库根目录加 `.env.example` | 以前没有任何代码读 `.env`，文档却写着"密钥在 `.env`"；本机一直靠默认值在跑，所以没人发现。准备接管线上时发现本机 `.env` 里数据库的变量名都是错的（`NEON_URL`） | **行为变了，只影响本机**：`.env` 里配了 `QCLAB_DATABASE_URL` 的话，本机每条命令和 notebook 都会连那个库（研究记录会登记进去）；所以 `.env` 建议填 dev 分支，线上库放另一个文件用 `QUANTLAB_ENV_FILE` 显式指定。云上和测试不受影响。只加不改 |
| 2026-11-21 | **K1：云上的 `code_version` 改记 Cloud Run 的修订版本名**。`QUANTLAB_CODE_VERSION` 没配、或者是镜像里的默认值 `dev` 时，取 Cloud Run 自动设置的 `K_REVISION`（如 `api-quant-lab-00003-abc`）；都没有才取 git。明确配了 `QUANTLAB_CODE_VERSION` 的照旧用它。同时删掉 `deploy/cloudbuild.yaml` 和 `deploy/setup.sh` | Allen 2026-11-21 定：服务全部在 Cloud Run 控制台手动管理和发布，不用仓库里的自动部署配置。控制台的构建不往镜像里写提交号，不改的话每条运行记录的代码版本都是 `dev`，查不到是哪版代码算的 | 运行记录里 `code_version` 的写法变了：以前是 7 位提交号，以后云上是修订版本名（在控制台的"修订版本"里能对上镜像和提交）。本机不变。已有的记录不动 |
| 2026-11-21 | **K9：`advisory_lock` 加参数 `keepalive`（默认 60 秒）**。拿着锁的这段时间，后台线程每隔 `keepalive` 秒在这条连接上发一次 `select 1`；`None` 不发。放锁时连接已经断了：不抛异常，打一行 `db.advisory_lock.lost` 的日志，并把连接标成已关 | 2026-11-21 第一次在云上真跑流水线（39 分钟）：拿着流水线锁的连接一直开着事务不做事，Neon 5 分钟后把它掐了（idle-in-transaction timeout）。锁中途就没了；跑完放锁时报错，评级都发布了接口却返回 500 | 只加不改，原来的调用不用动。每日流水线跑完不再返回 500；锁在整个运行期间有效，定时每 30 分钟调一次时不会有两个流水线同时跑 |
| 2026-11-22 | **K2、K6：因子表加 18 列**（短期交易信号的技术因子，名单见 K2）。`Factor` 加字段 `volume_bars`、`@factor` 加同名参数；`Inputs` 加 `dollar_volume`（最近几天每天的成交额，宽表）。`build_features` 的签名不变，`names=None` 时多算这 18 列 | issue #145 第一项：研究原型（`quantlab/research/tech.py`）里过线的模型要每天出信号，特征得先按因子的规矩每天算出来。原型和正式实现不共用计算，测试里逐个对答案 | 只加不改。每日流水线的因子表从 8 个因子变成 26 个，真实数据上一天多花不到 1 秒；以前写的行这 18 列为空（读的时候按列名对齐）。长期评级只读自己的 3 列，不受影响。`BASE_8` 预设写死了名单，也不变 |
| 2026-11-22 | **K7：加“训练出来的模型”**。新模块 `quantlab/models/_trained.py`（模型文件的格式、存取、numpy 打分）；第一个这样的模型 `short_v1`（产品 `grades_short`，25 个因子，5 个 LightGBM 取平均）。模型文件在 `<数据目录>/models/<版本>/model.json.gz`，写了就不改，模块里写死 sha256。这类模型的 `score` 会读自己的文件（“纯函数”的例外）。新命令 `ql study short-train <版本>` | issue #145 第二、三项：短期交易信号的模型是训练出来的，原来的契约只能放公式。Allen 2026-11-22 定了存法：放数据目录、一次训练一个版本、先手动每季度一次 | 只加不改。`models.all_versions()` 多了 `short_v1`；`grades_short` 还没有登记模型、没有角色，流水线不会跑它，`/v1/short` 也还没开。云上的桶里还没有模型文件，要等发布通道那个 PR 之前传上去 |
| 2026-11-22 | **K8：短期交易信号的发布通道**。`validate` 加参数 `max_changed`（默认 0.4，和原来一样），各产品的上限在 `MAX_DAILY_CHANGED_BY_PRODUCT`：`grades_short` 是 60%。每日流水线：不要求有主模型的产品（现在只有 `grades_short`；名单是 `watchdog.PRODUCTS_WITH_PRIMARY` 以外的）没有主模型不再算失败，一个角色都没有就跳过。定时（`daily.yml`）每次两个产品都调 | issue #145：短期信号先以影子角色试跑。真实数据上它每天换档的中位数 26%、最高 45%，40% 的上限偶尔会把它拦下来 | 长期评级的规则和结果不变。`grades_short` 在登记模型、给角色之前什么都不跑。`/v1/short` 仍然没开，网站看不到 |
| 2026-11-22 | **K1、K15：后台改成邮箱加密码登录，页面搬到 Cloudflare**。`Settings` 加 `admin_email`、`admin_password`（`QUANTLAB_ADMIN_EMAIL`、`QUANTLAB_ADMIN_PASSWORD`）。`POST /api/login` 的请求体从 `{token}` 改成 `{email, password}`；连着输错 5 次锁 15 分钟（429）。`/api/*` 仍然接受 `Authorization: Bearer <令牌>`。新增 `web/worker/`、`web/wrangler.jsonc`：一个 Cloudflare Worker 托管页面、把 `/api/*` 转发到 Cloud Run | Allen 2026-11-22：线上也要能看后台，只有他一个人登录；部署照 quant-trading（Cloudflare 在前，Cloud Run 只跑接口），一个 Worker | **改了已有的接口**：`/api/login` 不再接受令牌（只有后台页面在用，页面一起改了）。只配了令牌没配密码时页面登录不了，不会变成不用登录。`/v1`、`/tasks` 不变。本机不配邮箱密码照旧不用登录 |
| 2026-11-22 | **K8、K15：策略的登记表，后台按策略分两层**。新模块 `quantlab/products/registry.py`：每个交易策略（产品）一项。原来写死在几处的名单都改成读它：`products.grades.PRODUCTS`、`MAX_DAILY_CHANGED_BY_PRODUCT`、`watchdog.PRODUCTS_WITH_PRIMARY`、后台的总览和运行。内部接口加 `GET /api/products`；`GET /api/studies` 加参数 `product`，每行和每组多一个字段 `product`。后台的地址改成 `/s/<策略>/…`（概况、评级、模型、研究、回测和算法、运行），共用的是 `/data`、`/factors`、`/daily`；旧地址会跳到新地址 | Allen 2026-11-22：先有策略列表（长期、短期，以后可能更多），评级、任务、版本、回测在单个策略里面；数据集和因子库是所有策略共用的 | 只加不改，各名单的值和原来一样，评级的生成、发布、`/v1` 不受影响。加一个策略 = 在登记表里加一项。后台里原来的“策略”页（`strategies/` 下的算法文件）改叫“算法”，放在各策略的回测下面 |
| 2026-11-22 | **只用线上一个库；K8 加回补**。本机的 `.env` 直接填线上库，`scripts/dev.sh` 不再读 `~/.quantlab/dev.env`。新函数 `products.grades.job.backfill(connect, store, product, days, models=None, *, code_version, execution=None, on_day=None)` 和命令 `ql grades backfill --from --to [--product] [--models]`：给过去的评级日补发评级，每一天当场按时点规则算因子（不写数据目录），再走 `run_model` | Allen 2026-11-22：数据量和业务还不稳定，暂时不要 dev 库；新主模型要有一年的历史，不等每天攒 | 本机的命令、notebook、本机后台的写操作都直接作用到线上库（测试不受影响）。回补出来的是“按今天的数据版本重算的历史”：每天只看当时可知的数据，但发布时间是现在；已发布的日子不会改。只加不改 |
