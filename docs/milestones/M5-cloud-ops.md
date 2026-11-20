# M5 云上运行和上线

| | |
|---|---|
| 版本 | v0.1 草稿 |
| 一句话 | 把各块接成每天自动跑的流水线，放到云上：任务、镜像、部署、定时、告警；并执行"接管线上服务"这件事 |
| 前置 | M0 |
| 开发时不依赖 | M1–M4、M6。流水线的每一步都是可以注入的函数，测试里传假函数 |
| 拥有 | `quantlab/jobs/`、`Dockerfile`、`.dockerignore`、`deploy/`、`build-triggers.json`、`sql/040–049`、`tests/m5_jobs/` |
| 提供的契约 | K13（`launch`、`status`、三个任务的命令行） |
| 规模 | 约 1,500 行代码加测试；外加部署脚本和操作手册 |
| 必读 | [CONTRACTS.md](CONTRACTS.md) K1、K3、K5、K6、K8、K9、K10、K11、K13；[ARCHITECTURE.md](../ARCHITECTURE.md) 第 9、13 节；[M0-findings.md](M0-findings.md)（线上现状） |
| 参考的旧代码 | `legends/qc-lab/qclab/grades/job.py`（按步推进、每次触发只做没做完的）；`legends/qc-lab/Dockerfile`、`build-triggers.json`、`docs/qclab_deploy.md`、`tests/test_build_triggers.py` |

## 1. 范围

### A 阶段（恢复线上要用）

- 每日流水线 `daily`：更新数据 → 检查 → 算因子 → 评级 → 发布。
- 截止检查和告警。
- 镜像、Cloud Run 服务和 Job、存储桶、密钥、定时、构建触发器。
- 存储内核在挂载的桶上的那条写入路径（M0 留了函数边界）。
- 接管线上服务（架构文档第 13 节）和补发漏掉的日期。
- 操作手册。

### B 阶段

- 回测任务 `backtest`；`launch` 和 `status`（给 Web 界面的按钮用）。
- 维护任务 `maintenance`：历史回填、因子表整表重建、清理旧版本。
- 每日评级从"直接算"切换到"跑算法"（集成 I3）。
- 预算告警；每周一次到 R2 的异地备份（可选）。

### 不做

- 任何业务逻辑。流水线只管"按什么顺序调、失败了怎么办、记到哪"，每一步具体干什么是别的里程碑的函数。
- Web 界面（M6）。

**关于权限**：创建和修改云上资源（建桶、建 Job、建定时、切流量）的每一步，都先把要执行的命令写进 `deploy/` 的脚本或手册里，由 Allen 确认后执行。开发者不在没有确认的情况下改线上的任何东西。

## 2. 模块

```
quantlab/jobs/
├── __main__.py        python -m quantlab.jobs <daily|backtest|maintenance> …
├── daily.py           每日流水线
├── steps.py           流水线每一步的真实现（薄薄一层，调别的里程碑的函数）
├── watchdog.py        截止检查
├── backtest.py        回测任务（B）
├── maintenance.py     维护任务（B）
├── launch.py          launch、status（契约 K13）（B）
├── alerts.py          告警：打一行约定格式的日志
└── cli.py             ql job …
deploy/
├── README.md          操作手册：首次部署、日常操作、出了问题怎么办
├── setup.sh           首次创建云上资源的命令（逐条可读，不是一键脚本）
├── jobs.yaml          三个 Job 的规格
├── scheduler.sh       定时任务
├── alerts.sh          日志告警和通知渠道
└── cutover.md         接管线上的操作清单（第 8 节）
Dockerfile  .dockerignore  build-triggers.json
```

## 3. 每日流水线

### 3.1 结构

`quantlab/jobs/daily.py`。流水线是一串步骤，每一步是一个注入进来的函数。

