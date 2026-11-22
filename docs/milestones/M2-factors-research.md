# M2 因子和研究

| | |
|---|---|
| 版本 | v0.5。**A 阶段已实现（2026-11-18，PR #103）；B 阶段已实现（2026-11-18）**，和方案的出入见第 10 节。**I2 的两项已完成（2026-11-19）**，结果见第 12 节 |
| 一句话 | 股票池规则、因子库、因子表、模型，以及评估它们的尺子、读表接口和实验登记 |
| 前置 | M0 |
| 开发时不依赖 | M1、M3–M6。数据用 M0 的假数据 |
| 拥有 | `quantlab/factors/`、`quantlab/models/`、`quantlab/research/`、`research/`（notebook）、`sql/020–029`、`tests/m2_factors/` |
| 提供的契约 | K6（`build_features`、`write_features`）；K7（模型）；K12 的 `evaluation.json`；K14 的 `experiments` |
| 规模 | 约 2,500 行代码加测试 |
| 必读 | [CONTRACTS.md](CONTRACTS.md) K2（features）、K4、K6、K7、K12、K14；[PRD.md](../PRD.md) 4.1 节、第 7 节 |
| 参考的旧代码 | `legends/qc-lab/quantconnect/datasets/features.py`（因子公式）；`00_research/grading.py`、`01_grades_long/ruler.py`、`02_grades_short/short_ruler.py`（尺子）；`04_stock_grades/model_v2.py`、`model_v3.py`（模型） |

## 1. 范围

### A 阶段（恢复线上要用）

- 股票池规则 `us_top3000_adv1m`。
- 因子的登记机制和取数工具。
- 三个因子：`roic`、`earnings_yield`、`profit_stability`。
- `build_features`、`write_features`。
- 模型 `v4`、`v5`。
- 命令：`ql features build`。

### B 阶段

- 其余五个因子：`gross_profitability`、`low_volatility`、`momentum_12_1`、`reversal_1m`、`sue`。
- 尺子：面板和答案、评估、随机基准、短期评级的附加规则。
- 评估器：把一次回测的评级变成 `evaluation.json`。
- 读表接口、实验登记。
- 命令：`ql study`。
- 集成 I2 时：在真实数据上重跑"基准"和"单因子"两项研究。

### 不做

- `QuantBook` 和 QC 写法的任何东西（M3）。
- 发布评级（M4）。模型只管打分。
- 找短期因子。那是平台建好之后的研究。

## 2. 模块

```
quantlab/factors/
├── api.py            build_features、write_features、factor_names、month_starts（契约 K6）
├── registry.py       @factor、Factor、取数工具（ttm 等）
├── universe.py       股票池规则
├── fundamental.py    roic、earnings_yield、profit_stability、gross_profitability、sue
├── price.py          low_volatility、momentum_12_1、reversal_1m
└── cli.py            ql features …
quantlab/models/
├── __init__.py       get、all_versions（契约 K7）
├── long_v4.py
└── long_v5.py
quantlab/research/
├── read.py           读表接口
├── panel.py          面板和答案
├── grading.py        尺子（从旧 grading.py 搬）
├── short.py          短期评级的附加规则（从旧 short_ruler.py 搬）
├── evaluate.py       评估器：一次回测 → evaluation.json
├── experiments.py    实验登记
├── plots.py          图（从旧 grading.py 的画图函数搬）
└── cli.py            ql study …
research/
├── 01_grades_long/   notebook
└── 02_grades_short/
```

## 3. 股票池

`quantlab/factors/universe.py`。规则见 PRD 4.1 节，从旧 `main.py` 的 `_take_qc` 和 `ruler.py` 搬。

```python
TOP_N = 3000
MIN_PRICE = 1.0
MIN_DOLLAR_VOLUME = 1e6
ADV_DAYS, ADV_MIN_DAYS = 60, 20


def universe(portal: DataPortal, on: date) -> pd.DataFrame:
    """评级日 on 的候选证券和股票池。行索引 sid。
       列：symbol、company_id、price、market_cap、adv_60d、universe_rank、in_universe。
       只用 on 之前（不含）的数据。"""
    p = portal.at(on)                                   # on 的 00:00：最后可见的是 on 的前一个交易日
    last = p.visible_through
    sec = p.securities()
    sec = sec[(sec["security_type"] == "common") & ~sec["is_adr"]]
    sec = sec[sec["last_date"].isna() | (sec["last_date"] >= last)]

    px = p.prices(sec.index, fields=("close", "volume"), bars=ADV_DAYS, adjust="raw").reset_index()
    px["dv"] = px["close"] * px["volume"]
    traded = px[px["volume"] > 0].groupby("sid")["dv"]
    adv = traded.median().where(traded.count() >= ADV_MIN_DAYS)          # 成交不足 20 天：未知
    today = px[px["date"] == last].set_index("sid")                      # 最后一天有收盘价的才算

    x = sec.join(today[["close", "dv"]].rename(columns={"close": "price", "dv": "dv_last"}), how="inner")
    x["adv_60d"] = adv
    x["market_cap"] = p.market_cap(x.index)["market_cap"]

    # 一家公司只留一只：成交最多的。先比 60 天中位数，没有就比最后一天的成交额
    x["_liq"] = x["adv_60d"].fillna(x["dv_last"])
    x = x.sort_values("_liq", ascending=False).drop_duplicates("company_id", keep="first")

    # 股价 >= $1、有市值的，按市值排名
    ok = (x["price"] >= MIN_PRICE) & (x["market_cap"] > 0)
    x["universe_rank"] = x.loc[ok, "market_cap"].rank(ascending=False, method="first").astype("Int32")
    x["in_universe"] = (x["universe_rank"] <= TOP_N) & (x["adv_60d"] >= MIN_DOLLAR_VOLUME)
    x["symbol"] = p.symbols(x.index, "pub")
    return x[["symbol", "company_id", "price", "market_cap", "adv_60d", "universe_rank", "in_universe"]]
```

