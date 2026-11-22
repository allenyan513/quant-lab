# M6 Web 界面

| | |
|---|---|
| 版本 | v0.1 草稿 |
| 一句话 | Allen 在浏览器里看状态、看评级、管模型、发起回测、复核数据：一组内部接口加一个 React 界面，替换旧控制台 |
| 前置 | M0 |
| 开发时不依赖 | M1–M5。数据来自 M0 的假数据生成器（假的数据目录、假的数据库、假的回测目录）；要调别的里程碑的地方都经过一层可替换的"提供者" |
| 拥有 | `web/`、`quantlab/api/internal/`、`sql/050–059`、`tests/m6_web/` |
| 提供的契约 | K15 的 `quantlab.api.internal.mount(app, settings, connect)` |
| 规模 | 后端约 900 行；前端约 4,000 行 |
| 必读 | [CONTRACTS.md](CONTRACTS.md) K8、K9、K10、K12、K13、K14、K15、K17；[PRD.md](../PRD.md) 第 10 节；[ARCHITECTURE.md](../ARCHITECTURE.md) 第 11 节 |
| 参考的旧代码 | `legends/qc-lab/qclab/console/`（总览、运行、评级、对比、股票历史这五页的内容和查询）；`legends/quant-lab/web/`（React 的写法、回测页、数据复核页、视觉样式）；`legends/quant-lab/qf/api/`（旧的内部接口） |

## 1. 范围

不分 A、B（恢复线上先用 M4 搬过来的旧控制台）。内部按这个顺序做，前四页做完就可以先上线替换旧控制台：

| 顺序 | 页面 | 对应 PRD 第 10 节 |
|---|---|---|
| 1 | 总览、评级、模型、任务 | 运营必需的四页 |
| 2 | 回测、策略 | |
| 3 | 数据 | |
| 4 | 研究 | |

### 不做

- 网页上的代码编辑器。策略页只读。
- 多用户、权限分级。只有 Allen，一个令牌。
- 实时推送。页面定时刷新就够（每日任务一天跑一次，回测几分钟）。
- 任何计算。界面只读已经算好的结果，或者启动一个任务去算。

## 2. 整体结构

```
浏览器 ──▶ api-qc-lab（同一个 FastAPI 服务）
            ├── /console/*      前端构建好的静态文件（单页应用，所有路径都返回 index.html）
            ├── /api/*          内部接口（本里程碑）
            └── /v1/*           网站用的（M4，这里不碰）
```

- 前端不单独部署。`pnpm build` 的产物在构建镜像时复制到 `quantlab/api/internal/static/`（M5 的 `Dockerfile`）。
- 本地开发：`ql web --reload` 起后端（8000 端口），`pnpm dev` 起前端（5173 端口，把 `/api` 代理到 8000）。

## 3. 内部接口

### 3.1 模块

```
quantlab/api/internal/
├── __init__.py        mount(app, settings, connect)
├── auth.py            登录、cookie、写操作的防护
├── providers.py       要用到别的里程碑的地方，全部集中在这里
├── overview.py        /api/overview
├── grades.py          /api/grades/*、/api/tickers/*
├── models.py          /api/models/*
├── runs.py            /api/runs/*
├── backtests.py       /api/backtests/*、/api/strategies/*
├── data.py            /api/data/*
├── research.py        /api/factors、/api/studies
└── static/            前端的构建产物（不进 git）
```

```python
def mount(app, settings, connect, providers=None):
    """M4 的 create_app 发现这个包存在就调它。"""
    p = providers or real_providers(settings, connect)
    guard = require_session(settings)                       # cookie 或令牌
    for module in (overview, grades, models, runs, backtests, data, research):
        app.include_router(module.build(connect, settings, p), prefix="/api", dependencies=[Depends(guard)])
    app.include_router(auth.build(settings), prefix="/api")             # /api/login、/api/logout、/api/me
    app.mount("/console", SinglePageApp(directory=STATIC), name="console")   # 找不到的路径都返回 index.html
```

### 3.2 提供者

和 M5 的 `Deps` 同一个思路：别的里程碑的函数都从这里取，函数内部才导入。别的里程碑没合并时，对应的功能返回"暂不可用"，页面上显示一句说明，其余功能照常。

