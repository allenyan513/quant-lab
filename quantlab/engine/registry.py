"""策略登记（2026-11-26，#235）：写策略先注册，后台左边列出所有人的策略。

    ql new <名字> "<显示名>" [--description "一句话"]     登记进库（strategy_registry），再生成 strategies/<名字>/
    ql new <名字> "<显示名>" --register-only              文件夹已经有了（比如 momentum_top20），只登记

登记放在库里，不放在代码里：策略的代码在各人的分支上、不一定合进 main，但注册完线上和本机的后台马上都看得到。
作者取 git 里配的名字和邮箱（git config user.name / user.email）。这个策略的每一次回测在 experiments 里
（kind = 'backtest'，name = 策略名），ql backtest 跑完自动登记。

和"评级产品"（quantlab/sweetvaluelab/products.py：给网站供数的长期评级、短期信号）不是一回事；后台里两边并列，
所以名字不能和它们重（RESERVED；评级交接给 sweetvaluelab 以后删掉）。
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
RESERVED = ("grades", "grades_short")      # 评级产品的名字（quantlab/sweetvaluelab/products.py；tests/test_boundary.py 核对）


def check_name(name: str) -> None:
    if not NAME.match(name or ""):
        raise QuantLabError(f"名字 {name!r} 不行：小写字母开头，只有小写字母、数字、下划线（比如 news_sentiment）")
    if name in RESERVED:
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


# —— 回测的净值曲线和引擎指纹（2026-11-26）——

MAX_POINTS = 1500
ENGINE_FILES = ("brokerage.py", "statistics.py")     # 成交规则、手续费、滑点、统计：改了它们，回测就和别人的不可比


def engine_fingerprint() -> str:
    """成交规则和统计这两个文件的指纹。回测记下它；线上的服务（跑的是 main）拿自己的比，对不上就是引擎改过。"""
    import hashlib
    h = hashlib.sha256()
    for name in ENGINE_FILES:
        h.update((Path(__file__).parent / name).read_bytes())
    return h.hexdigest()[:12]


def curve_of(run_dir: Path) -> dict | None:
    """运行目录里的净值图（charts/净值.json，statistics.py 画的）→ {"dates", "strategy", "benchmark"}，点多了均匀抽到 MAX_POINTS 个
    （最后一天总留着）。没下过单的回测没有这张图，返回 None。"""
    f = Path(run_dir) / "charts" / "净值.json"
    if not f.is_file():
        return None
    series = json.loads(f.read_text(encoding="utf-8")).get("series", {})
    mine = series.get("策略") or []
    if not mine:
        return None
    bench = dict((d, v) for d, v in series.get("基准") or [])
    keep = range(len(mine)) if len(mine) <= MAX_POINTS else sorted(
        {round(i * (len(mine) - 1) / (MAX_POINTS - 1)) for i in range(MAX_POINTS)})
    pts = [mine[i] for i in keep]
    return {"dates": [d for d, _ in pts], "strategy": [v for _, v in pts], "benchmark": [bench.get(d) for d, _ in pts]}


def save_curve(conn, run_id: str, curve: dict) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("insert into backtest_curves (run_id, curve) values (%s, %s) on conflict (run_id) do nothing",
                 (run_id, Jsonb(curve)))


def curves(conn, run_ids: list[str]) -> list[dict]:
    rows = conn.execute("select run_id, curve from backtest_curves where run_id = any(%s)", (list(run_ids),)).fetchall()
    return [{"run_id": r["run_id"], **r["curve"]} for r in rows]


# —— 生成策略文件夹 ——

def scaffold(name: str, title: str, description: str, owner: str, root: Path | None = None) -> Path:
    """生成 strategies/<名字>/：main.py（照 QC 的四步框架写好的骨架，能直接跑）、README.md、config.json。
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


class {cls}Alpha(AlphaModel):
    """1. 选股：每月第一个交易日收盘，挑动量（过去 12 个月、去掉最近 1 个月）最强的 top 只，看多；
    上个月挑了、这个月没挑的，看法改成"不动"（组合模型会把它卖掉）。

    改这里换成你的信号：因子库 algorithm.features、自己的数据 algorithm.mine（data/mine/ 里的表）、
    价格历史 algorithm.history。只看得到当时已经知道的数据，不用担心偷看未来。"""

    def __init__(self, top: int = 20):
        self.top = top
        self.month = None
        self.held: set = set()

    def update(self, algorithm, data):
        if algorithm.time.month == self.month:
            return []                                  # 一个月只出一次看法
        self.month = algorithm.time.month
        f = algorithm.features(names=["momentum_12_1"], grid="M")
        if f.empty:
            return []
        best = set(f["momentum_12_1"].dropna().nlargest(self.top).index)
        insights = [Insight.price(s, timedelta(days=40), InsightDirection.UP) for s in best]
        insights += [Insight.price(s, timedelta(days=40), InsightDirection.FLAT) for s in self.held - best]
        self.held = best
        return insights


class {cls}(QCAlgorithm):
    """{title}：{description}

    照 QuantConnect 的四步框架写（quantlab/engine/framework.py），每一步一个部件，换你想研究的那一块就行：
      1. 选股  {cls}Alpha（上面）                  出看法：看多哪些、多久有效
      2. 组合  EqualWeightingPortfolioConstructionModel   看法变成目标仓位：等权
      3. 风控  MaximumSecurityWeight、MaximumDrawdownPercentPerSecurity   单只不超过 max_weight、单只亏 25% 卖掉
      4. 执行  ImmediateExecutionModel              目标一次调到位（下单后第一个开盘按开盘价成交）
    框架每天收盘跑一遍。现成的部件还有：InsightWeighting / ConfidenceWeighting（按看法的 weight、confidence 分仓）、
    MaximumDrawdownPercentPortfolio（整体回撤清仓）、MaximumUnrealizedProfitPercentPerSecurity（止盈）……
    写自己的就继承 AlphaModel、PortfolioConstructionModel、RiskManagementModel、ExecutionModel。

    跑：uv run ql backtest <名字> --start 2015-01-01
    参数（config.json 里有默认值，命令行 --param top=30 改）：top 挑几只，max_weight 单只上限。
    """

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.add_equity("SPY")
        top = self.get_parameter("top", 20)
        max_weight = self.get_parameter("max_weight", 0.1)
        self.set_alpha({cls}Alpha(top))                                         # 1. 选股
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())  # 2. 组合
        self.add_risk_management(MaximumSecurityWeight(max_weight))              # 3. 风控
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.25))
        self.set_execution(ImmediateExecutionModel())                            # 4. 执行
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
