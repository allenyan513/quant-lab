# 本地 web + api 设计文档（2026-10-26）

## 0. 一句话

在本机开一个网站，把 qf 的数据、策略、回测、因子研究、影子账本和 IBKR 模拟盘画出来，并且能在网页上做几件管理的事（发起回测、判定可疑市值）。**只在本地跑，不部署、不登录。**

## 1. 为什么

现在所有东西都是文件和代码：数据是 `data/qf/*.parquet`，回测结果在 `runs/<id>/`，判定在 `cap_reviews.csv`，结论在 `docs/research-notes.md`。要看懂一个结果，得读代码、跑命令、翻 log。目标是：打开一个网页就能看懂系统现在的状态和每个结果从哪来。

讨论过的另外两种做法（10/26）：
- **部署到云上（Cloud Run + R2）**：api 每次启动要从 R2 下载约 560 MB 的数据仓库，不现实。
- **静态站点（本地算好小 JSON，放 Cloudflare）**：可行，但先把"看懂"做好更重要；登录（Cloudflare Access）也太重。

本地版做好以后，所有数据只经过 api 这一个入口，以后想上线时再选上面任意一种（第 9 节）。

## 2. 原则

1. **逻辑只有一份，就是 qf。** api 只做两件事：把 qf 的结果变成 JSON，和在网页上点按钮时调用 qf 现成的函数。回测、因子研究、分析一行都不在前端或 api 里重写。
2. **网页能做的事，命令行都能做。** 网页上发起的回测和 `qf backtest` 写进同一个 `runs/` 和同一个实验登记（`registry/`）；网页上写的判定和手改 `cap_reviews.csv` 一样，由你检查后提交到 git。
3. **只读为主，写的地方很少而且看得见。** 写操作只有：发起回测（写 `runs/` 和 `registry/`）、写市值判定（写 `qf/data/cap_reviews.csv`）。不从网页调 FMP、不改数据仓库、不写模拟盘账本（账本要你检查后提交，继续用命令行）。
4. **只监听 127.0.0.1**，所以不需要登录。

## 3. 架构

```
浏览器 http://127.0.0.1:8000
   │
python -m qf web（= 根目录 pnpm web）  一条命令；web/src/ 比 web/dist/ 新就先构建
   ├── /api/*   FastAPI（qf/api/），直接 import qf，读本地 data/qf/
   │            长任务（回测、因子研究）在后台线程跑，网页轮询进度
   └── /*       前端（web/ 构建出的 web/dist/ 静态文件）

开发时：python -m qf web --dev（= pnpm dev）一条命令起两个进程：api 自动重载 + pnpm --dir web dev
        （前端热更新，http://127.0.0.1:5173，/api 代理到 api 的端口），Ctrl-C 一起关
```

- **数据**：api 进程里放一个共享的 `Data`（和回测用的一样，按需加载、加载后留在内存）。第一次打开某个页面时加载用到的表，之后不再读盘。数据仓库更新后（`qf data update`），重启 `qf web` 即可。
- **长任务**：回测和因子研究要几秒到一分钟，放进一个单线程的任务队列（一次只跑一个，避免内存翻倍），返回任务 id，前端每秒问一次进度。
- **网页发起的回测就是那条命令**（阶段 3，`qf/api/backtests.py`）：表单的每一项对应 `qf backtest` 的一个参数（`--fill`、`--costs size|none`、`--engine loop|fast`、`--label`），任务页把对应的命令行写出来。两种情况网页会拒绝发起，要先重启 `qf web`：启动以后改过 `qf/` 的代码（进程里还是旧代码，登记的代码版本却是新的），或者数据仓库更新过（内存里还是旧数据）。`strategies/` 每次发起前重新加载，改了策略文件不用重启。任务只放在内存里，重启后列表清空，结果留在 `runs/` 和 `registry/`。
- **因子研究也一样**（阶段 3，`qf/api/factors.py`）：因子列表是 `qf/research/factors.py`（SUE 和 P8 的 18 个），网页上的一次研究就是 `python -m qf study NAME --start --end [--universe p6]`（`study()`，持有期 1 / 3 / 6 / 12 个月），同样登记进 `registry/`。全部 / 大盘（每月市值前 500 名）/ 中盘（501–1500）/ 小盘（1501–3000）一次算完，页面上切换不用再跑（10/28 起按排名分组，之前是 3 亿 / 10 亿 / 100 亿以上的累计门槛；旧的登记记录在新的列下显示为 —）。口径 `p6` 用 P6 的 eligible 和下月收益，只为了和 P8–P12 的数字对上，第一次用时另外加载一份 `Data`。（原来还有一格「和 SUE 的相关」，每次另算一遍 SUE；10/28 去掉：SUE 只是因子之一，不该写死成每个因子的参照。）
- **写市值判定**（阶段 3，`qf/api/quality.py`）：数据质量页列出每个月没有判定的可疑市值（`caps.suspects`，和 `qf data check-caps` 同一份名单），点 wrong / real、填区间和理由，用 `caps.add` 写进 `qf/data/cap_reviews.csv`：格式和手写的一样，插在同类、同月份的行旁边，其余行不动；和同一家公司已有的区间重叠就拒绝。`Data` 是在加载月度表时套用判定的，所以写完以后页面换一个新的 `Data`（正在跑的任务继续用旧的）。启动后手改过这个文件，写判定和发起任务都会拒绝，要先重启。
- **影子账本只读**（阶段 3，`qf/api/shadow.py`）：读 `ledger/<策略>/`（`QF_LEDGER` 可以换目录），`shadow run / mark` 继续在命令行跑。每个策略写出下一步该跑哪条命令：只有当调仓日的成交日（下一个收盘）还没过去，才提示"现在做决定"，晚了就提示等下一期，这样账本里每一期都是事先写下的。净值对比用 `paper.compare`（同一个策略文件在现在的数据上从第一期重跑，加两个股票池基准），每一期的对账用 `paper.check`（同一天回测的决定逐家比较：一致 / 权重不同 / 只在账本 / 只在回测，和现在是否还在股票池里）；两者都要跑模拟器，按账本和数据仓库的版本缓存。