```python
@dataclass
class Providers:
    open_store: Callable[[], Store | None]                                  # 数据目录不存在时给 None
    describe_models: Callable[..., list[dict]]                              # M4 admin.describe
    set_primary: Callable[..., None]                                        # M4 admin.set_primary
    add_shadow: Callable[..., None]                                         # M4 admin.add_shadow
    end_role: Callable[..., None]                                           # M4 admin.end_role
    launch: Callable[[str, list[str]], str]                                 # M5 launch
    job_status: Callable[[str], str]                                        # M5 status
    suspects: Callable[[Store, str], pd.DataFrame]                          # M1 suspects
    set_verdict: Callable[..., None]                                        # M1 set_verdict
    factors: Callable[[], list[dict]]                                       # M2 登记的因子：名字、出处、说明
    experiments: "ExperimentsApi"                                           # M2 find、get、record_start

class Unavailable(Exception):
    """这个功能依赖的模块还没有。接口返回 503 和一句中文说明。"""
```

### 3.3 接口清单

所有接口返回 JSON。列表都分页（`limit`、`before` 或 `after`）。日期是 `YYYY-MM-DD`，时刻是带时区的 ISO 格式。

**总览**

| 方法和路径 | 返回 |
|---|---|
| `GET /api/overview` | `{as_of, now, data: {updated_through, version, checks: {block_failed, warn_failed}}, products: [{product, primary, state, last_published}], board: [{as_of, model_version, role, status, error_kind, published}], alerts: [...]}`。`state` 和 `/v1/status` 的算法相同；`board` 是最近 45 天每个模型每天一格（`runs.board`） |

**评级**

| 方法和路径 | 返回 |
|---|---|
| `GET /api/grades/days?product=&model=` | 这个模型发布过的日期，新的在前 |
| `GET /api/grades/{as_of}/{model}?grade=&q=&limit=` | 这一天的头信息（数量、股票池、数据截止日）和行；`grade` 过滤档位，`q` 按代码前缀搜 |
| `GET /api/grades/compare?a=&b=&date=&from=&to=` | 两个模型：每天的同档比例和名次相关（`store.agreement`）；`date` 那天的交叉表（`store.crosstab`） |
| `GET /api/tickers/{ticker}?model=&from=&to=` | 一只股票的评级历史 |

**模型**

| 方法和路径 | 做什么 |
|---|---|
| `GET /api/models?product=` | 模型和角色的历史 |
| `POST /api/models/{version}/primary` | 请求体 `{effective_from, note, confirm}`。`confirm` 必须等于版本号（防手滑） |
| `POST /api/models/{version}/shadow` | `{effective_from, note}` |
| `POST /api/models/{version}/end` | `{last_day}` |

**任务**

| 方法和路径 | 做什么 |
|---|---|
| `GET /api/runs?product=&status=&model=&from=&to=&limit=&before=` | 运行记录（`runs.search`）。`product` 可以是 `grades`、`grades_short`、`data`、`features` |
| `GET /api/runs/{run_id}` | 一条运行记录的全部字段 |
| `POST /api/runs/daily` | `{as_of?, product?, models?, test?, force?}` → 启动每日任务 → `{execution}`。重跑和补跑都是它 |
| `GET /api/jobs/{execution}` | 一次执行的状态 |

**回测和策略**

| 方法和路径 | 做什么 |
|---|---|
| `GET /api/backtests?name=&status=&limit=&before=` | 回测列表（`experiments` 表里 `kind = backtest`），带 `summary` |
| `POST /api/backtests` | `{project, start, end, params, evaluate}` → 生成 `run_id`，在 `experiments` 里写一行 `queued`，启动回测任务 → `{run_id, execution}` |
| `GET /api/backtests/{run_id}` | `run.json` 加 `evaluation.json` 的 `summary` |
| `GET /api/backtests/{run_id}/evaluation` | 整个 `evaluation.json` |
| `GET /api/backtests/{run_id}/log?tail=500` | 日志的最后若干行 |
| `GET /api/backtests/{run_id}/charts` | `charts/` 下的全部序列 |
| `GET /api/backtests/{run_id}/grades/{date}` | 那个评级日的评级内容 |
| `GET /api/backtests/compare?ids=a,b,c` | 几个回测的 `summary` 并排，加上各自的月度主指标序列 |
| `GET /api/strategies` | `strategies/` 下每个文件夹：名字、文件列表、`config.json` 里的参数、最近一次回测、是不是线上在跑的 |
| `GET /api/strategies/{name}/files/{path}` | 一个文件的文本（只读；只允许 `strategies/<name>/` 下的 `.py` 和 `.json`，路径里有 `..` 一律拒绝） |