和旧规则的两处有意的差别，都写进文件头的说明里：

1. 成交额用**原始价** × 成交量。旧数据仓库只有复权价，老的日子会偏低一点。
2. 市值同名并列时按 `sid` 的先后（`method="first"` 之前先按 `sid` 排序），保证结果确定。

## 4. 因子

### 4.1 登记和取数

`quantlab/factors/registry.py`。

```python
@dataclass(frozen=True)
class Factor:
    name: str
    func: Callable[["Inputs"], pd.Series]     # 返回行索引为 sid 的 Series，越大越好，算不出为空
    quarters: int = 0                         # 需要最近几个季度的报表（0 = 不需要）
    bars: int = 0                             # 需要最近几根日线（0 = 不需要）
    volume_bars: int = 0                      # 需要最近几天的成交额（0 = 不需要；2026-11-22 加）
    source: str = ""                          # 出处：论文、旧研究的编号
    note: str = ""                            # 和旧定义（Morningstar 口径）的差别

FACTORS: dict[str, Factor] = {}

def factor(name, *, quarters=0, bars=0, volume_bars=0, source="", note=""):
    def wrap(func):
        if name in FACTORS:
            raise ValueError(f"因子 {name} 重复登记")
        FACTORS[name] = Factor(name, func, quarters, bars, source, note)
        return func
    return wrap


@dataclass
class Inputs:
    """一个评级日的输入。框架按时点规则取好，因子函数只做算术。"""
    on: date
    base: pd.DataFrame            # universe() 的结果：行索引 sid
    q: pd.DataFrame | None        # portal.statements(last=N)：长表，q=0 是最近一期
    close: pd.DataFrame | None    # 全复权收盘价，宽表：行是日期（升序），列是 sid

    def item(self, name: str, q: int = 0) -> pd.Series:
        """某个科目第 q 期的值。"""
        d = self.q[self.q["q"] == q].set_index("sid")[name]
        return d.reindex(self.base.index)

    def ttm(self, name: str) -> pd.Series:
        """最近四个季度之和。四期必须都有且连续（相邻两期的期末相隔 80–100 天），否则为空。"""
        d = self.q[self.q["q"] < 4]
        s = d.groupby("sid")[name].sum(min_count=4)
        ok = d.groupby("sid").apply(_four_consecutive_quarters)
        return s.where(ok).reindex(self.base.index)

    def quarters(self, name: str, n: int) -> pd.DataFrame:
        """最近 n 期，宽表：行索引 sid，列 0..n-1（0 是最近）。"""
        return self.q[self.q["q"] < n].pivot(index="sid", columns="q", values=name).reindex(self.base.index)

    def age_days(self) -> pd.Series:
        """最近一期的报告期末距离评级日多少天。"""
        end = pd.to_datetime(self.q[self.q["q"] == 0].set_index("sid")["period_end"])
        return (pd.Timestamp(self.on) - end).dt.days.reindex(self.base.index)


MAX_STMT_AGE = 200     # 最近一期财报的期末超过 200 天：基本面因子算作未知（沿用旧规则）

def fresh(x: Inputs, s: pd.Series) -> pd.Series:
    return s.where(x.age_days() <= MAX_STMT_AGE)
```

**和旧系统在"晚报财报"上的差别**（重要，写进文件头）：旧系统的数据是"每月一张快照"，财报在评级日之后才公布的那一期被标成 `late_filing`，基本面因子整个作废。新系统的数据是时点正确的，评级日看不到还没公布的财报，自然就用**上一期**。所以不再有 `late_filing`，换成 `stmt_age_days` 和 200 天的新鲜度规则。这会让一小部分股票（约 2%）从"不评级"变成"用上一期的数评级"。

### 4.2 基本面因子

`quantlab/factors/fundamental.py`。公式从旧 `datasets/features.py` 搬。

```python
@factor("roic", quarters=4, source="qc-lab #7；model_v1",
        note="投入资本 = total_debt + total_equity。Morningstar 的 invested_capital 口径略有不同（含融资租赁）")
def roic(x):
    invested = x.item("total_debt").fillna(0) + x.item("total_equity")
    return fresh(x, x.ttm("operating_income") / invested.where(invested > 0))


@factor("earnings_yield", quarters=4, source="qc-lab #9；model_v2")
def earnings_yield(x):
    cap = x.base["market_cap"]
    return fresh(x, x.ttm("net_income") / cap.where(cap > 0))


@factor("profit_stability", quarters=8, source="qc-lab #41；model_v3")
def profit_stability(x):
    ni = x.quarters("net_income", 8)
    enough = ni.notna().sum(axis=1) >= 6
    return fresh(x, -(ni.std(axis=1, ddof=1) / ni.abs().mean(axis=1)).where(enough))


@factor("gross_profitability", quarters=4, source="Novy-Marx 2013")          # B
def gross_profitability(x):
    assets = x.item("total_assets")
    return fresh(x, x.ttm("gross_profit") / assets.where(assets > 0))


@factor("sue", quarters=12, source="Foster, Olsen & Shevlin 1984；qc-lab 03_sue_research")     # B
def sue(x):
    ni = x.quarters("net_income", 12)
    change = ni - ni.shift(-4, axis=1)                    # 每一期减去上年同期：列 0..7 有效
    change = change[list(range(8))]
    enough = change.notna().sum(axis=1) >= 4
    return fresh(x, (change[0] / change.std(axis=1, ddof=1)).where(enough))
```

### 4.3 价格因子（B）

`quantlab/factors/price.py`。旧定义按月末算，新定义按交易日算（这样每天的网格也能用）。一个月按 21 个交易日。

