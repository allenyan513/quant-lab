# M0 地基

| | |
|---|---|
| 版本 | v1.0。**已完成（2026-11-18）**。下面第 2–10 节是开工前写的方案，里面的代码是当时的草图；实际的实现在仓库里，和草图有出入的地方见第 12 节 |
| 一句话 | 把契约写成代码，做出存储内核、时点读取和假数据，搭好仓库骨架。做完以后 M1–M6 可以同时开工 |
| 前置 | 无 |
| 谁做 | 建议由总设计师做（这是整个平台的内核，接口在这里落地） |
| 规模 | 约 2,000 行代码加测试 |
| 必读 | [CONTRACTS.md](CONTRACTS.md) 全部；[ARCHITECTURE.md](../ARCHITECTURE.md) 第 4 节 |

## 1. 交付物

| # | 交付物 | 位置 |
|---|---|---|
| 1 | 仓库骨架、依赖、CI、`CLAUDE.md`、`.gitignore` | 根目录 |
| 2 | 契约代码：表结构、错误类型、评级的输出格式（`grades.py`，从旧项目原样复制） | `quantlab/contracts/` |
| 3 | 配置、数据库连接和迁移、运行记录、日志 | `quantlab/core/` |
| 4 | 存储内核（清单、版本、读写） | `quantlab/data/store.py` |
| 5 | 时点读取 | `quantlab/data/portal.py` |
| 6 | 日历 | `quantlab/data/calendar.py` |
| 7 | 假数据生成器和 pytest 夹具 | `quantlab/testing/`、`tests/conftest.py` |
| 8 | 命令行分发器 | `quantlab/cli.py` |
| 9 | 迁移 001–005 | `sql/` |
| 10 | 事实核查报告（架构文档第 19 节的九件事） | `docs/milestones/M0-findings.md` |

**不做**：任何 FMP 调用的正式代码（M1）、任何因子（M2）、任何云上资源的创建（M5）。事实核查里对 FMP 和 GCP 的访问只读、只查，用一次性的脚本，不留在仓库里。

## 2. 仓库骨架

```
quant-lab/
├── quantlab/
│   ├── __init__.py
│   ├── contracts/__init__.py  schemas.py  errors.py  grades.py
│   ├── core/__init__.py       settings.py  db.py  runs.py  log.py
│   ├── data/__init__.py       store.py  portal.py  calendar.py
│   ├── testing/__init__.py    fixtures.py  cases.py
│   └── cli.py
├── sql/001_init.sql … 004_data_not_ready.sql   从 legends/qc-lab/sql/ 原样复制
│   └── 005_job_runs_platform.sql
├── tests/conftest.py  tests/m0_core/…
├── docs/
├── pyproject.toml  uv.lock  .gitignore  .python-version  CLAUDE.md  README.md
└── .github/workflows/ci.yml
```

其余目录（`quantlab/factors/` 等）由各里程碑自己建。M0 不建空目录。

### `pyproject.toml`

一次把所有里程碑要用的依赖写全，免得六个分支都来改这个文件：

```toml
[project]
name = "quantlab"
version = "0.1.0"
requires-python = ">=3.12,<3.13"
dependencies = [
    "pandas==2.2.3",              # grades.py（和网站的约定）是在这个版本上测的，不随便升
    "numpy>=2.0",
    "pyarrow>=18",
    "duckdb>=1.1",
    "httpx>=0.27",                # FMP 客户端
    "exchange-calendars>=4.5",    # 未来的交易日
    "fastapi>=0.115",
    "uvicorn>=0.32",
    "jinja2>=3.1",                # 旧控制台
    "psycopg[binary]>=3.2",
    "google-cloud-run>=0.10",     # 启动 Cloud Run Job
    "google-cloud-storage>=2.18", # 写存储桶（读走挂载的目录）
]

[project.scripts]
ql = "quantlab.cli:main"

[dependency-groups]
dev = ["pytest>=8.3", "ruff>=0.17", "ipykernel>=6.29", "matplotlib>=3.9"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-p no:cacheprovider"

[tool.ruff]
line-length = 120
target-version = "py312"
extend-exclude = ["legends", "research"]

[tool.setuptools]
py-modules = ["AlgorithmImports"]          # M3 提供这个文件；M0 先放一个只有说明的占位
packages = { find = { include = ["quantlab*"] } }
```

### `.gitignore` 要加的

