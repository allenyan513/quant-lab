# M4 评级产品和对外接口

| | |
|---|---|
| 版本 | v0.1 草稿 |
| 一句话 | 一天的评级怎么从因子表变成发布出去的内容；模型的登记和角色；网站用的 `/v1`；旧控制台。大部分是把旧 `qclab` 搬过来，去掉和 QC 通信的部分 |
| 前置 | M0 |
| 开发时不依赖 | M1–M3、M5、M6。输入是一张因子表（测试里手造）和一个模型（测试里用假模型） |
| 拥有 | `quantlab/products/`、`quantlab/api/{app,auth,v1,cli}.py`、`quantlab/api/console/`、`sql/010–019`、`tests/m4_grades/` |
| 提供的契约 | K8（`grade_day`、`validate`、`publish`、`run_model`、`plan`、管理函数）；K15 的 `create_app` |
| 规模 | 约 1,800 行代码加测试（其中一半以上是搬运） |
| 必读 | [CONTRACTS.md](CONTRACTS.md) K7、K8、K9、K14、K15；[PRD.md](../PRD.md) 第 9 节；[ARCHITECTURE.md](../ARCHITECTURE.md) 第 8、10、13 节 |
| 参考的旧代码 | `legends/qc-lab/qclab/` 全部；`legends/qc-lab/tests/`；`legends/qc-lab/docs/grades_pull_service.md`、`sweetvaluelab_grades_schema_2.md`、`qclab_deploy.md` |

## 1. 范围

### A 阶段（恢复线上要用）

- 搬运：发布、模型登记和角色、`/v1`、鉴权、旧控制台、服务的装配。
- 新写：`grade_day`、`validate`、`run_model`、`plan`。
- 迁移 `010`。
- 对比报告（接管线上时用）。
- 命令：`ql grades`、`ql admin`、`ql web`。

### B 阶段

- 第二个产品 `grades_short`：登记、角色、发布通道、`/v1` 下的并列路径。
- "无信号不评级"在输出格式里怎么表示（要和网站约定）。

### 不做

- 算因子、定义模型（M2）。
- 定时、流水线的编排、部署（M5）。M4 提供"给一个模型算一天并发布"这个单元，M5 负责什么时候调它。
- 新的 Web 界面（M6）。M4 把旧控制台原样搬过来顶着。

**最高原则：网站一行不改。** `/v1` 的路径、参数、返回的每个字段、状态码、`ETag`、内容哈希的算法，都和旧服务一模一样。拿不准的地方以旧代码的行为为准，不以文档为准。

## 2. 搬运清单

| 旧文件（`legends/qc-lab/`） | 新文件 | 怎么改 |
|---|---|---|
| `qclab/grades/store.py` | `quantlab/products/grades/store.py` | 查询加 `product` 条件（`on_day`、`open_assignment`、`models`…）；`add_model` 的参数换成契约 K8 的 |
| `qclab/grades/admin.py` | `quantlab/products/grades/admin.py` | 加 `product`；"当前主模型"按产品找 |
| `qclab/grades/payload.py` | `quantlab/products/grades/publish.py` | `_canonical`、`payload_hash`、`to_text` 已经由 M0 原样搬到 `quantlab/contracts/payload.py`（和网站的约定），这里从那里导入，不要再复制一份；`rebuild` 不要了（那是从 QC 日志重建内容用的）；新加 `publish` |
| `qclab/grades/job.py` | `quantlab/products/grades/job.py` | 大改：去掉等 QC 回测的状态机，只留"计划"和"发布、判重、判冲突"的逻辑（第 4 节） |
| `qclab/grades/routes.py` | `quantlab/api/v1.py` | `build(connect)` 变成 `build(connect, product="grades", prefix="/v1")`；其余不动 |
| `qclab/grades/contract.py` | 不要了 | 输出格式现在是 `quantlab.contracts.grades`（M0） |
| `qclab/api.py` | `quantlab/api/app.py`、`auth.py` | 去掉 `/tasks/grades`、`/tasks/datasets` 和 QC 客户端；鉴权函数单拿出来；加挂 M6 的钩子（契约 K15） |
| `qclab/console/` | `quantlab/api/console/` | 路由和模板原样搬；模板里显示 QC 回测号、编译号的地方换成代码版本和数据版本 |
| `qclab/jobs.py` | `quantlab/products/grades/cli.py` | `admin` 子命令原样；`grades-daily` 换成第 6 节的 `ql grades` |
| `qclab/qc/`、`qclab/datasets/` | 不要了 | — |
| `tests/test_api.py`、`test_payload.py`、`test_admin.py`、`test_console.py` | `tests/m4_grades/` | 原样搬，改导入路径。**`test_api.py` 是"网站一行不改"的验收，断言不许放松** |
| `tests/test_grades_job.py` | `tests/m4_grades/test_job.py` | 按新的 `run_model` 重写；判重和判冲突的用例保留 |