**数据**

| 方法和路径 | 做什么 |
|---|---|
| `GET /api/data/tables` | 每张表：层、行数、日期范围、文件数（`Store.info`） |
| `GET /api/data/versions?limit=` | 数据版本的列表（`Store.versions`） |
| `GET /api/data/checks?day=` | 那一天的检查结果（`data_checks` 表）；不给 `day` 取最近一次 |
| `GET /api/data/suspects?kind=cap` | 没有判决的可疑值 |
| `POST /api/data/reviews` | `{kind, sid, day, verdict, note}` → 写判决 |
| `GET /api/data/reviews?kind=` | 已有的判决 |
| `GET /api/data/issues?status=open` | 证券对照的复核队列 |
| `POST /api/data/issues/{id}` | `{status, note}` → 标记已处理或忽略 |
| `GET /api/data/securities/{symbol}` | 一只证券的原始数据：证券属性、代码历史、最近 250 天的价格、拆股和分红、市值、最近 12 期财报（每期的各个版本） |

**研究**

| 方法和路径 | 做什么 |
|---|---|
| `GET /api/factors` | 登记的因子（名字、出处、说明、覆盖率），每个因子最近一次上尺子的 `summary` |
| `GET /api/studies?name=&limit=` | 研究的登记（`experiments` 表里 `kind = study`） |
| `GET /api/studies/{run_id}` | 一次研究的 `run.json` 和 `evaluation.json` |

实现上的规则：

- 读数据库的直接调 M0 的 `runs` 和 M4 的 `store` 里已有的查询函数（M4 的通过提供者）。**不在这里写新的 SQL 去重复它们**；确实缺一个查询，优先加在自己的模块里，不改别人的文件。
- 读数据仓库和运行目录：`/api/data/securities/*` 用 `DataPortal(store)`（全部可见）。读 `runs/<run_id>/` 下的文件是直接读 JSON。
- 大的返回值（一天 2,700 行评级）不分页，一次给完；前端自己做筛选和排序。

### 3.4 鉴权

- **2026-11-22 改**：登录是一个邮箱加一个密码（只有 Allen 一个人用），写在配置里：`QUANTLAB_ADMIN_EMAIL`、`QUANTLAB_ADMIN_PASSWORD`。没有注册、没有找回密码。
- 登录：`POST /api/login`，请求体 `{email, password}`。对了就种一个 cookie（`HttpOnly`、`Secure`、`SameSite=Strict`、30 天），值是由密码和邮箱派生的（HMAC），不是密码本身；改了密码旧的登录全部失效。
- 连着输错 5 次：15 分钟内不能再试（429）。
- `/api/*` 接受这个 cookie，也接受 `Authorization: Bearer <QCLAB_API_TOKEN>`（命令行调试用）。
- **写操作**（所有 `POST`）额外要求请求头 `X-QuantLab: 1`。浏览器的跨站表单发不出自定义头，加上 `SameSite=Strict`，足够防跨站请求。
- 密码和令牌都没配（本机）时不校验。只配了令牌没配密码：页面登录不了，接口只认令牌。
- 线上的页面在 Cloudflare 的一个 Worker 上，`/api/*` 由它转发到 Cloud Run（`deploy/console.md`）。

## 4. 前端

### 4.1 技术和目录

React 19、Vite、TypeScript、react-router、Recharts。包管理用 `pnpm`。不引入状态管理库和组件库：页面不多，状态都是"从接口取来的数据"。

