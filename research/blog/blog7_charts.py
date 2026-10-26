import sys, io, contextlib, warnings, os
from pathlib import Path
B = str(Path(__file__).resolve().parent.parent)
sys.path.insert(0, B + "/p09-multi-factor-ml"); sys.path.insert(0, B + "/p08-single-factor"); sys.path.insert(0, B + "/p06-data")
sys.argv = ["x", "1e9"]
warnings.filterwarnings("ignore")
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, numpy as np, pandas as pd
import walk_forward as wf, backtest as bt, large_caps as lc
OUT = "/Users/allen/Github/ligangyan-com-2026/src/content/blog/_images/quant-stock-selection-notes-7/"
os.makedirs(OUT, exist_ok=True)
BLUE, ORANGE, AQUA, GREY, LIGHT = "#2a78d6", "#eb6834", "#1baf7a", "#b8b6b0", "#86b6ef"
INK, INK2, SURF = "#0b0b0b", "#52514e", "#fcfcfb"
plt.rcParams.update({"font.family": ["Arial Unicode MS", "PingFang SC", "sans-serif"], "axes.edgecolor": INK2,
    "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
    "figure.facecolor": SURF, "axes.facecolor": SURF, "axes.spines.top": False, "axes.spines.right": False})

d = pd.read_parquet(wf.OUT / "xy.parquet")
base = pd.read_parquet(wf.OUT / "scores_baselines.parquet")
lin = pd.read_parquet(wf.OUT / "scores_linear.parquet")
trees = pd.read_parquet(wf.OUT / "scores_lgbm.parquet")
nets = pd.read_parquet(wf.OUT / "scores_mlp.parquet")

# 1 - scoreboard
models = [("阶段一固定的 6 个因子，等权", base["equal weight, Phase 1's 6"], GREY),
          ("全部 18 个，等权", base["equal weight, all 18"], GREY),
          ("IC 加权（学习）", base["IC-weighted, all 18 (learned)"], BLUE),
          ("OLS", lin["OLS"], BLUE), ("Ridge", lin["Ridge"], BLUE), ("Lasso", lin["Lasso"], BLUE),
          ("LightGBM（调参）", trees["LightGBM"], AQUA), ("LightGBM 深度 2", trees["depth 2"], AQUA),
          ("神经网络 NN1（5 个种子）", nets["NN1"], ORANGE), ("神经网络 NN3（5 个种子）", nets["NN3"], ORANGE)]
ics = [wf.ic_series(d.assign(score=s)).mean() for _, s, _ in models]
y = np.arange(len(models))[::-1]
fig, ax = plt.subplots(figsize=(9, 5))
ax.axvspan(0.1133, 0.118, color=LIGHT, alpha=0.35, lw=0)
ax.barh(y, ics, color=[c for *_, c in models], height=0.62, edgecolor=SURF, lw=1)
for yi, v in zip(y, ics):
    ax.text(v + 0.0006, yi, f"{v:.3f}", va="center", fontsize=8.5, color=INK2)
ax.set_yticks(y, [m for m, *_ in models]); ax.set_xlim(0.095, 0.124)
ax.set_xlabel("样本外月度 IC（2023-01 至 2026-08，44 个月）")
ax.set_title("10 种方法，一个答案：所有“学过”的模型都落在 0.113–0.118", loc="left", fontsize=11.5)
from matplotlib.patches import Patch
ax.legend(handles=[Patch(color=GREY, label="不学习"), Patch(color=BLUE, label="线性"),
                   Patch(color=AQUA, label="树模型"), Patch(color=ORANGE, label="神经网络")],
          frameon=False, fontsize=8.5, loc="lower right")
fig.tight_layout(); fig.savefig(OUT + "scoreboard.png", dpi=150); plt.close(fig)

# 2 - seeds
seeds = [wf.ic_series(d.assign(score=nets[f"NN3 seed {s}"])).mean() for s in range(1, 6)]
ridge = ics[4]
fig, ax = plt.subplots(figsize=(9, 2.8))
ax.scatter(seeds, [0] * 5, s=80, color=ORANGE, edgecolor=SURF, lw=1.5, zorder=3, label="单个 NN3（5 个随机种子）")
ax.scatter([ics[9]], [0], s=160, marker="D", color=ORANGE, edgecolor=INK2, lw=1, zorder=4, label="5 个平均")
ax.axvline(ridge, color=BLUE, lw=2); ax.text(ridge + 0.0003, 0.33, "Ridge", color=BLUE, fontsize=9)
ax.set_yticks([]); ax.set_ylim(-0.5, 0.5); ax.spines["left"].set_visible(False)
ax.set_xlabel("样本外月度 IC")
ax.set_title("单个神经网络都比 Ridge 差，5 个平均后才追平", loc="left", fontsize=11.5)
ax.legend(frameon=False, fontsize=8.5, loc="lower left")
fig.tight_layout(); fig.savefig(OUT + "nn-seeds.png", dpi=150); plt.close(fig)

# 3 - micro-caps
net = pd.read_parquet(wf.OUT / "backtest_net.parquet")
g = (1 + net[["long-short, all stocks, quarterly", "long-short, no micro-caps, quarterly"]]).cumprod()
g.index = g.index.to_timestamp("M")
fig, ax = plt.subplots(figsize=(9, 4.2))
ax.plot(g.index, g.iloc[:, 0], color=BLUE, lw=2, label="全部股票（含微型股）")
ax.plot(g.index, g.iloc[:, 1], color=ORANGE, lw=2, label="去掉市值 3 亿美元以下的公司")
ax.axhline(1, color=INK2, lw=0.8)
ax.set_ylabel("1 美元的增长（扣成本，多空）")
ax.set_title("季度调仓的多空组合：利润全部来自微型股", loc="left", fontsize=11.5)
ax.legend(frameon=False, fontsize=9, loc="upper left")
fig.tight_layout(); fig.savefig(OUT + "micro-caps.png", dpi=150); plt.close(fig)

# 4 - long-only $1B+
with contextlib.redirect_stdout(io.StringIO()):
    s = lc.scores(d)
    _, full = bt.load()
test = d[(d["month"] >= wf.TEST_FROM) & (d["mcap"] >= 1e9)]
r = bt.long_only(test.assign(score=s.loc[test.index, "all-stock weights"]), full, 3, "size")
f = pd.read_parquet(bt.FRENCH); f.index = f.index.to_period("M")
mkt = ((f["Mkt-RF"] + f["RF"]) / 100).reindex(r.index)
c = pd.DataFrame({"q5": (1 + r["Q5 net"]).cumprod(), "bench": (1 + r["benchmark"]).cumprod(),
                  "mkt": (1 + mkt.fillna(0)).cumprod()})
c.index = c.index.to_timestamp("M")
fig, ax = plt.subplots(figsize=(9, 4.2))
ax.plot(c.index, c["bench"], color=GREY, lw=2, label="全部 10 亿美元以上的公司（按市值加权）")
ax.plot(c.index, c["q5"], color=BLUE, lw=2, label="模型选出的 Q5（按市值加权，季度调仓，扣成本）")
ax.set_ylabel("1 美元的增长")
ax.set_title("只做多、只买 10 亿美元以上的公司：跑输“全买”", loc="left", fontsize=11.5)
ax.legend(frameon=False, fontsize=9, loc="upper left")
fig.tight_layout(); fig.savefig(OUT + "large-caps.png", dpi=150); plt.close(fig)
print("ok", [round(v, 4) for v in ics], [round(v, 4) for v in seeds],
      "q5", round(c['q5'].iloc[-1], 3), "bench", round(c['bench'].iloc[-1], 3))