## 4. 目录

```
qf/api/              api（qf 包的一部分，可以 import qf 的一切；qf 的其他部分不 import 它）
  app.py             create_app(data=None)：FastAPI 应用、路由、静态文件
  status.py          数据仓库的状态（阶段 1）
  ...                每个页面一个文件（阶段 2、3）
web/                 前端：Vite + React + TypeScript + React Router，图表用 recharts（和 SweetValueLab 一样）
  src/pages/         每个页面一个文件
  src/api.ts         调 /api 的函数和返回值的类型
tests/test_api.py    api 的测试（FastAPI TestClient，玩具数据仓库 + 真实数据仓库）
```

**设计系统沿用 SweetValueLab 的 "Terminal"**（Allen 10/26 定）：只有浅色、冷白背景、一个蓝色交互色、绿 / 橙红两个语义色、一个琥珀色（过期 / 待处理），其余都是灰；标题 Bricolage Grotesque、正文 Geist、**所有数字、代码、日期用 JetBrains Mono**（`className="num"`）。quant-trading 是另一个仓库，所以复制一份进来：
- `web/src/design/terminal.css`：quant-trading `services/web/src/globals.css` 的字体、`:root` 颜色 / 尺寸 / 字号变量和基础样式、设计系统原子（`.ui-*`）、工具类（`.c-*` 等）；
- `web/src/design/ui.tsx`：原子组件（`Panel`、`PanelHead`、`KpiStrip`、`Pill`、`Th` / `Td` ……）；
- `web/public/fonts/`：三个字体文件。

两个文件开头写着来自哪个提交；**不在这里改**，在 quant-trading 改了以后重新复制。本站自己的样式只放在 `web/src/lab.css`（`.lab-` 前缀，只用上面的变量，不写颜色值）；图表画在 SVG 上，读不到 CSS 变量，所以颜色用 `web/src/lib/colors.ts` 里和变量对应的十六进制（SweetValueLab 也是这样处理的）。

依赖：Python 端 `fastapi`、`uvicorn`（`requirements.txt` 和 `pyproject.toml` 的 `web` 可选依赖），测试用 `httpx`；前端用 pnpm，`web/pnpm-lock.yaml` 进 git，`web/node_modules/`、`web/dist/` 不进。

## 5. api 的约定

- 路径都以 `/api/` 开头；只用 GET（读）和 POST（发起回测、写判定）。
- 返回普通 JSON：数字就是数字（收益是小数，0.012 = 1.2%），日期是 `YYYY-MM-DD`，月份是 `YYYY-MM`，缺失是 `null`。
- 时间序列用"列"的形式（`{"month": [...], "value": [...]}`），比一行一个对象小得多。
- 出错返回 HTTP 状态码和 `{"detail": "..."}`（FastAPI 的默认格式）。

## 6. 页面

侧边栏分组（2026-10-27）：按"来这一趟要干什么"分，按用得多少排。

- **总览**
- **交易**（每天用）：影子账本 → IBKR 模拟盘 → IBKR 实盘。从上到下执行越来越真实，就是一个策略要爬的梯子：本地记账、券商的模拟账户、真钱。名字按"在哪里执行"起，不按调仓频率：一个月度策略以后也可以上 IBKR 模拟盘。
- **研究**（有想法时用）：因子研究 → 策略 → 回测，研究的顺序。
- **数据**（每月更新时用）：股票池、公司、数据质量。