```
web/
├── index.html  package.json  pnpm-lock.yaml  vite.config.ts  tsconfig.json
└── src/
    ├── main.tsx  App.tsx  routes.tsx
    ├── api/
    │   ├── client.ts        fetch 的薄封装：带 cookie、写操作加请求头、401 跳登录、错误变成中文提示
    │   ├── types.ts         接口返回值的类型（和 3.3 节一一对应）
    │   └── hooks.ts         useApi(path, {refresh?})：取数、加载中、出错、定时刷新
    ├── design/              sweetvaluelab 的 Terminal 设计系统，从 quant-trading 原样搬来（见 4.2 节）：
    │                        terminal.css（token、原子、外框的 class）、ui.tsx、public-chrome.tsx、tool-ui.tsx、
    │                        grade-badge.tsx、fonts/
    ├── components/          后台专用、基于 Terminal：console.tsx / console.css（运行状态、按钮、可排序的表格、
    │                        确认对话框、提示、取数的三种状态）、shell.tsx（外框）、GradesTable、Conclusion
    ├── charts/              主指标按月、各档跑赢比例、分年度柱状、评级历史、名次相关
    ├── pages/
    │   ├── Overview.tsx
    │   ├── Grades.tsx  GradesDay.tsx  GradesCompare.tsx  Ticker.tsx
    │   ├── Models.tsx
    │   ├── Runs.tsx
    │   ├── Backtests.tsx  BacktestDetail.tsx  BacktestCompare.tsx  BacktestNew.tsx
    │   ├── Strategies.tsx  StrategyDetail.tsx
    │   ├── Data.tsx  DataChecks.tsx  DataReview.tsx  Security.tsx
    │   ├── Research.tsx  StudyDetail.tsx
    │   └── Login.tsx
    ├── design-system.test.ts  设计规则的检查（见 4.2 节）
    └── lib/                 日期和数字的格式化、状态的中文和颜色（Pill 的 tone）
```

### 4.2 视觉

**完全按 sweetvaluelab 的 "Terminal" 设计系统来，不另造设计规范**（Allen 2026-11-20；10/26 的"沿用 sweetvaluelab 的设计"就是指它）。

- 来源：`quant-trading` 仓库（只读）。规范是 `.claude/rules/web.md` 的 "Public page design system (Terminal)" 一节；代码是
  `services/web/src/globals.css`、`components/ui.tsx`、`components/public-chrome.tsx`（和它导出的 `chrome/page-section.tsx`、
  `chrome/page-head.tsx`）、`components/tool-ui.tsx`、`components/grade-badge.tsx`、`public/fonts/`。原样搬进 `web/src/design/`，
  每个文件头写来源和提交号，不得不改的地方逐条列出。CSS 用 `web/scripts/extract-terminal-css.py` 抽（按行号段取，去掉网站专属的
  页面家族和顶栏的大菜单、搜索、页脚）。那边改了，在那边改完再搬过来，**不在 `design/` 里改**。
- 只有浅色。冷白底、一个蓝色交互色、绿 = 好 / 涨、橙红 = 坏 / 跌、琥珀 = 过期 / 滞后，其余灰色。标题 Bricolage Grotesque，正文 Geist，
  数字、代码、日期一律 JetBrains Mono（`className="num"`）。颜色、版宽、字号只在 `terminal.css` 的 `:root` 里定义，页面里不写十六进制颜色。
- 页面只用 Terminal 的原子和外框拼：`PageHead` / `PageSection` / `TabStrip`，`Panel` / `PanelHead` / `PanelFoot`，`KpiStrip` / `KpiCell`，
  `Chip` / `Segmented` / `Pill`，`Th` / `Td`，`Facts`，`Loading` / `Empty`。要新组件先看 Terminal 有没有；没有的放在
  `components/console.tsx`（注明"后台专用、基于 Terminal"），只用 Terminal 的 token 和原子拼。
- 档位用 Terminal 的 `GradeBadge`（`.grade-S` … `.grade-D`：S 实绿、A 浅绿、B 灰、C 浅橙红、D 实橙红，和网站一样），不再用旧尺子图表的蓝红配色。
  图表的线从 token 里取色：五档 S、D 实线，A、C 同色虚线。
- 外框：56px 的白色顶栏（Terminal 的 `.app-bar`），只放字标和右边的数据版本、退出登录；**导航在左边**（Allen 2026-11-20），照搬 sweetvaluelab 运维后台（`/account/admin`）的侧栏：`console.tsx` 第 228–250 行的结构和 `admin.css` 第 135–158 行的样式（`web/src/design/side-nav.css`），分三组——日常（总览 · 评级 · 任务）、模型和研究（模型 · 研究 · 回测 · 策略）、数据（数据）；手机宽时侧栏变成一行可横向滚动的分组。子页面仍用页内的 `TabStrip`。**没有页脚**。
- `web/src/design-system.test.ts` 检查：没有深色主题、`design/` 之外不写十六进制颜色、不手写居中容器、不写 `clamp()`、不在 `design/` 之外定义 token、
  `design/` 的文件头写了来源和提交号。
