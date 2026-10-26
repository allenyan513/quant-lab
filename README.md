# quant-lab：美股量化选股的研究和框架

这个仓库有两部分：

- **研究**（[`research/`](research/)）：P0–P12 和 P14，从 Kaggle 年度数据到 FMP 月度数据、再到盈余公告漂移、分析师评级、新闻稿语气、期权隐含波动率，每一步的代码、输出和结论。起源于 NSCC 机器学习课（2026-10-21）上的一个小 demo，2026-10-23 从 NSCC 仓库独立出来（git 历史原样保留），2026-10-25 改名 quant-lab。
- **框架 `qf`**：把研究里学到的规则做成可复用的代码——时点正确的数据层、回测、因子研究工具、模拟盘。设计见 [docs/framework-design.md](docs/framework-design.md)。

## 目录

```
qf/              框架：数据层（data/）、策略（strategy/）、模拟器（sim/）、分析（analytics/）、研究工具（research/）
strategies/      策略文件，每个文件一个策略
tests/           框架的测试
docs/            框架设计、研究笔记（P0–P12、P14 的结论）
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
  - P12.2 需要 Loughran-McDonald 词典：从 [SRAF](https://sraf.nd.edu/loughranmcdonald-master-dictionary/) 下载 `Loughran-McDonald_MasterDictionary_1993-2025.csv`，存成 `data/reference/lm/LM_MasterDictionary_1993-2025.csv`（9.1 MB；学术用途免费，商用需授权）。

## 用框架

```bash
.venv/bin/python -m qf data import                                   # 从 P6 / P10 的结果建 data/qf/（约 20 秒）
.venv/bin/python -m qf backtest sue_large_caps --start 2023-01-01 --end 2026-08-31   # 结果在 runs/<id>/report.md 和 report.html
.venv/bin/python -m pytest                                           # 测试
```

模拟盘（每个月底收盘后；账本在 `ledger/<策略>/`，进 git，提交时间就是"事先写下"的证据）：

```bash
.venv/bin/python -m qf data update                  # FMP 增量更新：价格、市值、财报公告、季报 / 年报和 18 个因子，约 2 小时（额度和业务共用，默认每分钟 120 次）
.venv/bin/python -m qf data check-caps             # 看一眼更新时提示的可疑大市值，判定写进 qf/data/cap_reviews.csv
.venv/bin/python -m qf paper run sue_large_caps     # 写下决定和订单清单
.venv/bin/python -m qf paper mark sue_large_caps    # 下一个交易日之后：按收盘价成交、记账
.venv/bin/python -m qf paper status sue_large_caps  # 和回测、基准对比
```

```python
from qf.research.ic import study          # 因子研究：IC、逐年、五分组、衰减

def sue(ctx, sids):
    return ctx.latest("earnings", sids, ["sue"], max_age_days=120)["sue"]

study(sue, "2021-01-01", "2026-08-31").table()
```

研究阶段的代码见 [research/README.md](research/README.md)。
