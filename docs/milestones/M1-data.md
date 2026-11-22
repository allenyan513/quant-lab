# M1 数据接入

| | |
|---|---|
| 版本 | v0.3。**A 阶段（2026-11-18）、B 阶段（2026-11-19）已实现**，实现和下文方案的出入见第 11、12 节 |
| 一句话 | 从 FMP 拿数据，变成契约 K2 规定的表；每日增量更新、历史回填、质量检查和人工复核 |
| 前置 | M0 |
| 开发时不依赖 | M2–M6。测试用录下来的 FMP 响应样本，不调真的 FMP |
| 拥有 | `quantlab/data/{fmp,update,quality,backfill,sync,cli}.py`、`quantlab/data/ingest/`、`sql/030–039`、`tests/m1_data/` |
| 提供的契约 | K10（`update`、`run_checks`、`Reviews`、`suspects`、`set_verdict`）；产出符合 K2 的 core 层数据 |
| 规模 | 约 3,500 行代码加测试 |
| 必读 | [CONTRACTS.md](CONTRACTS.md) K1–K5、K10、K14、K16；[ARCHITECTURE.md](../ARCHITECTURE.md) 第 4 节；[M0-findings.md](M0-findings.md)（FMP 套餐的事实） |
| 参考的旧代码 | `legends/quant-lab/qf/data/fmp.py`、`fundamentals.py`、`update.py`、`caps.py`、`spikes.py`、`cap_reviews.csv`、`price_reviews.csv`；`legends/quant-lab/research/p06-data/`（FMP 的坑） |

## 1. 范围

### A 阶段（恢复线上要用）

- FMP 客户端。
- 八张表的接入：`securities`、`symbols`、`calendar`、`prices_daily`、`splits`、`dividends`、`market_cap`、`statements`。
- 首次装载：最近 3 年的价格和公司行为、最近 12 个季度的财报（够算三个因子和 60 天成交额，也够补发漏掉的日期）。
- 每日更新 `update()`。
- 阻断级检查。
- 命令：`ql data update`、`ql data status`、`ql data check`。

### B 阶段

- 其余表：`earnings`、`estimates`、`ratings`、`sectors`、`delistings`。
- 历史回填到 2006 年（或 FMP 有的最早一年），含导入旧缓存。
- 提醒级检查、可疑市值和价格、人工复核、证券对照的复核队列。
- 本地同步 `ql data pull`；清理旧版本 `gc`。

### 不做

- 因子和股票池（M2）。`market_cap`、`prices_daily` 只管存对，谁进股票池不归这里管。
- 云上资源和定时（M5）。M1 提供函数和命令，M5 负责在云上调它们。
- Web 上的复核页面（M6）。M1 提供 `suspects` 和 `set_verdict`。

## 1.5 M0 查到的 FMP 的事实（开工前必读）

来自 [M0-findings.md](M0-findings.md)。**下文和这里不一致的地方，以这里为准。**

1. **当天的数据用 `batch-quote`**：一次 1,000 只证券（3,000 只会超出网址长度），返回 `price`（收盘）、`open`、`dayHigh`、`dayLow`、`volume`、`marketCap`、`previousClose`、`timestamp`。全市场约 7 次调用。`eod-bulk` 和 `profile-bulk` 不能用（402）。
2. 所以 5.2 节的"每天重取最近 5 个交易日"改成：当天的数据来自 `batch-quote`；用逐只的历史接口重取最近 5 天，每天只轮 1/5 的证券（按 `sid % 5`）。5.4 节的市值也可以直接用 `batch-quote` 的 `marketCap`（或 `market-capitalization-batch`），不必自己用股本乘价格；股本由 `marketCap ÷ price` 反推。
3. **盘中的半截数据**：历史价格接口在盘中就已经有"今天"这一行，`batch-quote` 盘中返回的也是即时价。`update()` 只在收盘之后（K5 的 `close_time`）才接受当天的数据，并用 `batch-quote` 的 `timestamp` 确认报价时间在收盘之后；不满足就抛 `DataNotReady`。收盘数据几点稳定下来还没测，M1 第一次接真实数据时在 16:30、17:30、18:30、20:00 各看一次，把结论写回 M0-findings.md 第 6 条。
4. **不复权接口的字段名带 `adj`**：`historical-price-eod/non-split-adjusted` 返回 `adjOpen`、`adjHigh`、`adjLow`、`adjClose`、`volume`，内容是真实的原始价和原始成交量（AAPL 2005-01-03 收盘 63.28）。`full` 接口返回的 `open`/`close` 反而是拆股复权后的。按内容映射，别被名字带偏。
5. **每次调用最多 5,000 行**（范围内最近的 5,000 行），价格和市值历史都是。回填按不超过 19 年一段取。不带 `from`/`to` 时只返回最近 5 年（价格）或 3 个月（市值）。
6. 历史深度：价格 1970–1980 年代起，季度报表 1985 年起，市值 2000 年起。回填到 2006 年没有问题。
7. 报表的 `acceptedDate` 是 `2026-11-03 08:05:15` 这样的美东时间，另有 `filingDate`、`fiscalYear`、`period`（`Q1`–`Q4`）。
8. `earnings`（`date`、`epsActual`、`epsEstimated`、`revenueActual`、`revenueEstimated`、`lastUpdated`）**没有盘前盘后**，`when` 留空。
9. **`analyst-estimates` 没有历史维度**：每个报告期一行当前值。所以 `estimates` 表只从上线那天起每天存快照，历史部分不入库。`grades`（逐条升降级，带日期和机构）有历史，进 `ratings` 表。
10. `splits` 返回 `numerator`、`denominator`（`ratio = numerator ÷ denominator`）；`dividends` 返回 `dividend`（原始的每股金额，用这个）和 `adjDividend`。有 `splits-calendar`、`dividends-calendar`、`symbol-change`。
11. `profile` 有 `cik`、`isin`、`cusip`、`isEtf`、`isFund`、`isAdr`、`isActivelyTrading`、`ipoDate`、`exchange`、`sector`、`industry`。`company-screener` 按"美国、三大交易所、在交易、不是 ETF 和基金"筛出约 4,200 只；注册地不在美国但在美国主板上市的普通股（不是 ADR）不在这个结果里，证券列表要另用 `stock-list` 加 `profile` 补上。
12. `delisted-companies` 能翻页（每页 100 条），至少回到 2025 年 7 月，第 300 页已经空了；做退市表时探到底。雷曼这类 2020 年以前死掉的公司，价格和报表都是空的。
13. 套餐在 2026-11-18 升级了，密钥和网站共用，额度不用担心（Allen）。升级后批量接口仍然是 402。具体的每分钟上限当时没有查到，`QUANTLAB_FMP_RATE` 从 300 起步。**2026-11-21 Allen 确认：套餐的上限是每分钟 750 次**，云上改成 600（和网站共用，留余量）。实测流量：一只证券 20 年的日线约 0.85 MB，全部季度报表约 0.8 MB。

