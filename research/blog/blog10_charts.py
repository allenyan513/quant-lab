import sys, io, contextlib, warnings, os
from pathlib import Path
B = str(Path(__file__).resolve().parent.parent)
for p in ("p12-press-releases", "p10-earnings-drift", "p08-single-factor", "p06-data"):
    sys.path.insert(0, f"{B}/{p}")
warnings.filterwarnings("ignore")
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, numpy as np, pandas as pd

if __name__ == "__main__":
    import tone_signal as ts
    ss, sf = ts.ss, ts.sf
    OUT = "/Users/allen/Github/ligangyan-com-2026/src/content/blog/_images/quant-stock-selection-notes-10/"
    os.makedirs(OUT, exist_ok=True)
    BLUE, ORANGE, AQUA, YELLOW, GREY, LIGHT = "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#b8b6b0", "#86b6ef"
    INK, INK2, SURF = "#0b0b0b", "#52514e", "#fcfcfb"
    plt.rcParams.update({"font.family": ["Arial Unicode MS", "PingFang SC", "sans-serif"], "axes.edgecolor": INK2,
        "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
        "figure.facecolor": SURF, "axes.facecolor": SURF, "axes.spines.top": False, "axes.spines.right": False})
    tone = pd.read_parquet(Path(B).parent / "data" / "p12" / "tone.parquet")
    checked = pd.read_parquet(Path(B).parent / "data" / "p12" / "releases_checked.parquet")

    # 1 - legal text grows; cleaning removes its drift
    k = checked[checked["main"] & (checked["text_chars"] > 0)]
    legal = k.groupby(k["filed"].dt.year)["legal_share"].median() * 100
    s = tone[tone["words"] >= 100]
    yr = s["filed"].dt.year
    neg_all = (100 * s["neg_raw"] / s["words_all"]).groupby(yr).median()
    neg_nar = s["neg_pct"].groupby(yr).median()
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.6), gridspec_kw={"wspace": 0.3})
    x = legal.index.to_numpy()
    a1.bar(x, legal.to_numpy(), width=0.7, color=GREY, edgecolor=SURF, lw=2)
    for xi, v in zip(x, legal.to_numpy()):
        a1.text(xi, v + 0.4, f"{v:.0f}%", ha="center", fontsize=9, color=INK2)
    a1.set_ylim(0, 28)
    a1.set_title("法律套话占新闻稿的比例（中位数）", loc="left", fontsize=11)
    a1.set_xticks(x, [str(v) for v in x])
    a1.spines["left"].set_visible(False); a1.set_yticks([])
    a2.plot(neg_all.index, neg_all.to_numpy(), color=GREY, lw=2, marker="o", ms=6)
    a2.plot(neg_nar.index, neg_nar.to_numpy(), color=BLUE, lw=2, marker="o", ms=6)
    a2.text(neg_all.index[-1] + 0.15, neg_all.iloc[-1], "全文", va="center", fontsize=9.5, color=INK2)
    a2.text(neg_nar.index[-1] + 0.15, neg_nar.iloc[-1], "清洗后（管理层的话）", va="center", fontsize=9.5, color=INK2)
    a2.set_xlim(neg_all.index[0] - 0.3, neg_all.index[-1] + 2.6)
    a2.set_ylim(0, 1.05)
    a2.set_xticks(neg_all.index, [str(v) for v in neg_all.index])
    a2.set_title("每 100 个词里的负面词（中位数）", loc="left", fontsize=11)
    a2.grid(axis="y", color="#e8e6e1", lw=0.8); a2.set_axisbelow(True)
    fig.savefig(OUT + "legal-drift.png", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # 2 - tone is house style: four companies, quarter by quarter
    fig, ax = plt.subplots(figsize=(9, 3.8))
    # (ticker, label, colour, label nudge so the two banks' labels do not collide)
    firms = [("TMUS", "T-Mobile", BLUE, 0), ("NVDA", "英伟达", ORANGE, 0.15), ("JPM", "摩根大通", AQUA, 0.1),
             ("PNC", "PNC 银行", YELLOW, -0.3)]
    for tk, name, c, nudge in firms:
        f = tone[tone["ticker"] == tk].sort_values("filed")
        ax.plot(f["filed"], f["tone"], color=c, lw=2, marker="o", ms=4)
        ax.text(f["filed"].iloc[-1] + pd.Timedelta(days=40), f["tone"].iloc[-1] + nudge, name, va="center",
                fontsize=9.5, color=INK2)
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set_xlim(pd.Timestamp("2020-05-01"), pd.Timestamp("2027-06-01"))
    ax.set_ylabel("语气（每 100 词：正面 − 负面）")
    ax.set_title("语气是公司的写作风格：T-Mobile 一直最热情，银行一直最平淡", loc="left", fontsize=11.5)
    ax.grid(axis="y", color="#e8e6e1", lw=0.8); ax.set_axisbelow(True)
    fig.savefig(OUT + "house-style.png", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # 3 - the reaction path: tone change stops on day +1, SUE keeps drifting
    with contextlib.redirect_stdout(io.StringIO()):
        ret, market = ts.daily()
        t = ts.load_releases(ret.index)
    col = ret.columns.get_indexer(t["ticker"])
    days = np.arange(-1, 61)
    ok = (col >= 0) & (t["day0"] - 1 >= 0) & (t["day0"] + 60 < len(ret))
    e = t[ok].reset_index(drop=True)
    c, d0 = col[ok], e["day0"].to_numpy()
    R, M = ret.to_numpy(), market.to_numpy()
    ab = np.stack([R[d0 + k, c] - M[d0 + k] for k in days], axis=1)
    car = np.nancumsum(ab, axis=1)
    e["quarter"] = e["announced"].dt.to_period("Q")
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 3.8), sharey=True, gridspec_kw={"wspace": 0.12})
    for ax, (label, mask) in zip(axes, (("全部股票", np.ones(len(e), bool)), ("10 亿美元以上", (e["mcap"] >= 1e9).to_numpy()))):
        for sig, name, colr in (("SUE", "SUE", ORANGE), ("d_tone", "语气变化", BLUE)):
            have = mask & e[sig].notna().to_numpy()
            q = np.ceil(e.loc[have].groupby("quarter")[sig].rank(pct=True) * 5).to_numpy()
            gap = (np.nanmean(car[have][q == 5], axis=0) - np.nanmean(car[have][q == 1], axis=0)) * 100
            ax.plot(days, gap, color=colr, lw=2)
            ax.text(61.5, gap[-1], f"{name}\n{gap[-1]:+.1f}", va="center", fontsize=9, color=INK2)
            ax.plot([1], [gap[days == 1][0]], marker="o", ms=8, color=colr, mec=SURF, mew=2)
        ax.axvline(1, color=GREY, lw=0.8, ls="--")
        ax.text(2, 0.3, "第 +1 天", fontsize=8.5, color=INK2)
        ax.axhline(0, color=INK2, lw=0.8)
        ax.set_xlim(-2, 76)
        ax.set_xlabel("距公告的交易日")
        ax.set_title(label, loc="left", fontsize=11)
        ax.grid(axis="y", color="#e8e6e1", lw=0.8); ax.set_axisbelow(True)
    axes[0].set_ylabel("最高五分之一 − 最低五分之一\n累计超额收益（百分点）")
    fig.savefig(OUT + "reaction-path.png", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # 4 - monthly IC by size: tone change vs SUE
    with contextlib.redirect_stdout(io.StringIO()):
        m = ts.monthly(t, ret.index)
    names = list(ss.UNIVERSES)
    labels = ["全部", "3 亿美元以上", "10 亿以上", "100 亿以上"]
    vals = {sig: [] for sig in ("d_tone", "SUE")}
    for n in names:
        u = ss.UNIVERSES[n](m)
        for sig in vals:
            ic = ss.ic_series(u, sig)
            vals[sig].append((ic.mean(), ic.mean() / sf.newey_west_se(ic, 3)))
    fig, ax = plt.subplots(figsize=(9, 3.6))
    x = np.arange(len(names))
    for off, (sig, name, colr) in zip((-0.19, 0.19), (("d_tone", "语气变化", BLUE), ("SUE", "EPS 超预期（SUE）", ORANGE))):
        v = np.array([a for a, _ in vals[sig]])
        ax.bar(x + off, v, width=0.36, color=colr, edgecolor=SURF, lw=2, label=name)
        for xi, (a, tt) in zip(x + off, vals[sig]):
            ax.text(xi, a + (0.0012 if a >= 0 else -0.0012), f"{a:+.3f}\n(t {tt:+.1f})", ha="center",
                    va="bottom" if a >= 0 else "top", fontsize=8.5, color=INK2)
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set_xticks(x, labels)
    ax.set_ylim(-0.012, 0.042)
    ax.set_ylabel("月度行业内 IC")
    ax.set_title("下个月的预测力：语气变化在每个规模都约等于 0", loc="left", fontsize=11.5)
    ax.legend(frameon=False, fontsize=9, loc="upper left", ncol=2)
    fig.savefig(OUT + "ic-by-size.png", dpi=170, bbox_inches="tight")
    plt.close(fig)
    print("saved", sorted(os.listdir(OUT)))