搬运时注释和文档字符串翻成中文（PRD 的 D7）。**逻辑不要顺手"优化"**：这些代码在线上跑过，改一处就多一处要重新验证的地方。

## 3. 生成一天的评级

`quantlab/products/grades/daily.py`，契约 K8。

```python
from quantlab.contracts import grades as contract
from quantlab.contracts.errors import GradeError


def grade_day(features, model, as_of, data_through, role=None, generated_at=None):
    """因子表的一天 → 发布的内容。纯函数。"""
    x = features[features["in_universe"]]
    if x.empty:
        raise GradeError(f"{as_of}：股票池是空的")
    symbol = x["symbol"]
    if symbol.isna().any() or symbol.duplicated().any():
        bad = sorted(symbol[symbol.duplicated(keep=False)].dropna().unique())
        raise GradeError(f"{as_of}：代码为空或重复 {bad[:10]}")
    missing = [c for c in model.FEATURES if c not in x.columns]
    if missing:
        raise GradeError(f"{model.VERSION} 需要的因子不在因子表里：{missing}")

    scores, reasons = model.score(x)                                   # 行索引 sid
    bad_reason = set(reasons.values()) - set(contract.REASONS)
    if bad_reason:
        raise GradeError(f"{model.VERSION} 给出了约定之外的原因：{sorted(bad_reason)}")
    graded = contract.assign(scores.dropna().rename(symbol), schema=model.SCHEMA)       # 换成代码再排：同分按代码字母序
    return contract.payload(as_of, data_through, model.VERSION, model.UNIVERSE, list(symbol), graded,
                            {symbol[sid]: r for sid, r in reasons.items()},
                            generated_at=generated_at, schema=model.SCHEMA, role=role)


def validate(body, previous=None):
    """发布前的检查。返回问题列表，空 = 通过。阈值是模块顶部的常量。"""
    problems = []
    n = sum(body["counts"][g] for g in "SABCD")
    size = body["universe"]["size"]
    if not MIN_UNIVERSE <= size <= MAX_UNIVERSE:                       # 1,500 – 3,500
        problems.append(f"股票池大小 {size} 不在 {MIN_UNIVERSE}–{MAX_UNIVERSE} 之间")
    if n < MIN_GRADED_SHARE * size:                                    # 至少 60% 评上了
        problems.append(f"只有 {n} / {size} 只评上了级")
    tickers = [g["ticker"] for g in body["grades"]]
    if len(set(tickers)) != len(tickers):
        problems.append("代码有重复")
    want = _expected_counts(n, body.get("grade_cuts"))                 # 用和分档同一个整数算法算出每档应该有几只
    got = {g: body["counts"][g] for g in "SABCD"}
    if want != got:
        problems.append(f"各档数量 {got} 和按比例应有的 {want} 不一致")
    if previous is not None:
        before = {g["ticker"]: g["grade"] for g in previous["grades"] if g["grade"]}
        both = [g for g in body["grades"] if g["grade"] and g["ticker"] in before]
        changed = sum(g["grade"] != before[g["ticker"]] for g in both) / max(len(both), 1)
        if changed > MAX_DAILY_CHANGED:                                # 40%
            problems.append(f"和上一个评级日相比 {changed:.0%} 的股票换了档")
    return problems
```

要点：

