# 交接：sweetvaluelab 的评级交给 quant-trading

2026-11-26，Allen 定的。讨论在 quant-trading 的 issue：https://github.com/allenyan513/quant-trading/issues/1130 ，
这份文件和那个 issue 内容一样（这里多一节"quant-lab 自己交接完要删的"）；
交接做完，这份文件连同整个 `quantlab/sweetvaluelab/` 一起删掉。

## 一句话

quant-lab 以后是通用的量化平台，**不做业务**：每个上线的策略每天出一份结果文件，谁要用谁读。
分 S/A/B/C/D 五档、发布、"发布出去不再变"、给网站的接口——这些是网站的业务，归 quant-trading。
quant-lab 这边相关的代码都在 `quantlab/sweetvaluelab/`，交接前照常运行，网站现在什么都不用动。

## quant-lab 给什么

每个交易日，每个上线的策略一份结果，在线上服务的只读数据入口：

```text
GET https://api-quant-lab-703253475033.us-east1.run.app/files/results/<策略ID>/index.json
GET https://api-quant-lab-703253475033.us-east1.run.app/files/results/<策略ID>/<日期>.json
Authorization: Bearer <QCLAB_READ_TOKEN>      # 只读令牌：只能读 /files，比现在用的主令牌安全
```

| 网站的评级 | quant-lab 的策略 ID | 当前版本 |
|---|---|---|
| Long-term grade（`product = 'long'`，现在读 `/v1`） | `long_12m` | `v5` |
| Short-term grade（`product = 'short'`，现在读 `/v1/short`） | `short_7d` | `short_v1` |

- **什么时候有**：每日流水线（美东工作日 17:00 起每 30 分钟一次）在因子表之后、评级发布之前写。
  也就是说，`/v1` 上能读到某一天的评级时，同一天的结果文件已经在了。
- **写了不改**：一天一份，写了就不再变。`index.json` 每天更新：`{"strategy", "latest", "version", "days": [...]}`。
  看 `latest` 就知道有没有新的一天。
- **格式（format 1）**，代码是 `quantlab/outputs.py`：

```json
{"format": 1, "strategy": "long_12m", "version": "v5", "as_of": "2026-11-27", "data_through": "2026-11-26",
 "horizon": "12 个月", "generated_at": "2026-11-26T22:41:07Z", "code_version": "...", "data_version": "...",
 "params": {"version": "v5"},
 "insights": [
   {"symbol": "AAPL", "sid": 123, "direction": "up", "period_days": 365, "magnitude": 0.83,
    "confidence": null, "weight": null, "tag": null, "source_model": "v5"},
   {"symbol": "XYZ", "sid": 456, "direction": "flat", "period_days": 365, "magnitude": null,
    "confidence": null, "weight": null, "tag": "missing_data", "source_model": "v5"}
 ]}
```

  - 股票池（`us_top3000_adv1m`）里每只一条。`up` 是打上了分，`magnitude` 是分数：越大越看好，只比大小，没有别的含义；
    `flat` 是没打上分，`tag` 是原因（`not_found`、`missing_data`，个别是 `no_score`）。
  - `symbol` 是那一天的代码，写法和现在 `/v1` 里的 `ticker` 一样（`BRK.B` 这种；网站自己的 `toSiteTicker` 照用）。
  - 分数、名次是方法的一部分：和现在一样，网站只公开档位。

## 网站要做什么

只改"从哪读"。读到以后转成和现在一模一样的 schema 2 内容，交给现有的 `ingestGrades`：入库、判重、页面、KV 都不动。

1. **新的读法**（代替 `services/api/src/data/grades/qclab.ts` 的 `feed`、`grades`）：
   读 `index.json`，从上次读到的那天之后的每一天逐个读结果文件。游标从 `seq` 换成日期；`GRADE_FEEDS` 改成上面那张表的映射。
2. **结果 → schema 2**：把 quant-lab 的 `contracts/grades.py` 的 `assign` 和 `payload` 搬成 TypeScript，大约 40 行：