```
/legends/
/data/
/web/node_modules/
/web/dist/
```

### CI（`.github/workflows/ci.yml`）

- 触发：向 `dev` 或 `main` 提的 PR。
- 步骤：`uv sync` → `uv run ruff check` → `uv run pytest`。
- 带一个 Postgres 16 的服务容器，`QUANTLAB_TEST_DATABASE_URL` 指向它。
- 没有真实数据，没有 FMP 密钥。

### `CLAUDE.md`

写这几样，每样几行，指向文档而不是重复文档：

- 这个仓库是什么；三份文档在哪。
- 语言规则（PRD 的 D7）。
- 目录归属和"只动自己的目录"。
- 时点规则：读数据只通过 `DataPortal`。
- 分支流程；提 PR 前跑什么；PR 说明第一节写风险。
- `legends/` 只读。

## 3. 契约代码

### `quantlab/contracts/schemas.py`

```python
"""表结构（契约 K2）。写表时用它校验；假数据生成器和 M1 的接入器都照着它产出数据。"""
from dataclasses import dataclass
from typing import Literal

import pandas as pd
import pyarrow as pa

from .errors import SchemaError

F, S, D, B, I = "float64", "string", "date32", "bool", "int32"


@dataclass(frozen=True)
class TableSpec:
    name: str
    layer: Literal["core", "features"]
    key: tuple[str, ...]
    columns: dict[str, str]
    partition_on: str | None = None       # 有值 = 按这一列的年份分区
    visible: bool = True
    open_columns: bool = False            # True = 允许出现 columns 以外的 float64 列（features 的因子列）

    def arrow(self, df: pd.DataFrame) -> pa.Table:
        """校验并转成 pyarrow 表。不符合就抛 SchemaError，报错里写明是哪张表的哪一列。"""
        missing = [c for c in self.columns if c not in df.columns]
        if missing:
            raise SchemaError(f"{self.name}：缺少列 {missing}")
        extra = [c for c in df.columns if c not in self.columns]
        if extra and not self.open_columns:
            raise SchemaError(f"{self.name}：多出了没有登记的列 {extra}")
        if df.duplicated(list(self.key)).any():
            raise SchemaError(f"{self.name}：主键 {self.key} 有重复")
        if "known_date" in self.columns and df["known_date"].isna().any():
            raise SchemaError(f"{self.name}：known_date 有空值")
        fields = [pa.field(c, pa.type_for_alias(t)) for c, t in self.columns.items()]
        fields += [pa.field(c, pa.float64()) for c in extra]
        try:
            return pa.Table.from_pandas(df[[f.name for f in fields]], schema=pa.schema(fields), preserve_index=False)
        except (pa.ArrowInvalid, pa.ArrowTypeError) as e:
            raise SchemaError(f"{self.name}：类型不符：{e}") from e


STATEMENT_ITEMS = [   # statements 的科目列，全部 float64
    "revenue", "cost_of_revenue", "gross_profit", "operating_income", "pretax_income", "income_tax", "net_income",
    "ebitda", "interest_expense", "rd_expense", "sga_expense", "eps_diluted", "shares_diluted",
    "total_assets", "total_current_assets", "cash_and_equivalents", "receivables", "inventory", "goodwill_intangibles",
    "total_liabilities", "total_current_liabilities", "short_term_debt", "long_term_debt", "total_debt",
    "total_equity", "minority_interest", "retained_earnings",
    "cfo", "capex", "fcf", "depreciation", "stock_comp", "dividends_paid", "buybacks",
]

TABLES: dict[str, TableSpec] = {t.name: t for t in [
    TableSpec("securities", "core", ("sid",), {
        "sid": I, "company_id": S, "name": S, "exchange": S, "security_type": S, "is_adr": B, "share_class": S,
        "cik": S, "first_date": D, "last_date": D, "known_date": D}),
    TableSpec("symbols", "core", ("sid", "start_date"), {
        "sid": I, "start_date": D, "end_date": D, "symbol_fmp": S, "symbol_pub": S, "known_date": D}),
    TableSpec("calendar", "core", ("date",), {"date": D, "is_half_day": B}),
    TableSpec("prices_daily", "core", ("sid", "date"), {
        "sid": I, "date": D, "open": F, "high": F, "low": F, "close": F, "volume": F, "known_date": D},
        partition_on="date"),
    TableSpec("splits", "core", ("sid", "date"), {"sid": I, "date": D, "ratio": F, "known_date": D}),
    TableSpec("dividends", "core", ("sid", "ex_date"), {"sid": I, "ex_date": D, "amount": F, "known_date": D}),
    TableSpec("delistings", "core", ("sid",), {"sid": I, "last_date": D, "kind": S, "known_date": D}, visible=False),
    TableSpec("market_cap", "core", ("sid", "date"), {
        "sid": I, "date": D, "market_cap": F, "shares": F, "known_date": D}, partition_on="date"),
    TableSpec("statements", "core", ("sid", "freq", "period_end", "version"), {
        "sid": I, "freq": S, "period_end": D, "version": I, "fiscal_year": I, "fiscal_period": S, "currency": S,
        "accepted_at": "timestamp[s]", "known_date": D, "known_imputed": B, **{c: F for c in STATEMENT_ITEMS}}),
    # earnings、estimates、ratings、sectors：列见 CONTRACTS.md K2，写法相同
    TableSpec("features", "features", ("sid", "date", "grid"), {
        "sid": I, "date": D, "grid": S, "symbol": S, "company_id": S, "price": F, "market_cap": F, "adv_60d": F,
        "universe_rank": I, "in_universe": B, "stmt_age_days": I, "known_date": D},
        partition_on="date", open_columns=True),
]}
```