- 输入的 `features` 已经带了对外写法的 `symbol`（契约 K2），所以这里不需要读数据仓库，也不做代码转换。
- 同分的排序在 `contract.assign` 里按代码字母序，和旧系统、和网站的校验一致。
- `validate` 的"换档比例"检查在切换模型的那一天会报警（`v2` 到 `v4`），所以 `previous` 只传**同一个模型**上一个评级日的内容；新模型第一天没有 `previous`。

## 4. 给一个模型算一天并发布

`quantlab/products/grades/job.py`、`publish.py`，契约 K8。

```python
@dataclass
class Step:
    model_version: str
    role: str
    state: Literal["published", "duplicate", "conflict", "failed", "skipped"]
    detail: str = ""
    seq: int | None = None


def plan(conn, product, as_of, models=None, test=False) -> list[dict]:
    """这一天要跑哪些模型，主模型在前：[{"model_version", "role"}]。
       models：只跑这几个（必须已登记）；默认是这一天有角色的全部。
       test=True：角色都记成 test，版本号加 -test 后缀（不进网站的拉取列表，不占正式版本的位置）。"""


def run_model(connect, product, spec, as_of, features, data_through, *,
              code_version, data_version, execution=None, force=False) -> Step:
    """给一个模型算 as_of 这一天并发布。connect：() -> 数据库连接的上下文管理器，每一小步开一个短事务。"""
    version, role = spec["model_version"], spec["role"]
    with connect() as conn:
        if not force and runs.published(conn, product, as_of, version):
            return Step(version, role, "skipped", "已经发布过")
        run_id, _ = runs.start(conn, product, as_of, version, role, code_version=code_version,
                               data_version=data_version, execution=execution)
    try:
        model = models.get(version.removesuffix("-test"))
        body = grade_day(features, model, as_of, data_through, role=role)
        if version.endswith("-test"):
            body["model_version"] = version
        with connect() as conn:
            previous = _previous_body(conn, product, version, as_of)
        problems = validate(body, previous)
        if problems:
            with connect() as conn:
                runs.finish(conn, run_id, "failed", "validate_failed", "；".join(problems))
            return Step(version, role, "failed", "；".join(problems))
        with connect() as conn:
            done = publish(conn, product, body, run_id)
        return Step(version, role, done.state, "", done.seq)
    except GradeError as e:
        kind = "model_error"
    except Exception as e:                       # 模型或内容生成里的任何错误：记下来，不影响下一个模型
        kind = "internal"
    with connect() as conn:
        runs.finish(conn, run_id, "failed", kind, repr(e))
    return Step(version, role, "failed", repr(e))
```

```python
# publish.py
def publish(conn, product, body, run_id) -> Published:
    text, digest = to_text(body), payload_hash(body)
    as_of, version = date.fromisoformat(body["as_of"]), body["model_version"]
    runs.note(conn, run_id, data_through=date.fromisoformat(body["data_through"]),
              universe_name=body["universe"]["name"], universe_size=body["universe"]["size"],
              counts=body["counts"], schema_version=body["schema_version"], payload_hash=digest)
    existing = runs.published(conn, product, as_of, version)
    if existing is None:
        try:
            with conn.transaction():                               # 保存点：唯一索引冲突时只回滚这一小段
                seq = runs.publish(conn, run_id, text)
                store.write_rows(conn, body)
            return Published("published", seq, digest)
        except psycopg.errors.UniqueViolation:                     # 检查和写入之间被别人抢先发布了
            existing = runs.published(conn, product, as_of, version)
    same = existing["payload_hash"] == digest
    runs.finish(conn, run_id, "duplicate" if same else "conflict",
                None, None if same else "和已发布的内容不同")
    return Published("duplicate" if same else "conflict", None, digest)
```

- 判重和判冲突的逻辑照旧 `job.py` 第 141–180 行搬。
- **`force`**：只用来重跑一个失败的日子。已经发布过的日子即使 `force` 也不会改，只会得到 `duplicate` 或 `conflict`。
- 这里没有锁。"同一时刻只有一个流水线在跑"由 M5 保证；即使没保证，唯一索引也挡得住重复发布。