## 2. 模块

```
quantlab/data/
├── fmp.py              FMP 客户端：限速、重试、流量记账、原始响应留档
├── ingest/
│   ├── __init__.py     Ingestor 协议；INGESTORS 列表
│   ├── securities.py   证券主表、代码历史、编号分配
│   ├── prices.py       日线、日历
│   ├── actions.py      拆股、分红
│   ├── caps.py         市值
│   ├── statements.py   三张报表合成一行、known_date、版本
│   ├── earnings.py     B
│   ├── estimates.py    B
│   ├── ratings.py      B
│   └── sectors.py      B
├── update.py           每日更新的编排（契约 K10）
├── quality.py          检查、可疑值、复核（契约 K10）
├── backfill.py         历史回填、导入旧缓存（B）
├── sync.py             本地同步、清理（B）
└── cli.py              ql data …
```

设计原则：**每个接入器分成"取"和"转"两半。**

- `fetch`：调 FMP，返回原始的 JSON（顺手留档）。有副作用，不好测。
- `transform`：把原始 JSON 变成符合表结构的 DataFrame。**纯函数**，所有清洗规则都在这里，用录下来的样本测。

## 3. FMP 客户端

`quantlab/data/fmp.py`。从旧 `qf/data/fmp.py` 改：去掉本地文件缓存（raw 层代替它），换成 `httpx`，加留档。

```python
BASE = "https://financialmodelingprep.com/stable/"

class Restricted(QuantLabError):
    """套餐不包含这个接口（HTTP 402）。"""

class FmpClient:
    def __init__(self, api_key: str, rate: int = 120, budget_bytes: int = 10 * 1024**3,
                 usage_path: Path | None = None, recorder: Callable[[str, dict, object], None] | None = None,
                 transport: httpx.BaseTransport | None = None):
        """rate：每分钟最多几次。budget_bytes：30 天滚动流量上限，超了抛 BudgetExceeded。
           usage_path：流量账本（<data_root>/raw/fmp/_usage.json）。recorder：每个成功的响应调一次，用来留档。
           transport：测试时传 httpx.MockTransport。"""
        self._http = httpx.Client(base_url=BASE, timeout=60, transport=transport)
        self._bucket = _TokenBucket(rate)             # 线程安全；get_many 的多个线程共用
        self.calls, self.bytes = 0, 0

    def get(self, endpoint: str, **params) -> list | dict:
        for attempt in range(RETRIES):
            self._bucket.take()
            r = self._http.get(endpoint, params={**params, "apikey": self._key})
            if r.status_code == 402:
                raise Restricted(endpoint)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(min(60, 2 ** attempt * 2))       # 2、4、8、16、32 秒
                continue
            r.raise_for_status()
            self._account(len(r.content))
            data = r.json()
            if isinstance(data, dict) and "Error Message" in data:
                raise FmpError(endpoint, data["Error Message"])
            if self._recorder:
                self._recorder(endpoint, params, data)
            return data
        raise FmpError(endpoint, f"重试 {RETRIES} 次后仍然失败")

    def get_many(self, endpoint: str, params_list: list[dict], workers: int = 8,
                 on_error: Literal["raise", "skip"] = "skip") -> list[tuple[dict, list | dict | None]]:
        """并发取。skip：单个失败记日志并返回 None，不影响其他的（每日更新里一只证券取不到不该让整个更新失败）。"""
```

### 用到的接口

接口名和字段名以 FMP 的文档和 `M0-findings.md` 为准。下表是按 stable API 写的预期：

| 用途 | 接口 | 调用方式 |
|---|---|---|
| 证券列表 | `stock-list`；`company-screener`（美国三大交易所、在交易的） | 每天各 1 次 |
| 公司资料（CIK、是否 ADR / ETF / 基金、交易所、行业） | `profile` | 新证券各 1 次；全量每 30 天轮一遍。有 `profile-bulk` 就用批量 |
| 代码变更 | `symbol-change` | 每天 1 次 |
| 退市 | `delisted-companies` | 每天取第 1 页 |
| 日线（原始价） | `historical-price-eod/non-split-adjusted` | 每只证券 1 次；有 `eod-bulk` 就每天 1 次 |
| 日线（分红复权，只用来核对） | `historical-price-eod/dividend-adjusted` | 抽样：每天 200 只 |
| 拆股 | `splits`；`splits-calendar` | 日历每天 1 次；有事件的证券各 1 次 |
| 分红 | `dividends`；`dividends-calendar` | 同上 |
| 市值 | `historical-market-capitalization` | 见 5.4 节 |
| 报表 | `income-statement`、`balance-sheet-statement`、`cash-flow-statement`，`period=quarter` 和 `annual` | 见 5.5 节 |
| 财报日历 | `earnings-calendar` | 每天 1 次（前后各 7 天） |
| 分析师预期 | `analyst-estimates` | B |
| 评级变动 | `grades-historical` | B |

"有批量就用批量"的写法：每个接入器的 `fetch` 先试批量接口，抛 `Restricted` 就退回逐只取，并把结果记住（这次运行里不再试）。

## 4. 证券编号

`ingest/securities.py`。这是数据层里最容易出错的一块：FMP 只认代码，代码会变、会重用。

```python
def assign(existing_sec: pd.DataFrame, existing_sym: pd.DataFrame, listing: pd.DataFrame,
           changes: pd.DataFrame, day: date) -> tuple[pd.DataFrame, pd.DataFrame, list[dict]]:
    """把 FMP 今天的证券列表对上已有的编号，返回 (新的 securities, 新的 symbols, 要人看的问题)。纯函数。

    规则，按顺序：
    1. listing 里的代码 == 某只证券当前在用的 symbol_fmp → 就是它。
    2. 否则，symbol-change 里说这个新代码是由旧代码改来的，且旧代码对得上一只证券
       → 同一只证券：旧代码那行 end_date = 变更日的前一天，新加一行。
    3. 否则，CIK 和 share_class 都对得上一只"当前代码已经从 listing 里消失"的证券
       → 当作改代码处理，并记一个问题（kind="symbol_change_inferred"）让人确认。
    4. 否则 → 新证券：发下一个 sid（现有最大值 + 1），记一个问题（kind="new_security"），不阻塞。
    已有证券今天不在 listing 里：不动它。连续 5 个交易日没有价格后，由 prices 接入器写 last_date。
    """
```