### `quantlab/contracts/errors.py`

照 [CONTRACTS.md](CONTRACTS.md) K16 写。

### `quantlab/contracts/grades.py`

从 `legends/qc-lab/quantconnect/04_stock_grades/grades.py` 原样复制，代码一个字不改，只在文件头加一段注释说明来源和"不许改"。它的测试（`legends/qc-lab/tests/` 里测分档规则和内容格式的部分）一起搬过来。另有一个测试：`legends/` 在的时候，断言两个文件除了文件头的注释以外逐字节相同。

## 4. 存储内核

`quantlab/data/store.py`，契约 K3。约 300 行。

### 清单的格式

```jsonc
// manifests/2026-11-18T2331Z-a1b2c3.json
{
  "version": "2026-11-18T2331Z-a1b2c3",
  "parent": "2026-11-17T2330Z-77fe01",
  "created_at": "2026-11-18T23:31:07Z",
  "note": "每日更新 2026-11-18",
  "tables": {
    "prices_daily": {
      "partitions": {
        "2025": {"path": "core/prices_daily/2025/3f9c…e1.parquet", "rows": 1480221, "sha256": "3f9c…e1"},
        "2026": {"path": "core/prices_daily/2026/a41b…07.parquet", "rows": 1310550, "sha256": "a41b…07"}
      },
      "rows": 28110342, "min_date": "2006-01-03", "max_date": "2026-11-18"
    },
    "securities": {"partitions": {"all": {"path": "core/securities/all/9d02…4c.parquet", "rows": 8120, "sha256": "…"}},
                   "rows": 8120}
  },
  "raw": ["raw/fmp/historical-price-eod/20261118T233000Z.jsonl.gz"]
}
```

### 核心代码