```python
@factor("momentum_12_1", bars=253, source="Jegadeesh & Titman 1993", note="旧：m−13 月末到 m−2 月末")
def momentum_12_1(x):
    c = x.close
    return (c.iloc[-22] / c.iloc[-253] - 1).reindex(x.base.index)       # 252 天前到 21 天前


@factor("reversal_1m", bars=22, source="Jegadeesh 1990")
def reversal_1m(x):
    c = x.close
    return -(c.iloc[-1] / c.iloc[-22] - 1).reindex(x.base.index)


@factor("low_volatility", bars=253, source="Ang et al. 2006", note="旧：上个月末的 12 个月波动率")
def low_volatility(x):
    r = x.close.pct_change(fill_method=None).iloc[-252:]
    enough = r.notna().sum() >= 120
    return -(r.std(ddof=1) * np.sqrt(252)).where(enough).reindex(x.base.index)
```

### 4.3.1 短期信号的技术因子（2026-11-22）

`quantlab/factors/technical.py`，18 个：近期涨跌（`ret_1d/3d/5d/10d/63d`）、RSI（`rsi_14`、`rsi_5`）、离均线多远（`ma_20/50/200`）、
离一年最高价多远（`high_52w`）、在 20 天高低点之间的位置（`range_20d`）、波动（`vol_20d`、`vol_60d`）、
成交量（`volume_1d`、`volume_5d`、`down_volume_10d`）、市值的对数（`log_cap`）。

- 来源是研究原型 `quantlab/research/tech.py`（全历史的宽表一次算完）。这里每个评级日只拿最近 253 根日线算最后一天，
  两边不共用计算，`tests/m2_factors/test_m2_technical.py` 逐个对答案（随机数据带停牌、新上市、不成交，再加假数据上走真的取数）。
- **不是"越大越好"**：是给机器学习模型的原料，方向由模型学。
- 原型的 `ret_21d`、`mom_12_1` 没有搬，用已有的 `reversal_1m`（= −`ret_21d`）和 `momentum_12_1`。
- 成交额走 `Inputs.dollar_volume`：只调拆股的收盘价 × 成交量。
- **还没搬的一个**：`ey_own_pct`（盈利收益率在自己过去 3 年里的位置）要用过去 3 年每天的值，一个评级日的输入里没有，另做。

### 4.4 构建因子表

`quantlab/factors/api.py`，契约 K6。

```python
def build_features(portal, dates, grid="D", names=None):
    names = list(names or FACTORS)
    need_q = max((FACTORS[n].quarters for n in names), default=0)
    need_bars = max((FACTORS[n].bars for n in names), default=0)
    out = []
    for on in dates:
        p = portal.at(on)
        base = universe(p, on)
        q = p.statements(base.index, "Q", last=max(need_q, 1)) if need_q else None
        close = (p.price_matrix("close", first=p.session_offset(p.visible_through, -(need_bars - 1)), adjust="total")
                 .reindex(columns=base.index) if need_bars else None)
        x = Inputs(on, base, q, close)
        row = base.copy()
        row["stmt_age_days"] = x.age_days().astype("Int32") if q is not None else pd.NA
        for n in names:
            row[n] = FACTORS[n].func(x).replace([np.inf, -np.inf], np.nan)
        row["date"], row["grid"], row["known_date"] = on, grid, p.visible_through
        out.append(row.reset_index())
    return pd.concat(out, ignore_index=True)


def write_features(store, df, note=""):
    txn = store.begin(note or f"因子表 {df['date'].min()}..{df['date'].max()}")
    txn.append("features", df)
    return txn.commit()
```

性能（PRD 7.6 节：整表重建 30 分钟内）：月度网格约 230 个评级日，每个评级日一次 `universe`、一次 `statements`、一次 `price_matrix`。`statements` 是 DuckDB 的窗口查询，`price_matrix` 只读一年多的日线。每个评级日 1–3 秒，整表几分钟。如果实测超了，优化点在 `DataPortal` 的缓存（一次读全、按日期切），不在这里。

`names` 只算一部分因子时，`write_features` 的 `append` 是按主键整行覆盖的，会把没算的因子列冲掉。所以：**只算部分因子的结果不能直接写表**，`ql features build --only` 会先读出已有的行、把新列并上去再写。

命令：

```
ql features build --grid M --from 2008-01-01 --to 2026-11-01      月度网格，整段重建
ql features build --grid D --date 2026-11-19                      只算一天（每日流水线调的就是这个函数）
ql features list                                                  登记的因子和说明
```

## 5. 模型

`quantlab/models/`，契约 K7。

```python
# long_v4.py —— v2 的定义，数据换成 FMP
VERSION, PRODUCT, SCHEMA = "v4", "grades", 2
UNIVERSE = "us_top3000_adv1m"
FEATURES = ["roic", "earnings_yield"]
DESCRIPTION = "ROIC 和盈利收益率各自在当天股票池里排百分位，等权平均；没有 ROIC 的不评级。v2 的定义，数据换成 FMP"

def score(x):
    pct = x[FEATURES].rank(pct=True)                        # 只在有这个因子的公司里排；并列取平均
    scores = pct.mean(axis=1).where(x["roic"].notna())      # 有哪个算哪个的平均，但必须有 ROIC
    return scores, {sid: "missing_data" for sid in scores.index[scores.isna()]}
```

