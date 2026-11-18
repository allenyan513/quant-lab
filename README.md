# quant-lab：美股量化选股的研究和框架

这个仓库有两部分：

- **研究**（[`research/`](research/)）：P0–P12 和 P14–P15，从 Kaggle 年度数据到 FMP 月度数据、再到盈余公告漂移、分析师评级、新闻稿语气、期权隐含波动率、散户的条件筛选，每一步的代码、输出和结论。起源于 NSCC 机器学习课（2026-10-21）上的一个小 demo，2026-10-23 从 NSCC 仓库独立出来（git 历史原样保留），2026-10-25 改名 quant-lab。
- **框架 `qf`**：把研究里学到的规则做成可复用的代码——时点正确的数据层、回测、因子研究工具、影子账本和 IBKR 模拟盘。设计见 [#83](https://github.com/allenyan513/quant-lab/issues/83)。

## 目录

```
qf/              框架：数据层（data/）、策略（strategy/）、模拟器（sim/）、分析（analytics/）、研究工具（research/）
strategies/      策略文件，每个文件一个策略
tests/           框架的测试
research/        研究记录 P00–P12，以及博客图表脚本
registry/        实验登记：每次回测和因子研究自动记一笔（进 git，见 registry/README.md）
data/  runs/     数据和回测结果（不进 git）
```

## 环境

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements.txt
uv pip install --python .venv/bin/python -e .        # 把 qf 装进同一个环境
```

- 数据放在 `data/`，密钥放在 `.env`，两者都不进 git。
  - `.env` 需要 `FMP_API_KEY`（阶段二起）和 `SEC_USER_AGENT="名字 邮箱"`（P12）。
  - `NEON_URL` 只有 P6 的一个验证步骤需要。
  - `R2_ACCOUNT_ID`、`R2_ACCESS_KEY_ID`、`R2_SECRET_ACCESS_KEY`（可选 `R2_BUCKET`，默认 `quant-lab`）：`qf data backup` 把 `data/qf/` 备份到 Cloudflare R2。
  - P12.2 需要 Loughran-McDonald 词典：从 [SRAF](https://sraf.nd.edu/loughranmcdonald-master-dictionary/) 下载 `Loughran-McDonald_MasterDictionary_1993-2025.csv`，存成 `data/reference/lm/LM_MasterDictionary_1993-2025.csv`（9.1 MB；学术用途免费，商用需授权）。

## 用框架

```bash
.venv/bin/python -m qf data import                                   # 从 P6 / P10 的结果建 data/qf/（约 20 秒）
.venv/bin/python -m qf backtest sue_large_caps --start 2023-01-01 --end 2026-08-31   # 结果在 runs/<id>/report.md 和 report.html
.venv/bin/python -m qf backtest sue_large_caps --start 2023-01-01 --end 2026-08-31 --costs none --engine fast --label "毛收益"   # 可选：不扣成本、numpy 引擎、登记备注；网页的"发起回测"是同一条命令
.venv/bin/python -m qf study sue --start 2021-01-01 --end 2026-08-31 --universe p6   # 一个因子的 IC、逐年、五分组、衰减（因子列表在 qf/research/factors.py；网页的"因子研究"是同一条命令）
.venv/bin/python -m pytest                                           # 测试
```

交易分三级，一个策略按顺序往上走：**影子账本**（只在本地记账，不碰券商）→ **IBKR 模拟盘**（订单真的发到 IBKR 的模拟账户）→ **IBKR 实盘**（还没开通，见 #35）。

影子账本（每个月底收盘后；账本在 `ledger/<策略>/`，进 git，提交时间就是"事先写下"的证据）：

```bash
.venv/bin/python -m qf data update --rate 250       # 每个交易日 18:00 ET 以后：先打快照，在副本上 FMP 增量更新（价格、财报公告、季报 / 年报；赶上月末再做市值和 18 个因子），检查完整个换进来。一次约半小时（默认每分钟 120 次；晚上可以用 250，10/27 定）
.venv/bin/python -m qf data check-caps             # 看一眼月末更新时提示的可疑大市值，判定写进 qf/data/cap_reviews.csv
.venv/bin/python -m qf data check-prices           # 看一眼更新时提示的价格跳变（一天大涨大跌、第二天又回来），判定写进 qf/data/price_reviews.csv
.venv/bin/python -m qf data backup                  # 更新成功后：快照并上传到 R2
.venv/bin/python -m qf shadow run sue_large_caps    # 写下决定和订单清单
.venv/bin/python -m qf shadow mark sue_large_caps   # 下一个交易日之后：按收盘价成交、记账
.venv/bin/python -m qf shadow status sue_large_caps # 和回测、基准对比
.venv/bin/python -m qf shadow check sue_large_caps  # 最近一期的决定和同一天的回测逐家对账（网页的"影子账本"页也显示）
```

IBKR 模拟盘（`qf/live/daily.py`；第一个策略 `strategies/reversal_daily.py`）：每个交易日收盘后做决定，下一个交易日收盘前批准，订单发到 IB Gateway（`127.0.0.1:4002`，只接受 `DU` 开头的模拟盘账户）。账本在 `data/ib/<策略>/`，不进 git：每天都变，IBKR 自己记着每一笔订单。

```bash
.venv/bin/python -m qf ibkr-paper run reversal_daily      # 18:00 ET 以后：同步成交 → 从 FMP 补上数据仓库之后的收盘价（几分钟）→ 记账 → 出明天的订单
.venv/bin/python -m qf ibkr-paper submit reversal_daily   # 成交日 15:45 ET 之前：全部检查通过才发 MOC 单（网页"IBKR 模拟盘"页的按钮是同一个函数）
.venv/bin/python -m qf ibkr-paper sync reversal_daily     # 收盘以后：成交和订单状态（run 也会先做）
.venv/bin/python -m qf ibkr-paper status reversal_daily
```

旧命令 `qf paper …`、`qf daily …` 和旧网址 `/paper`、`/daily` 还能用，指向新的。

Gateway 设置：API → Settings 里**不要勾 Read-Only API**（勾着的时候连接会卡住，也下不了单）。策略只动自己的那一份钱（默认 $10 万），账户里别的持仓不碰。

备份（`qf/data/backup.py`）：`data/qf/` 不进 git，靠两层备份。

- **本地快照** `data/qf_backup/<最后交易日>_<数据版本>/`：APFS 克隆，瞬间完成，update 改写文件之前不占空间；保留最新 6 份。`update` 跑到一半断了，就把 `data/qf` 挪开，用 `cp -cRp` 把快照拷回来。
- **R2** `r2://quant-lab/qf/<同名>/`：逐个文件上传，带 sha256 校验，最后写 `backup.json` 表示这份完整。旧快照不由代码删，在 R2 的 bucket 上设生命周期规则。

```bash
.venv/bin/python -m qf data backups                 # 本地和 R2 上有哪些快照
.venv/bin/python -m qf data restore <名字>          # 下载到 data/qf_restore/<名字>/，校验 sha256 和数据版本；不会覆盖 data/qf/
```

```python
from qf.research.ic import study          # 因子研究：IC、逐年、五分组、衰减

def sue(ctx, sids):
    return ctx.latest("earnings", sids, ["sue"], max_age_days=120)["sue"]

study(sue, "2021-01-01", "2026-08-31").table()
```

## 网页（本地）

在本机看数据、回测、研究和交易（设计见 [#84](https://github.com/allenyan513/quant-lab/issues/84)，进度见 [#47](https://github.com/allenyan513/quant-lab/issues/47)）：

```bash
pnpm web      # 平时用：打开 http://127.0.0.1:8000（= .venv/bin/python -m qf web）
pnpm dev      # 改代码时：打开 http://127.0.0.1:5173（= .venv/bin/python -m qf web --dev）
```

- **`pnpm web`**：api 和构建好的页面，一个进程、一个地址。页面是 `web/src/` 编译出的 `web/dist/`（不进 git），`web/src/` 或前端配置比它新的时候（拉了代码、改了页面），会先自动构建一次，几秒钟；第一次还会先 `pnpm install`。`--no-build` 跳过这一步，直接用现有的 `web/dist/`。
- **`pnpm dev`**：同时起两个进程——api（8000，改了 `qf/` 自动重启）和前端开发服务器（5173，改了页面立刻刷新，`/api` 转给 api）。Ctrl-C 一次两个都关。
- 在根目录跑；`pnpm web --port 8010` 这样可以换端口（`pnpm dev` 换的是 api 的端口，页面还在 5173）。

研究阶段的代码见 [research/README.md](research/README.md)。