```python
@dataclass
class Deps:
    """流水线用到的一切。真实现在 steps.real_deps(settings)；测试里传假的。"""
    settings: Settings
    connect: Callable[[], ContextManager]                       # 数据库
    open_store: Callable[[], Store]                             # 打开数据目录的当前版本
    update_data: Callable[[Store, date], "UpdateReport"]        # M1：update
    build_features: Callable[[Store, date], str]                # M2：算 D 这一天的因子表并写入，返回新的数据版本
    load_features: Callable[[Store, date], tuple[pd.DataFrame, date]]   # 读 D 的因子表，返回 (表, data_through)
    plan: Callable[..., list[dict]]                             # M4：plan
    run_model: Callable[..., "Step"]                            # M4：run_model；I3 之后换成"跑算法"的版本
    now: Callable[[], datetime] = lambda: datetime.now(NY)


@dataclass
class Outcome:
    as_of: date                      # 评级日 D
    data_day: date                   # 用到哪一天的收盘（D 的前一个交易日）
    state: Literal["done", "waiting", "failed", "busy"]
    steps: list[dict]                # 每一步的名字、状态、说明
    def exit_code(self) -> int:      # done、waiting、busy = 0；failed = 1
        ...


PIPELINE_LOCK = 7_310_002            # 数据库里的一把锁：同一时刻只有一个流水线


def run(deps: Deps, as_of: date | None = None, products: Sequence[str] = ("grades",),
        models: Sequence[str] | None = None, test: bool = False, force: bool = False) -> Outcome:
    as_of = as_of or grading_day(deps.now())                    # 契约 K5：下一个交易日
    data_day = prev_session(as_of)
    with deps.connect() as lock_conn, advisory_lock(lock_conn, PIPELINE_LOCK) as got:
        if not got:
            return Outcome(as_of, data_day, "busy", [])
        steps = []

        # ① 更新数据（含 ② 检查：M1 的 update 在提交前自己跑检查）
        ok = _data_step(deps, data_day, steps)
        if not ok:
            return Outcome(as_of, data_day, steps[-1]["state"], steps)       # waiting 或 failed

        # ③ 因子
        if not _features_step(deps, as_of, steps):
            return Outcome(as_of, data_day, "failed", steps)

        # ④⑤ 评级和发布：每个产品，主模型在前
        store = deps.open_store()
        features, data_through = deps.load_features(store, as_of)
        failed_primary = False
        for product in products:
            with deps.connect() as conn:
                todo = deps.plan(conn, product, as_of, models, test)
            for spec in todo:
                step = deps.run_model(deps.connect, product, spec, as_of, features, data_through,
                                      code_version=deps.settings.code_version, data_version=store.version,
                                      execution=deps.settings.execution, force=force)
                steps.append({"name": f"{product}:{step.model_version}", "state": step.state, "detail": step.detail})
                if step.state in ("failed", "conflict") and spec["role"] in ("primary", "test"):
                    failed_primary = True
        return Outcome(as_of, data_day, "failed" if failed_primary else "done", steps)
```

### 3.2 数据这一步

```python
def _data_step(deps, data_day, steps) -> bool:
    store = deps.open_store()
    if (updated_through(store) or date.min) >= data_day:
        steps.append({"name": "data", "state": "skipped", "detail": f"已经更新到 {updated_through(store)}"})
        return True
    with deps.connect() as conn:
        run_id, attempt = runs.start(conn, "data", data_day, "-", "primary",
                                     code_version=deps.settings.code_version, execution=deps.settings.execution)
    try:
        report = deps.update_data(store, data_day)
    except DataNotReady as e:                       # FMP 还没到齐：不算失败，下次触发再试
        _finish(deps, run_id, "failed", "data_not_ready", e)
        steps.append({"name": "data", "state": "waiting", "detail": str(e)})
        return False
    except DataCheckFailed as e:                    # 阻断级检查不过：告警，停在这里
        _save_checks(deps, data_day, None, e.checks)
        _finish(deps, run_id, "failed", "data_check_failed", e)
        alerts.fire("data_check_failed", f"{data_day} 的数据检查没通过：" + _first_failed(e.checks))
        steps.append({"name": "data", "state": "failed", "detail": str(e)})
        return False
    except Exception as e:
        _finish(deps, run_id, "failed", "fmp_error" if isinstance(e, FmpError) else "internal", e)
        steps.append({"name": "data", "state": "failed", "detail": repr(e)})
        return False
    _save_checks(deps, data_day, report.version, report.checks)
    with deps.connect() as conn:
        runs.note(conn, run_id, data_version=report.version)
        runs.succeed(conn, run_id)
    steps.append({"name": "data", "state": "done", "detail": f"版本 {report.version}，{report.fmp_calls} 次调用"})
    return True
```