```python
# long_v5.py —— v3 的定义，数据换成 FMP
VERSION, PRODUCT, SCHEMA = "v5", "grades", 2
UNIVERSE = "us_top3000_adv1m"
FEATURES = ["roic", "earnings_yield", "profit_stability"]
DESCRIPTION = "v4 的前 30%（S 和 A）按利润稳定性重排；B、C、D 和 v4 完全一样。v3 的定义，数据换成 FMP"
TOP_SHARE = 0.3

def score(x):
    base, reasons = long_v4.score(x)
    graded = base.dropna()
    order = sorted(graded.index, key=lambda s: (-graded[s], x.at[s, "symbol"]))   # 和 contract.assign 一样的排法
    top = order[:_top_count(len(order))]                    # 前 30%：和分档用同一个整数算法，保证正好是 S 加 A
    stab = x.loc[top, "profit_stability"].rank(pct=True).fillna(0.5)              # 不知道的放中间
    out = base.copy()
    out.loc[top] = 1 + stab                                 # v4 的分数在 0–1 之间，所以前 30% 整体仍在其余的上面
    return out, reasons

def _top_count(n):
    """有多少只是 S 或 A：第 i 名（从 0 起）满足 10*i < 3*n 的个数。"""
    return sum(10 * i < 3 * n for i in range(n))
```

要点：

- `score` 是纯函数。测试：对同一个输入调两次结果相同；打乱行的顺序结果相同；`v5` 的 B、C、D 和 `v4` 的逐只相同。
- 同分时按代码字母序，和 `contract.assign` 一致，所以"前 30%"和最终的 S、A 两档正好是同一批股票。
- `models/__init__.py` 的 `get(version)`：扫描本包里的模块，按 `VERSION` 建索引；两个模块 `VERSION` 相同就报错。

## 6. 尺子（B）

### 6.1 面板和答案

`quantlab/research/panel.py`。旧的 `load_panel` 是从 QC 数据仓库的几张月度表拼的，新的直接读 `features` 和价格。

```python
STUDY_START = date(2008, 1, 1)
SPLIT = date(2021, 1, 1)             # 两段：2008–2020、2021 至今
MONTHLY_CAP = 10.0                   # 一个月的收益最多算 +1,000%
BENCHMARK = "SPY"


def load_panel(store: Store, horizons: Sequence[int] = (12,), grid: str = "M",
               first: date = STUDY_START, columns: Sequence[str] | None = None) -> pd.DataFrame:
    """每个评级日、股票池里每只证券一行：因子、答案（beat_<h>m、excess_<h>m、ret_<h>m、spy_<h>m）、period。
       这是唯一允许看未来的地方：答案要用评级日之后的价格。"""
    portal = DataPortal(store, as_of=None)                          # 全部可见
    f = store.read("features", columns, where="grid = ? and in_universe and date >= ?", params=[grid, first])
    dates = sorted(f["date"].unique())
    px = portal.price_matrix("close", first=dates[0], adjust="total")          # 行是全部交易日
    px = px.ffill()                                                  # 退市后沿用最后一个收盘价
    at = px.reindex(dates)                                           # 评级日当天的收盘
    spy = at[portal.sids([BENCHMARK])[BENCHMARK]]
    for h in horizons:
        ahead = _dates_ahead(dates, h, grid, portal)                 # 每个评级日 h 个月后的那个评级日；还没到的为空
        later = px.reindex(ahead.values).set_axis(dates)
        ret = (later / at - 1).clip(upper=MONTHLY_CAP * h)
        spy_h = later[spy.name] / spy - 1
        long = ret.stack().rename(f"ret_{h}m").reset_index().rename(columns={"level_0": "date", "level_1": "sid"})
        f = f.merge(long, on=["date", "sid"], how="left")
        f[f"spy_{h}m"] = f["date"].map(spy_h)
        f[f"excess_{h}m"] = f[f"ret_{h}m"] - f[f"spy_{h}m"]
        f[f"beat_{h}m"] = (f[f"excess_{h}m"] > 0).astype(float).where(f[f"excess_{h}m"].notna())
    f["period"] = np.where(pd.to_datetime(f["date"]) < pd.Timestamp(SPLIT), "2008-2020", "2021+")
    return f[f[[f"excess_{h}m" for h in horizons]].notna().any(axis=1)].reset_index(drop=True)
```

- "h 个月后"：月度网格是 h 个评级日之后；每天的网格是 21 × h 个交易日之后。
- 评级日当天的收盘到 h 个月后那天的收盘。这和旧尺子一致（旧的用"每月第一个交易日的收盘"）。
- 退市：`ffill` 让退市后的价格停在最后一个收盘价，不额外记 −100%（PRD 7.2 节）。
- 面板把评级日 `date` 当"月份"用。旧代码里的 `month` 列在新代码里就是 `date`；搬尺子时把 `month + 1` 这种写法换成"下一个评级日"。

### 6.2 评估

`quantlab/research/grading.py`。从旧 `grading.py` 搬这些函数，逻辑不变：`assign_grades`、`evaluate`、`summarise`、`newey_west_t`、`random_grading`。改动只有三处：

1. `month` 换成 `date`（上面说的）。"上个月的档位"换成"上一个评级日的档位"。
2. `evaluate` 拆成两层，让"给定分数"和"给定档位"共用同一段计算：

```python
def evaluate(d: pd.DataFrame, score: pd.Series, cuts=CUTS, horizon: int = 12) -> dict:
    """给定分数：先分档，再评估。研究用。"""
    return evaluate_grades(d, assign_grades(d, score, cuts), horizon)

def evaluate_grades(d: pd.DataFrame, grade: pd.Series, horizon: int = 12) -> dict:
    """给定档位（0 = S … 4 = D，空 = 未评级）：评估。回测的结果用这个。
       返回的字典和旧的一样：base、hit、main、s_d、ex_s_all、coverage、changed、adv_s_all、horizon。"""
```

3. 加一个把结果变成契约 K12 格式的函数：

```python
def to_evaluation(ev: dict, grid: str = "M") -> dict:
    """evaluate 的结果 → evaluation.json 的内容（summary、monthly、yearly）。"""
```

