import sys, io, contextlib, warnings, os
from pathlib import Path
B = str(Path(__file__).resolve().parent.parent)
for p in ("p10-earnings-drift", "p09-multi-factor-ml", "p08-single-factor", "p06-data"):
    sys.path.insert(0, f"{B}/{p}")
warnings.filterwarnings("ignore")
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, numpy as np, pandas as pd

if __name__ == "__main__":
    import build_signals as bs, single_signal as ss, final_test as ft, backtest as bt, new_information as ni, walk_forward as wf
    OUT = "/Users/allen/Github/ligangyan-com-2026/src/content/blog/_images/quant-stock-selection-notes-8/"
    os.makedirs(OUT, exist_ok=True)
    BLUE, ORANGE, AQUA, GREY, LIGHT = "#2a78d6", "#eb6834", "#1baf7a", "#b8b6b0", "#86b6ef"
    INK, INK2, SURF = "#0b0b0b", "#52514e", "#fcfcfb"
    plt.rcParams.update({"font.family": ["Arial Unicode MS", "PingFang SC", "sans-serif"], "axes.edgecolor": INK2,
        "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
        "figure.facecolor": SURF, "axes.facecolor": SURF, "axes.spines.top": False, "axes.spines.right": False})

    # 1 - event study: cumulative abnormal return, top vs bottom SUE fifth
    with contextlib.redirect_stdout(io.StringIO()):
        price, ret, market = bs.daily()
        a, ab = bs.per_announcement(price, ret, market)
    have = a["SUE"].notna().to_numpy()
    q = a.loc[have].groupby(a.loc[have, "date"].dt.to_period("Q"))["SUE"].transform(
        lambda x: np.ceil(x.rank(pct=True) * 5)).to_numpy()
    days = list(bs.EVENT_DAYS)
    abh = np.nan_to_num(ab[have])
    top = np.cumsum(abh[q == 5].mean(axis=0)) * 100
    bot = np.cumsum(abh[q == 1].mean(axis=0)) * 100
    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax.axvspan(-0.5, 1.5, color=LIGHT, alpha=0.3, lw=0)
    ax.plot(days, top, color=BLUE, lw=2, marker="o", ms=5, label="超预期最多的 20%")
    ax.plot(days, bot, color=ORANGE, lw=2, marker="o", ms=5, label="低于预期最多的 20%")
    ax.axhline(0, color=INK2, lw=0.8)
    ax.text(0.5, ax.get_ylim()[1] * 0.92 if top.max() > 0 else 1, "公告当天和第二天", ha="center", fontsize=9, color=INK2)
    ax.set_xticks(days); ax.set_xlabel("相对公告日的交易日")
    ax.set_ylabel("累计异常收益（%，相对市场）")
    ax.set_title("事件研究：反应集中在第 0、1 天，说明公告日期是对的", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=9, loc="upper left")
    fig.tight_layout(); fig.savefig(OUT + "event-study.png", dpi=150); plt.close(fig)

    # 2 - IC by company size
    with contextlib.redirect_stdout(io.StringIO()):
        e = ss.load()
    unis = list(ss.UNIVERSES)
    series = [("SUE（EPS 意外）", "SUE", BLUE), ("低波动", "volatility_12m", GREY), ("投入资本回报率", "return_on_capital", AQUA)]
    vals = {lab: [ss.ic_series(ss.UNIVERSES[u](e), col).mean() for u in unis] for lab, col, _ in series}
    x = np.arange(len(unis)); w = 0.26
    fig, ax = plt.subplots(figsize=(9, 4.4))
    for i, (lab, col, c) in enumerate(series):
        ax.bar(x + (i - 1) * w, vals[lab], width=w, color=c, label=lab, edgecolor=SURF, lw=1)
        for xi, v in zip(x, vals[lab]):
            ax.text(xi + (i - 1) * w, v + 0.002, f"{v:.3f}", ha="center", fontsize=7.5, color=INK2)
    ax.set_xticks(x, ["全部股票", "3 亿美元以上", "10 亿美元以上", "100 亿美元以上"])
    ax.set_ylabel("行业内月度 IC（2021–2026）")
    ax.set_title("老因子随公司变大而失效，SUE 几乎不变", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=9, loc="upper right")
    fig.tight_layout(); fig.savefig(OUT + "ic-by-size.png", dpi=150); plt.close(fig)

    # 3 - drift by age
    ages = [f"{lo}–{hi} 天" for lo, hi in ss.AGES[:3]]
    fig, ax = plt.subplots(figsize=(9, 3.8))
    for i, (name, c) in enumerate((("all eligible", BLUE), ("$1B+", AQUA))):
        u = ss.UNIVERSES[name](e)
        v = [ss.ic_series(u[u["age"].between(lo, hi)], "SUE", keys=["month"]).mean() for lo, hi in ss.AGES[:3]]
        ax.bar(np.arange(3) + (i - 0.5) * 0.36, v, width=0.36, color=c, edgecolor=SURF, lw=1,
               label="全部股票" if i == 0 else "10 亿美元以上")
        for xi, vi in zip(np.arange(3) + (i - 0.5) * 0.36, v):
            ax.text(xi, vi + 0.001, f"{vi:.3f}", ha="center", fontsize=8, color=INK2)
    ax.set_xticks(range(3), ["公告后 0–30 天", "31–60 天", "61–90 天"])
    ax.set_ylabel("SUE 的 IC")
    ax.set_title("漂移大约持续两个月", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout(); fig.savefig(OUT + "drift-by-age.png", dpi=150); plt.close(fig)

    # 4 - the benchmark trap: $10B+, SUE Q5 equal-weighted vs EW and VW benchmarks
    d = ni.load()
    _, full = bt.load()
    s = ft.scores(d)
    data = d[(d["month"] >= wf.TEST_FROM) & (d["mcap"] >= 1e10)]
    r_sue = bt.long_only(data.assign(score=s["SUE alone"]), full, 1, "equal")
    r_p9 = bt.long_only(data.assign(score=s["P9 score (18 features)"]), full, 1, "equal")
    vw = bt.universe(data.assign(score=s["SUE alone"]), "size").reindex(r_sue.index)
    c = pd.DataFrame({"sue": (1 + r_sue["Q5 net"]).cumprod(), "p9": (1 + r_p9["Q5 net"]).cumprod(),
                      "ew": (1 + r_sue["benchmark"]).cumprod(), "vw": (1 + vw).cumprod()})
    c.index = c.index.to_timestamp("M")
    fig, ax = plt.subplots(figsize=(9, 4.4))
    ax.plot(c.index, c["vw"], color=GREY, lw=2, ls="--", label="全部 100 亿以上公司，按市值加权（类似指数基金）")
    ax.plot(c.index, c["sue"], color=BLUE, lw=2.2, label="SUE 选出的 Q5，等权（扣成本）")
    ax.plot(c.index, c["p9"], color=ORANGE, lw=1.6, label="P9 合成分数的 Q5，等权（扣成本）")
    ax.plot(c.index, c["ew"], color=GREY, lw=2, label="全部 100 亿以上公司，等权")
    ax.set_ylabel("1 美元的增长")
    ax.set_title("SUE 跑赢等权持有，但这三年仍跑输按市值加权的指数", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=8.5, loc="upper left")
    fig.tight_layout(); fig.savefig(OUT + "benchmark-trap.png", dpi=150); plt.close(fig)
    print("ok", {k: round(v.iloc[-1], 3) for k, v in c.items()})