- `waiting` 和 `failed` 的区别：`waiting` 是"还没到时候"，不告警；到了截止时间还在 `waiting`，由截止检查告警。
- 检查结果写 `data_checks`（契约 K14；表是 M1 的迁移建的，表不存在时跳过并记一行日志，这样 M5 的测试不依赖 M1 的迁移）。
- 因子这一步同理：因子表里已经有 D 这一天（`grid = "D"`）就跳过；否则调 `deps.build_features`，记一条 `product = "features"` 的运行记录。

### 3.3 真实现

`quantlab/jobs/steps.py`。这是 M5 里**唯一**导入别的里程碑的文件，而且都在函数内部导入（这样别的里程碑没合并时，`quantlab.jobs` 包本身照样能导入，测试照样能跑）。

```python
def real_deps(settings: Settings) -> Deps:
    connect = partial(db.connect, settings.database_url)

    def update_data(store, day):
        from quantlab.data.update import update                 # M1
        from quantlab.data.quality import DbReviews
        return update(store, day, settings, reviews=DbReviews(connect))

    def build_features(store, as_of):
        from quantlab.factors.api import build_features as build, write_features     # M2
        df = build(DataPortal(store), [as_of], grid="D")
        return write_features(store, df, note=f"因子表 {as_of}")

    def load_features(store, as_of):
        df = DataPortal(store, as_of).features(on=as_of, grid="D", only_universe=False)
        if df.empty:
            raise QuantLabError(f"因子表里没有 {as_of}")
        return df, df["known_date"].iloc[0]

    def plan(*args, **kwargs):
        from quantlab.products.grades.job import plan as real   # M4
        return real(*args, **kwargs)

    def run_model(*args, **kwargs):
        from quantlab.products.grades.job import run_model as real
        return real(*args, **kwargs)

    return Deps(settings, connect, lambda: Store(settings.data_root), update_data, build_features,
                load_features, plan, run_model)
```

### 3.4 为什么这样就够了

- **幂等**：每一步开始前先看"是不是已经做完了"（数据更新到了、因子表有了、这个模型已经发布了）。所以流水线可以随便重复触发。
- **重试**：没有专门的重试逻辑。定时每 30 分钟触发一次，每次只做还没成功的那一步。
- **互斥**：数据库里的一把锁。抢不到（上一次还在跑）就直接退出，状态 `busy`。
- **一个模型失败不影响别的模型**：`run_model` 不抛异常。
- **主模型失败**：任务的退出码非 0，Cloud Run 把这次执行标成失败（界面上能看到），下一次触发会再试。

### 3.5 命令行

```
python -m quantlab.jobs daily [--as-of D] [--product grades] [--models v4,v5] [--test] [--force]
```

- 不带参数：给下一个交易日评级。定时触发的就是这个。
- `--as-of`：补跑过去的某一天（第 8.3 节）。
- 结束时打印一行 JSON（`Outcome`），方便在 Cloud Run 的日志里搜。

## 4. 截止检查和告警

`quantlab/jobs/watchdog.py`、`alerts.py`。

```python
def check(deps, now=None) -> list[str]:
    """到点了该有的东西有没有。返回问题列表（空 = 正常），每个问题同时触发一次告警。"""
    now = now or deps.now()
    as_of = grading_day(now)
    problems = []
    with deps.connect() as conn:
        for product in PRODUCTS_WITH_PRIMARY:                    # 有主模型的产品
            primary = admin.on_day(conn, product, as_of)
            primary = [m for m in primary if m["role"] == "primary"]
            if not primary:
                problems.append(f"{product}：{as_of} 没有主模型")
            elif not runs.published(conn, product, as_of, primary[0]["model_version"]):
                last = runs.last_run(conn, product, as_of, primary[0]["model_version"])
                why = f"最近一次：{last['status']} {last['error_kind'] or ''} {last['error'] or ''}" if last else "还没开始跑"
                problems.append(f"{product}：{as_of} 的主模型 {primary[0]['model_version']} 还没发布。{why}")
    for p in problems:
        alerts.fire("deadline", p)
    return problems
```

