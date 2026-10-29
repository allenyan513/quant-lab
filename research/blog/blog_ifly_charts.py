"""Charts for the blog series 财报铁蝶研究笔记 (1)-(7) on ligangyan.com.

python research/blog/blog_ifly_charts.py

Every number here is an aggregate already printed by the QuantConnect runs and notebooks
(strategies/qc/earnings_iron_butterfly_v*.py headers, Square Brown Dog notebooks). QuantConnect's
terms keep dataset values in its cloud, so no per-trade price or quote appears in these charts.
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = "/Users/allen/Github/ligangyan-com-2026/src/content/blog/_images/"
BLUE, ORANGE, AQUA, YELLOW, GREY, LIGHT = "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#b8b6b0", "#86b6ef"
INK, INK2, SURF, GRID = "#0b0b0b", "#52514e", "#fcfcfb", "#e8e6e1"
plt.rcParams.update({"font.family": ["Arial Unicode MS", "PingFang SC", "sans-serif"], "axes.edgecolor": INK2,
    "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
    "figure.facecolor": SURF, "axes.facecolor": SURF, "axes.spines.top": False, "axes.spines.right": False})


def out(slug, name):
    d = ROOT + slug + "/"
    os.makedirs(d, exist_ok=True)
    return d + name


def save(fig, slug, name):
    fig.savefig(out(slug, name), dpi=170, bbox_inches="tight")
    plt.close(fig)


def grid(ax):
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)


# ---------- (1) what an iron butterfly is, and the first backtest
S1 = "earnings-iron-butterfly-notes-1"
K, W, C = 100, 8, 5.6        # illustration only: strike 100, wings 8 away, credit 5.6
s = np.linspace(84, 116, 400)
pnl = C - np.minimum(np.abs(s - K), W)
fig, ax = plt.subplots(figsize=(8.5, 3.6))
ax.axhline(0, color=INK2, lw=0.8)
ax.fill_between(s, pnl, 0, where=pnl >= 0, color=AQUA, alpha=0.25, lw=0)
ax.fill_between(s, pnl, 0, where=pnl < 0, color=ORANGE, alpha=0.25, lw=0)
ax.plot(s, pnl, color=INK, lw=2)
for x, t in ((K - W, "买入 put\n（翅膀）"), (K, "卖出 call + put\n（中间档 K）"), (K + W, "买入 call\n（翅膀）")):
    ax.axvline(x, color=GREY, lw=0.8, ls="--")
    ax.text(x, 6.6, t, ha="center", va="bottom", fontsize=9, color=INK2)
ax.text(K, C + 0.25, "最大盈利 = 收到的权利金", ha="center", fontsize=9.5, color=INK)
ax.text(K + W + 4, C - W - 0.9, "最大亏损 = 翅膀宽度 − 权利金", ha="center", fontsize=9.5, color=INK)
ax.text(K - C, -0.9, "盈亏平衡", ha="center", fontsize=9, color=INK2)
ax.text(K + C, -0.9, "盈亏平衡", ha="center", fontsize=9, color=INK2)
ax.set_ylim(-3.6, 8.6)
ax.set_xlabel("到期时的股价")
ax.set_ylabel("每股盈亏（美元）")
ax.set_title("铁蝶到期时的盈亏（示意：K = 100，翅膀宽 8，权利金 5.6）", loc="left", fontsize=11)
save(fig, S1, "payoff.png")

fig, ax = plt.subplots(figsize=(7.5, 3.2))
vals = [6.8, -155.7]
bars = ax.barh(["按中间价成交\n（假设）", "按 bid / ask 成交\n（回测实际）"], vals, color=[BLUE, ORANGE], height=0.55)
for b, v in zip(bars, vals):
    ax.text(v + (3 if v > 0 else -3), b.get_y() + b.get_height() / 2, f"{v:+.1f}k",
            va="center", ha="left" if v > 0 else "right", fontsize=10)
ax.axvline(0, color=INK2, lw=0.8)
ax.set_xlim(-185, 30)
ax.set_xlabel("72 笔合计盈亏（千美元，含佣金）")
ax.set_title("第一次回测（2026 年 7 月财报季）：同样 72 笔，只差成交价", loc="left", fontsize=11)
ax.spines["left"].set_visible(False)
save(fig, S1, "mid-vs-bidask.png")

# ---------- (2) v1-v5
S2 = "earnings-iron-butterfly-notes-2"
ver = ["v1\n7 月\n72 笔", "v2\n流动性过滤\n103 笔", "v3\n持有到期\n80 笔", "v4\n按历史挑票\n35 笔", "v5\n照表格\n239 笔"]
mid = [94, -254, -206, -409, -181]
ba = [-2162, -967, -619, -903, -1735]
x = np.arange(len(ver))
fig, ax = plt.subplots(figsize=(9, 3.8))
ax.bar(x - 0.2, mid, 0.38, color=BLUE, label="按中间价成交")
ax.bar(x + 0.2, ba, 0.38, color=ORANGE, label="按 bid / ask 成交")
for xi, a, b in zip(x, mid, ba):
    ax.text(xi - 0.2, a + (40 if a > 0 else -40), f"{a:+,}", ha="center", va="bottom" if a > 0 else "top", fontsize=8.5)
    ax.text(xi + 0.2, b - 40, f"{b:+,}", ha="center", va="top", fontsize=8.5)
ax.axhline(0, color=INK2, lw=0.8)
ax.set_xticks(x, ver, fontsize=9)
ax.set_ylim(-2600, 500)
ax.set_ylabel("每笔盈亏（美元，含佣金）")
ax.legend(frameon=False, loc="lower right", fontsize=9)
ax.set_title("五个版本：按中间价都在 0 附近，按 bid / ask 都亏", loc="left", fontsize=11)
grid(ax)
save(fig, S2, "versions.png")

fig, ax = plt.subplots(figsize=(8.5, 3.0))
cats = ["留在翅膀内，赚钱", "越过翅膀，接近亏满", "留在翅膀内，没赚"]
n = [123, 67, 49]
tot = [156.3, -159.9, -18.9]
bars = ax.barh(cats[::-1], tot[::-1], color=[GREY, ORANGE, AQUA], height=0.55)
for b, v, k in zip(bars, tot[::-1], n[::-1]):
    ax.text(v + (4 if v > 0 else -4), b.get_y() + b.get_height() / 2, f"{k} 笔  {v:+.1f}k",
            va="center", ha="left" if v > 0 else "right", fontsize=9.5)
ax.axvline(0, color=INK2, lw=0.8)
ax.set_xlim(-230, 230)
ax.set_xlabel("合计盈亏（千美元，按中间价，不含佣金）")
ax.set_title("v5 的 239 笔：一半小赚，四分之一多一次亏掉两笔的盈利", loc="left", fontsize=11)
ax.spines["left"].set_visible(False)
save(fig, S2, "v5-outcomes.png")

# ---------- (4) the dataset
S4 = "earnings-iron-butterfly-notes-4"
pct = ["10%", "25%", "中位数", "75%", "90%"]
r1 = [0.085, 0.214, 0.507, 1.010, 1.530]
r2 = [0.113, 0.292, 0.690, 1.308, 1.916]
x = np.arange(len(pct))
fig, ax = plt.subplots(figsize=(8.5, 3.6))
ax.bar(x - 0.2, r1, 0.38, color=GREY, label="实际涨跌 ÷ 整个跨式")
ax.bar(x + 0.2, r2, 0.38, color=BLUE, label="实际涨跌 ÷ 纯财报部分")
for xi, a, b in zip(x, r1, r2):
    ax.text(xi - 0.2, a + 0.03, f"{a:.2f}", ha="center", fontsize=8.5, color=INK2)
    ax.text(xi + 0.2, b + 0.03, f"{b:.2f}", ha="center", fontsize=8.5)
ax.axhline(1, color=ORANGE, lw=1, ls="--")
ax.text(4.55, 1.03, "= 期权的定价", color=ORANGE, fontsize=9, ha="right")
ax.set_xticks(x, pct)
ax.set_ylim(0, 2.2)
ax.legend(frameon=False, loc="upper left", fontsize=9)
ax.set_title("5,915 次财报：实际涨跌是期权所定价幅度的多少倍（分位数）", loc="left", fontsize=11)
grid(ax)
save(fig, S4, "ratio-dist.png")

fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.4), gridspec_kw={"wspace": 0.25})
q = ["1\n低", "2", "3", "4", "5\n高"]
for ax, vals, wins, title in (
        (a1, [-0.3, 8.6, 5.2, 5.0, 8.9], [49, 51, 53, 52, 55], "按建仓日 VIX 分五档"),
        (a2, [2.4, 1.4, 3.9, 6.8, 7.4], [53, 49, 52, 52, 55], "按「这次的定价 ÷ 过去 4 次实际涨跌」分五档")):
    b = ax.bar(range(5), vals, color=[GREY] * 4 + [BLUE], width=0.6)
    for i, (v, w) in enumerate(zip(vals, wins)):
        ax.text(i, v + (0.3 if v >= 0 else -0.3), f"{v:+.1f}%\n胜率 {w}%", ha="center",
                va="bottom" if v >= 0 else "top", fontsize=8.5)
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set_xticks(range(5), q)
    ax.set_ylim(-3, 13)
    ax.set_title(title, loc="left", fontsize=10.5)
    ax.spines["left"].set_visible(False); ax.set_yticks([])
fig.suptitle("铁蝶平均收益（占最大亏损，按中间价，反应日收盘平仓，不含成本）", x=0.125, ha="left", fontsize=11, y=1.03)
save(fig, S4, "quintiles.png")

# ---------- (5) machine learning
S5 = "earnings-iron-butterfly-notes-5"
qs = ["24Q1", "24Q2", "24Q3", "24Q4", "25Q1", "25Q2", "25Q3", "25Q4", "26Q1", "26Q2"]
ic = [0.081, 0.017, 0.189, 0.016, 0.189, 0.286, 0.216, 0.233, 0.202, 0.202]
fig, ax = plt.subplots(figsize=(8.5, 3.2))
ax.bar(range(10), ic, color=BLUE, width=0.6)
for i, v in enumerate(ic):
    ax.text(i, v + 0.006, f"{v:+.2f}", ha="center", fontsize=8.5)
ax.axhline(np.mean(ic), color=ORANGE, lw=1, ls="--")
ax.text(9.4, np.mean(ic) + 0.008, f"平均 {np.mean(ic):+.2f}", color=ORANGE, fontsize=9, ha="right")
ax.set_xticks(range(10), qs, fontsize=9)
ax.set_ylim(0, 0.33)
ax.set_title("每个季度只用之前的数据训练：预测和实际的秩相关（样本外）", loc="left", fontsize=11)
grid(ax)
save(fig, S5, "ic-by-quarter.png")

scen = ["中间价", "只扣佣金", "+ 半价差 1%", "+ 半价差 2%", "+ 半价差 5%\n（≈ bid/ask）"]
lines = [("全做", [284, 132, -237, -606, -1713], GREY), ("规则：VIX 前 40%", [386, 238, -129, -496, -1597], AQUA),
         ("LightGBM 前 30%", [1082, 894, 452, 9, -1318], LIGHT), ("LightGBM 前 20%", [1458, 1246, 769, 292, -1139], BLUE)]
fig, ax = plt.subplots(figsize=(9, 3.8))
for name, v, c in lines:
    ax.plot(range(5), v, color=c, lw=2, marker="o", ms=5)
    ax.text(4.12, v[-1], name, va="center", fontsize=9, color=INK2)
ax.axhline(0, color=INK2, lw=0.8)
ax.set_xticks(range(5), scen, fontsize=9)
ax.set_xlim(-0.2, 5.3)
ax.set_ylabel("每笔盈亏（美元，最大亏损 $4,000）")
ax.set_title("快照数据上的样本外结果：成本一加，优势就没了", loc="left", fontsize=11)
grid(ax)
save(fig, S5, "costs-by-selection.png")

fig, ax = plt.subplots(figsize=(8.5, 3.4))
bk = ["0.45–0.60\n18 笔", "0.60–0.75\n704 笔", "0.75 以上\n111 笔"]
mid = [-0.3, -1.2, 20.4]
spr = [93, 73, 182]
x = np.arange(3)
ax.bar(x - 0.2, mid, 0.38, color=BLUE, label="按中间价的收益")
ax.bar(x + 0.2, spr, 0.38, color=ORANGE, label="买卖价差")
for xi, a, b in zip(x, mid, spr):
    ax.text(xi - 0.2, max(a, 0) + 3, f"{a:+.1f}%", ha="center", fontsize=9)
    ax.text(xi + 0.2, b + 3, f"{b}%", ha="center", fontsize=9)
ax.set_xticks(x, bk)
ax.set_xlabel("净权利金 ÷ 翅膀宽度")
ax.set_ylabel("占最大亏损的比例")
ax.set_ylim(-10, 205)
ax.legend(frameon=False, loc="upper left", fontsize=9)
ax.set_title("真实报价回测（v7，模型的前 20%）：信号所在的地方，价差最贵", loc="left", fontsize=11)
grid(ax)
save(fig, S5, "v7-by-credit.png")

fig, ax = plt.subplots(figsize=(8.5, 3.4))
net = [-31.0, -21.3, -25.1, -9.8, -9.1]
midr = [0.8, 4.4, -1.5, 11.8, 9.7]
cost = [53, 41, 37, 30, 29]
x = np.arange(5)
ax.bar(x - 0.2, midr, 0.38, color=BLUE, label="按中间价")
ax.bar(x + 0.2, net, 0.38, color=ORANGE, label="付一半价差后")
for xi, a, b, c in zip(x, midr, net, cost):
    ax.text(xi - 0.2, a + (1 if a >= 0 else -1), f"{a:+.1f}%", ha="center", va="bottom" if a >= 0 else "top", fontsize=8.5)
    ax.text(xi + 0.2, b - 1, f"{b:+.1f}%", ha="center", va="top", fontsize=8.5)
    ax.text(xi, -40, f"价差 {c}%", ha="center", fontsize=8.5, color=INK2)
ax.axhline(0, color=INK2, lw=0.8)
ax.set_xticks(x, ["1\n预测最差", "2", "3", "4", "5\n预测最好"])
ax.set_ylim(-44, 18)
ax.legend(frameon=False, loc="upper left", fontsize=9)
ax.set_title("扣成本训练的模型 v2：按预测分五档（样本外，流动性好的事件）", loc="left", fontsize=11)
grid(ax)
save(fig, S5, "model-v2-quintiles.png")

# ---------- (6) structures
S6 = "earnings-iron-butterfly-notes-6"
wings = [1.0, 1.5, 2.0, 2.5, 3.0]
R0 = [0.7, -0.5, -0.5, -0.3, -0.1]; R5 = [-20.5, -10.1, -6.3, -4.4, -3.2]
T0 = [-0.8, -2.6, -2.8, -3.1, -3.3]; T5 = [-12.9, -8.4, -6.4, -5.6, -5.3]
cR = [38, 18, 11, 8, 6]; cT = [22, 11, 7, 5, 4]
fig, (a1, a2) = plt.subplots(1, 2, figsize=(10.5, 3.8), gridspec_kw={"wspace": 0.28})
for ax, a, b, title in ((a1, R0, R5, "反应日收盘平仓"), (a2, T0, T5, "持有到期")):
    ax.plot(wings, a, color=BLUE, lw=2, marker="o", ms=5, label="只扣佣金（按中间价）")
    ax.plot(wings, b, color=ORANGE, lw=2, marker="o", ms=5, label="再付一半报价价差")
    for xw, v in zip(wings, b):
        ax.text(xw, v - 1.2, f"{v:+.1f}%", ha="center", va="top", fontsize=8.5, color=ORANGE)
    for xw, v in zip(wings, a):
        ax.text(xw, v + 0.9, f"{v:+.1f}%", ha="center", fontsize=8.5, color=BLUE)
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set_xticks(wings, [f"{w:g}×" for w in wings])
    ax.set_xlabel("翅膀宽度 = 跨式价格 ×")
    ax.set_ylim(-24, 4)
    ax.set_title(title, loc="left", fontsize=10.5)
    grid(ax)
a1.set_ylabel("平均收益（占最大亏损）")
a1.legend(frameon=False, loc="lower right", fontsize=8.5)
fig.suptitle("3,097 个流动性好的事件，10 种结构：没有一种扣完成本还赚钱", x=0.125, ha="left", fontsize=11, y=1.02)
save(fig, S6, "structures.png")

fig, ax = plt.subplots(figsize=(8, 3.0))
ax.plot(wings, cR, color=ORANGE, lw=2, marker="o", ms=5)
ax.plot(wings, cT, color=YELLOW, lw=2, marker="o", ms=5)
ax.text(3.06, cR[-1], "反应日收盘平仓（8 次跨价差）", va="center", fontsize=9, color=INK2)
ax.text(3.06, cT[-1] - 1.2, "持有到期（4–5 次）", va="center", fontsize=9, color=INK2)
for xw, v in zip(wings, cR):
    ax.text(xw, v + 1.5, f"{v}%", ha="center", fontsize=8.5)
ax.set_xticks(wings, [f"{w:g}×" for w in wings])
ax.set_xlim(0.9, 4.3)
ax.set_ylim(0, 45)
ax.set_ylabel("报价价差 ÷ 最大亏损（中位数）")
ax.set_title("翅膀越宽，成本占比越低", loc="left", fontsize=11)
grid(ax)
save(fig, S6, "cost-vs-wing.png")

# ---------- (7) the framework
S7 = "earnings-iron-butterfly-notes-7"
fig, ax = plt.subplots(figsize=(10, 3.4))
ax.set_xlim(0, 10); ax.set_ylim(0, 3.4); ax.axis("off")
boxes = [("1 选股\nUniverse", "财报日历 × 模型的预测\n15:15 订阅合约"), ("2 信号\nAlpha", "15:30 选 K 和翅膀\n发 4 条 Insight"),
         ("3 仓位\nPortfolio", "张数 = 4000 ÷\n每张最大亏损"), ("4 风控\nRisk", "同时最多 30 只\n分低的先砍"),
         ("5 执行\nExecution", "4 条腿市价单\n全成交才算数")]
for i, (head, body) in enumerate(boxes):
    x0 = 0.15 + i * 2
    ax.add_patch(matplotlib.patches.FancyBboxPatch((x0, 1.25), 1.6, 1.6, boxstyle="round,pad=0.04",
                 fc="#eef4fc" if i != 1 else "#fdeee6", ec=INK2, lw=1))
    ax.text(x0 + 0.8, 2.45, head, ha="center", va="center", fontsize=10, fontweight="bold")
    ax.text(x0 + 0.8, 1.7, body, ha="center", va="center", fontsize=8.5, color=INK2)
    if i < 4:
        ax.annotate("", xy=(x0 + 1.92, 2.05), xytext=(x0 + 1.68, 2.05), arrowprops=dict(arrowstyle="->", color=INK2))
ax.add_patch(matplotlib.patches.FancyBboxPatch((0.15, 0.2), 9.6, 0.65, boxstyle="round,pad=0.04", fc="#f3f2ee", ec=GREY, lw=1))
ax.text(4.95, 0.52, "共用的账本 FlyBook：每只铁蝶一条记录（Insight 的 tag = 事件 key），五个部分靠它交接",
        ha="center", va="center", fontsize=9.5, color=INK2)
ax.text(0.15, 3.2, "一只铁蝶在 QC 框架里的一天", fontsize=11, ha="left")
save(fig, S7, "framework.png")

print("charts written under", ROOT)