常量照搬：`CUTS = (0.1, 0.3, 0.7, 0.9)`、`NW_LAGS = 12`、`MAX_CHANGED = 25.0`、`RANDOM_DRAWS = 1000`。过线和护栏的规则见 PRD 7.2 节。

**搬运的验证**：旧尺子有一组在假数据上的测试（`legends/qc-lab` 里和 `grading` 有关的测试，以及 CLAUDE.md 里说的"在假数据上检查和旧 `ruler.py` 完全一致"）。做法：造一份小面板，分别用旧代码（从 `legends/` 里按路径加载，只在这个测试里）和新代码评估，结果逐个数字相等。这个测试在 `legends/` 不存在时跳过。

### 6.3 短期评级的附加规则

`quantlab/research/short.py`，从 `short_ruler.py` 搬。`HORIZONS = (1, 3)`；`candidates(res, overlap)` 的五条规则见 PRD 7.2 节最后一行。"和长期主模型比"里的长期主模型从 `v2` 换成 `v4`。

### 6.4 评估器

`quantlab/research/evaluate.py`。把一次回测存下的评级（契约 K12 的 `grades/<日期>.json`）变成 `evaluation.json`。M5 的回测任务在引擎跑完后调它。

```python
def evaluate_run(run_dir: Path, store: Store, horizon: int = 12, grid: str = "M") -> dict:
    """读 run_dir/grades/*.json → 每个评级日每只股票的档位 → 和面板的答案对上 → 写 run_dir/evaluation.json。
       返回 summary。评级里的代码用那一天的 symbols 表对回 sid。"""
    panel = load_panel(store, horizons=(horizon,), grid=grid)
    rows = []
    for path in sorted((run_dir / "grades").glob("*.json")):
        body = json.loads(path.read_text())
        day = date.fromisoformat(body["as_of"])
        sid = DataPortal(store, day).sids([g["ticker"] for g in body["grades"]])
        rows += [(day, sid.get(g["ticker"]), "SABCD".index(g["grade"]) if g["grade"] else None) for g in body["grades"]]
    grades = pd.DataFrame(rows, columns=["date", "sid", "grade"]).dropna(subset=["sid"])
    d = panel.merge(grades, on=["date", "sid"], how="left")
    out = to_evaluation(evaluate_grades(d, d["grade"], horizon), grid)
    (run_dir / "evaluation.json").write_text(json.dumps(out, ensure_ascii=False))
    return out["summary"]
```

### 6.5 读表接口

`quantlab/research/read.py`。给 notebook 用的最短路径。

```python
def open_store(version: str | None = None) -> Store               # 按 Settings.data_root 打开
def read(*args, columns=None, first=None, last=None, store=None) -> pd.DataFrame:
    """read("features", columns=[...], first="2020-01-01")。
       为了让旧 notebook 少改，也接受旧的写法 read(qb, "表名", ...)：第一个参数不是字符串就忽略它。
       first、last 作用在这张表的日期列上。研究用，全部可见（as_of=None）。"""
```

### 6.6 实验登记

`quantlab/research/experiments.py`，契约 K14。表 `experiments` 的迁移是 `sql/020_experiments.sql`。

研究里的用法：

```python
with experiments.study("single_factor", params={"factor": "roic", "horizon": 12}) as run:
    d = load_panel(run.store, horizons=(12,))
    ev = evaluate(d, d["roic"])
    run.save_evaluation(to_evaluation(ev))        # 写 runs/<run_id>/evaluation.json
    run.summary = summarise(ev)[0]
```

- `study()` 建 `runs/<run_id>/`、写 `run.json`（代码版本、数据版本、参数）；配了数据库就写 `experiments`。退出时填状态和主要数字；出异常记为失败。
- 没配数据库时只留本地的目录，不报错。
- `trials(conn, name)`：同名研究一共有多少组不同的参数。`summarise` 的结果旁边显示"这是第 N 次尝试"。

命令：

```
ql study factor roic --horizon 12            一个因子上尺子，打印结果并登记
ql study baseline --draws 1000               随机基准
ql study list [--name …]                     查登记
```

## 7. notebook

`research/` 下，文字用中文，结论格放在最上面（沿用旧习惯）。

- `research/01_grades_long/1_baseline.ipynb`、`2_single_factor.ipynb`：I2 时在真实数据上做。这两项的结论决定 `v4` 在 FMP 数据上站不站得住。
- 旧 notebook 不搬。需要重做哪一项，按新接口重写，旧的只作参考。

## 8. 测试

全部在 `tests/m2_factors/`，用 M0 的假数据。

- **股票池**：`ADR`、`PENNY`、`DELISTED`（退市后）不在候选里；`CLASS_A` 和 `CLASS_B` 只留 `CLASS_B`；`ILLIQUID` 有排名但 `in_universe` 为假；`IPO` 上市不足 20 天时 `adv_60d` 为空；结果里 `symbol` 是对外的写法（`XYZ.B`）。
- **时点**：对 `build_features` 做截断测试：把数据截到某一天再算这一天之前的评级日，结果和用完整数据算的逐个相等。
- **因子**：每个因子一个手算的例子（造三四家公司的报表，手算出期望值）；`NEGATIVE_CAPITAL` 的 ROIC 为空；`NO_STATEMENTS` 的基本面因子全空；`RESTATED` 在重述可见之前和之后的值不同；`LATE_FILER` 用的是上一期；财报超过 200 天的为空；四个季度不连续的 TTM 为空。
- **因子表**：符合表结构（`TABLES["features"].arrow` 不报错）；写入再读出相等；`known_date` 是评级日的前一个交易日。
- **模型**：见第 5 节。另外用 `grade_day` 的同款排法验证 `v5` 的前 30% 正好是 S 加 A（不依赖 M4：测试里自己实现那四行整数分档）。
- **尺子**：手造一个小面板（两个评级日、十只股票、已知答案），断言主指标、S 减 D、换档比例的数值；`newey_west_t` 对照一个手算的例子；`random_grading` 给定种子结果固定；和旧代码逐数字对比的那个测试（6.2 节）。
- **面板**：`DELISTED` 退市后的收益按最后收盘价算；`SPLIT_4_FOR_1` 跨拆股的收益连续；最后 h 个月的评级日没有答案。
- **评估器**：用 `make_runs` 造的回测目录跑通，输出符合契约 K12 的格式。
- **实验登记**：有数据库和没数据库两种情况；异常时记为失败。