- 界面文字全部中文。日期一律 `YYYY-MM-DD`。桌面优先，窄屏能看（表格横向滚动）。

### 4.3 页面

**总览**（`/console`）

- 最上面一行三个状态：数据（更新到哪天、检查有没有不通过的）、长期评级（今天的主模型发布了没有、几点发布的）、短期评级（有主模型时才显示）。
- 没处理的告警和阻断级检查，红色，在最上面。
- 最近 45 天的格子图：行是模型，列是日期，颜色是状态（已发布、失败、冲突、休市）。点一格跳到那一天的评级或那次运行。
- 每 60 秒刷新。

**评级**（`/console/grades`）

- 选产品、模型、日期 → 一张表：代码、档位、名次、百分位、未评级的原因。可按档位筛选、按代码搜、按列排序。顶上是各档数量和股票池大小。
- 点代码 → 这只股票的评级历史（一条名次百分位的线，背景按档位着色），多个模型可以叠在一起。
- 对比页：选两个模型 → 每天的同档比例和名次相关（两条线）；选一天 → 5 × 5 的交叉表。
- 导出当天的表为 CSV（前端生成）。

**模型**（`/console/models`）

- 两个产品各一栏。每个模型：版本、说明、当前角色、角色的历史。
- 操作：设为主模型、加为影子、结束角色。每个操作弹确认框，写明"从哪天起生效、会结束谁的角色"。设为主模型要手打一遍版本号。

**任务**（`/console/runs`）

- 运行记录的表：时间、产品、日期、模型、角色、状态、失败原因、用时、代码版本、数据版本。可按产品、状态、模型、日期筛选。
- 点一行看全部字段和错误信息。
- 按钮："重跑今天"、"补跑某一天"（选日期、可选模型、可选测试模式）。点了以后显示任务的状态，直到结束。

**回测**（`/console/backtests`）

- 列表：名字、参数、起止、状态、主指标、t 值、是否过线、S 减 D、换档比例、用时。可按名字筛选，可勾选几个去对比。
- 新建：选策略（下拉，来自 `/api/strategies`）、起止日期、参数（键值对，默认值来自策略的 `config.json`）、评估几个月。提交后跳到详情页，状态自动刷新。
- 详情：
  - 头部：状态、参数、代码版本、数据版本、用时。
  - 结论卡片：主指标、t 值、两段各自的值、护栏、过线与否（PRD 7.2 节的规则逐条打勾或打叉）。
  - 图：主指标按月（柱）加 12 期移动平均（线）；五档各自跑赢 SPY 的比例（五条线）；分年度的主指标（柱）；换档比例；覆盖率。
  - 某个评级日的评级表（复用评级页的组件）。
  - 日志（最后 500 行，可以展开看全部）。
- 对比：几个回测的结论并排一张表，月度主指标的累计值叠在一张图上。

**策略**（`/console/strategies`）

- 列表：策略名、文件、参数、最近一次回测的结果、是不是线上在跑的。
- 详情：文件树和代码（只读，等宽字体，带行号，不做语法高亮也可以）、它的回测列表、"用它新建回测"的按钮。

**数据**（`/console/data`）

- 数据集目录：每张表的层、行数、日期范围、最后更新。
- 检查：选日期 → 每项检查的结果和说明。阻断级不通过的置顶。
- 版本：数据版本的列表（时间、说明）。
- 复核：两个队列（可疑市值、可疑价格）。每条显示代码、日期、数值、为什么可疑，旁边一张前后 30 天的小图。两个按钮："是真的"、"是错的"，可填备注。已判的可以查、可以改。
- 证券对照的问题队列：新证券、推断出来的代码变更。标记已处理或忽略。
- 单只证券：输入代码 → 属性、代码历史、价格图（原始价和复权价可切换，拆股和分红标在图上）、市值、财报表（每期各版本，重述的标出来）。

**研究**（`/console/research`）

- 因子库：每个因子的名字、出处、和旧定义的差别、覆盖率，最近一次上尺子的结果（主指标、t、过线与否）。
- 研究的登记：按名字分组，每组显示试过多少个版本。点进去是和回测详情同样的结论卡片和图。

### 4.4 状态的表示

统一的规则，免得每页各写各的：