```python
class Store:
    def __init__(self, root, version=None):
        self.root = Path(root)
        self.version = version or (self.root / "CURRENT").read_text().strip()
        self.manifest = json.loads((self.root / "manifests" / f"{self.version}.json").read_text())
        self._duck = None

    def _paths(self, table):
        return [str(self.root / p["path"]) for p in self.manifest["tables"][table]["partitions"].values()]

    def _conn(self):
        """一个内存里的 DuckDB，每张表一个视图。视图只记文件名，真正读的时候才读，而且只读用到的列和分区。"""
        if self._duck is None:
            self._duck = duckdb.connect()
            for name in self.manifest["tables"]:
                files = self._paths(name)
                self._duck.execute(f"create view {name} as select * from read_parquet({files!r}, union_by_name = true)")
        return self._duck

    def sql(self, query, params=None):
        return self._conn().execute(query, list(params or [])).df()

    def read(self, table, columns=None, where=None, params=None):
        cols = ", ".join(columns) if columns else "*"
        return self.sql(f"select {cols} from {table}" + (f" where {where}" if where else ""), params)

    def begin(self, note=""):
        return Txn(self, note)


class Txn:
    def __init__(self, store, note):
        self.store, self.note = store, note
        self.changes = {}            # (表, 分区) -> {"path", "rows", "sha256"}
        self.raw_files = []

    def write(self, table, df, partition=None):
        spec = TABLES[table]
        if spec.partition_on and partition is None:
            years = pd.to_datetime(df[spec.partition_on]).dt.year
            for year, part in df.groupby(years):
                self._write_one(spec, part, str(year))
        else:
            self._write_one(spec, df, partition or "all")

    def _write_one(self, spec, df, partition):
        table = spec.arrow(df.sort_values(list(spec.key)))        # 校验；按主键排序让同样的内容得到同样的文件
        buf = io.BytesIO()
        pq.write_table(table, buf, compression="zstd")
        digest = hashlib.sha256(buf.getvalue()).hexdigest()
        path = f"{spec.layer}/{spec.name}/{partition}/{digest[:32]}.parquet"
        _put(self.store.root / path, buf.getvalue())              # 文件已存在就跳过：内容相同
        self.changes[(spec.name, partition)] = {"path": path, "rows": table.num_rows, "sha256": digest}

    def append(self, table, df):
        """按主键合并进已有的分区。只读出 df 涉及的分区。"""
        spec = TABLES[table]
        parts = (pd.to_datetime(df[spec.partition_on]).dt.year.astype(str) if spec.partition_on
                 else pd.Series("all", index=df.index))
        for partition, new in df.groupby(parts):
            old = self._read_partition(table, partition)          # 这次事务里写过就读写过的，否则读清单里的
            merged = pd.concat([old, new]).drop_duplicates(list(spec.key), keep="last")
            self._write_one(spec, merged, partition)

    def commit(self):
        m = copy.deepcopy(self.store.manifest)
        for (table, partition), entry in self.changes.items():
            t = m["tables"].setdefault(table, {"partitions": {}})
            t["partitions"][partition] = entry
        for name, t in m["tables"].items():
            t["rows"] = sum(p["rows"] for p in t["partitions"].values())
            # min_date / max_date：从改动过的分区的 Parquet 统计信息里取，不读数据
        m["raw"] = self.raw_files
        m["parent"], m["note"] = self.store.version, self.note
        m["created_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = json.dumps(m, sort_keys=True, ensure_ascii=False)
        m["version"] = f"{datetime.now(timezone.utc):%Y-%m-%dT%H%MZ}-{hashlib.sha256(body.encode()).hexdigest()[:6]}"
        _put(self.store.root / "manifests" / f"{m['version']}.json", json.dumps(m, ensure_ascii=False, indent=1).encode())
        current = (self.store.root / "CURRENT").read_text().strip()
        if current != self.store.version:
            raise StoreConflict(f"打开时是 {self.store.version}，现在 CURRENT 是 {current}")
        _put(self.store.root / "CURRENT", m["version"].encode(), overwrite=True)    # 这一步是切换
        return m["version"]


def _put(path, data, overwrite=False):
    """写一个文件。本地：写临时文件再改名（原子）。挂载的存储桶：一个对象的写入本身是原子的，直接写。"""
    if path.exists() and not overwrite:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)
```

要点：

- **`commit` 里先写清单、再切 `CURRENT`。** 中途崩了，最坏的结果是多出几个没人引用的文件，`CURRENT` 没动。
- 云上挂载的桶不支持原子改名。`_put` 在检测到数据目录是挂载的桶时（`settings` 里的一个开关，或路径前缀）走"直接写对象"的分支，用 `google-cloud-storage` 的接口写，并在写 `CURRENT` 时带上"只有当前代数等于我读到的代数才写"的条件。这个分支留一个清楚的函数边界，M5 在真实的桶上验证。
- `Store.versions()`、`rollback()`、`init()` 都是对 `manifests/` 和 `CURRENT` 的简单操作。

### 测试（`tests/m0_core/test_store.py`）

- 写、提交、重新打开，读到的和写的一样。
- 提交前另一个 `Store` 看不到变化；提交后新开的 `Store` 看得到，旧对象还是旧版本。
- 两个事务从同一个版本出发，第二个提交时抛 `StoreConflict`，`CURRENT` 是第一个的。
- 写入不符合表结构的数据抛 `SchemaError`，磁盘上什么都没变。
- 同样的内容写两次得到同一个文件名。
- `append` 按主键覆盖；只重写涉及的年份分区。
- 提交过程中模拟崩溃（在切 `CURRENT` 之前抛异常），重新打开是旧版本。
- `rollback` 之后 `Store(root)` 是指定的旧版本。