## 5. 数据库迁移

`sql/010_grades_products.sql`：

```sql
-- 010：评级有了第二个产品（短期）。模型和角色各加 product 列，旧行都是长期评级。
-- "每天只有一个主模型"改成"每个产品每天只有一个主模型"。
alter table grades_models add column product text not null default 'grades';
alter table grades_models add column model_file text;              -- quantlab/models/ 下的模块名，例如 long_v4
alter table grades_models alter column qc_model drop not null;     -- QC 时期的参数，新模型不填

alter table grades_role_assignments add column product text not null default 'grades';

-- 旧的两个排他约束没有显式起名，按类型找出来删掉，再按新规则建
do $$
declare c text;
begin
  for c in select conname from pg_constraint
           where conrelid = 'grades_role_assignments'::regclass and contype = 'x' loop
    execute format('alter table grades_role_assignments drop constraint %I', c);
  end loop;
end $$;

alter table grades_role_assignments add constraint grades_one_primary_per_product
  exclude using gist (product with =, daterange(effective_from, effective_to, '[]') with &&) where (role = 'primary');
alter table grades_role_assignments add constraint grades_one_role_per_model
  exclude using gist (model_version with =, daterange(effective_from, effective_to, '[]') with &&);
```

- `grades_rows` 不动：模型版本号在两个产品之间不重复（长期 `v4`、`v5`…；短期用 `s1`、`s2`…），`add_model` 里检查。
- 迁移要在**线上库的一份副本**（Neon 分支）上先跑一遍，确认旧的角色记录都还在、两个新约束建得上。这一步写进验收。
- 回滚：这份迁移只加列、换约束，旧版本的服务代码（不认识 `product` 列）照常能读写。所以接管线上时即使把流量切回旧版本也没问题。

## 6. `/v1`

`quantlab/api/v1.py`。旧 `routes.py` 原样搬，只把固定的 `PRODUCT` 换成参数：

```python
def build(connect, product: str = "grades", prefix: str = "/v1") -> APIRouter:
    router = APIRouter(prefix=prefix)
    # 下面七个路由的函数体和旧代码相同，凡是用到 PRODUCT 的地方换成 product
    #   GET {prefix}/feed  /grades/latest  /grades/{as_of}/{model_version}  /models  /runs  /tickers/{ticker}  /status
    return router
```

返回值里和 QC 有关的字段（`/v1/runs` 的 `qc_project_id`、`compile_id`、`backtest_id`、`code_hash`）**保留**，新的运行这些是空。契约是"字段只加不减"。新加 `code_version`、`data_version`。

`/v1/status` 里"今天该有哪一天的结果"的算法照旧（今天的日期，周末退到周五）。不要换成 K5 的 `grading_day`：网站的健康检查按旧行为写的。

## 7. 服务的装配

`quantlab/api/app.py`、`auth.py`。

```python
def create_app(settings=None, connect=None, migrate=True) -> FastAPI:
    settings = settings or settings_mod.load()
    connect = connect or partial(db.connect, settings.database_url)
    token = require_token(settings)                        # auth.py：和旧代码同样的比较方式

    @asynccontextmanager
    async def lifespan(app):
        if migrate:
            db.migrate(settings.database_url)
        yield

    app = FastAPI(title="quantlab", version="1", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.include_router(v1.build(connect, "grades", "/v1"), dependencies=[Depends(token)])
    if short_enabled(settings):                            # B 阶段
        app.include_router(v1.build(connect, "grades_short", "/v1/short"), dependencies=[Depends(token)])

    try:
        from quantlab.api import internal                  # M6。存在就由它接管 /console 和 /api
    except ModuleNotFoundError as e:
        if e.name != "quantlab.api.internal":
            raise
        internal = None
    if internal is not None and settings.console != "legacy":
        internal.mount(app, settings, connect)
    else:
        app.include_router(console_routes.build(connect, settings))     # 旧控制台

    @app.get("/")
    def root():
        return RedirectResponse("/console", status_code=303)

    @app.get("/health")
    def health():
        return {"ok": True}

    return app
```

