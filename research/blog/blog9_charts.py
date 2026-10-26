import sys, io, contextlib, warnings, os
from pathlib import Path
B = str(Path(__file__).resolve().parent.parent)
for p in ("p11-analyst-ratings", "p10-earnings-drift", "p08-single-factor", "p06-data"):
    sys.path.insert(0, f"{B}/{p}")
warnings.filterwarnings("ignore")
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, numpy as np, pandas as pd

if __name__ == "__main__":
    import report_card as rc, build_signals as bs
    ss = rc.ss
    OUT = "/Users/allen/Github/ligangyan-com-2026/src/content/blog/_images/quant-stock-selection-notes-9/"
    os.makedirs(OUT, exist_ok=True)
    BLUE, ORANGE, AQUA, GREY, LIGHT = "#2a78d6", "#eb6834", "#1baf7a", "#b8b6b0", "#86b6ef"
    INK, INK2, SURF = "#0b0b0b", "#52514e", "#fcfcfb"
    plt.rcParams.update({"font.family": ["Arial Unicode MS", "PingFang SC", "sans-serif"], "axes.edgecolor": INK2,
        "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
        "figure.facecolor": SURF, "axes.facecolor": SURF, "axes.spines.top": False, "axes.spines.right": False})
    e = rc.load()

    # events with daily abnormal returns -5..+60 and last month's size
    with contextlib.redirect_stdout(io.StringIO()):
        price, ret, market = bs.daily()
    g = pd.read_parquet(rc.OUT / "rating_events.parquet")
    g = g[g["date"] >= "2021-01-01"]
    dates = price.index.to_numpy()
    day0 = np.searchsorted(dates, g["date"].to_numpy(), side="left")
    ok = (day0 >= 5) & (day0 + 60 < len(dates))
    g, day0 = g[ok].reset_index(drop=True), day0[ok]
    col = price.columns.get_indexer(g["symbol"])
    R, M = ret.to_numpy(), market.to_numpy()
    days = np.arange(-5, 61)
    ab = np.stack([R[day0 + k, col] - M[day0 + k] for k in days], axis=1)
    size = e[["ticker", "month", "mcap"]].assign(month=e["month"] + 1)
    g["month"] = g["date"].dt.to_period("M")
    m = g.reset_index().merge(size, left_on=["symbol", "month"], right_on=["ticker", "month"], how="inner")
    ab = ab[m["index"].to_numpy()]
    up = (m["direction"] > 0).to_numpy()
    groups = [("10 亿美元以下", m["mcap"] < 1e9, ORANGE), ("10 亿–100 亿", (m["mcap"] >= 1e9) & (m["mcap"] < 1e10), AQUA),
              ("100 亿以上", m["mcap"] >= 1e10, BLUE)]

    # 1 - day-0 jump by size
    fig, ax = plt.subplots(figsize=(9, 3.6))
    vals = []
    for lab, mask, c in groups:
        mask = mask.to_numpy()
        d0 = np.nanmean(ab[up & mask][:, days == 0]) - np.nanmean(ab[~up & mask][:, days == 0])
        d1 = np.nanmean(ab[up & mask][:, days == 1]) - np.nanmean(ab[~up & mask][:, days == 1])
        vals.append((lab, d0 * 100, d1 * 100, c))
    x = np.arange(3)
    ax.bar(x - 0.18, [v[1] for v in vals], width=0.36, color=[v[3] for v in vals], edgecolor=SURF, lw=1, label="当天")
    ax.bar(x + 0.18, [v[2] for v in vals], width=0.36, color=[v[3] for v in vals], alpha=0.45, edgecolor=SURF, lw=1, label="第二天")
    for xi, v in zip(x, vals):
        ax.text(xi - 0.18, v[1] + 0.3, f"{v[1]:.1f}", ha="center", fontsize=9, color=INK2)
        ax.text(xi + 0.18, v[2] + 0.3, f"{v[2]:.1f}", ha="center", fontsize=9, color=INK2)
    ax.set_xticks(x, [v[0] for v in vals])
    ax.set_ylabel("上调减下调（百分点）")
    ax.set_title("评级变动当天的反应：公司越大，反应越小", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout(); fig.savefig(OUT + "day0-jump.png", dpi=150); plt.close(fig)

    # 2 - drift after day +1
    fig, ax = plt.subplots(figsize=(9, 4.2))
    after = days >= 2
    for lab, mask, c in groups:
        mask = mask.to_numpy()
        diff = np.nanmean(ab[up & mask][:, after], axis=0) - np.nanmean(ab[~up & mask][:, after], axis=0)
        cum = np.cumsum(diff) * 100
        ax.plot(days[after], cum, color=c, lw=2.2, label=lab)
        ax.text(61, cum[-1], f" {cum[-1]:+.1f}", va="center", fontsize=9, color=INK2)
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set_xlabel("评级变动后的交易日（从第 2 天开始累计）")
    ax.set_ylabel("上调减下调，累计（百分点）")
    ax.set_title("第 2 天以后还有没有漂移？只有小公司有", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=9, loc="upper left")
    ax.set_xlim(2, 66)
    fig.tight_layout(); fig.savefig(OUT + "drift-by-size.png", dpi=150); plt.close(fig)

    # 3 - frozen monthly counts
    h = pd.read_parquet(rc.OUT / "rating_counts.parquet").sort_values(["symbol", "month"])
    L = ["analystRatingsStrongBuy", "analystRatingsBuy", "analystRatingsHold", "analystRatingsSell", "analystRatingsStrongSell"]
    prev = h.groupby("symbol")[L].shift(1)
    moved = (h[L] != prev).any(axis=1).where(prev.notna().all(axis=1))
    by = moved.groupby(h["month"]).mean()
    by = by[by.index >= pd.Period("2020-01", "M")] * 100
    fig, ax = plt.subplots(figsize=(9, 3.8))
    t = by.index.to_timestamp()
    ax.bar(t, by.values, width=25, color=[GREY if v < 5 else BLUE for v in by.values], edgecolor=SURF, lw=0.5)
    ax.set_ylabel("这个月有变化的公司（%）")
    ax.set_title("“每月”评级人数：2025 年以前大部分月份是冻结的（灰色：不到 5% 有变化）", loc="left", fontsize=11)
    fig.tight_layout(); fig.savefig(OUT + "frozen-counts.png", dpi=150); plt.close(fig)

    # 4 - IC by size: net_30 vs SUE vs ROC
    unis = list(ss.UNIVERSES)
    series = [("评级净上调（30 天）", "net_30", ORANGE), ("SUE（EPS 意外）", "SUE", BLUE), ("投入资本回报率", "return_on_capital", AQUA)]
    vals = {lab: [ss.ic_series(ss.UNIVERSES[u](e), c).mean() for u in unis] for lab, c, _ in series}
    x = np.arange(len(unis)); w = 0.26
    fig, ax = plt.subplots(figsize=(9, 4.4))
    for i, (lab, c, colr) in enumerate(series):
        ax.bar(x + (i - 1) * w, vals[lab], width=w, color=colr, label=lab, edgecolor=SURF, lw=1)
        for xi, v in zip(x, vals[lab]):
            ax.text(xi + (i - 1) * w, v + 0.002, f"{v:.3f}", ha="center", fontsize=7.5, color=INK2)
    ax.set_xticks(x, ["全部股票", "3 亿美元以上", "10 亿美元以上", "100 亿美元以上"])
    ax.set_ylabel("行业内月度 IC（2021–2026）")
    ax.set_title("评级变动的月度信号几乎为零", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=9, loc="upper right")
    fig.tight_layout(); fig.savefig(OUT + "ic-by-size.png", dpi=150); plt.close(fig)
    print("ok", vals)