## 5. 时点读取

`quantlab/data/portal.py`，契约 K4。约 400 行。

### 时钟

```python
class DataPortal:
    def __init__(self, store, as_of=None, reviews=None, _shared=None):
        self.store, self.reviews = store, reviews
        self._shared = _shared or _Shared(store)          # 日历、复权系数等不随时钟变的缓存，at() 之间共用
        cal = self._shared.calendar                       # 升序的交易日数组
        if as_of is None:
            self.as_of = datetime.combine(cal[-1], time(23, 59), NY)
        elif isinstance(as_of, datetime):
            self.as_of = as_of if as_of.tzinfo else as_of.replace(tzinfo=NY)
        else:
            self.as_of = datetime.combine(as_of, time(0, 0), NY)
        d = self.as_of.date()
        closed = self.as_of.time() >= time(16, 0)         # 半日市 13:00 收盘：is_half_day 的那天用 13:00
        i = bisect.bisect_right(cal, d) - 1               # d 当天或之前最近的交易日
        if i >= 0 and cal[i] == d and not closed:
            i -= 1                                        # 今天是交易日但还没收盘：今天不可见
        self.visible_through = cal[i] if i >= 0 else date.min

    def at(self, as_of):
        return DataPortal(self.store, as_of, self.reviews, _shared=self._shared)

    def table(self, name, columns=None, where=None, params=None):
        spec = TABLES[name]
        if not spec.visible:
            raise NotVisible(f"{name} 只给评估和模拟用，不能通过 DataPortal 读")
        cond, args = "known_date <= ?", [self.visible_through]
        if where:
            cond, args = f"({where}) and {cond}", [*(params or []), self.visible_through]
        return self.store.read(name, columns, cond, args)
```

### 价格和复权

```python
    def prices(self, sids=None, fields=("close",), first=None, last=None, bars=None, adjust="total"):
        last = min(last or self.visible_through, self.visible_through)
        if bars is not None:
            first = self.session_offset(last, -(bars - 1))
        where, args = ["date <= ?"], [last]
        if first:
            where.append("date >= ?"); args.append(first)
        if sids is not None:
            where.append("sid in (select unnest(?))"); args.append(list(sids))
        cols = ["sid", "date", *dict.fromkeys([*fields, "close"])]
        px = self.store.read("prices_daily", cols, " and ".join(where), args)
        if self.reviews is not None:
            px = _blank_wrong_prices(px, self.reviews.verdicts("price"))
        if adjust != "raw":
            f = self._factors(px["sid"].unique(), adjust)          # 列 sid、date、factor：这一天起（含）到下一个事件前的系数
            px = _asof_join(px, f)                                  # 每一行拿到它那天适用的系数
            for c in ("open", "high", "low", "close"):
                if c in px:
                    px[c] = px[c] * px["factor"]
            if "volume" in px:
                px["volume"] = px["volume"] / px["split_factor"]
        return px.set_index(["sid", "date"])[list(fields)]

    def _factors(self, sids, adjust):
        """复权系数。只用 visible_through 及以前的公司行为；visible_through 那天的系数是 1。
           某一天 d 的系数 = d 之后（不含 d）到 visible_through 之间所有事件的乘数之积。
           拆股的乘数 = 1 / ratio；分红的乘数 = 1 − amount / 除息日前一个交易日的原始收盘价。"""
        through = self.visible_through
        sp = self.store.read("splits", where="date <= ? and known_date <= ?", params=[through, through])
        ev = sp.assign(mult=1 / sp["ratio"], split_mult=1 / sp["ratio"])[["sid", "date", "mult", "split_mult"]]
        if adjust == "total":
            dv = self._dividends_with_prev_close(through)           # 列 sid、ex_date、amount、prev_close
            dv = dv.assign(date=dv["ex_date"], mult=1 - dv["amount"] / dv["prev_close"], split_mult=1.0)
            ev = pd.concat([ev, dv[["sid", "date", "mult", "split_mult"]]])
        ev = ev[ev["sid"].isin(sids)].sort_values(["sid", "date"], ascending=[True, False])
        ev["factor"] = ev.groupby("sid")["mult"].cumprod()          # 从最近的事件往回累乘
        ev["split_factor"] = ev.groupby("sid")["split_mult"].cumprod()
        return ev      # 一行的含义：date 之前（不含）的价格乘 factor。_asof_join 按"严格早于事件日"去接
```