```ts
const CUT_TENTHS = [1, 3, 7, 9];                          // S 10 / A 20 / B 40 / C 20 / D 10
const GRADES = ["S", "A", "B", "C", "D"] as const;
const gradeIndex = (i: number, n: number) => CUT_TENTHS.filter((c) => 10 * i >= c * n).length;  // 全是整数，没有浮点的边界问题

function toPayload(r: ResultFile) {
  const up = r.insights.filter((x) => x.direction === "up" && x.magnitude !== null);
  // 分数从高到低；同分按代码字母序（和 quant-lab 一样，所以同样的分数永远是同样的名次）
  up.sort((a, b) => b.magnitude! - a.magnitude! || (a.symbol < b.symbol ? -1 : a.symbol > b.symbol ? 1 : 0));
  const n = up.length;
  const graded = new Map(up.map((x, i) => [x.symbol, {
    rank: i + 1, grade: GRADES[gradeIndex(i, n)],
    percentile: n === 1 ? 100 : roundHalfEven1((100 * (n - 1 - i)) / (n - 1)),   // 见下面的注意
  }]));
  const rows = r.insights.map((x) => x.symbol).sort().map((t) => graded.has(t)
    ? { ticker: t, ...graded.get(t)! }
    : { ticker: t, grade: null, rank: null, percentile: null, reason: reasonOf(t) });  // not_found / missing_data，别的都算 missing_data
  return {
    schema_version: 2, as_of: r.as_of, data_through: r.data_through, generated_at: r.generated_at,
    model_version: r.version, role: "primary",
    universe: { name: "us_top3000_adv1m", size: rows.length }, grade_cuts: [0.1, 0.3, 0.7, 0.9],
    counts: { ...countByGrade(rows), ungraded: rows.length - n }, grades: rows,
  };
}
```

   - **percentile 的舍入**：quant-lab 用的是 Python 的 `round(x, 1)`，按二进制的精确值舍入，正好在一半时取偶数。
     JS 的 `toFixed(1)` 在正好一半时取大的那个。只在 `n - 1` 碰巧能让值落在 `.x5` 上时才不同（比如 `n - 1 = 2000`），
     下面第 4 步的对账会把它抓出来。
   - quant-lab 有对应的测试：从结果文件分档，和现在 `/v1` 发布的逐只一样（名次、档位、原因）。
     见 `tests/sweetvaluelab/test_from_results.py`。
3. **健康检查**（`data/health/probes/grades.ts`）：现在的 `GET /v1/status` 换成看 `index.json` 的 `latest`。
   quant-lab 自己的流水线失败会在 GitHub Actions 报错。网站这边只要知道"那一天的结果文件有没有"。
4. **并行对账，再切换**：新读法先只算不存，每天把转出来的内容和 `/v1` 上同一天的比一遍（`payloadHash`，
   `generated_at` 除外）。连续 5 个交易日两边都一样，再切过去。
5. **令牌**：切过去以后网站只需要只读令牌 `QCLAB_READ_TOKEN`（找 Allen 要），不再用主令牌 `QCLAB_API_TOKEN`。
6. `services/api/scripts/gen-qclab-universe.ts` 现在从 `/v1` 拿股票池名单，可以改读结果文件里的 `symbol`。

### 可以不搬的

quant-lab 的 `quantlab/sweetvaluelab/` 里，下面这些是因为"quant-lab 往外发布"才有的。网站直接读结果文件以后用不着：

| quant-lab 的 | 做什么的 | 网站那边 |
|---|---|---|
| `v1.py`、`publish.py`、`store.py`、表 `grades_*`、`job_runs` 的发布列 | 发布、发布序号、`/v1` 接口 | 不要了：网站读文件、自己入库 |
| `job.py`、`daily.py` 的 `grade_day` | 每天算一遍评级 | 换成上面的 `toPayload` |
| `daily.py` 的 `validate` | 发布前检查：股票池 1,500–3,500、至少 60% 评上级、换档不超过 40%（短期 60%） | 想要就搬进 `ingestGrades` 的检查（建议搬） |
| `admin.py`、`cli.py`（`ql versions release`、`ql grades backfill`） | 换当前版本、补历史 | 版本跟着结果文件的 `version` 走，历史在 `history/`（见下面） |
| `scores.py`、表 `version_scores` | 版本的成绩：答案揭晓以后对一遍 Rank IC、各档收益 | 网站的"评级记录复盘"（#1078）要的话自己算；quant-lab 的平台会有通用的成绩 |
| `watchdog.py` | 当前版本到点没发布就告警 | 换成网站自己的健康检查（第 3 步） |
| `console/`、后台的评级、成绩页 | quant-lab 后台看评级 | 不要了：网站有自己的后台 |