- `sid` 从 1 开始，按首次出现的顺序发。基准 ETF（SPY、RSP、IWM、QQQ）在首次装载时最先建，`sid` 固定为 1–4。
- `symbol_pub`：`symbol_fmp` 里的 `-` 换成 `.`（`BRK-B` → `BRK.B`）。这是唯一的规则。集成时拿它和线上数据库里网站见过的代码对一遍（I1 的对比报告）。
- `company_id`：有 CIK 用 CIK（去掉前导零后转字符串再补到 10 位，统一写法），没有用 `S<sid>`。CIK 为全零的当作没有。
- `share_class`：同一个 CIK 下有多只普通股时，从代码后缀或名字里取（`A`、`B`、`C`）；只有一只时为空。
- `security_type`：`isEtf` → `etf`；`isFund` → `fund`；名字或代码表明是优先股、权证、单位的 → `preferred` / `other`；其余 `common`。`is_adr` 取 `isAdr`。
- 发现问题不抛异常，写进 `data_issues`（契约 K14），更新照常进行。

## 5. 各张表怎么接

### 5.1 `calendar`

- 一天算交易日的条件：SPY 这天有价格。
- `is_half_day` 取 `exchange_calendars`（K5）。
- 检查：和 K5 的日历在重叠日期上一致，不一致是阻断级问题（要么 FMP 漏了一天，要么日历库没更新）。

### 5.2 `prices_daily`

- 存不复权接口返回的开高低收和成交量。`known_date = date`。
- 每天：补到今天，并重取最近 5 个交易日（FMP 会事后更正）。重取的值和已存的不同就覆盖，并计数（提醒级检查显示改了多少）。
- 没有价格的日子不写行（不填充）。
- 如果 M0 查出不复权接口不可用：改成存拆股复权价，用 `splits` 反推原始价（`原始价 = 拆股复权价 × 这天之后所有拆股比例之积`）。这个变换在 `transform` 里，下游不受影响。

### 5.3 `splits`、`dividends`

- 用日历接口发现"最近有事件的证券"，再对这些证券取完整的历史，按主键合并。
- `known_date`：拆股是生效日，分红是除息日。两者都是事件当天已经公开的信息。不是交易日的顺延到下一个交易日。
- 检查（阻断级）：拆股日那天，`原始收盘价 × ratio ÷ 前一天原始收盘价` 应该在 0.5–2 之间。不在范围内说明拆股没记对或价格其实已经复权了。

### 5.4 `market_cap`

每天对每只证券调一次历史市值接口太贵（又是 6,000 次）。做法：

- **每天**：`market_cap = 当天原始收盘价 × shares`，`shares` 用这只证券最近一次从 FMP 取到的股本。
- **重取 FMP 的市值历史**（同时更新 `shares`）的时机：新证券；有拆股；有新财报；距上次重取超过 30 天（把全部证券按 `sid % 20` 分成 20 组，每个交易日轮一组）。
- 重取到的 FMP 值和自己算的差超过 20% 的，记进可疑市值（5.7 节），**不自动替换**。

### 5.5 `statements`

`ingest/statements.py`。规则从旧 `qf/data/fundamentals.py` 搬，加上版本。

```python
PLACEHOLDER_DAYS = 10        # 接收时间离报告期末不到 10 天 = 占位值
IMPUTE_DAYS = {"Q": 45, "A": 90}

FIELD_MAP = {                # 我们的列名 <- (报表, FMP 的字段名)。字段名以实际返回为准
    "revenue": ("income", "revenue"), "cost_of_revenue": ("income", "costOfRevenue"),
    "gross_profit": ("income", "grossProfit"), "operating_income": ("income", "operatingIncome"),
    "pretax_income": ("income", "incomeBeforeTax"), "income_tax": ("income", "incomeTaxExpense"),
    "net_income": ("income", "netIncome"), "ebitda": ("income", "ebitda"),
    "interest_expense": ("income", "interestExpense"), "rd_expense": ("income", "researchAndDevelopmentExpenses"),
    "sga_expense": ("income", "sellingGeneralAndAdministrativeExpenses"),
    "eps_diluted": ("income", "epsDiluted"), "shares_diluted": ("income", "weightedAverageShsOutDil"),
    "total_assets": ("balance", "totalAssets"), "total_current_assets": ("balance", "totalCurrentAssets"),
    "cash_and_equivalents": ("balance", "cashAndCashEquivalents"), "receivables": ("balance", "netReceivables"),
    "inventory": ("balance", "inventory"), "goodwill_intangibles": ("balance", "goodwillAndIntangibleAssets"),
    "total_liabilities": ("balance", "totalLiabilities"),
    "total_current_liabilities": ("balance", "totalCurrentLiabilities"),
    "short_term_debt": ("balance", "shortTermDebt"), "long_term_debt": ("balance", "longTermDebt"),
    "total_debt": ("balance", "totalDebt"), "total_equity": ("balance", "totalStockholdersEquity"),
    "minority_interest": ("balance", "minorityInterest"), "retained_earnings": ("balance", "retainedEarnings"),
    "cfo": ("cashflow", "netCashProvidedByOperatingActivities"), "capex": ("cashflow", "capitalExpenditure"),
    "fcf": ("cashflow", "freeCashFlow"), "depreciation": ("cashflow", "depreciationAndAmortization"),
    "stock_comp": ("cashflow", "stockBasedCompensation"), "dividends_paid": ("cashflow", "commonDividendsPaid"),
    "buybacks": ("cashflow", "commonStockRepurchased"),
}


def transform(sid: int, freq: str, income: list, balance: list, cashflow: list, sessions: list[date]) -> pd.DataFrame:
    """三张表按报告期末对齐，合成一行一期。只有三张表都有的期才要。纯函数。"""
    frames = {k: pd.DataFrame(v).set_index("date") for k, v in
              (("income", income), ("balance", balance), ("cashflow", cashflow)) if v}
    if len(frames) < 3:
        return _empty()
    periods = frames["income"].index.intersection(frames["balance"].index).intersection(frames["cashflow"].index)
    out = pd.DataFrame({"period_end": pd.to_datetime(periods).date}, index=periods)
    for col, (stmt, field) in FIELD_MAP.items():
        out[col] = pd.to_numeric(frames[stmt].reindex(periods).get(field), errors="coerce")
    inc = frames["income"].reindex(periods)
    out["fiscal_year"] = pd.to_numeric(inc["fiscalYear"], errors="coerce").astype("Int32")
    out["fiscal_period"], out["currency"] = inc["period"], inc["reportedCurrency"]

    # 何时可知：三张表里最晚的接收时间
    accepted = pd.concat([pd.to_datetime(f.reindex(periods)["acceptedDate"], errors="coerce")
                          for f in frames.values()], axis=1).max(axis=1)
    gap = (accepted.dt.normalize() - pd.to_datetime(out["period_end"])).dt.days
    imputed = accepted.isna() | (gap < PLACEHOLDER_DAYS)
    accepted = accepted.mask(imputed, pd.to_datetime(out["period_end"]) + pd.Timedelta(days=IMPUTE_DAYS[freq]))
    out["accepted_at"], out["known_imputed"] = accepted, imputed
    out["known_date"] = [known_session(ts, sessions) for ts in accepted]
    out["sid"], out["freq"] = sid, freq
    return out.reset_index(drop=True)


def known_session(accepted_at: datetime, sessions: list[date]) -> date:
    """接收时间之后的第一个收盘：16:00 以前接收的是当天（当天是交易日的话），之后的顺延到下一个交易日。
       sessions 之外的未来日期用 K5 的 next_session。"""


def merge_versions(existing: pd.DataFrame, fresh: pd.DataFrame, day: date, tolerance: float = 1e-6) -> pd.DataFrame:
    """把新取到的报表并进已有的，返回要追加的行。纯函数。
       - 新的报告期：版本 1，known_date 用 transform 算出来的。
       - 已有的报告期，任何一个科目和已存的最新版本相差超过 tolerance（相对值）：
         追加一行，版本 +1，known_date = day（我们发现它变了的那天），accepted_at 不变。
       - 没变：不写。"""
```