```python
# alerts.py
def fire(kind: str, message: str) -> None:
    """打一行约定格式的错误日志。Cloud Monitoring 有一条日志告警盯着 'QUANTLAB_ALERT'，命中就给 Allen 发邮件。"""
    print(json.dumps({"severity": "ERROR", "message": f"QUANTLAB_ALERT {kind}: {message}",
                      "alert": kind}, ensure_ascii=False), flush=True)
```

- 这里用到 M4 的 `admin.on_day`。和 `steps.py` 一样在函数内部导入，测试里注入假的。
- 告警只有三种：`deadline`（到点没发布）、`data_check_failed`（数据检查不过）、`conflict`（重跑得出了和已发布不同的内容）。**不要每次失败都告警**：流水线每 30 分钟会自己重试，告警只在需要人介入时发。
- 同一个问题不重复轰炸：Cloud Monitoring 的告警策略里设"同一条告警 6 小时内不重复通知"。

## 5. 镜像

```dockerfile
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/pnpm-lock.yaml ./
RUN corepack enable && pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build                                   # 产出 /web/dist。web/ 还不存在时（M6 没合并）这一段整个去掉

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=0 UV_LINK_MODE=copy PATH=/app/.venv/bin:$PATH
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.12.17 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project && rm /usr/local/bin/uv
COPY sql/ sql/
COPY AlgorithmImports.py ./
COPY quantlab/ quantlab/
COPY strategies/ strategies/
COPY --from=web /web/dist quantlab/api/internal/static/
ARG CODE_VERSION=dev
ENV QUANTLAB_CODE_VERSION=$CODE_VERSION QUANTLAB_DATA=/data
USER nobody
CMD ["sh", "-c", "exec uvicorn quantlab.api.app:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers"]
```

- 一个镜像，服务和三个 Job 共用。Job 在定义里覆盖启动命令：`python -m quantlab.jobs daily` 等。
- `CODE_VERSION` 由 Cloud Build 传入 git 提交号。
- `tests/m5_jobs/test_build_triggers.py`（从旧项目搬）：`Dockerfile` 里 `COPY` 的每个路径都在 `build-triggers.json` 的 `include` 里，防止"改了文件但触发器不认"。
- 镜像里 `web/` 那一段在 M6 合并之前先不要。`Dockerfile` 归 M5，M6 合并时由 M5 加上这一段。

## 6. 云上资源

全部在 GCP 项目 `default-allen`、区域 `us-east1`。命令写在 `deploy/setup.sh` 里，**逐条给 Allen 确认后执行**，不是一键脚本。

| 资源 | 名字 | 要点 |
|---|---|---|
| 存储桶 | `quantlab-data-<项目号>` | 区域 us-east1，标准存储，统一的桶级权限，开启对象版本（误删能恢复），旧版本 30 天后删除 |
| 服务账号 | `sa-quantlab` | 桶的对象管理员；能读下面四个密钥；能启动三个 Job（`run.jobs.run`）；能写日志 |
| 密钥 | `fmp-api-key`、`qclab-database-url`、`qclab-api-token` | 后两个沿用线上已有的值，从现在的服务配置里迁到 Secret Manager |
| Cloud Run 服务 | `api-qc-lab`（已有，不新建） | 换镜像；加挂载桶（只读）；环境变量见下；账号换成 `sa-quantlab` |
| Cloud Run Job | `quantlab-daily` | 2 vCPU / 8 GiB，超时 2 小时，不自动重试（下一次触发就是重试），挂载桶（读写） |
| Cloud Run Job | `quantlab-backtest`（B） | 4 vCPU / 16 GiB，超时 6 小时，可并行多个执行 |
| Cloud Run Job | `quantlab-maintenance`（B） | 4 vCPU / 16 GiB，超时 24 小时 |
| 定时 | `quantlab-daily` | 美东周一到周五 18:30–22:30 每 30 分钟，触发 `quantlab-daily` |
| 定时 | `quantlab-watchdog` | 美东周一到周五 21:30，触发 `quantlab-daily` 但命令是 `python -m quantlab.jobs watchdog` |
| 日志告警 | `quantlab-alert` | 日志里出现 `QUANTLAB_ALERT` → 邮件通知渠道（Allen） |
| 构建触发器 | 新建，绑 `allenyan513/quant-lab` 的 `main` | 构建镜像 → 更新服务和三个 Job 的镜像 |

