---
paths:
  - "web/**"
  - "quantlab/api/internal/**"
  - "tests/web/**"
---

# 后台界面：`web/`（Vite + React）和内部接口 `quantlab/api/internal/`

接口清单看 `quantlab/api/internal/__init__.py` 和各模块开头的说明。

## 页面的结构：按交易策略分两层（Allen 2026-11-22）

```
/                      总览：策略列表和今天的状态
/s/<策略>/…            一个策略：概况、评级（含 tickers）、成绩、研究、回测（含 algorithms）、运行
/data  /factors  /daily   所有策略共用：数据、因子库、每日运行（整条流水线）
```

- 左边"策略"一组：先是评级产品（后端的登记表 `quantlab/sweetvaluelab/products.py`，`GET /api/products`），再是所有人用
  `ql new` 登记的策略（库里的 `strategy_registry`，`GET /api/team/strategies`，页面 `/strategy/<名字>`）。
- 评级产品的名单在后端的登记表 `quantlab/sweetvaluelab/products.py`（`GET /api/products`）。**加一个策略只改登记表**，导航和页面自己多出一项；
  前端不写死 `grades`、`grades_short`。
- 策略里的页面用 `lib/product.ts`：`useProductKey()` 取当前策略，`useBase()` 拼站内链接（`${base}/grades`），接口带上 `product`。
  外框和分页在 `components/StrategyLayout.tsx`，地址在 `routes.tsx`（旧地址在那里跳转）。
- `strategies/` 下照 QuantConnect 写法写的文件在界面上叫"**算法**"，"策略"指产品。
- 新东西先想清楚属于某个策略还是共用，再决定挂在哪。

## 界面只用 Terminal 设计系统

- `web/src/design/` 是从 quant-trading 原样搬来的（sweetvaluelab 的 Terminal）。**不改这个目录**，
  要改去 quant-trading 改了再搬过来。
- 新东西按这个顺序找：
  1. `design/ui.tsx`：`Panel`、`PanelHead`、`Kpi`、`KpiStrip`、`StatTile`、`Chip`、`Segmented`、`Pill`、`Bar`、`Th`、`Td`、`Row`、`Stack`、`Grid`、`Facts`、`Empty`…
  2. `design/public-chrome.tsx`：`PageSection`（页面的外框）、`PageHead`、`EntityHead`、`TabStrip`、`Breadcrumbs`
  3. `components/console.tsx`：后台自己拼好的，`DataTable`、`Button`、`ConfirmDialog`、`Load`、`ErrorBox`、`RunStatus`、`useToast`…
  4. 都没有：用 Terminal 的 token（`var(--…)`）和上面的原子拼，放进 `components/`。
- `web/src/design-system.test.ts` 会查（`design/` 之外）：只有浅色；不写十六进制颜色；不手写居中容器（用 `PageSection`）；
  不写 `clamp()`；不定义 token；宽度只用 `--w-page`、`--w-measure`。说明文字里要提到 `#123` 这种写法，放在注释里。
- 档位用 `GradeBadge`，状态用 `Pill`（tone：up / down / accent / warn / muted）。数字、代码、日期加 `className="num"`（等宽字）。
- UI text is all English (2026-11-26); dates are always `YYYY-MM-DD`. 桌面优先，窄屏能看（表格横向滚动）。

## 内部接口

- **后台只读 Neon，不读数据目录里的大表**（Allen 2026-11-25）：价格 `prices_daily`、市值 `market_cap`、因子表 `features`、
  财报 `statements`。冷的实例第一次碰到一张表会把它全部年份的文件从桶里下载下来（几百 MB），页面要等几十秒。
  要用这些表算出来的数，由每日流水线算好存进 Neon，接口直接读；库里没有（以前的日子、数据又变了）才现算一次、存回去。
  现在存的：`data_flags`（复核页的可疑值）、`company_snapshots`（评级表旁边的公司信息）、`factor_coverage`（因子覆盖率）、
  `version_scores`（版本的成绩）。
  `tests/web/test_no_heavy_reads.py` 会查；例外只有一只证券的明细（`/api/data/window`、`/api/data/securities/…`）。
- 一个页面一个模块（`overview.py`、`grades.py`…），每个有 `build(connect, settings, p)`，在 `__init__.py` 的 `MODULES` 登记。
- 别的模块（评级查询、版本和成绩、数据复核、实验登记）接口文件直接 import。`providers.py` 的 `Providers` 只放测试和本地开发要换掉的几样（数据目录、"现在"、运行目录、算法目录）。
  要的东西还没有（比如数据目录还没有建）抛 `Unavailable`（503）。
- 谁能调（`quantlab/api/identity.py`，2026-11-25）：主令牌 `QCLAB_API_TOKEN`（机器和应急），或者 Neon Auth 的 JWT
  （和 sweetvaluelab 共用的账号，谷歌登录）而且是实验室成员（`lab_members`，第一次填邀请码加入）。
  **会改数据的接口加 `dependencies=[Depends(require_admin)]`**，记"谁改的"用 `data.by(request)`（登录的人记邮箱）。
  本机没配主令牌也没配 Neon Auth 时不校验。
  前端：`lib/auth.ts`（问 Neon 要 JWT；谷歌登录回来先拿地址栏上的 `neon_auth_session_verifier` 换会话）、`pages/Login.tsx`
  （谷歌登录 → 填邀请码；主令牌入口收在下面）。`api/client.ts` 存着主令牌就带主令牌，否则带 JWT。
- 接口只把已有函数的结果变成 JSON。算法、口径不在接口或前端里再写一遍：缺数就到对应的模块里加（带测试）。

## 改了接口的返回值

接口的结构由一份样例同时管前后端（`tests/web/shapes/`）：

```bash
UPDATE_SHAPES=1 uv run pytest tests/web/test_shapes.py   # 重写样例
pnpm --dir web typecheck                                           # 看 web/src/api/types.ts 要不要跟着改
```

## 跑起来、查一遍

```bash
./scripts/dev.sh            # API 8010 + 前端 5173（页面 http://localhost:5173/console/），改了代码自动刷新
pnpm --dir web test         # vitest，含 design-system.test.ts
pnpm --dir web build        # tsc + 构建，产物写到 quantlab/api/internal/static/
pnpm --dir web build:cf     # 给 Cloudflare 的构建（dist/console/）；线上的页面在一个 Worker 上，见 .claude/rules/deploy.md
```

页面做完在浏览器里走一遍主要操作并截图，截图附在 PR 里。