| 情况 | 显示 |
|---|---|
| 加载中 | 骨架占位，不用转圈 |
| 出错 | 一句中文说明和"重试"按钮；503（功能暂不可用）显示提供者给的说明 |
| 没有数据 | 一句话说明为什么没有，和下一步能做什么（比如"还没有回测。新建一个"） |
| 写操作成功 | 页面顶部一条提示，3 秒后消失；相关的数据重新取 |
| 写操作失败 | 对话框不关，错误显示在里面 |

## 5. 本地开发

```bash
ql fixtures make ./data            # 假的数据目录，含几个回测目录
docker run -d -p 127.0.0.1:5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16    # 只监听本机，不设密码
export QCLAB_DATABASE_URL=postgres://postgres@localhost:5432/postgres
ql fixtures seed                   # 往数据库里造模型、角色、30 天的评级、运行记录、实验登记
ql web --reload                    # 后端 8000
cd web && pnpm install && pnpm dev # 前端 5173
```

- `.claude/launch.json` 里配两个条目（后端、前端），这样可以在应用里直接预览和截图验证。
- M4 没合并时 `ql web` 不存在：M6 自带一个最小的启动入口 `python -m quantlab.api.internal.dev`，只挂内部接口和静态文件，用假的提供者。M4 合并后删掉。
- 提供者是假的时候，写操作改的是内存里的状态或本地数据库，足够把交互做完。

## 6. 测试

后端在 `tests/m6_web/`，前端在 `web/` 里。

**后端**（`pytest`，用 `seed_database` 和 `make_store`、`make_runs`）：

- 每个接口：返回的结构和 `web/src/api/types.ts` 里的类型对得上。做法是维护一份 JSON 形式的样例（`tests/m6_web/shapes/`），后端测试断言返回值的键和类型符合样例，前端的类型由同一份样例检查。
- 鉴权：没有 cookie 是 401；登录后可以；`POST` 没有 `X-QuantLab` 头是 403。
- 写操作：设主模型后 `/api/models` 反映出来；`confirm` 不对被拒；写判决后可疑值列表里没有它了；启动任务时调了提供者的 `launch`，参数对。
- 提供者不可用：对应的接口 503，别的接口照常。
- 策略文件接口：带 `..` 的路径被拒；只能读 `strategies/` 下的文件。
- 单页应用：`/console/任意路径` 返回 `index.html`；`/api/不存在` 返回 404 而不是 `index.html`。

**前端**：

- `vitest`：格式化函数、档位颜色、`client.ts` 的错误处理。
- 不写大量的组件单元测试。每一页做完，在浏览器里用假数据走一遍主要操作并截图，截图附在 PR 里。
- `pnpm build` 和 `tsc --noEmit` 在 CI 里跑。

## 7. 上线

集成 I4：

1. M5 在 `Dockerfile` 里加上构建前端的那一段。
2. 合并后，M4 的 `create_app` 发现 `quantlab.api.internal` 存在，就由它接管 `/console`，旧控制台不再挂载。
3. 旧控制台的代码（`quantlab/api/console/`）在新界面稳定运行两周后删掉。
4. 提供者换成真的。逐页用线上的数据核对一遍。

回退：环境变量 `QUANTLAB_CONSOLE=legacy`（契约 K1、K15），服务回到旧控制台。

## 8. 验收

- [ ] 3.3 节的每个接口都有实现和测试。
- [ ] 八个页面都能用假数据完整操作，每页有截图。
- [ ] 提供者全部是假的时候，界面能正常打开，不可用的功能有中文说明。
- [ ] 所有写操作都有确认；设主模型要手打版本号。
- [ ] 只有浅色（Terminal）；1280 宽和 800 宽都能用。
- [ ] `pnpm build` 的产物被 FastAPI 正确托管：刷新任意子页面不 404。
- [ ] 集成 I4 时：接真的提供者，Allen 不用命令行完成这五件事：看今天的状态、补跑一天、切换主模型（在测试产品上演示）、发起一个回测并看到结果、复核一个可疑值。

## 9. 实现记录（2026-11-19）

和上面的方案不一样、或者方案没写到的地方：