定时的时间用 `America/New_York` 时区，不用 UTC：这样夏令时和冬令时都是收盘后 2 个半小时开始。周五晚上那几次是给下周一评级；周末和假日的触发不存在，不需要特殊处理。

环境变量（服务和 Job 相同）：

```
QUANTLAB_DATA=/data                     挂载的桶
QUANTLAB_DATA_BUCKET=quantlab-data-<项目号>
QUANTLAB_GCP_PROJECT=default-allen
QCLAB_DATABASE_URL、QCLAB_API_TOKEN、FMP_API_KEY     来自 Secret Manager
QUANTLAB_FMP_RATE=…                     按 M0 查到的额度定
```

### 6.1 在挂载的桶上写

Cloud Run 把桶挂成一个目录（Cloud Storage FUSE）。读没问题；写有两个要注意的地方，M0 的 `store.py` 留了 `_put` 这个边界，M5 负责在真实的桶上把它做对：

1. **没有原子改名。** `_put` 在桶上不走"写临时文件再改名"，而是用 `google-cloud-storage` 的接口直接上传对象（一个对象的上传本身是原子的）。
2. **`CURRENT` 的切换要防并发。** 上传 `CURRENT` 时带条件：只有当对象的代数（generation）等于我打开时读到的代数才写。不满足就是有别人改过，抛 `StoreConflict`。

判断"现在是不是在桶上"：`Settings.data_bucket`（契约 K1，环境变量 `QUANTLAB_DATA_BUCKET`）。有值时写走存储接口、读走挂载的目录。

验证（M0 核查清单第 9 项）：在真实的桶上，用 DuckDB 通过挂载目录读一年的 `prices_daily` 的两列，记下用时。慢到不能接受（比如超过 30 秒）就换方案：DuckDB 用它自己的 GCS 扩展直接读，不走挂载。改动限在 `Store._paths` 里（把本地路径换成 `gs://` 路径）。

## 7. 构建和发布

- `build-triggers.json`：记下触发器监听哪些路径（和旧项目同样的做法：这个文件是控制台里设置的副本，改它不会改触发器，要两边一起改）。
- 触发器的步骤：
  1. 构建镜像，标签是提交号。
  2. `gcloud run services update api-qc-lab --image …`
  3. `gcloud run jobs update quantlab-daily --image …`（以及另外两个 Job）
- 合并到 `main` 才触发。`dev` 上的东西不部署。
- 数据库迁移在服务和 Job 启动时自动执行。**顺序上的保证**：迁移只加不改，所以新旧版本的代码可以同时跑。

## 8. 接管线上服务

操作清单写在 `deploy/cutover.md`，每一步有"执行什么、怎么验证、怎么撤回"。这是集成 I1 的主体，由总设计师主持，M5 的开发者准备材料。

> **2026-11-18 核查的结果**（[M0-findings.md](M0-findings.md) 第 7 条）：旧服务还在每天正常发布（主模型 `v2`，序号到 39），定时任务 `qclab-grades` 是启用的。所以：
> - 接管那天**必须先停旧定时、再开新定时**，否则新旧两边都会给同一天发布。第 12 步里"停掉旧的"要排在"建新的"前面。
> - **QC 在 2026-11-18 停了**，旧服务最后发布的是 `as_of = 2026-11-19`。缺口从 2026-11-20 开始：第 10 步里 `v4` 的生效日期设成 `2026-11-20`，第 11 步从这一天补到接管那天。旧的影子 `v3` 有一条 11-19 的记录一直挂在 `running`，不用管。
> - 第 8 步的同日对比用不上了（QC 不会再出新的一天）。改成：先让 `v4-test` 补出 `as_of = 2026-11-19` 这一天，和线上已发布的 `v2` 的 11-19 比。测试角色不进网站的拉取列表，不影响线上。
> - 旧的定时 `qclab-grades` 在 QC 停了以后每小时失败一次，建议接管之前就先暂停（要 Allen 点头）。
> - 迁移的演练不用在 Neon 上开分支：把线上库 `pg_dump` 到本机一个临时的 Postgres 里跑即可（对线上只读）。`005` 和 M4 的 `010` 已经这样演练通过。第 2 步的 Neon 分支只作为切换前的备份点。
> - 旧服务的四个环境变量是直接配的，不在 Secret Manager 里。迁到 Secret Manager 是第 3 步的一部分。