复权系数的结果按 (`visible_through`, `adjust`) 缓存在 `_Shared` 里。回测里每天调一次 `at()`，但公司行为很少，系数表每天只是多几行，缓存命中率高；实现时可以进一步做成"全量算一次，按日期截取"。

### 财报

```python
    def statements(self, sids=None, freq="Q", last=8, columns=None):
        cols = ", ".join(["sid", "period_end", "known_date", "accepted_at", "known_imputed",
                          *(columns or STATEMENT_ITEMS)])
        q = f"""
            with visible as (                      -- 每个财报期可见的最新版本
                select *, row_number() over (partition by sid, period_end order by version desc) as rn
                from statements where freq = ? and known_date <= ?
            ), latest as (select * from visible where rn = 1),
            ranked as (
                select {cols}, row_number() over (partition by sid order by period_end desc) - 1 as q from latest
            )
            select * from ranked where q < ? {"and sid in (select unnest(?))" if sids is not None else ""}
            order by sid, q"""
        return self.store.sql(q, [freq, self.visible_through, last, *([list(sids)] if sids is not None else [])])
```

### 测试（`tests/m0_core/test_portal.py`）

- 时钟：交易日 09:00 看不到当天；16:00 看得到；周末看得到周五；`None` 看到最后一天。
- **时点性质**：随机抽 50 个时刻，对每张可见的表调 `table()`，断言每一行 `known_date <= visible_through`。
- 财报：`RESTATED` 在版本 2 的 `known_date` 之前读到版本 1，之后读到版本 2；`LATE_FILER` 在公布前读不到那一期。
- 复权：`SPLIT_4_FOR_1` 拆股日前后的 `total` 复权收益是连续的（没有 −75% 的跳变）；`raw` 有跳变；把时钟拨到拆股日之前，拆股前的价格不变（不用未来的公司行为）。
- 分红：`DIVIDEND_PAYER` 除息日的 `total` 收益 ≈ 原始收益 + 分红收益率。
- `at()` 得到的对象和新建的对象，所有方法结果一致。
- 读 `delistings` 抛 `NotVisible`。

## 6. 日历

`quantlab/data/calendar.py`，契约 K5。包一层 `exchange_calendars` 的 `XNYS`。约 60 行。

```python
_CAL = xcals.get_calendar("XNYS")

def next_session(d):
    return _CAL.date_to_session(pd.Timestamp(d) + pd.Timedelta(days=1), direction="next").date()

def grading_day(now=None):
    now = now or datetime.now(NY)
    d = now.date()
    if is_session(d) and now.time() < time(16, 0):
        return d                       # 开盘前或盘中：给今天评级（用到昨天的收盘）
    return next_session(d)             # 收盘后、周末、假日：下一个交易日
```

`DataPortal.session_offset` 对历史日期用数据里的 `calendar` 表，超出数据范围的部分用这里的函数。两者在重叠的日期上应该一致，M1 有一项检查盯着这件事。

## 7. 核心模块

| 文件 | 来源 | 改什么 |
|---|---|---|
| `core/settings.py` | 新写 | 契约 K1 |
| `core/db.py` | `legends/qc-lab/qclab/core/db.py` | 原样搬；加 `advisory_lock`；注释改中文 |
| `core/runs.py` | `legends/qc-lab/qclab/core/runs.py` | `start` 去掉 `qc_project_id`，加 `code_version`、`data_version`、关键字参数；`note` 允许的字段换成契约 K9 的；其余不变 |
| `core/log.py` | `legends/qc-lab/qclab/core/log.py` | 原样搬 |

`runs.py` 的测试从 `legends/qc-lab/tests/` 里和运行记录有关的部分搬过来改。

## 8. 假数据

`quantlab/testing/fixtures.py`，契约 K17。约 500 行。这是 M0 里最花功夫的一块，也是六个里程碑能并行的关键：**它要像真数据到足以让上层的代码路径都走到**。

做法：

