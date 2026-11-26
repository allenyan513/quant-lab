"""策略登记（2026-11-26，#235）：写策略先注册，后台左边列出所有人的策略。

    ql new <名字> "<显示名>" [--description "一句话"]     登记进库（strategy_registry），再生成 strategies/<名字>/
    ql new <名字> "<显示名>" --register-only              文件夹已经有了（比如 momentum_top20），只登记

登记放在库里，不放在代码里：策略的代码在各人的分支上、不一定合进 main，但注册完线上和本机的后台马上都看得到。
作者取 git 里配的名字和邮箱（git config user.name / user.email）。这个策略的每一次回测在 experiments 里
（kind = 'backtest'，name = 策略名），ql backtest 跑完自动登记。

和"评级产品"（quantlab/products/registry.py：长期评级、短期信号，给网站供数）不是一回事；名字不能和它们重。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from quantlab.contracts.errors import QuantLabError
from quantlab.core import settings as settings_mod

NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
STRATEGIES = settings_mod.REPO / "strategies"
COLUMNS = "name, title, description, owner, owner_email, created_at"


def check_name(name: str) -> None:
    from quantlab.products import registry as products
    if not NAME.match(name or ""):
        raise QuantLabError(f"名字 {name!r} 不行：小写字母开头，只有小写字母、数字、下划线（比如 news_sentiment）")
    if name in products.PRODUCTS:
        raise QuantLabError(f"{name} 是评级产品的名字，换一个")


def git_author(cwd: Path | None = None) -> tuple[str, str | None]:
    """git 里配的名字和邮箱。没配名字就报错，说清楚怎么配。"""
    def get(key):
        try:
            out = subprocess.run(["git", "config", key], cwd=cwd or settings_mod.REPO, capture_output=True, text=True,
                                 timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() or None
    name, email = get("user.name"), get("user.email")
    if not name:
        raise QuantLabError("git 里还没配名字：先 git config --global user.name \"你的名字\"（登记策略时记作者用）")
    return name, email


def register(conn, name: str, title: str, description: str, owner: str, owner_email: str | None) -> dict:
    """登记一个策略。名字已经被人登记了就报错（登记了就不改）。"""
    check_name(name)
    if not title.strip():
        raise QuantLabError("要一个显示名（后台里显示，中文可以）")
    got = conn.execute("select owner from strategy_registry where name = %s", (name,)).fetchone()
    if got:
        raise QuantLabError(f"{name} 已经被 {got['owner']} 登记了，换一个名字")
    return conn.execute(f"insert into strategy_registry (name, title, description, owner, owner_email) "
                        f"values (%s, %s, %s, %s, %s) returning {COLUMNS}",
                        (name, title.strip(), description.strip(), owner, owner_email)).fetchone()


def all_strategies(conn) -> list[dict]:
    """全部登记的策略，带回测次数和最近一次的时间。按登记时间排。"""
    return conn.execute(f"""
        select r.{COLUMNS.replace(', ', ', r.')}, coalesce(b.n, 0)::int as backtests, b.latest
        from strategy_registry r
        left join (select name, count(*) as n, max(started_at) as latest from experiments
                   where kind = 'backtest' group by name) b on b.name = r.name
        order by r.created_at, r.name""").fetchall()


def get(conn, name: str) -> dict | None:
    return conn.execute(f"select {COLUMNS} from strategy_registry where name = %s", (name,)).fetchone()


# —— 生成策略文件夹 ——

def scaffold(name: str, title: str, description: str, owner: str, root: Path | None = None) -> Path:
    """生成 strategies/<名字>/：main.py（照量化的四步写好的骨架，能直接跑）、README.md、config.json。
    root 默认 STRATEGIES（调用时再取，测试能换掉）。"""
    d = Path(root or STRATEGIES) / name
    if d.exists():
        raise QuantLabError(f"{d} 已经有了。只想登记已有的文件夹：加 --register-only")
    d.mkdir(parents=True)
    cls = "".join(p.capitalize() for p in name.split("_")) or "Strategy"
    (d / "main.py").write_text(MAIN.format(cls=cls, title=title, description=description or "（还没写）"), encoding="utf-8")
    (d / "README.md").write_text(README.format(name=name, title=title, owner=owner,
                                               description=description or "（一句话：这个策略想赚什么钱）"),
                                 encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"description": title, "parameters": {"top": "20", "max_weight": "0.1"}},
                                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


MAIN = '''# region imports
from AlgorithmImports import *

# endregion


class {cls}(QCAlgorithm):
    """{title}：{description}

    量化交易的四步，每一步一个方法，改你想研究的那一步就行（rebalance 按顺序调它们）：
      1. 选股 select     挑哪些股票、各自的信号多强
      2. 组合 allocate   信号变成每只占总资产多少
      3. 风控 risk       限制：单只上限、总仓位……
      4. 执行 execute    下单（成交规则：quantlab/engine/brokerage.py，下单后第一个开盘按开盘价成交）

    现在的默认实现是"每月动量最强的 20 只、等权、单只不超过 10%"，能直接跑：
      uv run ql backtest <名字> --start 2015-01-01
    参数（config.json 里有默认值，命令行 --param top=30 改）：top 挑几只，max_weight 单只上限。
    """

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.top = self.get_parameter("top", 20)
        self.max_weight = self.get_parameter("max_weight", 0.1)
        spy = self.add_equity("SPY").symbol
        # 每月第一个交易日开盘前调仓；单子当天开盘成交
        self.schedule.on(self.date_rules.month_start(spy), self.time_rules.at(9, 0), self.rebalance)

    def rebalance(self):
        signals = self.select()
        if signals.empty:
            self.log("没有信号，这次不调仓")
            return
        weights = self.allocate(signals)
        weights = self.risk(weights)
        self.execute(weights)

    # —— 1. 选股 ——
    def select(self) -> pd.Series:
        """返回 Symbol → 信号（越大越想买）。可以用因子库（self.features）、自己的数据（self.mine，data/mine/ 里的表）、
        价格历史（self.history）。只看得到当时已经知道的数据，不用担心偷看未来。"""
        f = self.features(names=["momentum_12_1"], grid="M")
        if f.empty:
            return pd.Series(dtype=float)
        return f["momentum_12_1"].dropna().nlargest(self.top)

    # —— 2. 组合 ——
    def allocate(self, signals: pd.Series) -> pd.Series:
        """返回 Symbol → 占总资产的比例。默认等权。"""
        return pd.Series(1 / len(signals), index=signals.index)

    # —— 3. 风控 ——
    def risk(self, weights: pd.Series) -> pd.Series:
        """改目标仓位：默认单只不超过 max_weight。"""
        return weights.clip(upper=self.max_weight)

    # —— 4. 执行 ——
    def execute(self, weights: pd.Series) -> None:
        """目标仓位变成订单：默认一次调到位，不在目标里的卖掉。"""
        targets = [PortfolioTarget(symbol, float(w)) for symbol, w in weights.items()]
        self.set_holdings(targets, liquidate_existing_holdings=True)
'''

README = '''# {title}（`{name}`）

作者：{owner}

**结论**：（放最上面：成了没有，再给两三个关键数字——年化、夏普、最大回撤、对 SPY 的超额。没成也写。）

## 想赚什么钱

{description}

## 怎么做

（四步各做了什么：选股用了什么信号和数据，组合怎么分仓，风控怎么限制，执行怎么下单。用了自己的数据就写清楚
`data/mine/` 里哪张表、从哪来、`known_date` 怎么定的。）

## 结果

```bash
uv run ql backtest {name} --start 2015-01-01
```

（每次回测自动登记，后台这个策略的页面能看到。这里写你的解读：哪段赚、哪段亏、为什么。）
'''