### 8.1 步骤

| # | 做什么 | 怎么验证 | 怎么撤回 |
|---|---|---|---|
| 1 | 记录现状：最后发布的日期和序号、角色记录、服务当前的版本号、两个旧定时任务 | 写进 `cutover.md` | — |
| 2 | 备份：给 Neon 库开一个分支作为备份点 | 分支存在 | — |
| 3 | 建桶、服务账号、密钥、`quantlab-daily` Job（先不建定时） | `gcloud … describe` | 删掉新建的资源 |
| 4 | 首次装载数据：手动执行一次 `quantlab-daily` 的变体，只跑数据装载（M1 的首次装载） | `ql data check` 阻断级全过 | 清空桶 |
| 5 | 在 Neon 分支上演练：迁移、登记 `v4`、`v4-test` 发布一天、`/v1` 返回值和线上逐项对比 | M4 的验收清单 | 删分支 |
| 6 | 新镜像部署到 `api-qc-lab`，**不接流量**（`--no-traffic --tag next`） | 对 `next` 的地址调 `/health`、`/v1/feed`，和线上地址的返回值相同 | 删掉这个版本 |
| 7 | 切流量到新版本 | 线上地址 `/v1/feed?after=<当前序号−3>` 返回值不变；网站那边同步正常 | `gcloud run services update-traffic api-qc-lab --to-revisions <旧版本>=100` |
| 8 | 登记 `v4`、`v5`；手动跑 `python -m quantlab.jobs daily --test`，得到 `v4-test` 的一天 | `ql grades compare` 出报告 | 测试角色不进拉取列表，无需撤回 |
| 9 | **Allen 看对比报告，决定是否继续** | — | — |
| 10 | `ql admin set-primary v4 --from <D>`、`add-shadow v5 --from <D>`；旧的 `v1`、`v3` 影子在 D 的前一天结束 | `/v1/models` | 角色是带日期的记录：加一条把 `v2` 设回主模型的记录 |
| 11 | 补发漏掉的日期（8.3 节） | `/v1/feed` 里按序号出现 | 已发布的不能撤回（规则如此），所以先在分支上演练 |
| 12 | 建两个新定时；停掉旧的 `qclab-grades`、`qclab-datasets`；停掉旧的构建触发器 | 当晚自动发布成功 | 暂停新定时 |
| 13 | 观察 5 个交易日 | 每天 `/v1/status` 是 `published` | — |

### 8.2 第 7 步为什么安全

新版本的服务在切流量的那一刻只做一件事：**读**。它不会自己发布任何东西（发布是 Job 干的，那时还没开定时）。它读的表只加了列。所以切过去以后网站看到的和之前完全一样，切回来也一样。

### 8.3 补发漏掉的日期

QC 停用以后有一段交易日没有发布。用 `v4` 补上（PRD 的 D2）。

```
python -m quantlab.jobs daily --as-of 2026-11-10        # 一天一天来，从最早的开始
```

- 补发某一天 D 时：数据仓库已经更新到最新，所以"数据"一步跳过；"因子"一步算的是 D 这一天的因子表，用的是 D−1 收盘时可见的数据（`DataPortal` 保证）。结果和"假如那天按时跑"是一样的，除了一点：**首次装载的财报都是版本 1**，所以那段时间里如果有公司事后改过财报，补发用的是改过的数。这个偏差接受，写进 `cutover.md`。
- 主模型的生效日期 `--from` 要设在第一个要补的日期，否则那些天没有主模型，`plan` 是空的。
- 网站那边：补发的日期在 `/v1/feed` 里按序号出现在最新的位置（序号是递增的，但 `as_of` 是过去的日期）。旧系统的手动补跑也是这样，网站的同步逻辑按序号拉、按 `as_of` 存，能处理。演练时在分支上确认一次。
- 先补最早的，按日期顺序，这样 `validate` 里"和上一个评级日相比"的检查有意义。

## 9. B 阶段