旧网址 `/paper`、`/daily` 转到 `/shadow`、`/ibkr-paper`。

| 页面 | 看什么 | 能做什么 | 接口（草案） | 阶段 |
|---|---|---|---|---|
| 总览 | 数据更新到哪天、数据版本、各表行数、备份；每月 eligible / 100 亿以上的家数；最新月的可疑市值；（阶段 3 起）影子账本净值 | — | `GET /api/status` | 1 |
| 策略 | 每个策略的说明、参数、规则流程（股票池 → 打分 → 选股 → 权重）、最近的回测 | — | `GET /api/strategies`、`/api/strategies/{name}` | 2 |
| 回测 | 列表（`runs/`）；详情：净值、回撤、滚动超额、逐年、区间、试过的版本数、风格 / 行业暴露、归因，任一决策日的持仓和交易（交易按成交日找：`next_close` 是下一个交易日）；两次并排对比（前端各取一次 `/api/runs/{id}`） | 发起回测（策略、区间、成交方式、成本） | `GET /api/runs`、`/api/runs/{id}`、`/api/runs/{id}/holdings?date=`；`POST /api/backtests` | 2（看）、3（发起） |
| 股票池 | 某个月有哪些公司（市值、行业、SUE），按市值筛 | — | `GET /api/universe?month=&min_mcap=` | 2 |
| 公司页 | 价格、市值、每次财报的 SUE、财报数据、被哪个策略在哪几个月持有、市值判定 | — | `GET /api/companies?q=`、`/api/companies/{sid}` | 2 |
| 因子研究 | IC（逐月、逐年）、五分组、衰减 | 选一个因子、规模、区间，现场跑 `study()` | `GET /api/factors`；`POST /api/factors/{name}/study` | 3 |
| 数据质量 | 市值判定表；某个月的可疑公司（股数检查、跳变检查） | 点 wrong / real 写判定（计划：多源投票的建议和一键接受，`docs/data-quality-voting.md`） | `GET /api/caps/reviews`、`/api/caps/suspects?month=`；`POST /api/caps/reviews` | 3 |
| 影子账本 `/shadow` | 每期的决定、订单、成交、净值 vs 回测 vs 基准、对账。只在本地记账，不碰券商 | —（`shadow run / mark` 继续用命令行） | `GET /api/shadow/{name}` | 3 |
| IBKR 模拟盘 `/ibkr-paper` | 账户号、今天的订单和发单前的检查（现连 IB Gateway）、净值、持仓、每天的订单、成交 | 运行当天的决定；**批准并发送**（全部检查通过才能发）；同步成交 | `GET /api/ibkr-paper/{name}`、`/checks`；`POST …/run`、`…/submit`、`…/sync` | 2026-10-27 |
| IBKR 实盘 `/ibkr-live` | 未开通：一个策略从回测到真钱的四级，开通前要有的条件（#35） | — | — | — |

## 7. 阶段和验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| **1 骨架** | `qf/api` + `web/`；`python -m qf web`；总览页（数据状态 + 每月家数的图） | 一条命令打开总览页，数字和 `qf data check-caps` / 数据仓库一致；api 有测试；`pnpm --dir web build` 通过 |
| **2 看结果** | 策略、回测列表 / 详情 / 对比、股票池、公司页 | 现有的 SUE 回测在网页上的数字和 `runs/<id>/report.md` 一致 |
| **3 管理和研究** | 发起回测、因子研究、数据质量（写判定）、影子账本（研究记录页做过又删了：结论直接读 `docs/research-notes.md`，Allen 10/26 定） | 网页发起的回测和命令行跑出完全相同的结果、登记成同一个版本；写的判定在 `git diff` 里能看到 |

## 8. 不做的事

- 在浏览器里写策略代码（等于让网页执行任意代码；策略继续在本地写、进 git）。
- 从网页触发 `qf data update`（约 2 小时、要用 FMP 额度）、`shadow run / mark`（账本要你检查后提交）。以后要做，先单独讨论。
- 多用户、登录、权限。

## 9. 以后想上线

数据都只经过 api，所以两条路都留着：
1. **静态导出**：本地把每个页面要的数据算成小 JSON（实测：月度面板 7 MB、周线价格 6 MB、财报事件 5 MB，按页面切开后每页几十到几百 KB），放到 Cloudflare R2，前端改成读这些文件。
2. **把 api 搬上云**：需要先解决数据仓库的加载（只放网页用到的列和年份），以及登录。