每天取哪些公司的报表：

1. 财报日历里过去 3 天公告了的。
2. 最新一期的报告期末已经过去 100 天以上、而且最近 3 天没查过的（逾期未报）。
3. 轮查：全部证券按 `sid % 60` 分 60 组，每个交易日查一组（发现重述）。

每家公司每次取最近 12 个季度和 4 个年度。

**历史数据的版本**：首次装载和回填时，所有报表都是版本 1，`known_date` 来自 FMP 现在给的接收时间。这意味着回填的历史里看不到重述，这个偏差写进数据目录的说明里（PRD 5.3 节）。

### 5.6 B 阶段的表

| 表 | 要点 |
|---|---|
| `earnings` | `known_date` = 公告日后第 2 个交易日。`when` 从 FMP 的时间字段取；没有就空 |
| `estimates` | **每天存一份快照**，`date` 是抓取日。回填的历史部分是否时点正确看 `M0-findings.md` 第 5 项；不是的话历史部分不入库，只从上线那天开始积累 |
| `ratings` | 事件表，按 (`sid`, `date`, `firm`) 合并 |
| `sectors` | 每天比较 `profile` 的行业和已存的最新一行，变了才加一行 |
| `delistings` | 连续 5 个交易日没有价格 → 写 `securities.last_date` 和一行 `delistings`。`kind`：FMP 的退市列表里有就取它的原因，否则按旧规则推断（退市前股价低于 $1 或 6 个月跌一半以上 = `delisted`，否则 `acquired`） |

### 5.7 可疑值和人工复核

规则从旧 `caps.py`、`spikes.py` 搬，只负责**找出来**，不自动改：

- **可疑市值**：市值 > 3 × 股本 × 价格且换手率低于 1%；或市值相对前一天跳了 1.5 倍以上而价格没跳。只看市值 $10 亿以上的。
- **可疑价格**：单日涨跌超过 50% 且第二天回到原来的 20% 以内。只看市值 $10 亿以上的。

`suspects()` 返回还没有判决的。`set_verdict()` 写 `data_reviews`。`DbReviews`（`Reviews` 的数据库实现）给 `DataPortal` 用：判为"错"的市值和价格在读取时被剔除。

`ql data import-reviews`：把 `legends/quant-lab/qf/data/cap_reviews.csv` 和 `price_reviews.csv` 导入 `data_reviews`。旧表里是 CIK 和代码，要通过 `symbols` 对成 `sid`，对不上的列出来。

## 6. 每日更新

`quantlab/data/update.py`，契约 K10。

```python
def update(store: Store, day: date, settings: Settings, reviews: Reviews | None = None) -> UpdateReport:
    done = updated_through(store)
    if done is not None and done >= day:
        return _report_of_current(store, done)                 # 幂等：已经更新过了

    txn = store.begin(note=f"每日更新 {day}")
    fmp = FmpClient(settings.fmp_api_key, settings.fmp_rate, int(settings.fmp_budget_gb * 1024**3),
                    usage_path=store.root / "raw/fmp/_usage.json", recorder=_Recorder(txn))
    ctx = Context(store=store, txn=txn, fmp=fmp, day=day, sessions=_sessions(store))
    rows = {}
    try:
        for ingestor in INGESTORS:                             # 顺序见架构文档 4.7 节
            if ingestor.stage == "B" and not ingestor.enabled(store):
                continue
            rows.update(ingestor.run(ctx))                     # 取 → 转 → txn.append
        if not _has_day(ctx, day):
            raise DataNotReady(f"FMP 还没有 {day} 的收盘数据（有价格的证券 {ctx.priced_today} 只，"
                               f"前一天 {ctx.priced_prev} 只）")
        staged = _staged_view(store, txn)                      # 一个能读到未提交内容的只读视图，给检查用
        checks = run_checks(staged, day)
        if any(c.level == "block" and not c.ok for c in checks):
            raise DataCheckFailed(checks)
        version = txn.commit()
    except Exception:
        txn.abort()
        raise
    return UpdateReport(day, version, rows, checks, fmp.calls, fmp.bytes)
```

要点：

- **`DataNotReady` 的判断**：SPY 有 `day` 的价格，并且今天有价格的证券数不低于前一天的 90%。不满足就不提交，流水线下次再试。
- **检查在提交之前跑**，跑的是"假如提交了会是什么样"。`_staged_view` 的实现：把事务里改过的分区和清单里没改的分区拼成一个临时的 `Store`（一份只在内存里的清单）。
- **原始响应留档**：`_Recorder` 把每个响应攒在内存里，按接口分组，`commit` 前通过 `txn.raw()` 写成每个接口一个压缩文件。`abort` 时丢弃。
- **单只证券取不到**不让整个更新失败（`get_many` 的 `skip`）。失败的数量进报告；超过 2% 是阻断级检查不过。
- **数据库**：`update()` 本身不碰数据库。把检查结果写进 `data_checks`、记运行记录是调用方（M5 的流水线）的事。这样 `update()` 在本地没有数据库时也能跑。