### 9.1 回测任务

`quantlab/jobs/backtest.py`。

```python
def main(args, settings) -> int:
    """python -m quantlab.jobs backtest --run-id ID --project NAME --start D --end D [--param k=v …] [--evaluate 12]"""
    from quantlab.engine.api import run_algorithm               # M3
    store = Store(settings.data_root)
    _record(settings, args.run_id, status="running", data_version=store.version)        # experiments 表（M2）
    result = run_algorithm(args.project, store=store, start=args.start, end=args.end,
                           params=dict(args.param or []), run_id=args.run_id)
    summary = None
    if result.status == "completed" and args.evaluate:
        from quantlab.research.evaluate import evaluate_run     # M2
        summary = evaluate_run(result.run_dir, store, horizon=args.evaluate)
    _record(settings, args.run_id, status=result.status, summary=summary, error=result.error)
    return 0 if result.status == "completed" else 1
```

- 运行目录在挂载的桶上（`/data/runs/<run_id>/`），所以跑完以后服务（Web 界面）直接能读到。
- 引擎写很多小文件（每个评级日一个）。挂载的桶上小文件写入慢。做法：引擎的 `run_dir` 给一个容器里的临时目录，跑完后整个目录一次性上传到桶。`launch` 的返回值和 `run.json` 的位置不变。

### 9.2 `launch` 和 `status`

`quantlab/jobs/launch.py`，契约 K13。

```python
JOBS = {"daily": "quantlab-daily", "backtest": "quantlab-backtest", "maintenance": "quantlab-maintenance"}

def launch(kind, args, settings) -> str:
    if settings.gcp_project is None:                            # 本地：子进程
        proc = subprocess.Popen([sys.executable, "-m", "quantlab.jobs", kind, *args])
        return f"local-{proc.pid}"
    from google.cloud import run_v2
    client = run_v2.JobsClient()
    name = f"projects/{settings.gcp_project}/locations/{settings.gcp_region}/jobs/{JOBS[kind]}"
    override = run_v2.RunJobRequest.Overrides(container_overrides=[
        run_v2.RunJobRequest.Overrides.ContainerOverride(args=["-m", "quantlab.jobs", kind, *args])])
    operation = client.run_job(run_v2.RunJobRequest(name=name, overrides=override))
    return operation.metadata.name                              # 执行名
```

Job 定义里容器的命令是 `python`，参数由 `launch` 覆盖。定时触发时用 Job 定义里默认的参数。

### 9.3 维护任务

```
python -m quantlab.jobs maintenance backfill --from 2006-01-01 [--daily-budget-gb 2]     # M1 的 backfill
python -m quantlab.jobs maintenance features --grid M --from 2008-01-01                  # M2 的整表重建
python -m quantlab.jobs maintenance gc --keep-days 30 --yes                              # M1 的清理
python -m quantlab.jobs maintenance backup                                               # 同步到 R2（可选）
```

- 这些任务要写数据仓库，和每日流水线用同一把锁。回填时间长：每提交一批就放一次锁再重新抢，让每日流水线能插进来。
- `gc` 另建一个每周日的定时。

### 9.4 每日评级改成跑算法（集成 I3）

`Deps.run_model` 换成一个新的实现，对外的签名不变：

```python
def run_model_via_engine(connect, product, spec, as_of, features, data_through, *, code_version, data_version,
                         execution=None, force=False) -> Step:
    """和 M4 的 run_model 一样的流程，只是"生成内容"这一步换成跑 strategies/grades_long：
       run_algorithm(..., start=as_of, end=as_of, live_mode=True, params={"model": 版本, "role": 角色})
       → 从 object_store 读 stock_grades/daily/<as_of>.json → validate → publish。"""
```

切换的条件（集成 I3 的完成标准）：连续 5 个交易日，两条路对同一个模型生成的内容，除 `generated_at` 外完全相同（内容哈希相同）。这 5 天里引擎那条路以测试角色跑（`v4-engine-test`），不影响线上。

切换是 `steps.real_deps` 里的一个开关（环境变量 `QUANTLAB_GRADE_VIA=direct|engine`），切回去只要改环境变量。

### 9.5 预算告警