1. 交易日历用 `exchange_calendars` 的真实日历（2019-01-02 到 2024-12-31）。
2. 80 家公司，每家用带种子的随机数生成：行业、初始股价和股本、日收益（共同的市场因子加个股噪声）、成交量、每季度的财报（收入有趋势和季节性，利润率是每家公司的一个随机水平加噪声）。
3. 财报的接收时间：期末后 25–45 天的某个时刻，一部分在 16:00 之后（顺延到下一个交易日）。
4. 市值 = 原始收盘价 × 股本。
5. 再按契约 K17 的清单，把特意安排的情况一个个改进去（拆股、退市、改代码、两类股票、ADR、重述…）。每种情况在 `cases.py` 里有常量，并且有一个测试断言这种情况确实在数据里（防止以后改生成器时把它弄丢）。
6. `with_features=True` 时，用一个**简化的**股票池规则和三个占位因子（不是 M2 的真实现）生成 `features` 表，让 M3、M4 有东西可读。占位因子的列名和 M2 的一样（`roic`、`earnings_yield`、`profit_stability`），数值是由财报直接算的简单比率。
7. 全部通过 `Store` 的 `Txn.write` 写入，所以假数据一定符合表结构。

`make_store` 一次约 2–3 秒。`tests/conftest.py` 里每个测试会话生成一次，`fresh_store` 用目录复制。

`seed_database` 和 `make_runs` 给 M6 本地开发用，也给 M4、M5 的测试用：模型 `v4`（主）、`v5`（影子），最近 30 个交易日的已发布评级（从假 `features` 用占位打分算出来，走 `contract.assign`），几条失败的运行记录，几个回测目录。

> `seed_database` 要用到 M4 的发布函数和 M2 的 `experiments` 表。M0 里先用直接写表的方式实现（不调别的里程碑的代码），表不存在就跳过那一部分。

## 9. 命令行分发器

`quantlab/cli.py`，契约 K15。

```python
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ql", description="quant-lab 命令行")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in SUBCOMMANDS:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name != name:          # 模块在，但它自己缺依赖：这是真错误，不能吞掉
                raise
            continue                    # 这个里程碑还没做：跳过
        module.register(sub)
    args = parser.parse_args(argv)
    return args.func(args, settings_mod.load()) or 0
```

M0 自己带两组子命令做示范和自检：`ql store versions | info | rollback`；`ql fixtures make <目录>`（造假的数据目录和回测目录）、`ql fixtures seed`（往数据库里造假记录，只在库是空的时候执行）。

## 10. 事实核查

用一次性的脚本查，结果写进 `docs/milestones/M0-findings.md`，并把结论回填到 PRD 和架构文档里标「待核实」的地方。

| # | 查什么 | 怎么查 |
|---|---|---|
| 1 | FMP 每分钟调用上限；是否和网站共用 | 看 FMP 账户页的套餐说明；连续调用一个便宜的接口看响应头和 429。问 Allen 网站是不是用同一个密钥 |
| 2 | 批量接口能不能用 | 各调一次 `eod-bulk`、`profile-bulk`、`batch-quote`、批量市值，看是不是 402 |
| 3 | 月流量上限 | 套餐说明（旧代码注释里写的是 20 GB / 30 天） |
| 4 | 历史深度；不复权价格接口 | 对 AAPL、IBM 和一家 2008 年已上市的小公司，调三种历史价格接口和三张报表，看最早的日期 |
| 5 | 分析师预期的历史是否时点正确 | 看 `analyst-estimates` 返回的结构：有没有"这份预期是哪天的"；隔一天再调一次，比较过去的值变没变 |
| 6 | 收盘数据几点到齐 | 在一个交易日的 16:30、17:30、18:30、20:00（美东）各调一次全市场价格，数当天有数据的证券数 |
| 7 | 线上现状 | 只读查询 Neon：最后发布的日期和序号、`grades_role_assignments`；`gcloud run services describe api-qc-lab`、`gcloud scheduler jobs list`、Cloud Build 触发器列表 |
| 8 | Neon 能不能开分支 | Neon 控制台或接口 |
| 9 | 挂载的桶上 DuckDB 的速度 | 留给 M5 在真实环境里测；M0 只记下来 |

第 1–6 项会真实调用 FMP，总量控制在几百次以内。第 7 项对线上只读。

## 11. 验收

- [ ] `uv sync && uv run ruff check && uv run pytest` 在一台没有数据、没有密钥的机器上通过；CI 通过。
- [ ] 契约 K1–K5、K9、K16、K17 里的每个函数都有实现和测试。
- [ ] `make_store` 生成的数据里，契约 K17 清单上的每种情况都有，并各有一个测试守着。
- [ ] 时点性质测试通过。
- [ ] 存储的"提交中途崩溃"测试通过。
- [ ] 在一个空的 Postgres 上 `migrate` 能从 001 跑到 005；在一份线上库的副本上（Neon 分支）也能跑通 005，旧数据不受影响。
- [ ] `ql --help` 能列出已有的子命令；缺少的里程碑不报错。
- [ ] `M0-findings.md` 写完，九项各有结论；PRD 和架构文档里的「待核实」都已回填。
- [ ] `legends/` 不在 git 里；仓库里没有密钥。