- 旧服务的 `/tasks/grades`、`/tasks/datasets` 不搬。它们是给旧的定时任务调的；新的定时直接触发 Cloud Run Job（M5）。接管线上时旧的两个定时任务会被停掉，在这之前它们调到新服务会得到 404，没有副作用。
- 启动命令和旧的一样：`uvicorn quantlab.api.app:app`，用模块级的 `__getattr__` 惰性建 `app`。
- `ql web [--port 8000] [--reload]`：本地起服务，相当于旧的 `scripts/dev.sh`。**本地默认连的是 `.env` 里的数据库；如果那是线上库，启动时打印一行醒目的提示。**

## 8. 命令

`quantlab/products/grades/cli.py`。

```
ql admin add-model v4 --product grades --schema 2 --universe us_top3000_adv1m --file long_v4 --description "…"
ql admin set-primary v4 --from 2026-11-24 --by allen [--note "…"]
ql admin add-shadow v5 --from 2026-11-24 --by allen
ql admin end-role v1 --last-day 2026-11-21
ql admin list [--product grades]

ql grades run --date 2026-11-24 [--product grades] [--models v4,v5] [--test] [--force] [--dry-run]
ql grades status [--date …]
ql grades compare v2@2026-11-04 v4-test@2026-11-24
ql web
```

`ql grades run`：手动给一天评级。它自己打开数据仓库，从 `features` 表里读那一天（没有就报错，提示先 `ql features build`），然后对计划里的每个模型调 `run_model`。`--dry-run` 只生成内容并跑 `validate`，打印各档数量，不碰数据库。

> `ql grades run` 读因子表时要用 `DataPortal`（契约 K4）。这是 M4 里唯一碰数据仓库的地方，而且只在命令行这一层；`grade_day`、`run_model` 本身不碰。测试用假数据里自带的 `features` 表。

`add-model` 时可以省略 `--schema`、`--universe`、`--description`，从模型文件里取（`models.get`）。M2 没接上时必须手填。

## 9. 对比报告

`quantlab/products/grades/compare.py`。接管线上时用它回答："`v4` 和 QC 时期的 `v2` 差多少？"

```python
def compare(conn, a: tuple[date, str], b: tuple[date, str]) -> dict:
    """两次发布（日期, 模型版本）的对比。可以是不同的日期。全部从 grades_rows 算，不需要数据仓库。
       返回：
         universe：a 有几只、b 有几只、都有的几只、只在 a 的、只在 b 的（各列前 50 个代码）
         graded：两边都评上级的几只
         same_grade：两边都评上的里面，同档的比例
         within_one：差一档以内的比例
         rank_corr：名次的相关系数
         crosstab：5 × 5 的档位交叉表（加未评级的一行一列）
         movers：从 S 或 A 掉到 C 或 D 的、和反过来的，各列前 30 个"""

def render(report: dict) -> str       # 中文的纯文本报告，可以贴进 PR 或邮件
```

`store.crosstab`、`store.agreement`（旧代码已有）要求两边是同一天；这里放宽成任意两次发布。

怎么读这份报告（写进报告的开头）：数据源不同，两者不会一样。大致的预期是股票池重合 85% 以上、同档 50% 以上、名次相关 0.7 以上。明显低于这些，先怀疑代码写法没对上或因子口径有错，而不是"数据就是这样"。

## 10. B 阶段：短期评级的通道

短期评级的模型要等研究出结果，但通道可以先通：

- `PRODUCTS` 里已经有 `grades_short`；迁移 `010` 已经加了 `product`。
- 登记一个占位模型 `s0`（M2 提供，随便用一个价格因子打分），角色 `test`，端到端跑通：`ql grades run --product grades_short --models s0 --test`。
- `/v1/short/*` 七个路径，内容格式和长期的相同。

**"无信号不评级"**：现在的输出格式只有两种未评级原因。短期评级需要第三种 `no_signal`。`quantlab/contracts/grades.py` 是和网站的约定，不能悄悄改：

