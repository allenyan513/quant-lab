---
paths:
  - "web/**"
  - "quantlab/api/internal/**"
  - "tests/m6_web/**"
---

# 后台界面：`web/`（Vite + React）和内部接口 `quantlab/api/internal/`

完整的设计在 `docs/milestones/M6-web.md`（接口清单 3.3 节、页面 4.3 节、换成 Terminal 10 节）。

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
- 界面文字全部中文，日期一律 `YYYY-MM-DD`。桌面优先，窄屏能看（表格横向滚动）。

## 内部接口

- 一个页面一个模块（`overview.py`、`grades.py`…），每个有 `build(connect, settings, p)`，在 `__init__.py` 的 `MODULES` 登记。
- 别的模块的函数都经过 `providers.py` 的 `Providers` 取，不在接口文件里直接 import。依赖的东西没有时抛 `Unavailable`（503）。
- 都要登录；写操作要请求头 `X-QuantLab: 1`。
- 接口只把已有函数的结果变成 JSON。算法、口径不在接口或前端里再写一遍：缺数就到对应的模块里加（带测试）。

## 改了接口的返回值

接口的结构由一份样例同时管前后端（`tests/m6_web/shapes/`）：

```bash
M6_UPDATE_SHAPES=1 uv run pytest tests/m6_web/test_m6_shapes.py   # 重写样例
pnpm --dir web typecheck                                           # 看 web/src/api/types.ts 要不要跟着改
```

## 跑起来、查一遍

```bash
./scripts/dev.sh            # API 8010 + 前端 5173（页面 http://localhost:5173/console/），改了代码自动刷新
pnpm --dir web test         # vitest，含 design-system.test.ts
pnpm --dir web build        # tsc + 构建，产物写到 quantlab/api/internal/static/
pnpm --dir web build:cf     # 给 Cloudflare 的构建（dist/console/）；线上的页面在一个 Worker 上，见 deploy/console.md
```

页面做完在浏览器里走一遍主要操作并截图，截图附在 PR 里。