## 9. 验收

### A 阶段

- [x] `universe`、三个因子、`build_features`、`write_features`、`v4`、`v5` 都有实现和测试。
- [x] 截断测试通过。
- [x] `ql features build --grid D --date <某天>` 在假数据上能跑并写表。
- [x] 集成 I1 时：在真实数据上对最近一个交易日建因子表，股票池大小在 2,000–3,000 之间，ROIC 的覆盖率在 80% 以上；人工核对三家公司（一家大盘、一家小盘、一家金融）的 ROIC 和盈利收益率。
  - 上限原来写的是 2,800。全量装载后的真实数据（版本 `2026-11-18T2358Z-878694`，评级日 2026-11-18）上股票池是 2,887 只，
    **Allen 2026-11-18 决定接受，把上限改成 3,000**（规则本身就是"市值前 3,000 名再按成交额去掉一些"，3,000 是它能到的最大值）。
    规则（PRD 4.1 节）没改；比网站上原来的约 2,700 只多，差别来自数据源（Morningstar 换成 FMP）。M4 发布前检查的范围是 1,500–3,500，不受影响。
  - 同一次核对：第 3,000 名的市值 $3.05 亿，前 3,000 名里被成交额规则去掉 113 只；股票池里 ROIC 覆盖率 97.1%、盈利收益率 97.4%。
  - 三家公司用 FMP 的原始报表独立重算，和因子表一致：AAPL ROIC 0.8224、盈利收益率 0.0258；JPM 0.0531、0.0747；ALEC 0.2541、0.1446。
  - M1 补完"三张表期末对不上而丢掉的季报"、出了新的数据版本后，再在新版本上重算一次，确认数字没有大的变化。

### B 阶段

- [x] 其余五个因子和测试。（手算的例子、拆股前后连续、新上市不足一年为空、日线里混进休市日的行时结果不变）
- [x] 尺子搬完，和旧代码逐数字对比的测试通过。（`test_same_numbers_as_old_code`：本机有 `legends/` 时跑，误差 1e-12 以内；CI 里没有 `legends/`，跳过）
- [x] `evaluate_run` 输出符合契约 K12。（在 `make_runs` 造的回测目录上跑；和研究里直接给分数分档的结果逐个相等）
- [x] 实验登记可用；`ql study` 三个子命令可用。（有数据库和没数据库两种情况都测了；异常记为失败）
- [x] 集成 I2 时：月度因子表全历史重建在 30 分钟内；`load_panel` 10 秒内；一个因子上尺子 1 分钟内；随机基准 1,000 次 5 分钟内（PRD 7.6 节）。
  - 2026-11-19 在真实数据上实测（第 12 节）：重建 **109 秒**；`load_panel` **5.7 秒**；一个因子上尺子 **0.2 秒**；随机基准 1,000 次 **41 秒**。
- [x] 集成 I2 时：`1_baseline` 和 `2_single_factor` 两个 notebook 在真实数据上跑完，各有结论，并和 QC 时期的结论并排比较（PRD 7.2 节最后一段）。
  - 结论在两个 notebook 最上面的格子里，摘要见第 12 节。

## 10. 实现和方案的出入（B 阶段）

上面第 4、6 节的代码是开工前的草图。实际实现的出入，都是只加不改：

- **价格因子只按交易日数**：`inputs` 取的全复权收盘价按 `portal.sessions` 重排行。真实数据里出现过休市日的行（加密货币的周末报价），不重排的话"倒数第 253 根"会落到周末那一行，动量整列为空。
- **窗口不够长时为空**：价格因子在日线不够（数据开始不久、新上市）时返回空值，不报错。
- **面板**：`load_panel` 多一个 `last` 参数（评估器只读回测覆盖的那几个评级日）。月度网格的"h 个月后"按日历算（h 个月后那个月的第一个交易日），不依赖因子表里有没有那个月。没有基准 SPY 时报错。
- **尺子**：`evaluate_grades` 的结果多一项 `n`（每个评级日评上级的个数，`evaluation.json` 的 monthly 要用）；`summarise` 多一项 `S-D_t`（`evaluation.json` 的 `s_d_t`）。过线检查的名字用契约 K12 的写法（`main>0,t>=2`、`两段都>0`、`ex_s_t>-2`、`changed<25`），结论的名字换成中文（`过线`：是/否，`护栏`：正常/破了）。数值和旧代码完全一样。
- **短期规则**：和长期主模型比的那一列叫 `S_in_v4_S`（旧的是 `S_in_v2_S`），规则的名字换成中文。
- **图**：`plots.py` 的函数返回 `Figure`，不调 `plt.show()`；文字用中文，字体先找中文字体。`matplotlib` 是开发依赖，镜像里没有，所以只有研究环境导入它。
- **实验登记**：`study()` 多两个参数：`connect`（测试和服务传自己的连接）、`kind`。`Run` 多 `trial`（配了数据库时是同名研究的第几组参数）和 `statistics`（写进 `run.json`）。没配数据库时 `ql study list` 读本地运行目录（`local_runs`）。`record_start` 对同一个 `run_id` 再调一次时更新状态（回测从 queued 变成 running）。
- **读表接口**：`read` 多 `where`、`params` 两个参数；结果按表的主键排序。