## 7. 检查

`quantlab/data/quality.py`。每项检查是一个小函数，返回 `CheckResult`。

| 名字 | 级别 | 内容 |
|---|---|---|
| `calendar.matches_exchange` | 阻断 | 数据里的交易日和 K5 的日历一致 |
| `prices.has_day` | 阻断 | SPY 有今天的价格 |
| `prices.coverage` | 阻断 | 今天有价格的证券数 ≥ 前一天的 90% |
| `prices.fetch_failures` | 阻断 | 取不到的证券 ≤ 2% |
| `keys.unique` | 阻断 | 每张表主键不重复（`Txn.write` 已保证，这里再查一次跨分区的） |
| `known.not_null` | 阻断 | `known_date` 无空值，且都是交易日 |
| `splits.consistent` | 阻断 | 5.3 节的拆股检查 |
| `caps.coverage` | 阻断 | 有价格的普通股里 ≥ 95% 有市值 |
| `rows.jump` | 提醒 | 每张表行数的日变化在历史波动的范围内 |
| `prices.restated` | 提醒 | 重取的 5 天里被 FMP 改过的行数 |
| `adjust.matches_fmp` | 提醒 | 抽样 200 只，自己推的全复权日收益和 FMP 分红复权价的日收益，差超过 0.5% 的比例 |
| `statements.fresh` | 提醒 | 财报日历里 3 天前公告的公司，已有报表的比例 |
| `caps.suspects`、`prices.suspects` | 提醒 | 未复核的可疑值数量 |
| `issues.open` | 提醒 | `data_issues` 里未处理的数量 |

`detail` 用中文写，带数字，例如："今天有价格的证券 5,812 只，前一天 5,820 只（99.9%）"。

## 8. 回填和同步（B）

### 回填

`quantlab/data/backfill.py`，命令 `ql data backfill --from 2006-01-01 [--tables …] [--daily-budget-gb 2]`。

- 按证券分批，每批（200 只）一个事务、一次提交。这样中断了能接着跑，已提交的不重做。
- 进度记在 `<data_root>/raw/_backfill.json`：每张表做到了哪只证券。
- 每天的流量有上限（参数），到了就停，第二天再跑。
- 回填只写比已有数据**更早**的日期，不动每日更新写的部分。
- 回填期间每日更新照常跑：两者靠数据库的同一把锁互斥（M5 负责加锁），回填每批之间放一次锁。

导入旧缓存：`ql data import-legacy <legends/quant-lab/data/fmp_cache 的路径>`

- 旧缓存是每个接口一个目录、每次调用一个 gzip JSON。
- 报表、市值、拆股、分红、公司资料：读出来直接喂给对应接入器的 `transform`，和从 FMP 取到的走同一条路。
- 旧缓存里的价格是分红复权的，**不导入**。
- 旧缓存的抓取日期是 2026 年 9–10 月，所以导入的报表都按"版本 1"处理。

### 本地同步

`quantlab/data/sync.py`，命令 `ql data pull [--version V] [--tables …]`。

```python
def pull(remote: str, local: Path, version: str | None = None, tables: Sequence[str] | None = None) -> str:
    """remote 形如 gs://<桶名>。读远端的 CURRENT（或指定版本）和清单，下载本地没有的文件，最后写本地的 CURRENT。
       文件名带哈希，本地有同名文件就不用再下。先下文件、后写 CURRENT，中断了重跑即可。"""
```

`gc`：`ql data gc --keep-days 30`。列出要保留的清单（最近 30 天的全部，更早的每月最后一份），收集它们引用的文件，删掉 `core/`、`features/` 下不在这个集合里且超过 7 天的文件。先打印要删什么，加 `--yes` 才真删。

## 9. 测试

全部在 `tests/m1_data/`，不调真的 FMP。

- **样本**：`tests/m1_data/samples/` 下放手工精简过的 FMP 响应（每个接口几家公司、几行）。样本里**不放真实的数值**，结构照真的写，数字编造。包含这些情况：占位的接收时间、16:00 之后接收、三张表缺一张、某科目为空、重述、拆股、合股、改代码、同一 CIK 两只股票、空 CIK。
- **`transform` 的测试**：每个接入器，样本进、表出，断言列、类型、`known_date`。
- **编号分配**：四条规则各一个测试；代码被另一家公司重用的情况；结果是确定的（同样输入同样输出）。
- **版本合并**：新报告期、没变、变了、变化小于容差。
- **`update` 的端到端测试**：用 `httpx.MockTransport` 做一个假的 FMP（从一份假数据里按日期吐响应），对一个 `fresh_store` 连续更新 3 天：
  - 每天提交一个版本，行数对。
  - 同一天调两次，第二次不提交。
  - 假 FMP 当天没数据 → `DataNotReady`，`CURRENT` 没变。
  - 假 FMP 的拆股不一致 → `DataCheckFailed`，`CURRENT` 没变。
  - 中途抛异常 → `CURRENT` 没变。
  - 更新后用 `DataPortal` 读，时点性质成立。
- **限速和重试**：假的传输层先返回 429 再成功；并发下每分钟不超过上限。
- **需要真实 FMP 的检查**不放进 `pytest`：`ql data probe`（调几个接口，打印返回的字段和我们的 `FIELD_MAP` 对不上的地方）。首次接真数据时跑它。

## 10. 验收

### A 阶段

- [ ] 八张表的接入器，`transform` 各有样本测试。
- [ ] `update` 的端到端测试全部通过。
- [ ] 用真实的 FMP 做一次首次装载（3 年），`ql data check` 阻断级全过；`ql data probe` 没有对不上的字段。
- [ ] 连续 3 个交易日对真实数据跑 `ql data update`，各自成功提交。记录每次的调用次数、流量、用时，写进 PR 说明。
- [ ] 装载后的数据通过 `DataPortal` 能算出 AAPL 最近四个季度的收入之和，和财报对得上（人工核对一家公司）。
- [ ] `symbol_pub` 对 `BRK-B`、`BF-B` 这类代码转换正确。

### B 阶段

