# quant-lab

自己的量化研究平台：只用 FMP 数据，策略照 QuantConnect 的写法写，给 sweetvaluelab.com 供数（长期评级和短期交易信号）。

- 从哪看起：[CLAUDE.md](CLAUDE.md)（规则、目录、怎么跑）和 `.claude/rules/`（按目录的细则）。
- 仓库以代码为主，不另外维护设计文档。项目早期的设计文档存档在关闭的 issue 里，标签"文档存档"。
- 研究：[research/README.md](research/README.md)。

## 队员入门（第一次来先看这里）

这个仓库也是一门机器学习课的团队项目。你能做两件事：

1. **写交易策略**：用自己的想法、研究、新数据，在量化交易的四步（选股、组合、风控、执行）里做自己的东西。
2. **一起维护核心引擎**：回测引擎是照 QuantConnect 的写法从零写的（`quantlab/engine/`），觉得哪里有问题、缺什么，就提代码。

### 第一次（半小时）

先装好 [uv](https://docs.astral.sh/uv/)、git、Node 22 和 pnpm（本机后台要），再：

```bash
git clone git@github.com:allenyan513/quant-lab.git && cd quant-lab
uv sync                                     # 装依赖
uv run ql data pull                         # 把线上的数据拉到本机 data/（约 4 GB，几分钟）
uv run ql backtest momentum_top20 --start 2015-01-01    # 跑示例策略，一两分钟，最后打印年化、夏普、最大回撤
./scripts/dev.sh                            # 本机后台：http://localhost:5173/console/
```

线上后台在 https://lab.sweetvaluelab.com ：用谷歌账号登录，第一次要填邀请码（找 Allen 要）。

什么都不用配：仓库里的 `.env.dev` 已经写好了数据入口和数据库账号。数据是只读的，数据库账号只能读、只能写研究和回测的结果，
所以本机怎么折腾都碰不到线上的数据和网站。

### 写一个策略：先注册

```bash
uv run ql new news_sentiment "新闻情绪选股" --description "盘后新闻情绪最正面的 30 只"
uv run ql backtest news_sentiment --start 2015-01-01
```

`ql new` 做两件事：在共用的数据库里登记（作者取 `git config user.name`），线上和本机后台的左边马上多出这个策略，所有人都看得到；
在本机生成 `strategies/news_sentiment/`：`main.py` 照 QuantConnect 的四步框架（选股、组合、风控、执行，`quantlab/engine/framework.py`）写好了骨架，能直接跑；
每一步是一个部件，有几个现成的可以换，也可以自己写，改你想研究的那一步就行。完整的例子：`strategies/momentum_framework/`。
每次 `ql backtest` 跑完自动登记、传上净值曲线：策略页能看到每一次的年化、夏普、最大回撤，勾几次叠在一张图上比。
引擎的成交规则或统计（`quantlab/engine/brokerage.py`、`statistics.py`）改过的回测会标"引擎改过"，有没提交的改动的标出来：不拦你，只是让大家知道它和别人的不可比。

### 你自己的数据：`data/mine/`

`data/` 下别的东西是从线上下载的，程序管，不要动；**`data/mine/` 是你自己的地盘**（新闻、社交媒体、别的 API 拉下来的东西，
自己做的表、自己的因子），程序永远不碰它，也不进 git。

```python
import pandas as pd
from quantlab.core import settings
from quantlab.data import mine

df = pd.DataFrame({"sid": [...], "date": [...], "known_date": [...], "score": [...]})   # 约定见 quantlab/data/mine.py
mine.save("news_sentiment", df, settings.load().data_root)
```

`known_date` 是"这一行哪天才知道"，写对了回测就不会偷看未来。读：策略里 `self.mine("news_sentiment")`，
研究里 `DataPortal(store).mine("news_sentiment")`，都只给当时已经知道的行。`uv run ql data mine` 列出你有哪些表。

### 写代码、交代码

- 跟你的 Claude 说话就行，它会先读 [CLAUDE.md](CLAUDE.md)。
- 开分支（`feature/<主题>`），PR 提到 `dev`（`gh pr create --base dev`），**不要直接推 `dev` 和 `main`**。
- 策略放在 `strategies/<名字>/`；改 `quantlab/` 的核心（引擎、数据、评级）大的改动先开 issue 讨论。
- 写的东西都用中文；代码里的名字用英文。