## 11. 非美元报表的盈利收益率（2026-11-19）

在真实数据上发现：股票池里约 3% 的公司（评级日 2026-11-19 是 89 家）以非美元报告财报，主要是加元、欧元、巴西雷亚尔。
`earnings_yield` = 最近四个季度的净利润（报表的币种）÷ 市值（美元），币种没对齐：加元的银行偏高（BNS 13%），越南盾、印度卢比、
巴西雷亚尔的几家数值荒谬（−18,245、4.99、0.93），会把它们推到 v4 的最前面。

- **Allen 决定（2026-11-19）**：先把"最近四期不全是美元报告"的公司的 `earnings_yield` 置空，`v4` 对它们只按 ROIC 排。
- 实现：`inputs` 给财报的每一期加上 `currency`（`DataPortal.statements` 的返回里没有这一列，按同样的时点规则另外用 `portal.table` 读）；
  `Inputs.in_usd(n)`：最近 n 期是不是都以美元报告；`earnings_yield` 加 `.where(x.in_usd(4))`。
- 真实数据上（版本 `2026-11-19T0045Z-922780`，评级日 2026-11-19）：83 家的 `earnings_yield` 被置空，覆盖率 97.5% → 94.7%；其余各列逐个不变；
  改之前 v4 的 S 档里有 11 家非美元报表的公司，改之后其中 5 家不在 S 了，v4 一共 43 只换档。
- 其余因子是同一份报表里的科目相除，币种抵消，不受影响。例外是**换过报告币种**的公司：窗口里混了两种币种。股票池里最近 4 / 8 / 12 期
  混了两种币种的分别是 3 / 8 / 12 家，影响 `roic`（TTM）、`profit_stability`、`sue`。数量很少，暂不处理，等汇率表一起修。
- 长期的修法：M1 加一张汇率表 `fx_daily`，M2 换算成美元。**Allen 2026-11-19 确认**，契约见 CONTRACTS.md K2 和变更记录。

### 11.1 有了汇率表以后怎么换算

**规则：评级日 D 的所有财报金额，一律按 D−1 当天或之前最近的汇率（最多往前找 10 天）换成美元。** 美元是 1。

- 为什么用 D−1 的汇率，不用每个季度当时的汇率：
  1. 同一家公司所有季度乘的是同一个数，所以单一币种公司的 `roic`、`gross_profitability`、`profit_stability`、`sue` 完全不变，
     美元公司更是逐个相等。真正需要换算的只有 `earnings_yield`（分母是美元市值）。
  2. 换过报告币种的公司（窗口里混了两种币种）换算后都是美元，顺手修好。
  3. 和 FMP 的口径一致，能对账：FMP 的 `earningsYieldTTM` 是"报表币种的利润 ÷ 报表币种的市值"，相当于也用当前汇率。
     例：RY 不换算是 8.6%，乘上 D−1 的加元汇率 0.698 是 6.0%，FMP 给的正是 6.0%。
  4. 每个评级日每种货币只要一个数。
- 实现：`inputs` 读出每种货币 D−1 的汇率，给财报的每一期加一列，所有金额科目乘上它；因子函数不改。
  去掉 `earnings_yield` 上的 `in_usd(4)`。找不到汇率的公司，基本面因子全部为空（M1 有检查盯着）。
- 验证：
  1. 手算的例子：全加元、换过币种、全美元三家；美元那家的因子和换算前逐个相等。
  2. 截断测试照常通过（汇率也走时点规则）。
  3. 真实数据上：美元公司的因子表逐个不变；现在置空的 83 家重新有 `earnings_yield`；抽 10 家外国公司（RY、TD、SPOT…）
     和 FMP 的 `earningsYieldTTM` 比，差别只来自价格的时间差，在几个百分点以内。
- 依赖：M0 先加表结构和假数据（PR #109，已合并），M1 回填汇率，M2 才能上线。
- 状态（2026-11-19）：M1 把 `fx_daily` 写进了正式数据（版本 `2026-11-19T0410Z-3b3621`，19 种外币，2006 年起）。
  在它上面做了第 3 条验证（评级日 2026-11-19），都通过：
  1. 4,873 只"最近 12 期都是美元或没有财报"的证券，因子表的每一列和不换算时逐个相等。
  2. 股票池里最近一期非美元的 86 家，81 家重新有了 `earnings_yield`（另外 5 家是财报太旧等原因本来就算不出）；股票池覆盖率 97.3%。
  3. 抽 10 家和 FMP 的 `earningsYieldTTM` 对账：RY 6.01% / 6.02%、SPOT 2.60 / 2.60、CNQ 10.52 / 10.49、BAP（PEN）8.03 / 8.03、
     XP（BRL）13.05 / 13.05、STNE（BRL）32.51 / 32.51、VFS（VND）−70.98 / −70.98、RNW（INR）5.34 / 5.34，相对差别都在 0.5% 以内。
     TD（8.31 / 5.93）、DB（11.24 / 13.64）对不上，原因在市值不在汇率：我们的市值 = 收盘价 × 股数，股数和财报的摊薄股数差不到 2%；
     FMP 的 key-metrics 用的股数明显不同（TD 要对上它的市值得有约 16 亿股，它自己的财报是 11.8 亿）。

## 12. 集成 I2：全历史的真实数据（2026-11-19）

数据：M1 补完退市公司的版本 `2026-11-19T1425Z-47722c`。在它的副本上（APFS 克隆到草稿区，没写正式数据）重建了月度因子表
（2008-01-02 → 2026-11-02，227 个评级日，902,618 行，版本 `2026-11-19T1446Z-c74899`）。

### 12.1 速度（PRD 7.6 节）