**已经发布过的历史不用搬**：网站一直在拉 `/v1`，每一条都已经存在网站自己的库里（`data_stock_grade_*`）。

## 换版本时的历史（2026-11-26 定）

以前 quant-lab 换当前版本（比如 v5 → v6），会先把新版本过去一年的评级补发出去（`role = shadow`），网站个股页的走势是连着的。
现在同样的事放在结果文件里：

```text
GET /files/results/<策略ID>/history/<版本>/index.json     {"strategy", "version", "days": [...], "first", "last"}
GET /files/results/<策略ID>/history/<版本>/<日期>.json    格式和每天的结果一样，多一个 "history": true
```

- quant-lab 换版本的顺序：先补历史（`ql results history <ID> --version v6 --from … --to <切换日前一天>`），
  再改策略的版本。所以网站读到第一天 `version` 是 v6 的结果时，v6 的历史已经在了。
- **网站要做的**：读到某一天结果的 `version` 和前一天的不一样时，读这个版本的 `history/<版本>/index.json`，
  把里面每一天转成 schema 2（同一个 `toPayload`），用 `role: "shadow"` 交给 `ingestGrades`。和现在从 `/v1` 收到补发的 shadow 一样：
  存下来，不显示。历史还没有（404）就下次再读。
- 同一个版本、同一天，历史和每天的结果里的看法一样（quant-lab 有测试：`tests/engine/test_daily_results.py`）。
- 写了也不改；切换比预想的晚了几天，quant-lab 会把历史补到切换前一天（`index.json` 的 `last` 会变）。

## 还没定的

- **网站要不要继续用 `product = long/short` 这两个名字**：只是网站自己的事，quant-lab 不在乎，映射在上面那张表。

## 顺序

| 步骤 | 谁 | 线上变什么 |
|---|---|---|
| 1. quant-lab 每天写结果文件 | quant-lab（已合进 `dev`，等 Allen 发布到 `main`） | 桶里多了 `results/` |
| 2. 新读法 + 对账 5 个交易日 | quant-trading | 不变：还在用 `/v1` |
| 3. 切换到结果文件，换只读令牌 | quant-trading | 网站不再调 `/v1` |
| 4. 在 quant-trading#1130 里说一声"切完了" | quant-trading | — |
| 5. 删掉 `quantlab/sweetvaluelab/`、`/v1`、评级的表、接线点 | quant-lab | `/v1` 下线 |

第 4 步之前 quant-lab 不动 `/v1`，网站随时可以切回去。

## quant-lab 自己交接完要删的（第 5 步，留着备查）

- 整个 `quantlab/sweetvaluelab/` 和 `tests/sweetvaluelab/`。
- `tests/test_boundary.py` 的 `WIRING` 里列的 14 个接线点，每一处旁边写了它接的是什么。删完 `WIRING` 是空的。
- 后台：总览的评级卡片、`/s/<策略>/` 下的评级、成绩页（`web/src/pages/Grades*.tsx`、`Scores.tsx`、`StrategyLayout`）。
- 表：`grades_models`、`grades_role_assignments`、`grades_rows`、`version_scores`、`job_runs` 里评级的行（新的迁移文件）。
- `.github/workflows/daily.yml` 的 `product=grades,grades_short` 参数、`/tasks/watchdog`。
- 模型模块里的 `PRODUCT`、`SCHEMA` 字段；`quantlab/engine/registry.py` 的 `RESERVED`。
- `CLAUDE.md`、`.claude/rules/grades.md`、`deploy.md` 里讲 `/v1` 的部分。