GCP 结算里给这个项目设预算 $50 / 月（PRD 的 D4），50%、90%、100% 各发一封邮件。命令在 `deploy/alerts.sh`。

## 10. 操作手册

`deploy/README.md`。从旧的 `qclab_deploy.md` 改写，中文。必须有这几节：

- **日常**：怎么看今天发布了没有（一条 `curl`）；怎么手动触发一次；怎么看日志。
- **补跑某一天**。
- **切换主模型**。
- **数据检查没通过怎么办**：看哪一项、怎么判断是 FMP 的问题还是我们的问题、怎么回退数据版本（`ql store rollback`）、确认没问题后怎么放行。
- **发布冲突怎么办**：冲突意味着重跑得出了不同的内容。已发布的不改。查原因（数据被更正了？代码变了？），需要更正就用新的模型版本号。
- **回滚服务**：一条切流量的命令。
- **密钥轮换**：换了令牌要改哪几处（Secret Manager；网站那边）。
- **首次部署**：指向 `setup.sh` 和 `cutover.md`。

## 11. 测试

全部在 `tests/m5_jobs/`。流水线的测试用假的 `Deps`，不需要别的里程碑。

- **流水线正常走完**：假的五个函数各记一次调用，顺序对；`Outcome.state == "done"`。
- **幂等**：连跑两次，第二次每一步都是 `skipped`，假函数没有被再调。
- **FMP 没到齐**：`update_data` 抛 `DataNotReady` → `waiting`，后面的步骤没跑，没有告警，退出码 0。下一次 `update_data` 成功 → 走完。
- **检查不过**：`DataCheckFailed` → `failed`，触发 `data_check_failed` 告警，后面的步骤没跑。
- **一个影子模型失败**：主模型照常发布，`state == "done"`。
- **主模型失败**：`state == "failed"`，退出码 1。
- **互斥**：两个流水线同时跑（两个线程、同一个数据库），一个 `busy`。
- **评级日的计算**：周五 18:30 → 下周一；假日前一天 → 假日后的第一个交易日；交易日上午 08:00 手动跑 → 今天。
- **补跑**：`--as-of` 指定过去的日期，"数据"一步跳过。
- **截止检查**：已发布 → 空；没发布 → 一个问题和一次告警；没有主模型 → 一个问题。
- **告警的格式**：输出是一行合法的 JSON，含 `QUANTLAB_ALERT`。
- **真实现能接上**（集成测试，标记为 `integration`，别的里程碑都合并之后才跑）：用假数据、假 FMP、测试数据库，`real_deps` 跑完整的一天，`/v1/feed` 里出现这一天。
- **`launch`**（B）：本地模式起子进程；云上模式用假的 `JobsClient`，断言请求里的 Job 名和参数。
- **`test_build_triggers.py`**：见第 5 节。
- **在桶上写**：`_put` 的存储接口分支用假的存储客户端测：条件写入不满足时抛 `StoreConflict`。真实的桶上的验证是手动的，记在操作手册里。

## 12. 验收

### A 阶段

- [ ] 流水线的全部测试通过（不依赖别的里程碑）。
- [ ] `deploy/setup.sh`、`scheduler.sh`、`alerts.sh`、`cutover.md`、`README.md` 写完，每条命令都能直接执行，每一步有验证和撤回的办法。
- [ ] 镜像能在本地构建并启动（`docker run` 后 `/health` 返回正常）。
- [ ] 集成 I1 时：
  - [ ] 桶上的写入路径在真实的桶上验证过（提交、冲突、回退）；DuckDB 读挂载目录的用时记录在案。
  - [ ] `cutover.md` 的 13 步逐步执行并各自验证。
  - [ ] 告警实际触发过一次（故意让截止检查不通过），Allen 收到邮件。
  - [ ] 连续 5 个交易日自动发布成功，每天的用时、FMP 调用次数记录在案。
  - [ ] 漏掉的日期全部补发。

### B 阶段

- [ ] `launch`、`status`、回测任务、维护任务的测试通过。
- [ ] 集成 I3 时：从命令行 `ql backtest … --cloud` 发起一次云上回测，跑完后本地 `ql data pull` 能拿到运行目录；两条评级路径连续 5 天内容哈希相同，然后切换。
- [ ] 预算告警已设置。