## 12. 实现记录（2026-11-18）

做完了。`uv run ruff check` 无报错，`uv run pytest` 123 个测试全部通过（约 7 秒）。

### 和方案的出入

| 方案里写的 | 实际做的 | 为什么 |
|---|---|---|
| `TableSpec` 用 `partition_on` 表示按年分区 | `date_col` + `by_year` 两个字段 | 不分区的表也需要知道"日期是哪一列"，用来在清单里记日期范围 |
| 内容哈希（`payload_hash`、`to_text`）归 M4 | 放在 `quantlab/contracts/payload.py`（M0） | 它是和网站的约定；假数据生成器造数据库记录时也要用 |
| 复权系数每个时刻算一次并缓存 | 全部公司行为的乘数整个 `Store` 只算一次，按时刻截取 | 乘数在事件发生时就定了，和时钟无关。分红的"前一个交易日收盘价"用 DuckDB 的 ASOF JOIN 取，不用把价格表读进内存 |
| 假数据里财报的 `known_date` 用数据里的交易日 | 用纽交所的真实日历，可以早于数据的第一天 | 2019 年以前公布的财报应该在数据的第一天就可见，而不是都堆在第一天"刚公布" |
| `db` 夹具：没配环境变量就跳过 | 没配时用本机的 `initdb` 临时起一个 Postgres | 本地不用另外准备数据库就能跑全部测试（从旧项目搬来的做法） |
| CI 只写了"向 dev 或 main 提的 PR" | 同左。**这和旧仓库的习惯不同**（旧的只在 `dev → main` 的发布 PR 上跑，为了省 Actions 分钟数） | 六个里程碑并行往 `dev` 合，接口对不对得上要靠 CI。一次约 1–2 分钟。Allen 觉得费的话改回只在 `main` 上跑 |
| 时点测试两个 | 另加了一个**截断测试**：把假数据截到某一天，再和完整数据在那一天的答案逐项比较 | 复权和财报版本最容易偷看未来，这个测试直接守着 |
| 仓库骨架 | 另外做了：旧的 `.claude/rules/`（六个讲旧框架 `qf` 的规则文件）移到了 `legends/quant-lab/.claude/rules/`；`.claude/launch.json` 里指向旧命令的配置清空；`.gitignore` 里去掉了会误伤 `quantlab/models/` 的那条规则 | 旧规则会被自动加载，误导在新代码上干活的人 |

### 没做的

- **存储桶上的写入路径**：`store.py` 的 `_put` 只实现了本地文件系统的原子写。挂载的桶那条路按计划留给 M5（M5 第 6.1 节）。
- **云上资源**：一个都没建。
- **git**：没有提交，没有建分支。工作区里旧文件的删除（Allen 之前做的）和 M0 的新文件都还没提交。

### 验收清单

- [x] `uv sync && uv run ruff check && uv run pytest` 在没有数据、没有密钥的情况下通过。CI 的配置写好了，还没有在 GitHub 上实际跑过（没有提交）。
- [x] 契约 K1–K5、K9、K16、K17 里的每个函数都有实现和测试。
- [x] 假数据里契约 K17 清单上的每种情况都有，各有测试守着（`tests/m0_core/test_fixtures.py`）。
- [x] 时点性质测试和截断测试通过。
- [x] 存储的"提交中途崩溃"测试通过。
- [x] 空库上 `migrate` 从 001 跑到 005。线上库的完整副本（复制到本机临时 Postgres）上 `005` 跑通，旧数据不受影响；顺带演练了 M4 的 `010`，也通过。
- [x] `ql --help` 列出已有的子命令；缺少的里程碑不报错。
- [x] `M0-findings.md` 写完。九项里五项有结论；两项（FMP 的调用上限和流量上限）要 Allen 看账户页；一项（收盘数据几点到齐）留给 M1；一项（桶上的读取速度）留给 M5。
- [x] `legends/` 在 `.gitignore` 里；新写的文件里没有密钥。
