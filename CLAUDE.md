# quant-lab

自己的量化平台（2026-11-18 从零重做）：只用 FMP 数据，策略照 QuantConnect 的写法写，回测和交易引擎、因子、研究都是通用的。

**平台不做业务**（Allen 2026-11-26）：对外只出一样东西，每个上线的策略每天一份结果（`quantlab/outputs.py`，
桶里的 `results/<策略ID>/<日期>.json`，用只读令牌从 `/files/results/…` 读）。谁要用谁按策略 ID 读，自己做业务。
现在上线的两个策略：`long_12m`（未来 12 个月最可能跑赢 SPY 的排名）、`short_7d`（未来 7 个交易日的涨幅排名）。

sweetvaluelab.com 的评级（分 S/A/B/C/D 五档、发布、`/v1`、和网站的约定）还在 `quantlab/sweetvaluelab/` 里照常运行，
**要整个交给 quant-trading 项目**，交接完删掉。平台只在几个接线点碰它（`tests/test_boundary.py` 的 `WIRING`），不要再加。

## 先读什么

**仓库以代码为主**（Allen 2026-11-22）：代码、测试和下面这几份规则就是全部的说明，不另外维护设计文档。

| 在哪 | 讲什么 |
|---|---|
| 这个文件 | 最重要的几条规则、目录、怎么跑 |
| `.claude/rules/*.md` | 按目录的细则，动到对应的文件时自动加载：`deploy.md`（线上怎么部署、配了什么、出了事怎么办）、`grades.md`（评级：版本和发布，要交出去的那部分）、`web.md`（后台界面和内部接口）、`sql.md`（迁移）、`point-in-time.md`（因子、模型、引擎、策略）、`research.md`（研究） |
| 代码的模块说明和测试 | 接口怎么用、为什么这样做 |
| GitHub issue | 要做的事、设计的讨论。项目早期的设计文档（PRD、架构、契约、各里程碑的方案、上线清单）已经存档成关闭的 issue，标签是"文档存档"：`gh issue list --state closed --label 文档存档` |

- **不要新建设计文档**。小改动写在 PR 说明里；要讨论的开 issue；以后还要遵守的规矩写进 `.claude/rules/`（只写规矩和现状，不写经过）。
- 代码注释里提到的 `docs/…`、`deploy/….md`、"M2 文档 4.1 节"、"契约 K7"指的都是那批存档的旧文档。它们不再更新，和代码不一致时以代码为准；
  改到那段代码时顺手把这种引用删掉或换成一句话的说明。

## Language (Allen, 2026-11-26; replaces the 11-18 "all Chinese" rule)

- Talk to Allen and teammates in **Chinese** (unless they write in English).
- **Everything written in the repo is English** from now on: UI text, CLI output, logs and error messages,
  comments and docstrings, docs, commit messages, PRs and issues.
- Migration in progress: user-visible text is English (PR `chore/english-ui`); many comments, docstrings, tests
  and research notes are still Chinese. When you edit a file, translate the comments you touch; don't open
  translation-only churn in files you aren't otherwise changing.
- Exception: `quantlab/sweetvaluelab/contracts/grades.py` is copied verbatim from the old project and is the contract
  with the website: never change a byte. `/v1` output and the published daily results files don't change either.

## 和 Allen 协作

- **汇报先说结论**，再用几条白话讲清楚，只留要紧的数字。细节和注意事项等他问了再说（2026-11-19）。
- **汇报改动时带上核心代码**：从改动里摘几行承载逻辑的代码，代码太长就写伪代码，每段配一句它管什么。Allen 要监督代码（2026-11-19）。
- **先把框架搭起来，再慢慢优化**。验收差一点、原因已经查清的，记一笔接着做；只有影响框架方向、接口或线上正确性的事才停下来问（2026-11-20）。
- Allen 刚接触 ML：讲 ML 的每一步配一张图和一段白话（2026-11-20）。

## 队员（2026-11-26）

这个仓库也是 Allen 机器学习课的团队项目，队员（不是专业程序员）用 Claude 在这里写策略、改引擎。和你说话的可能是队员，不是 Allen：

- 对队员也用中文，也是先说结论、带核心代码。他们学 ML，讲 ML 照样配图和白话。
- 队员的机器：数据只读（线上的只读入口）、数据库是队员账号 `qclab_member`（只能读、只能写研究和回测结果）。
  写不进去是设计如此，**不要想办法绕过去**（不要找别的连接串、不要直连桶）。
- 队员自己的数据放 `data/mine/`（`quantlab/data/mine.py`）；策略先 `ql new <名字> "<显示名>"` 登记（`quantlab/engine/registry.py`），
  代码在 `strategies/<名字>/`，每次 `ql backtest` 自动登记进库，后台的策略页能看到。
- 队员开分支、PR 提到 `dev`，不推 `dev`、`main`；改 `quantlab/` 核心的大改动先开 issue。合并只有 Allen 做。
- 入门步骤在 README 的"队员入门"。

## 最重要的几条规则