1. 和网站那边商定：是加一种原因（出一个 schema 3），还是没信号的股票干脆不出现在内容里。
2. 定了以后走契约变更（[README.md](README.md) 第 6 节），由总设计师改 `contracts/grades.py`。
3. 短期评级在网站上显示本来就要改网站代码，所以这件事不违反"一行不改"（那句话说的是长期评级）。

这一步到真正要上短期评级时再做，B 阶段只写一份对接说明的草稿：`docs/sweetvaluelab_short_grades.md`，格式参考旧的 `sweetvaluelab_grades_schema_2.md`。

## 11. 测试

全部在 `tests/m4_grades/`。需要数据库的用 `db` 夹具（没有数据库时跳过）。

- **搬过来的测试**：`test_api.py`、`test_payload.py`、`test_admin.py`、`test_console.py`。只改导入路径和建数据的辅助函数，**断言不改**。
- **`grade_day`**：
  - 用假数据的 `features` 表和一个假模型：结果通过 `contract` 的全部规则；各档数量正好是 10 / 20 / 40 / 20 / 10 的整数分法。
  - 同分按代码字母序。
  - `in_universe` 为假的不出现在内容里。
  - 模型说算不出的，`grade` 为空、`reason` 是 `missing_data`。
  - 代码重复、股票池为空、缺因子列、原因不在约定里：各抛 `GradeError`。
  - 打乱 `features` 的行序，内容哈希不变。
  - `CLASS_B` 的代码在内容里是带点的写法。
- **内容哈希**：M0 已经有测试（`tests/m0_core/test_grades_contract.py`，含用 node 跑网站那份算法的对照）。M4 不用重复，只要保证 `publish` 用的是 `quantlab.contracts.payload` 里的函数。
- **`validate`**：每条规则一个不通过的例子；正常的内容返回空列表。
- **`publish`**：第一次 → `published`，序号递增；同样内容第二次 → `duplicate`；不同内容 → `conflict`，已发布的不变；并发（两个连接同时发布同一个键）只有一个成功。
- **`run_model`**：成功；模型抛异常 → `failed / internal`，下一个模型照常；`validate` 不过 → `failed / validate_failed`，没有发布；已发布 → `skipped`；`-test` 后缀的版本角色是 `test`，不出现在 `/v1/feed` 的默认结果里。
- **迁移 010**：在一个只跑到 004、里面有旧的角色记录的库上跑 005 和 010：旧记录还在，`product` 都是 `grades`；同一产品同一天插两个主模型被拒绝；不同产品各一个主模型可以。
- **两个产品**：`grades_short` 的发布不出现在 `/v1/feed`；`/v1/short/feed` 只有短期的。
- **`create_app`**：没有 `quantlab.api.internal` 时挂旧控制台；注入一个假的 `internal` 模块时调它的 `mount`。
- **对比报告**：两次手造的发布，断言各个数字。

## 12. 验收

### A 阶段

- [ ] 搬过来的四个测试文件全部通过，断言没有放松。
- [ ] 契约 K8 的每个函数都有实现和测试。
- [ ] 内容哈希的固定样例测试通过。
- [ ] 迁移 010 在线上库的副本（Neon 分支）上跑通，旧的角色记录完好。在 PR 说明里写明用的是哪个分支、跑完后查了什么。
- [ ] 用 `seed_database` 造的库，`ql web` 起服务，旧控制台的五个页面都能打开。
- [ ] 用线上库的副本起服务，用**旧仓库的** `tests/test_api.py` 里对真实返回值的那类检查，手工对比新旧两个服务对同一批请求的返回（`/v1/feed?after=0&limit=5`、最近一天的 `/v1/grades/…`、`/v1/models`、`/v1/status`）：除新增的字段外逐字节相同。
- [ ] `ql grades run --dry-run` 在假数据上打印出各档数量。
- [ ] 集成 I1 时：`v4-test` 在真实数据上发布一天；`ql grades compare` 出报告；Allen 看过。

### B 阶段

- [ ] `grades_short` 用占位模型 `s0` 端到端跑通；`/v1/short/*` 可用；长期的 `/v1/*` 返回值不受影响（搬过来的测试仍然全过）。
- [ ] 对接说明的草稿写完。