| 操作 | 目标 | 实测 |
|---|---|---|
| 重建整张月度因子表 | 30 分钟内 | 109 秒（最高内存 1.9 GB） |
| `load_panel`（12 个月，488,711 行） | 10 秒内 | 5.7 秒 |
| 一个因子上尺子 | 1 分钟内 | 0.2 秒 |
| 随机基准 1,000 次 | 5 分钟内 | 41 秒 |

PRD 写的"约 90 万行"是因子表的行数（含股票池外的候选）；面板只留股票池里、有答案的行，所以是 49 万行。

### 12.2 结论（详见两个 notebook）

- **股票池和尺子复现了 QC 时期**：股票池一年后跑赢 SPY 的比例 43.5%（QC 43.8%），随机分档主指标 95% 在 −0.41 … +0.39
  （QC −0.43 … +0.42），靠运气过线 2.3%（QC 2.8%）。
- **单因子一个都没过线**。盈利收益率、毛利 / 资产、SUE、低波动和 QC 时期差不到 0.3 个百分点；**只有 ROIC 明显变弱**：
  +1.9（t 1.7），QC 时期 +3.1（t 2.8）。原因查过了，见 12.5 节：不是定义、覆盖率或退市公司，最可能是 QC 时期的数偏高。
- **`v4` 没过线**（+1.5，t 1.2；QC 时期的 v2 是 +3.1，t 2.5），输在 2008–2020。**`v5` 过线**（+4.6，t 4.1，两段 +3.6 / +7.1；QC 时期的 v3 是 +5.0，t 4.0）。
- **Allen 2026-11-19 决定：主模型换成 v5，v4 做影子**（PRD 的 D1 已改）。新平台接管线上时按这个角色上线（ARCHITECTURE 的上线步骤已改）。

### 12.3 I2 时发现并修的两个问题

- **`load_panel` 在真实数据上报错**：月度网格"h 个月后那个月的第一个交易日"原来查纽交所日历，而它只往后排一年左右；
  最近一年的评级日 12 个月后的那个月超出范围就报错（假数据到 2024 年，碰不到）。改成用数据里的交易日：那个月还没有数据时答案未知。
  测试 `test_horizon_beyond_exchange_calendar`。
- **notebook 里图的中文变成方框**：`plots.py` 在 `rc_context` 里设的是 `font.sans-serif`，notebook 在退出 `rc_context` 以后才画图，
  那时按默认字体找。改成把具体的字体名写进 `font.family`（文字对象创建时就记下），只列本机装了的字体。
  另外每张图在 notebook 里显示两次（内联显示自动画一次、返回的 Figure 又显示一次），返回前关掉 pyplot 的引用。
  测试 `test_plot_fonts_survive_after_context`。

### 12.4 实验登记和研究页（2026-11-20）

在正式数据（版本 `2026-11-20T1423Z-f7f050`）上用 `ql study` 正式跑了一遍，登记进实验表（Neon dev 分支）：8 个因子各一次（`single_factor`）、
v4 和 v5 各一次（`long_model`，新加的 `ql study model`）、随机基准一次（`baseline`）。数字和 12.2 节一样。
后台研究页（`/console/research`）的因子库里，每个因子的主指标、t、过线、最近一次都有值；"研究的登记"里有 v4、v5 和随机基准。

```
ql study model v5 --horizon 12          # 每个评级日把面板交给 models.get("v5").score，再上尺子
```

### 12.5 ROIC 为什么比 QC 时期弱（2026-11-20）

结论：**不是因子定义、覆盖率或退市公司的问题。最可能是 QC 时期的数偏高**，ROIC 的定义不改。详见 `research/01_grades_long/4_roic_check`。

| 检查 | 结果 |
|---|---|
| 投入资本换 5 种口径（扣现金、加少数股东权益、资本占用、期初期末平均、税后） | +1.5 到 +1.9，都没过线；现在的定义已经是最好的之一 |
| 去掉金融公司（覆盖率降到 81%） | +1.7 |
| 故意去掉后来退市的公司 | 各段只变 −0.3 到 +0.5，方向不一致 |
| 让 ROIC 提前 1 / 2 / 3 个月知道财报 | +2.0 / +2.5（过线）/ +2.8 |

QC 时期自己记过 Morningstar 早年的日期提前了约两个月；2021 年以后两边差不多（+1.3 对 +1.6），差距全在 2008–2020。
FMP 的可知日期每年都正常（季报期末到可知日中位数 41–44 天）。契约里没有租赁负债，"含经营租赁"的口径没法试。

### 12.6 v5 的稳健性（2026-11-20）

结论：**v5 能放心当主模型，但它赢在"胜率高、少踩雷"，不在平均收益高。** 详见 `research/01_grades_long/3_v5_robustness`。

- **各档单调**：跑赢 SPY 的比例 S 48.1 > A 45.1 > B 44.0 > C 41.9 > D 40.5（%），超额的中位数 S −1.2 > … > D −12.6（%），分段看 S 一直最好。
  平均超额不单调：D 最高（+4.9%，S +0.5%），因为 D 档 8.8% 的股票一年涨一倍以上（S 档 0.8%）。
- **逐年**：18 年里 3 年为负（2009 −1.2、2019 −2.0、2025 −0.6），都不大。
- **行业**：S 档的金融公司从早年 7–14% 升到 2019 年以后 31–36%，银行从 0–5% 升到 19–26%。但不要银行主指标还是 +4.6（t 3.8），
  行业中性以后 +3.0（t 2.8），仍过线：银行不是成绩的来源。
- **换手**：S 档每月换约 10%，平均待 10 个月。
- **幸存者偏差**：退市公司齐全的 2020 年以后 +6.2（t 2.7），高于全期 +4.6；去掉后来退市的公司，各段只变 −0.5 到 +0.7。
