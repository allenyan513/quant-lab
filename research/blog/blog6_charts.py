import sys, io, contextlib, warnings, os
from pathlib import Path
B = str(Path(__file__).resolve().parent.parent)
sys.path.insert(0, B + "/p08-single-factor"); sys.path.insert(0, B + "/p06-data")
warnings.filterwarnings("ignore")
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, numpy as np, pandas as pd
import single_factor as sf
OUT = "/Users/allen/Github/ligangyan-com-2026/src/content/blog/_images/quant-stock-selection-notes-6/"
os.makedirs(OUT, exist_ok=True)
BLUE, ORANGE, AQUA, GREY = "#2a78d6", "#eb6834", "#1baf7a", "#b8b6b0"
LIGHT = "#86b6ef"
INK, INK2, SURF = "#0b0b0b", "#52514e", "#fcfcfb"
plt.rcParams.update({"font.family": ["Arial Unicode MS", "PingFang SC", "sans-serif"], "axes.edgecolor": INK2,
    "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
    "figure.facecolor": SURF, "axes.facecolor": SURF, "axes.spines.top": False, "axes.spines.right": False})
CN = {"return_on_capital": "投入资本回报率", "roa": "ROA", "gross_profitability": "毛利率", "fcf_margin": "自由现金流率",
      "profitable": "是否盈利", "earnings_yield": "盈利收益率", "book_to_market": "账面市值比", "sales_to_price": "市销率",
      "dividend_yield": "股息率", "share_issuance": "少增发", "asset_growth": "低资产增长", "altman_z": "Altman Z",
      "leverage": "低杠杆", "size": "小市值", "momentum_12_1": "动量", "reversal_1m": "短期反转",
      "volatility_12m": "低波动", "max_day_1m": "低单日最大涨幅"}

with contextlib.redirect_stdout(io.StringIO()):
    e = sf.load()
    neutral = sf.monthly_ic(e, neutral=True)
    q = sf.fifths(e); q = q[sf.even_factors(q)]
    r = sf.fifth_returns(e, q)
    cost = sf.costs(e, q, r)
    full = sf.full_panel()
    decay = sf.old_signals(e, full)
    hz = sf.horizons(e, full)

# 1 - Phase 1 vs Phase 2 (1 month and 12 months)
f = sf.PHASE1.index.tolist()
d = pd.DataFrame({"p1": sf.PHASE1["P1 neutral"], "m1": neutral.mean()[f], "m12": hz.loc[f, "12m IC"]})
d = d.sort_values("m1")
y = np.arange(len(d)); h = 0.27
fig, ax = plt.subplots(figsize=(9, 6.6))
ax.barh(y + h, d["p1"], height=h, color=GREY, label="阶段一：预测下一年（Kaggle，2014–2018）", edgecolor=SURF, lw=0.8)
ax.barh(y, d["m1"], height=h, color=LIGHT, label="阶段二：预测下个月（2021–2026）", edgecolor=SURF, lw=0.8)
ax.barh(y - h, d["m12"], height=h, color=BLUE, label="阶段二：预测未来 12 个月", edgecolor=SURF, lw=0.8)
ax.axvline(0, color=INK2, lw=0.8)
ax.set_yticks(y, [CN[n] for n in d.index])
ax.set_xlabel("行业内 Rank IC（理论方向，越大越好）")
ax.set_title("阶段一的排序在新数据上基本成立；同样预测 12 个月，信号更强", loc="left", fontsize=11.5)
ax.legend(frameon=False, fontsize=8.5, loc="lower right")
fig.tight_layout(); fig.savefig(OUT + "phase1-vs-phase2.png", dpi=150); plt.close(fig)

# 2 - a cliff, not a staircase; mean vs median
fig, (a1, a2) = plt.subplots(1, 2, figsize=(9.5, 4.2))
x = np.arange(1, 6)
for name, col, off in (("roa", BLUE, -0.2), ("volatility_12m", ORANGE, 0.2)):
    by = r[name]
    ex = by[[1, 2, 3, 4, 5]].sub(by["all"], axis=0).mean() * 100
    a1.bar(x + off, ex.to_numpy(), width=0.38, color=col, label=CN[name], edgecolor=SURF, lw=0.8)