- [x] 五张表的接入器和测试（`tests/m1_data/test_phase_b.py`）。
- [x] 回填能中断后续跑（测试里按流量上限停下再续跑）；对真实数据回填到 2006 年（第 12 节）。数据目录说明是 `docs/data-catalog.md`（`ql data catalog` 生成）。
- [x] 旧缓存导入完成，报告导入了多少、对不上多少（第 12 节）。
- [ ] 旧的两张复核表导入：代码和测试做完了，在本机临时数据库上对真实的 sid 演练过（第 12 节）；**导入线上库要等迁移 030 随接管线上（M5）上去、Allen 点头**。
- [ ] `ql data pull`：从一个目录拉的测试通过，和远端的版本名一致、核对校验和；**从真的存储桶拉没测，桶还没建（M5）**。
- [x] `gc` 在测试里只删该删的。
- [x] 提醒级检查全部实现，`detail` 是带数字的中文。

## 11. A 阶段的实现记录（2026-11-18）

### 做了什么

| 文件 | 内容 |
|---|---|
| `quantlab/data/fmp.py` | 客户端：限速（把调用均匀排开）、429 和 5xx 退避重试、30 天滚动流量记账、原始响应留档 |
| `quantlab/data/ingest/securities.py` | 证券的分类、发编号、改代码的匹配 |
| `quantlab/data/ingest/prices.py` | 价格、拆股和分红、市值 |
| `quantlab/data/ingest/statements.py` | 三张报表合一行、可知日期、版本 |
| `quantlab/data/load.py` | 首次装载和回填：分批提交，能中断后续跑 |
| `quantlab/data/update.py` | 每日更新（契约 K10） |
| `quantlab/data/quality.py` | 六项阻断级检查，一项提醒 |
| `quantlab/data/cli.py` | `ql data load / update / status / check` |
| `tests/m1_data/` | 81 个测试。`fake_fmp.py` 是一个假的 FMP：拿 M0 的假数据当"世界"，按 FMP 的接口和字段名吐出来；装载和更新的结果和世界逐项对比 |

### 和方案的出入

| 方案里写的 | 实际做的 | 为什么 |
|---|---|---|
| 当天的价格用 `batch-quote`，再轮着重取历史 | **价格只走一条路**：每天对全部在跟踪的证券调历史接口，重取最近 5 个交易日到今天 | `batch-quote` 盘后给的可能是盘后成交价，不是正式收盘价（没验证过）；历史接口给的是正式的日线。一条路还顺带解决了"FMP 事后更正"和"漏跑的日子自动补上"。代价是每天约 5,100 次调用（300 次/分钟下 17 分钟），额度不成问题 |
| 市值每天自己用"股本 × 收盘价"算，定期重取 | 市值和价格一样，每天对全部在跟踪的证券重取最近 5 个交易日到今天（`historical-market-capitalization`）；FMP 没给的日子用"沿用的股本 × 收盘价"补，遇到拆股自动乘比例 | 原来用 `market-capitalization-batch`（全市场约 7 次调用），2026-11-18 全市场核对时发现它和即时报价一样，有 14% 的证券和历史接口对不上（加拿大的银行是加元、BRK-B 只算 B 股、TSLA 多两成），改掉了。代价是每天多约 5,100 次调用 |
| 首次装载放在 `backfill.py` | 放在 `load.py`，B 阶段的回填也用它（换一个起始日期） | 首次装载和回填是同一件事 |
| 取季度和年度报表 | **A 阶段只取季度报表** | 三个因子只用季度数据；年度报表多一倍调用。B 阶段补 |
| 证券名单来自筛选器 | 筛选器加一张补充名单 `EXTRA`（9 个代码） | 筛选器对双重股权的公司只留一类股票（没有 GOOGL、FOXA 等）。拿旧系统 2026-11-19 的股票池核对出来的 |
| 新证券没有数量限制 | 一次更新最多接纳 100 只新证券（`MAX_NEW`），多的留到下次并记一个问题 | 试跑时发现：只装了一部分的数据仓库做每日更新，会把全市场当成新证券去装历史 |
| 证券的 `known_date` 是首次出现的那天 | 用 `profile` 里的上市日期；如果装到的第一个价格更早，就用那个 | 否则把时钟拨回过去时，`DataPortal` 里一只证券都看不到 |
| `update()` 把检查结果写数据库 | `update()` 不碰数据库，问题和检查结果都放在返回的报告里 | 契约 K10 的原意；本地没有数据库也能跑 |

### 只跟踪哪些证券

普通股（不含 ADR）和四只基准 ETF 取价格、市值、财报。ADR、优先股、权证、单位只在 `securities` 表里登记，不取数据：它们永远进不了股票池。别的 ETF 和基金根本不进名单。2026-11-18 的名单是 5,566 只股票，其中在跟踪的约 5,100 只。

### 在真实 FMP 上验证过的

小范围试跑（18 只证券，3 年）：

- 装载 136 次调用、6 MB、28 秒。六项阻断级检查全过；764 个交易日和纽交所的日历逐日对得上。
- 分类：TSM、ARM 认成 ADR，`BAC-PB` 认成优先股，`LOVIU` 认成单位，`BRK-B`、`BF-B` 的股票类别是 B，GOOG 和 GOOGL 是同一家公司。
- **复权**：自己用拆股和分红推的全复权价，和 FMP 的分红复权接口比，五只证券（含 NVDA 1 拆 10、WMT 1 拆 3、KO 的季度分红、SPY）763 个交易日里，日收益的最大差是 0.0002，期初的累计系数到小数点后四位都一样。
- 财报：AAPL 最近六个季度的报告期、接收时间、可知日期都对。
- 每日更新：数据到 11-12，更新到 11-17，补上了中间的 11-13 和 11-16；重复执行不产生新版本；盘中更新当天会被拒绝（退出码 2）。

### 还没做、没验证的

- **全市场的首次装载**在写这一节的时候正在跑，结果另外补记。
- **收盘数据几点到齐**（M0-findings 第 6 条）还没测：试跑都在盘中。现在的规则是收盘后 30 分钟才取当天的数据。
- 人工复核（`Reviews`）、可疑值、`data_issues` 的落库、提醒级检查的其余几项、`earnings` 等五张表、年度报表、本地同步、清理：都是 B 阶段。
- 补充名单 `EXTRA` 是手工维护的。B 阶段做成自动发现。

## 12. B 阶段的实现记录（2026-11-18）

### 做了什么