- **提供者**：`providers.py` 按模块给（`grades`、`admin`、`quality`、`experiments`……），模块在函数内部才导入；模块不在、或者缺某个函数时抛 `Unavailable`（503，带中文说明）。M4 的 `AdminError` 变成 `Rejected`（400）。另有 `now`：本地开发把"现在"定在假数据的最后一天。
- **M5 的 `launch` / `status` 还没有**（K13，M5 的 B 阶段）。接真的提供者时，"重跑""补跑""新建回测"返回 503"启动任务暂不可用"，其余照常。新建回测启动失败时，登记里那一行记成 `failed`（"启动失败：…"），不会留下一条永远 `queued` 的。
- **本地开发入口** `python -m quantlab.api.internal.dev` 保留（方案说 M4 合并后删）：它把 `launch` 换成本地的——回测在后台线程里真的跑 M3 的引擎和 M2 的评估器，每日任务是假的（几秒后记一条"重复"）。M5 的 `launch` 合进来以后再删。没配 `QCLAB_DATABASE_URL` 时它在数据目录下用 `initdb` 起一个临时库；配的不是本机的库直接拒绝。
- **多了一个接口** `GET /api/data/window?kind=&sid=&day=&last_day=`：复核页每条可疑值旁边"前后 30 天的小图"的数据。
- **cookie** 名 `quantlab_session`，路径 `/`（旧控制台的 cookie 路径是 `/console`，`/api` 收不到，所以切换后要重新登录一次）。`X-QuantLab: 1` 在没配令牌的本地也要求。
- **"线上在跑的策略"** = `experiments` 里有这个名字的 `kind = live` 的登记。现在还没有这样的登记，所以都显示"否"。
- **数据集的"最后更新"** = 往回看最多 60 个版本的清单，这张表的分区最后一次变化是哪个版本提交的。
- **评级历史的图**：点的颜色是当天的档位，没有做"背景按档位着色"（档位的界线按 schema 变，不是固定的百分位）。
- **样例**：`tests/m6_web/shapes/` 由后端测试生成（`M6_UPDATE_SHAPES=1`），`web/src/api/shapes.check.ts` 让 `tsc` 检查样例符合前端的类型。CI 加了一个 `web` 任务：`pnpm test`、`pnpm build`（含 `tsc --noEmit`）。
- `.claude/launch.json` 加了两个条目：`m6-backend`（本地开发入口，8000）、`m6-frontend`（`pnpm dev`，5173）。
- M4 的两个测试文件跟着改了几行（M6 合并后它们必然失败）：`test_app.py` 的 `test_legacy_console_without_internal` 原来断言"M6 的包不存在"，改成用 monkeypatch 模拟不存在；`test_console.py` 测的是旧控制台，现在它只在 `QUANTLAB_CONSOLE=legacy` 时挂，所以这几个测试的配置加上 `legacy`。断言一个没改。

## 10. 换成 Terminal 设计系统（2026-11-20）

Allen：后台完全按 sweetvaluelab 的 Terminal 来，不自己再造一套。做法见 4.2 节。和第一版相比：

- 删掉了自造的 `styles/tokens.css`（含深色主题）和 `styles/base.css`；`components/` 里和 Terminal 重复的原子（Pill、Tile、PageHead、Tabs、Seg、KV、
  表格、空状态）换成 Terminal 的。
- 档位换成网站的 `GradeBadge`（绿到橙红），状态换成 Terminal 的 `Pill`（tone：up / down / accent / warn / muted）。
- 外框从左侧栏换成 Terminal 的顶栏；没有页脚。
- 前后对照的截图（真实后台，Neon 的 dev 分支、11-20 的真实评级）在 `docs/milestones/m6-terminal/`（before-0N / after-0N）。
- 仓库根的 `CLAUDE.md` 加了第 6 条规则：界面只用 `web/src/design/`，不另造设计规范（Allen 2026-11-20 确认）。

## 11. 导航移到左边（2026-11-20）

Allen："我喜欢导航栏放在左边的布局"。不自己设计，照搬 Terminal 体系里现成的左侧导航——sweetvaluelab 运维后台的外框
（quant-trading c1f7bab4：`pages/account/admin/console.tsx` 第 228–250 行、`admin.css` 第 135–158 行，规范在 `.claude/rules/web.md`
第 234 行）。样式原样放在 `web/src/design/side-nav.css`，结构在 `web/src/components/shell.tsx`。后台自己加的两条（在 `console.css`）：
侧栏右边的页面不再重复加页边距；中文组名在手机宽时不折行。截图在 `docs/milestones/m6-side-nav/`。