a1.axhline(0, color=INK2, lw=0.8)
a1.set_xticks(x, ["Q1\n(最差)", "Q2", "Q3", "Q4", "Q5\n(最好)"])
a1.set_ylabel("每月收益 − 全部股票平均（%）")
a1.set_title("不是阶梯，是悬崖", loc="left", fontsize=11)
a1.legend(frameon=False, fontsize=9, loc="lower right")
g = pd.DataFrame({"m": e["month"], "q": q["book_to_market"], "r": e["ret_next"]}).dropna()
mean = g.groupby(["m", "q"])["r"].mean().unstack().mean() * 100
med = g.groupby(["m", "q"])["r"].median().unstack().mean() * 100
a2.plot(x, mean.to_numpy(), color=BLUE, lw=2, marker="o", ms=7, label="均值")
a2.plot(x, med.to_numpy(), color=ORANGE, lw=2, marker="o", ms=7, label="中位数")
a2.axhline(0, color=INK2, lw=0.8)
a2.set_xticks(x, ["Q1\n(最贵)", "Q2", "Q3", "Q4", "Q5\n(最便宜)"])
a2.set_ylabel("每月收益（%）")
a2.set_title("账面市值比：均值是阶梯，中位数是平的", loc="left", fontsize=11)
a2.legend(frameon=False, fontsize=9, loc="upper left")
fig.tight_layout(); fig.savefig(OUT + "cliff-and-median.png", dpi=150); plt.close(fig)

# 3 - gross vs net
pick = ["roa", "volatility_12m", "return_on_capital", "share_issuance", "momentum_12_1", "max_day_1m", "reversal_1m"]
c = cost.loc[pick][::-1]
y = np.arange(len(c))
fig, ax = plt.subplots(figsize=(9, 4.6))
ax.barh(y + 0.19, c["Q5-Q1"] * 100, height=0.36, color=GREY, label="扣成本前", edgecolor=SURF, lw=0.8)
ax.barh(y - 0.19, c["net"] * 100, height=0.36, color=[BLUE if v > 0 else ORANGE for v in c["net"]],
        label="扣交易成本和借券费后", edgecolor=SURF, lw=0.8)
for yi, (n, row) in zip(y, c.iterrows()):
    turn = (row["Q5 turnover"] + row["Q1 turnover"]) / 2
    ax.text(2.45, yi, f"每月换手 {turn:.0%}", va="center", fontsize=8.5, color=INK2)
ax.axvline(0, color=INK2, lw=0.8)
ax.set_yticks(y, [CN[n] for n in c.index]); ax.set_xlim(-2.4, 3.2)
ax.set_xlabel("多空组合（Q5 − Q1）每月收益，%（2021-02 至 2026-08）")
ax.set_title("换手慢的基本面因子撑过了成本，快信号被吃光", loc="left", fontsize=11.5)
from matplotlib.patches import Patch
ax.legend(handles=[Patch(color=GREY, label="扣成本前"), Patch(color=BLUE, label="扣交易成本和借券费后"),
                   Patch(color=ORANGE, label="扣成本后为负")], frameon=False, fontsize=8.5, loc="upper left")
fig.tight_layout(); fig.savefig(OUT + "gross-vs-net.png", dpi=150); plt.close(fig)

# 4 - decay
lags = sf.LAGS
fig, ax = plt.subplots(figsize=(9, 4.2))
for n, col in (("volatility_12m", ORANGE), ("roa", BLUE), ("max_day_1m", AQUA), ("momentum_12_1", "#6250d6")):
    vals = [decay.loc[n, f"{k}m old"] for k in lags]
    ax.plot(lags, vals, color=col, lw=2, marker="o", ms=6)
    nudge = {"volatility_12m": 0.003, "roa": -0.003}.get(n, 0)
    ax.text(12.3, vals[-1] + nudge, CN[n], va="center", fontsize=9, color=INK2)
ax.set_xticks(lags, ["现在", "1 个月前", "3 个月前", "6 个月前", "12 个月前"])
ax.set_xlim(-0.5, 15); ax.set_ylim(0, 0.13)
ax.set_ylabel("预测下个月收益的 IC")
ax.set_xlabel("用多久以前的因子值")
ax.set_title("信号变旧得很慢：半年前的财报信号还保留约 90%", loc="left", fontsize=11.5)
fig.tight_layout(); fig.savefig(OUT + "signal-decay.png", dpi=150); plt.close(fig)
print("ok")