| 文件 | 内容 |
|---|---|
| `quantlab/data/ingest/earnings.py` | 财报公告：逐只的全部历史（`earnings`）、每日的财报日历（`earnings-calendar`）。可知日期 = 公告日后第 2 个交易日 |
| `quantlab/data/ingest/ratings.py` | 评级变动：逐只的全部历史（`grades`）、每日的最新评级新闻（`grades-latest-news`，翻到比上次早就停） |
| `quantlab/data/ingest/estimates.py` | 一致预期：每天存一份快照（`date` = 抓取日），轮着取，每只证券两周一次 |
| `quantlab/data/ingest/sectors.py` | 行业：变了才加一行；第一次看到的值从证券的 `first_date` 起算 |
| `quantlab/data/ingest/delistings.py` | 退市：价格断了 5 个交易日、名单里也没有了 → 写 `last_date` 和 `delistings` |
| `quantlab/data/update.py` | 每日更新接上五张表和年报；抽 200 只证券核对复权 |
| `quantlab/data/quality.py` | 阻断级加 `keys.unique`、`known.not_null`；提醒级全部；可疑值、判决（内存和数据库两种实现）、旧复核表的导入、检查结果和问题的落库、数据目录的说明 |
| `quantlab/data/backfill.py` | 回填（只补装载起点以前的，按表按批提交，能续跑，流量有上限）；导入旧缓存 |
| `quantlab/data/sync.py` | `ql data pull`（存储桶或目录，核对校验和，最后才切换 `CURRENT`）；`ql data gc` |
| `sql/030_data_quality.sql` | `data_checks`、`data_reviews`、`data_issues` |
| `tests/m1_data/test_phase_b.py` | 17 个测试：五张表的"转"、更新里的新几步（含一次退市）、可疑值和判决、数据库里的判决、旧复核表、回填和续跑、导入旧缓存、同步、清理 |

命令：`ql data backfill / import-legacy / suspects / review / import-reviews / pull / gc / catalog`。

### 和方案的出入

| 方案里写的 | 实际做的 | 为什么 |
|---|---|---|
| 回填放在 `backfill.py`，和首次装载分开 | 回填在 `backfill.py`，首次装载仍在 `load.py`；两者用同一套接入器 | 回填有"只补更早的、已有的不动"这条规矩，装载没有 |
| 回填的进度"每张表做到了哪只证券" | 每张表记做完了哪些 sid，外加回填的分界日（装载的起点） | 回填会把日历往前延，分界日不能每次重看日历的第一天 |
| 可疑值一天一行 | 连着几个交易日都可疑的合成一段，出一行（多 `last_date`、`days` 两列） | 一段错的市值常常连着几个月，一天一天判不现实；`set_verdict_range` 一次判一段 |
| 旧的市值复核表是按月的范围 | 导入时展开成范围里的每个交易日各一条判决；没有结束月的到导入那天为止 | 契约 K10 的判决是一天一条 |
| `delistings` 的 `kind` 取 FMP 退市列表的原因 | 一律按旧规则推断（价格低于 $1 或半年跌一半以上 = `delisted`，否则 `acquired`，价格不到 20 天 = `unknown`） | FMP 的退市列表只有代码和日期，没有原因，被收购的也在里面 |
| 行业每天比较 `profile` | 每天轮查 1/20 的证券，加上新证券（对名单时已经取过的 profile 直接用） | 全市场每天 5,000 次 `profile` 太多，行业很少变 |
| 一致预期每天存全市场 | 每天轮着取 1/10 的证券（季度、年度各一次调用） | 同上；研究预期修正，两周一份够用 |
| `issues.open` 由检查自己查 | `run_checks` 收一个 `open_issues` 参数，由调用方从数据库查好传进来 | `update()` 不碰数据库（第 6 节） |
| 拆股和分红的日子照 FMP 的 | 落在休市日的顺延到下一个交易日 | 回填出来一条 2001-09-12 的拆股，`known_date` 不是交易日 |
| 旧缓存里的市值也导入 | 不导入（回填时重取） | 市值要配原始价才能用，旧缓存里的价格是分红复权的 |

### 补充名单 `EXTRA` 没有做成自动发现

`stock-list` 只有代码和名字，没有 CIK，要对上"同一家公司的另一类股票"得对每个候选代码调一次 `profile`，
误报也多（同名的优先股、权证）。现在漏掉的就是那 9 个，手工维护的成本很低。以后发现新的漏网之鱼仍然加在 `EXTRA` 里。

### 在真实数据上做过的（2026-11-18 到 19）

**试跑**（10 只证券，含 AAPL、NVDA、WMT、CMG、AVGO、BRK-B、GOOG/GOOGL、PFE）：装载 → 带 B 阶段的每日更新 → 导入旧缓存 → 回填到 2006 年，全部通过。
回填到 2006 年后拿全复权日收益和 FMP 的分红复权价比了 5,252 个交易日：SPY、KO、BRK-B、CMG、GOOGL 最大日差 ≤ 0.0013；
AAPL、NVDA、WMT、AVGO 个别日子差 0.5%–0.8%；PFE 2020 年分拆 Viatris（分拆不在拆股和分红表里）20 年累计差 2%。

**全市场**（在正式数据 `data/` 的一份副本上做的，免得几个小时里和别人写 `data/` 冲突；什么时候换成正式的由 Allen 定）：

| 步骤 | 结果 |
|---|---|
| 导入旧缓存 | 缓存里 15,908 个代码，对上在跟踪的 4,208 个；写入季报和年报约 14 万行、公告 15 万行、评级 25 万行、拆股 4,000 多行、行业 500 行。85 秒，不调 FMP |
| 回填到 2006 年 | 5,171 只，2 小时 1 分，67,187 次调用，5.0 GB（600 次/分钟），取不到的 0 只。写入价格 1,198 万行、市值 1,191 万行、拆股和分红 9.6 万行、季报 2.2 万行、年报 1.3 万行、公告 6.8 万行、评级 4.8 万行、行业 4,420 行 |
| 之后 `ql data check` | 阻断级全过：2006-01-03 到 2026-11-18 共 5,253 个交易日和纽交所日历逐日对上；11 张表主键不重复；`known_date` 都是交易日 |

每年有价格的证券数从 2006 年的 1,896 只涨到 2026 年的 5,170 只（`docs/data-catalog.md`）。这就是幸存者偏差的样子：名单是今天还在交易的公司。

**旧的两张复核表**在本机临时起的 Postgres 上按真实的 sid 演练导入：60 条旧记录对上 41 条，展开成 16,158 条按天的判决（市值 "错" 8,514 条、"真" 7,643 条，价格 1 条）。
对不上的 19 条都是已经退市、合并或改名、不在今天名单里的公司（ARTH、DEN、BIORQ、WBD……）。

