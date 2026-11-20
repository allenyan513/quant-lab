"""尺子的图（从 legends/qc-lab/quantconnect/00_research/grading.py 的画图函数搬）。

要 matplotlib（开发依赖，只在研究环境里有），所以只有用到图的时候才导入这个模块。
每个函数返回 Figure，不调 plt.show()：notebook 里放在格子最后一行就会显示，测试里也能检查。
档位的颜色：S → D 由蓝到灰到红。字体优先用中文字体，找不到就退回默认字体（中文会显示成方框，但不报错）。
"""
import logging

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import font_manager

from .grading import GRADES
from .panel import SPLIT

GRADE_COLORS = dict(zip(GRADES, ["#1c5cab", "#6da7ec", "#a3a29c", "#ec8b8a", "#c23a39"], strict=True))
BLUE, RED, INK, MUTED, GRID, SHADE = "#2a78d6", "#c23a39", "#0b0b0b", "#52514e", "#e4e3df", "#f0efec"
CJK_FONTS = ["PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei"]
_INSTALLED = {f.name for f in font_manager.fontManager.ttflist}
# 只列本机装了的：列了没装的字体，matplotlib 每画一次都为每个找不到的字体记一行日志
FONTS = [f for f in CJK_FONTS if f in _INSTALLED] + ["DejaVu Sans"]
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)   # 字重找不到时的提示（退到相近的字重）不打印
STYLE = {
    "figure.dpi": 110, "figure.facecolor": "white", "axes.facecolor": "white", "font.size": 9.5,
    # 字体写进 font.family（具体的字体名），不写 font.sans-serif：文字对象创建时记下 font.family，
    # notebook 在 rc_context 退出以后才画图，写 sans-serif 的话那时按默认设置找，中文变成方框
    "font.family": FONTS,
    "axes.unicode_minus": False,
    "axes.titlesize": 10.5, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlecolor": INK,
    "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": MUTED, "axes.labelcolor": MUTED,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID,
    "grid.linewidth": 0.6, "axes.axisbelow": True, "lines.linewidth": 2, "legend.frameon": False}


def _months(h: int) -> str:
    return f"{h} 个月"


def plot_base_rate(base: pd.Series, title: str = "股票池跑赢 SPY 的比例", horizon: int = 12):
    """整个股票池每个评级日跑赢 SPY 的比例：随机分档时每一档都是这个数。2021 年起的一段加灰底。"""
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(9, 3.4))
        x = pd.to_datetime(base.index)
        ax.plot(x, base.to_numpy(), color=BLUE)
        ax.axhline(50, color=MUTED, lw=0.8)
        ax.axhline(base.mean(), color=INK, lw=1, ls=(0, (4, 3)))
        ax.annotate(f"平均 {base.mean():.1f}%", (x[0], base.mean()), xytext=(0, 6), textcoords="offset points",
                    fontsize=8.5, color=MUTED)
        if x.max() >= pd.Timestamp(SPLIT):
            ax.axvspan(pd.Timestamp(SPLIT), x.max(), color=SHADE, zorder=0, lw=0)
        ax.set_title(title)
        ax.set_ylabel(f"{_months(horizon)}内跑赢 SPY 的比例（%）")
        fig.tight_layout()
    return _done(fig)


def plot_random(rand: pd.DataFrame, grades: pd.DataFrame, horizon: int = 12):
    """左：随机分档时各档跑赢 SPY 的比例（都一样）。右：所有随机分档的主指标的分布，虚线是 95% 的范围。"""
    with plt.rc_context(STYLE):
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 3.4), gridspec_kw={"width_ratios": [1, 1.4]})
        vals = grades.mean().to_numpy()
        ax1.bar(GRADES, vals, color=[GRADE_COLORS[g] for g in GRADES], width=0.7, edgecolor="white", linewidth=2)
        for i, v in enumerate(vals):
            ax1.text(i, v + 0.6, f"{v:.1f}", ha="center", va="bottom", fontsize=8, color=MUTED)
        ax1.set_ylim(0, max(60, vals.max() + 8))
        ax1.set_title("随机分档：各档跑赢 SPY 的比例")
        ax1.set_ylabel(f"{_months(horizon)}内跑赢 SPY 的比例（%）")
        ax2.hist(rand["main"], bins=30, color=BLUE, edgecolor="white", linewidth=1)
        lo, hi = rand["main"].quantile([0.025, 0.975])
        for v in (lo, hi):
            ax2.axvline(v, color=INK, lw=1, ls=(0, (4, 3)))
        ax2.axvline(0, color=MUTED, lw=0.8)
        ax2.set_title(f"主指标，{len(rand)} 次随机分档")
        ax2.text(0.99, 0.97, f"虚线：95% 范围\n{lo:+.2f} .. {hi:+.2f} 个百分点", transform=ax2.transAxes, ha="right",
                 va="top", fontsize=8.5, color=MUTED, bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.9})
        ax2.set_xlabel("S 档跑赢的比例 − 股票池的（百分点）")
        ax2.grid(axis="x", color=GRID, lw=0.6)
        fig.tight_layout()
    return _done(fig)