1. **读数据只通过 `DataPortal`**（`quantlab/data/portal.py`）。它带着"现在是什么时候"，只返回当时已经可知的行。
   因子、模型、算法里不许直接用 `Store.read`，也不许自己打开 Parquet 文件。例外只有写数据的一方（`quantlab/data/` 的接入和更新）。
   评估要看未来时用 `DataPortal(store, as_of=None)`，这种代码只能在 `quantlab/research/`、引擎的评估部分和评级的成绩（`quantlab/sweetvaluelab/scores.py`）。
2. **数据只有一份，正本在桶里；只有线上程序写它**（2026-11-25）。本机和线上的 `data/` 都是正本的缓存：打开时看一眼 CURRENT，
   读到哪个文件才下载（`quantlab/data/mirror.py`）。本机默认（`.env.dev`）通过线上服务的只读入口 `/files` 读，不要谷歌云账号，
   也写不了：建因子表、回退被拒绝，研究的运行目录、回测、模型只留在本机。要改线上的数据，就改代码、合进 `main`，让线上程序去做。
   本机直连桶（`gs://`，能写）只有 Allen 应急时用 `.env.prod`。
   **库只有一个**（线上的 qclab）：本机默认用队员账号 `qclab_member`（能读，只能写研究和回测结果，碰不到评级）；
   最高权限的 `qclab_writer` 只有 Cloud Run 和 Allen 的 `.env.prod` 有。
3. **改接口要在 PR 里说清楚**。没有单独的接口说明书，代码和测试就是说明。改已有的函数签名、删东西、改一列的含义、
   改和网站约定的东西，在 PR 说明的"风险"里单独写出来，Allen 看过再合。只加不改的（加表、加列、加可选参数）直接做。
4. **一件事一个 PR，按先后做完**（表 → 数据 → 因子和研究 → 界面），不再按里程碑分目录。数据库迁移只加新文件，
   编号接着最大的往下排，已有的迁移文件不改。
5. **发布出去的不再变**：评级每个"日期 + 版本"只发布一次，要更正就用新的版本号；每天的结果文件写了也不改。
6. **`legends/` 只读**：旧项目，只作参考，不改、不 `import`、不进 git。
7. **界面只用 `web/src/design/`**（sweetvaluelab 的 Terminal 设计系统，来源 quant-trading），不另造设计规范；
   要新组件先看 Terminal 有没有，没有再用它的 token 和原子拼（Allen，2026-11-20）。`web/src/design-system.test.ts` 会查。

## 目录

```
quantlab/contracts/   契约：表结构、错误类型、和网站约定的输出格式
quantlab/core/        配置、数据库、运行记录
quantlab/data/        存储内核、时点读取、日历；FMP 接入、每日更新、检查
quantlab/testing/     假数据。所有测试都用它；因子表用真的 build_features 建
quantlab/factors/ models/ research/   因子、模型、尺子
quantlab/engine/      QC 写法的算法、回测和交易
quantlab/outputs.py   每天的结果：上线的策略（strategies/*/config.json 里 live = true）每天一份，平台唯一的出口
quantlab/sweetvaluelab/  网站的评级：分档、发布、/v1、和网站的约定（要交给 quant-trading，交接完删掉）
quantlab/api/         内部接口 /api、后台 /console、只读的数据入口 /files
quantlab/jobs/        每日流水线、云上任务
strategies/  research/  web/  sql/  tests/  scripts/
```

## 跑起来

```bash
uv sync                                  # 装依赖（Python 3.12）
uv run ruff check && uv run pytest       # 提 PR 前必须都过
uv run ql --help                         # 命令行；各模块挂自己的子命令
uv run ql fixtures make ./data-dev       # 造一份假的数据目录看看
./scripts/dev.sh                         # 本地后台：API + 前端，页面 http://localhost:5173/console/
pnpm --dir web test                      # 前端测试（动了 web/ 要过，含设计规则的检查）
```

- 测试不依赖真实数据、真实的 FMP、真实的云服务。数据用 `tests/conftest.py` 的夹具（`store`、`fresh_store`、`portal`、
  `db`…），里面特意安排的情况见 `quantlab/testing/cases.py`。
- 用到数据库的测试：有环境变量 `QUANTLAB_TEST_DATABASE_URL` 就用它，没有就用本机的 `initdb` 临时起一个 Postgres；
  两样都没有时这些测试跳过。
- 配置两层：`.env.dev`（进 git，数据库的队员账号和只读的数据入口，拉下项目就能用）打底，`.env`（不进 git，自己的值）盖过它，
  终端里的环境变量又盖过文件（有哪些变量见 `.env.example`）。读环境变量和这些文件只在 `quantlab/core/settings.py`；
  测试从不读；第二层换文件用 `QUANTLAB_ENV_FILE`。线上库的连接串、主令牌、FMP 的密钥不进 `.env.dev`。

## Git

- `feature|fix|chore/<主题>` → `dev` → `main`。`main` 是要上线的代码；**服务由 Allen 在 Cloud Run 控制台手动管理和发布**
  （2026-11-21，`.claude/rules/deploy.md`），仓库里没有自动部署的配置。不从本地部署。
- 一件事一个分支，从 `dev` 开，PR 提到 `dev`（`gh pr create --base dev`：默认分支是 `main`，不写就提到线上去了）。
- PR 说明第一节写"风险"：改了什么、影响哪些结果或线上的什么、怎么检查的、怎么撤回。
- 只有 Allen 说可以，才把 `dev` 合到 `main`。