**回填中途发现、修在 A 阶段分支（#102）上的**：FMP 有 1954 年的拆股，比交易日历（1960 年起）还早，顺延到交易日时报错。
现在日历开始以前的拆股和分红不要。

### 还没做的

- 迁移 `030` 和旧复核表的导入还没上线上库（见验收清单）。
- 从真的存储桶 `ql data pull`（桶还没建）。
- 一致预期和退市表只在每日更新里产生：副本里还没跑过 B 阶段的每日更新，所以这两张表还是空的。
- 汇率表 `fx_daily`（契约 2026-11-19 加的）：下一步做。

## 13. 汇率表 `fx_daily`（2026-11-19）

契约见 CONTRACTS.md K2 和变更记录（Allen 2026-11-19 确认）。M2 用它把非美元的财报金额换成美元。

| 文件 | 内容 |
|---|---|
| `quantlab/data/ingest/fx.py` | 取 FMP 的 `historical-price-eod/light`，代码写 `USD×××`，存倒数（1 单位 ××× 值多少美元）；只留纽交所开市的日子 |
| `quantlab/data/update.py` | 每日更新：报表里出现过的币种重取最近 5 个交易日到今天；新出现的币种从 2006 年起取全部 |
| `quantlab/data/load.py`、`backfill.py` | 装载时带上；`ql data backfill --tables fx` 补历史（汇率表是新加的，所以不限于装载起点以前，只加还没有的行） |
| `quantlab/data/quality.py` | 提醒级 `fx.coverage`（用到的外币最近 5 个交易日都有汇率）、`fx.jumps`（一天变动超过 15%） |

和方案的出入：

- M2 文档里写的接口名 `forex-historical-price-eod-light` 在 FMP 上是 404，实际是 `historical-price-eod/light`（和股票同一个接口，代码写成 `USDCAD`）。
- 一次调用最多 5,000 行，外汇有的货币周末也有行，按股票的分段（一年 252 行）取会截掉最早的一两年。外汇按日历天分段（`fx.WINDOW`）。
- "单日变动超过 15% 进人工复核"：`data_reviews` 只有市值和价格两种（迁移 030 的约束），所以汇率的跳变只在提醒级检查里列出来，没有判决表。

在真实数据上：报表里用到 19 种外币（加元 125 家公司、人民币 35、欧元 31……越南盾、南非兰特各 1 家），
2006-01-03 到 2026-11-18 每种 5,221–5,253 个交易日（共 5,253 个），38 次调用。20 年里一天变动超过 15% 的只有一次：
瑞士法郎 2015-01-15（+22%，瑞士央行放弃汇率下限那天，是真的）。

## 14. 补上已经退市的公司（2026-11-19）

装载用的证券名单是那天还在交易的，2006 年以来退市的公司都不在，回测有幸存者偏差。`ql data add-delisted`
从 FMP 的退市名单（`delisted-companies`，171 页、17,093 条，只有代码、交易所、退市日，没有原因）补回来。

```
候选 = 退市名单里美国三大交易所的，每个代码只留最近一次退市；代码现在被在交易的证券用着的不要（FMP 按代码给数据，取到的会是现在那家）
每批 200 只：
  profile → ETF、基金不要；classify 不是普通股的不要（ADR、优先股、权证、单位、票据）
  价格（2006 年起到退市日）→ 退市日前 30 天里没有价格的不要（代码被重用了），退市日以后的截掉
  其实没退市的不要：同一个 CIK 另有一只普通股，价格日期和它重叠超过 30 天（not_really_gone）
  发新 sid；securities.last_date、symbols.end_date = 最后一个有价格的日子；delistings 按 kind_of 推断被收购还是真退市
  拆股、分红、历史市值、季报年报、财报公告、评级、行业，一批一个事务提交；进度在 raw/_delisted.json，能续跑
```

### 在真实数据上（在 `data/` 的副本上做的）

- 6,669 个候选，跑了 9 小时 55 分（中间电脑睡了 8 小时），约 7 万次调用、2.8 GB。
- 跑完核对时发现两类错收的，代码修好，副本上用一次性脚本按修好的规则删掉（和用修好的代码重跑结果一样）：
  1. **不是普通股的 1,330 只**：SPAC 的单位、权证、权利，票据，优先股，待发行股票。FMP 给退市证券的名字常常不写
     Units / Warrants（AACQU 就叫 Artius Acquisition Inc.），原来只看名字认不出来。现在 `classify` 按纳斯达克 5 个字母代码
     第五个字母的约定认（P、O、N、M 优先股；G、H、I、L 票据；R、T、U、V、W、Z 权利、单位、待发行、权证），例外只有 GOOGL。
     顺带查出在跟踪的证券里也有 9 只是这样（BCTXL、BCTXZ、BRRKU、FACTW、LATAW、OCSAW、QADRW、SCQCU、TMSWW），
     改了类型，不再取数据。
  2. **其实没退市的 636 只**：FMP 把改了代码的也算退市（MMC 改成 MRSH、FI 改成 FISV、MPW 改成 MPT、DISCA 并成 WBD），
     旧代码下还能取到全部历史，补进来就是同一家公司算两遍。按同一个 CIK、价格重叠超过 30 天认出来删掉。
     先后接上、不重叠的（FMP 改代码时把历史拆开了，约 80 只）留着：不重复，只是看起来像退市后又上了一家。
- 最后留下 **2,550 只退市证券**（推断被收购 2,045、真退市 485、不清楚 20），NOK、RUB 两种新币种的汇率也补上了。
  阻断级检查全过。例子：TWTR、ATVI、XLNX、CELG、SIVB、FRC、WFM、COL 都在，价格到退市日。
- 每年年底有价格的普通股（原来 → 现在）：2006 年 1,882 → 2,516，2015 年 2,650 → 3,782，2020 年 3,410 → 4,663，
  2022 年 3,959 → 5,426，2025 年 4,739 → 5,090。

### 还缺的

- **2021 年以前退市的大多还是缺的**。FMP 的退市名单 2021 年以后每年 900–3,500 条，2016–2020 年每年 100–230 条，
  2016 年以前加起来不到 80 条；TIF、EMC、YHOO、LNKD、RHT、孟山都、雷曼都不在名单里，也就没法按代码去取。
  要补全得另找名单（比如 SEC 的历史代码表），再看 FMP 按旧代码能不能取到价格。没做，等 Allen 定。
- 价格中间断了一年以上的退市证券十几只，有的可能是两家公司接在一起，没有自动处理（`docs/data-catalog.md` 已知偏差）。
- 推断的 kind（被收购 / 真退市）是按最后半年的价格猜的，FMP 不给原因。