def plot_models(rows: dict, base: float, horizon: int = 12):
    """每个模型一张小图：各档跑赢 SPY 的比例（柱），股票池的比例（虚线）。rows：{模型: summarise 的数字}。"""
    n = len(rows)
    cols = 3
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots((n + cols - 1) // cols, cols, figsize=(10, 3.0 * ((n + cols - 1) // cols)),
                                 squeeze=False)
        for ax, (name, r) in zip(axes.ravel(), rows.items(), strict=False):
            vals = [r[g] for g in GRADES]
            ax.bar(GRADES, vals, color=[GRADE_COLORS[g] for g in GRADES], width=0.7, edgecolor="white", linewidth=1.5)
            ax.axhline(base, color=INK, lw=1, ls=(0, (4, 3)))
            ax.set_ylim(0, 65)
            ax.set_title(f"{name}\n主指标 {r['main']:+.1f}，t {r['main_t']:+.1f}", fontsize=9.5)
        for ax in axes.ravel()[n:]:
            ax.axis("off")
        axes[0, 0].set_ylabel(f"{_months(horizon)}内跑赢 SPY 的比例（%）")
        fig.suptitle(f"各档跑赢 SPY 的比例（虚线：股票池 {base:.1f}%）", x=0.01, ha="left", fontsize=10.5,
                     fontweight="bold")
        fig.tight_layout()
    return _done(fig)


def plot_yearly_main(evs: dict):
    """每个模型一张小图：主指标按评级的年份平均（柱），2021 年起加灰底。evs：{模型: evaluate 的结果}。"""
    n = len(evs)
    cols = 3
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots((n + cols - 1) // cols, cols, figsize=(10, 2.8 * ((n + cols - 1) // cols)),
                                 squeeze=False, sharey=True)
        for ax, (name, ev) in zip(axes.ravel(), evs.items(), strict=False):
            main = ev["main"]
            y = main.groupby(pd.DatetimeIndex(main.index).year).mean()
            ax.bar(y.index, y.to_numpy(), color=[BLUE if v >= 0 else RED for v in y.to_numpy()], width=0.75)
            ax.axhline(0, color=MUTED, lw=0.8)
            if y.index.max() >= SPLIT.year:
                ax.axvspan(SPLIT.year - 0.5, y.index.max() + 0.5, color=SHADE, zorder=0, lw=0)
            ax.set_title(name, fontsize=9.5)
        for ax in axes.ravel()[n:]:
            ax.axis("off")
        axes[0, 0].set_ylabel("S 减股票池（百分点）")
        fig.suptitle("主指标按年份（S 档跑赢 SPY 的比例 − 股票池的）", x=0.01, ha="left", fontsize=10.5,
                     fontweight="bold")
        fig.tight_layout()
    return _done(fig)


def plot_decay(curve: pd.DataFrame, noise: dict | None = None,
               title: str = "主指标随 horizon 的变化（S 档跑赢 SPY 的比例 − 股票池的）"):
    """因子的衰减曲线：每个因子一张小图，横轴是 horizon。curve：每行 factor、horizon、main、main_t、passed。
    竖线 = ±1.96 个 Newey-West 标准误（main / t），离开 0 大约就是 t ≥ 2；实心点 = 过线。
    noise：{horizon: (lo, hi)}，随机分档的 95% 范围，画成灰带。"""
    names = list(dict.fromkeys(curve["factor"]))
    hs = sorted(curve["horizon"].unique())
    xs = {h: i for i, h in enumerate(hs)}
    cols = 4
    rows_n = (len(names) + cols - 1) // cols
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(rows_n, cols, figsize=(11, 2.9 * rows_n), squeeze=False, sharey=True)
        for ax, name in zip(axes.ravel(), names, strict=False):
            c = curve[curve["factor"] == name].sort_values("horizon")
            x = np.array([xs[h] for h in c["horizon"]])
            y = c["main"].to_numpy(float)
            se = np.abs(y / c["main_t"].to_numpy(float))
            if noise:
                ax.fill_between(range(len(hs)), [noise[h][0] for h in hs], [noise[h][1] for h in hs], color=SHADE,
                                lw=0, zorder=0)
            ax.axhline(0, color=MUTED, lw=0.8)
            ax.errorbar(x, y, yerr=1.96 * se, color=BLUE, lw=1.6, capsize=3, elinewidth=1, zorder=2)
            passed = c["passed"].to_numpy(bool)
            ax.scatter(x[passed], y[passed], s=42, color=BLUE, zorder=3)
            ax.scatter(x[~passed], y[~passed], s=42, facecolor="white", edgecolor=BLUE, linewidth=1.4, zorder=3)
            for xi, yi, ti in zip(x, y, c["main_t"].to_numpy(float), strict=True):
                ax.annotate(f"t {ti:+.1f}", (xi, yi), xytext=(5, 4), textcoords="offset points", fontsize=7.5,
                            color=MUTED)
            ax.set_xticks(range(len(hs)), [f"{h}个月" for h in hs])
            ax.set_title(name, fontsize=9.5)
        for ax in axes.ravel()[len(names):]:
            ax.axis("off")
        for r in range(rows_n):
            axes[r, 0].set_ylabel("S 减股票池（百分点）")
        fig.suptitle(title + "\n竖线：±1.96 个标准误；实心点：过线；灰带：随机分档的 95% 范围",
                     x=0.01, ha="left", fontsize=10.5, fontweight="bold")
        fig.tight_layout()
    return _done(fig)


def _done(fig):
    """关掉 pyplot 对这张图的引用再返回：notebook 的内联显示不会再自动画一遍（不然每张图显示两次），
    返回的 Figure 放在格子最后一行照样显示，也能 savefig。"""
    plt.close(fig)
    return fig
