"""研究的图（尺子、模型的稳健性）。用 seaborn 画，颜色用网站的 Terminal 设计系统（web/src/design/terminal.css）。

要 matplotlib 和 seaborn（开发依赖，只在研究环境里有），所以只有用到图的时候才导入这个模块。
每个函数返回 Figure，不调 plt.show()：notebook 里放在格子最后一行就会显示，测试里也能检查。

颜色：
- 档位 S → D：和网站的评级徽章同一套"绿 → 灰 → 橙红"（.grade-S … .grade-D）。中间的灰浅一些，A 和 C 是两头的浅一级；
  五个颜色用 dataviz 的校验脚本量过：相邻两档在色弱和正常视力下都分得开（ΔE ≥ 9.5 / 15.1）。
  A、B、C 对白底的对比度不到 3:1，所以档位的图都直接标字母和数值，不只靠颜色。
- 正负（主指标为正 / 为负）：网站的涨跌色 --up / --down。
- 单一序列：网站的强调色 --accent；作对照的序列用正文色。
- 热力图：以 0 为中点的发散色（档位的两头 → 浅灰），超配 / 低配用蓝 ↔ 玫红（不带好坏的意思，所以不用绿和橙红）。
字体：中文字体（只列本机装了的），找不到就退回默认字体（中文会显示成方框，但不报错）。
"""
import logging

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from matplotlib import font_manager
from matplotlib.colors import LinearSegmentedColormap

from .grading import GRADES
from .panel import SPLIT

# Terminal 设计系统的颜色（web/src/design/terminal.css 的 :root）
TEXT, TEXT_2, MUTED, MUTED_2 = "#101828", "#475467", "#5b6472", "#98a2b3"
BORDER, GRID, SHADE, PANEL = "#dde2ea", "#eef2f8", "#f4f6f9", "#ffffff"
ACCENT, UP, DOWN, MAGENTA = "#1f5eff", "#0f7b4f", "#c2410c", "#c11574"
GRADE_COLORS = dict(zip(GRADES, ["#0f7b4f", "#4dad80", "#aeb5c1", "#e8834f", "#c2410c"], strict=True))
GRADE_TEXT = {"S": "#ffffff", "A": TEXT, "B": TEXT, "C": TEXT, "D": "#ffffff"}
GRADE_CMAP = LinearSegmentedColormap.from_list("grade", [DOWN, "#e8834f", SHADE, "#4dad80", UP])     # 负 → 正
TILT_CMAP = LinearSegmentedColormap.from_list("tilt", [MAGENTA, "#e7a3c6", SHADE, "#8fadff", ACCENT])
BLUE, RED, INK = ACCENT, DOWN, TEXT                               # 旧名字，notebook 里可能用到

CJK_FONTS = ["PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei"]
_INSTALLED = {f.name for f in font_manager.fontManager.ttflist}
# 只列本机装了的：列了没装的字体，matplotlib 每画一次都为每个找不到的字体记一行日志
FONTS = [f for f in CJK_FONTS if f in _INSTALLED] + ["DejaVu Sans"]
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)   # 字重找不到时的提示（退到相近的字重）不打印

STYLE = {
    **sns.axes_style("white"),
    "figure.dpi": 110, "figure.facecolor": PANEL, "axes.facecolor": PANEL, "savefig.facecolor": PANEL,
    "font.size": 9.5,
    # 字体写进 font.family（具体的字体名），不写 font.sans-serif：文字对象创建时记下 font.family，
    # notebook 在 rc_context 退出以后才画图，写 sans-serif 的话那时按默认设置找，中文变成方框
    "font.family": FONTS,
    "axes.unicode_minus": False,
    "axes.titlesize": 10.5, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlecolor": TEXT,
    "axes.titlepad": 8, "axes.labelsize": 9, "axes.labelcolor": MUTED,
    "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False, "axes.edgecolor": BORDER,
    "axes.linewidth": 0.8, "xtick.color": MUTED, "ytick.color": MUTED, "xtick.labelsize": 8.5, "ytick.labelsize": 8.5,
    "xtick.bottom": True, "xtick.major.size": 3, "xtick.major.width": 0.8,
    "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "lines.linewidth": 2, "lines.solid_capstyle": "round", "legend.frameon": False, "legend.fontsize": 8.5,
    "patch.linewidth": 0}


def _months(h: int) -> str:
    return f"{h} months"


def _fmt(v: float, digits: int = 1, sign: bool = False) -> str:
    """图上的数字：四舍五入成 0 的不带负号（不出现"−0.0"）。"""
    if not np.isfinite(v):
        return ""
    text = f"{v:+.{digits}f}" if sign else f"{v:.{digits}f}"
    return f"{0:.{digits}f}" if float(text) == 0 else text


def _annot(table: pd.DataFrame, digits: int = 0, sign: bool = False) -> np.ndarray:
    return np.vectorize(lambda v: _fmt(v, digits, sign))(table.to_numpy(dtype=float))


def _figure(*args, **kw):
    """在 STYLE 里建图。调用方在 with plt.rc_context(STYLE) 里面用。"""
    return plt.subplots(*args, **kw)


def _note(fig, text: str) -> None:
    """图下面一行灰色的小字说明。"""
    fig.text(0.01, -0.02, text, ha="left", va="top", fontsize=8, color=MUTED)


def _suptitle(fig, text: str) -> None:
    fig.suptitle(text, x=0.01, ha="left", fontsize=11, fontweight="bold", color=TEXT)


def _shade_recent(ax, x_max, as_year: bool = False) -> None:
    """2021 年起的一段加浅灰底（尺子的第二段）。"""
    start = SPLIT.year - 0.5 if as_year else pd.Timestamp(SPLIT)
    if x_max >= (SPLIT.year if as_year else pd.Timestamp(SPLIT)):
        end = x_max + 0.5 if as_year else x_max
        ax.axvspan(start, end, color=SHADE, zorder=0, lw=0)


def _grade_bars(ax, values, labels=True, baseline=None) -> None:
    """一组 S → D 的柱：档位色，柱顶标数值。baseline：画一条虚线作对照（比如股票池）。"""
    vals = np.asarray(values, dtype=float)
    ax.bar(GRADES, vals, color=[GRADE_COLORS[g] for g in GRADES], width=0.68, edgecolor=PANEL, linewidth=2)
    if baseline is not None:
        ax.axhline(baseline, color=TEXT, lw=1, ls=(0, (4, 3)), zorder=3)
    if labels:
        span = np.nanmax(np.abs(vals)) if np.isfinite(vals).any() else 1.0
        for i, v in enumerate(vals):
            if np.isfinite(v):
                off = span * 0.03 * (1 if v >= 0 else -1)
                ax.text(i, v + off, _fmt(v), ha="center", va="bottom" if v >= 0 else "top", fontsize=8,
                        color=TEXT_2)
    ax.axhline(0, color=BORDER, lw=0.8, zorder=1)
    ax.tick_params(axis="x", length=0)


def plot_base_rate(base: pd.Series, title: str = "Share of the universe beating SPY", horizon: int = 12):
    """整个股票池每个评级日跑赢 SPY 的比例：随机分档时每一档都是这个数。
    细线是每个评级日，粗线是 12 个评级日的移动平均；虚线是全期平均；2021 年起的一段加浅灰底。"""
    x = pd.to_datetime(base.index)
    s = pd.Series(base.to_numpy(float), index=x)
    with plt.rc_context(STYLE):
        fig, ax = _figure(figsize=(10, 3.4))
        _shade_recent(ax, x.max())
        sns.lineplot(x=x, y=s.to_numpy(), ax=ax, color=ACCENT, lw=1, alpha=0.45)
        roll = s.rolling(12, min_periods=6).mean()
        sns.lineplot(x=x, y=roll.to_numpy(), ax=ax, color=ACCENT, lw=2.2)
        ax.axhline(50, color=BORDER, lw=1)
        ax.axhline(s.mean(), color=TEXT, lw=1, ls=(0, (4, 3)))
        ax.annotate(f"Full-period mean {s.mean():.1f}%", (x[-1], s.mean()), xytext=(6, 3), textcoords="offset points",
                    fontsize=8.5, color=TEXT_2, va="bottom")
        ax.set_xlim(right=x[-1] + (x[-1] - x[0]) * 0.1)
        for when, label in ((s.idxmin(), "Low"), (s.idxmax(), "High")):
            ax.scatter([when], [s[when]], s=30, color=ACCENT, edgecolor=PANEL, linewidth=1.5, zorder=4)
            ax.annotate(f"{label} {s[when]:.1f}% ({when:%Y-%m})", (when, s[when]), xytext=(6, -3 if label == "Low" else 3),
                        textcoords="offset points", fontsize=8, color=TEXT_2, va="top" if label == "Low" else "bottom")
        ax.set_title(title)
        ax.set_ylabel(f"Share beating SPY over {_months(horizon)} (%)")
        ax.set_xlabel("")
        ax.set_ylim(max(0, s.min() - 8), min(100, s.max() + 8))
        _note(fig, "Thin line: each grading day; thick line: 12-grading-day moving average; light grey: 2021 onward (second period of the evaluation)")
        fig.tight_layout()
    return _done(fig)


def plot_random(rand: pd.DataFrame, grades: pd.DataFrame, horizon: int = 12):
    """随机分档：左边是主指标的分布（虚线是 95% 范围），右边是 t 的分布（t ≥ 2 那一侧是"碰巧过了 t 那一关"的）。
    grades：各次随机分档各档跑赢的比例，标在标题里（随机分档每一档都差不多）。"""
    lo, hi = rand["main"].quantile([0.025, 0.975])
    pass_t = (rand["main_t"] >= 2).mean() * 100
    avg = float(np.nanmean(grades.to_numpy())) if len(grades) else float("nan")
    with plt.rc_context(STYLE):
        fig, (ax1, ax2) = _figure(1, 2, figsize=(10, 3.4))
        sns.histplot(rand["main"], bins=40, ax=ax1, color=ACCENT, alpha=0.85, edgecolor=PANEL, linewidth=0.6)
        ax1.axvspan(lo, hi, color=SHADE, zorder=0, lw=0)
        for v in (lo, hi):
            ax1.axvline(v, color=TEXT, lw=1, ls=(0, (4, 3)))
        ax1.set_title(f"Main metric: {len(rand):,} random gradings")
        ax1.text(0.98, 0.95, f"95% range\n{lo:+.2f} … {hi:+.2f}", transform=ax1.transAxes, ha="right", va="top",
                 fontsize=8.5, color=TEXT_2)
        ax1.set_xlabel("S-grade share beating − universe share (pp)")
        ax1.set_ylabel("Count")
        t = rand["main_t"]
        sns.histplot(t, bins=40, ax=ax2, color=MUTED_2, alpha=0.85, edgecolor=PANEL, linewidth=0.6)
        sns.histplot(t[t >= 2], bins=np.histogram_bin_edges(t, 40), ax=ax2, color=ACCENT, edgecolor=PANEL,
                     linewidth=0.6)
        ax2.axvline(2, color=TEXT, lw=1, ls=(0, (4, 3)))
        ax2.text(2, ax2.get_ylim()[1] * 0.95, f"  t ≥ 2: {pass_t:.1f}%", fontsize=8.5, color=TEXT_2, va="top")
        ax2.set_title("Newey-West t of the main metric")
        ax2.set_xlabel("t")
        ax2.set_ylabel("")
        _suptitle(fig, f"Random gradings: every grade beats SPY about {avg:.1f}% of the time, main metric near 0")
        fig.tight_layout()
    return _done(fig)


def _label(name: str, r: dict) -> str:
    return f"{name}  {r['main']:+.1f} (t {r['main_t']:.1f})"


def plot_models(rows: dict, base: float, horizon: int = 12):
    """各模型（或因子）各档跑赢 SPY 的比例，画成热力图：一行一个模型，一列一档。
    格子里是跑赢的比例（%），颜色是它比股票池高多少（绿）或低多少（橙红）。行名后面是主指标和 t。
    rows：{名字: summarise 的数字}，按主指标从高到低排。"""
    order = sorted(rows, key=lambda k: -float(rows[k]["main"]))
    hit = pd.DataFrame({g: [float(rows[k][g]) for k in order] for g in GRADES}, index=[_label(k, rows[k]) for k in order])
    diff = hit - base
    lim = max(2.0, float(np.nanmax(np.abs(diff.to_numpy()))))
    with plt.rc_context(STYLE):
        fig, ax = _figure(figsize=(7.5, 0.5 * len(order) + 1.6))
        sns.heatmap(diff, ax=ax, cmap=GRADE_CMAP, center=0, vmin=-lim, vmax=lim, annot=_annot(hit, 1), fmt="",
                    annot_kws={"fontsize": 8.5}, linewidths=2, linecolor=PANEL,
                    cbar_kws={"label": "Above / below the universe (pp)", "shrink": 0.8})
        ax.set_xlabel("")
        ax.set_ylabel("")
        ax.tick_params(axis="both", length=0)
        ax.xaxis.tick_top()
        ax.set_yticklabels(ax.get_yticklabels(), rotation=0, color=TEXT)
        ax.grid(False)
        ax.set_title(f"Share beating SPY over {horizon} months by grade (%); universe {base:.1f}%", pad=24)
        _note(fig, "Row labels: main metric (S grade − universe, pp) and t; sorted by main metric, high to low")
        fig.tight_layout()
    return _done(fig)


def plot_forest(rows: dict, noise: tuple[float, float] | None = None,
                title: str = "Main metric with 95% interval (S-grade share beating SPY − universe share)"):
    """每个模型（或因子）一行：点是主指标，横线是 ±1.96 个 Newey-West 标准误（main / t）；实心点 = 过线。
    noise：随机分档主指标的 95% 范围，画成灰带。rows：{名字: summarise 的数字}。"""
    order = sorted(rows, key=lambda k: float(rows[k]["main"]))
    y = np.arange(len(order))
    main = np.array([float(rows[k]["main"]) for k in order])
    se = np.abs(main / np.array([float(rows[k]["main_t"]) for k in order]))
    passed = np.array([rows[k].get("过线") == "是" or rows[k].get("passed") is True for k in order])
    with plt.rc_context({**STYLE, "axes.grid.axis": "x"}):
        fig, ax = _figure(figsize=(8, 0.42 * len(order) + 1.4))
        if noise is not None:
            ax.axvspan(noise[0], noise[1], color=SHADE, zorder=0, lw=0)
        ax.axvline(0, color=BORDER, lw=1)
        ax.hlines(y, main - 1.96 * se, main + 1.96 * se, color=ACCENT, lw=2, zorder=2)
        ax.scatter(main[passed], y[passed], s=64, color=ACCENT, edgecolor=PANEL, linewidth=1.5, zorder=3, label="Passes")
        ax.scatter(main[~passed], y[~passed], s=64, color=PANEL, edgecolor=ACCENT, linewidth=1.8, zorder=3,
                   label="Does not pass")
        for yi, m, s, k in zip(y, main, se, order, strict=True):
            ax.text(m + 1.96 * s, yi, f"  {m:+.1f} (t {rows[k]['main_t']:.1f})", va="center", fontsize=8, color=TEXT_2)
        ax.set_yticks(y, order, color=TEXT)
        ax.tick_params(axis="y", length=0)
        ax.set_xlabel("Percentage points")
        ax.set_title(title)
        ax.legend(loc="lower right", ncol=2)
        right = float(np.nanmax(main + 1.96 * se))
        ax.set_xlim(right=right + (right - float(np.nanmin(main - 1.96 * se))) * 0.25)
        if noise is not None:
            _note(fig, f"Grey band: 95% range of random gradings ({noise[0]:+.2f} … {noise[1]:+.2f}); bars: ±1.96 standard errors; "
                       "passing also requires both periods > 0")
        fig.tight_layout()
    return _done(fig)


def plot_yearly_main(evs: dict):
    """主指标按评级的年份平均。一个模型画柱（正绿负橙红，2021 年起浅灰底）；几个模型画成"模型 × 年份"的热力图。
    evs：{名字: evaluate 的结果}。"""
    years = {k: ev["main"].groupby(pd.DatetimeIndex(ev["main"].index).year).mean() for k, ev in evs.items()}
    with plt.rc_context(STYLE):
        if len(evs) == 1:
            (name, y), = years.items()
            fig, ax = _figure(figsize=(10, 3.2))
            _shade_recent(ax, int(y.index.max()), as_year=True)
            ax.bar(y.index, y.to_numpy(), color=[UP if v >= 0 else DOWN for v in y.to_numpy()], width=0.72)
            ax.axhline(0, color=BORDER, lw=1)
            for xi, v in zip(y.index, y.to_numpy(), strict=True):
                ax.text(xi, v + (0.3 if v >= 0 else -0.3), _fmt(v, 1, sign=True), ha="center", va="bottom" if v >= 0 else "top",
                        fontsize=7.5, color=TEXT_2)
            ax.set_xticks(y.index, [str(v) for v in y.index], rotation=0)
            ax.tick_params(axis="x", length=0)
            ax.set_ylabel("Percentage points")
            ax.set_title(f"{name}: main metric by grading year (S-grade share beating SPY − universe share)")
            _note(fig, "Light grey: 2021 onward (second period of the evaluation)")
        else:
            table = pd.DataFrame(years).T
            lim = max(2.0, float(np.nanpercentile(np.abs(table.to_numpy()), 95)))
            fig, ax = _figure(figsize=(11, 0.45 * len(table) + 1.6))
            sns.heatmap(table, ax=ax, cmap=GRADE_CMAP, center=0, vmin=-lim, vmax=lim, annot=_annot(table, 0, sign=True), fmt="",
                        annot_kws={"fontsize": 7.5}, linewidths=1.5, linecolor=PANEL,
                        cbar_kws={"label": "Percentage points", "shrink": 0.8})
            ax.set_xlabel("")
            ax.set_ylabel("")
            ax.tick_params(axis="both", length=0)
            ax.set_yticklabels(ax.get_yticklabels(), rotation=0, color=TEXT)
            ax.set_xticklabels(ax.get_xticklabels(), rotation=0)
            ax.grid(False)
            ax.axvline(list(table.columns).index(SPLIT.year) if SPLIT.year in table.columns else len(table.columns),
                       color=TEXT, lw=1.2)
            ax.set_title("Main metric by grading year (S-grade share beating SPY − universe share, pp)")
            _note(fig, "Left of the vertical line: 2008–2020; right: 2021 onward (the two periods of the evaluation)")
        fig.tight_layout()
    return _done(fig)


def plot_grade_returns(table: pd.DataFrame, title: str = "12-month excess return over SPY by grade"):
    """各档的收益，按时段分开画：一行一种量（列的第二层，比如"超额 %""超额中位数 %"），一列一个时段（列的第一层）。
    table：行是 S … D，列是 (时段, 量) 两层。"""
    periods = list(dict.fromkeys(table.columns.get_level_values(0)))
    measures = list(dict.fromkeys(table.columns.get_level_values(1)))
    with plt.rc_context(STYLE):
        fig, axes = _figure(len(measures), len(periods), figsize=(3.4 * len(periods), 2.6 * len(measures)),
                            sharey="row", squeeze=False)
        for i, m in enumerate(measures):
            for j, p in enumerate(periods):
                ax = axes[i, j]
                _grade_bars(ax, table[(p, m)].reindex(GRADES).to_numpy())
                ax.set_title(f"{p}: {m}", fontsize=9.5)
            axes[i, 0].set_ylabel(m)
            lo, hi = axes[i, 0].get_ylim()
            pad = (hi - lo) * 0.08
            axes[i, 0].set_ylim(lo - pad, hi + pad)
        _suptitle(fig, title)
        fig.tight_layout()
    return _done(fig)


def plot_tilt(share: pd.DataFrame, pool: pd.DataFrame, title: str = "S-grade sector overweight vs. the universe (pp)"):
    """S 档里各行业的占比减去股票池里的占比，画成"行业 × 年份"的热力图：蓝 = 超配，玫红 = 低配。
    share、pool：行是年份，列是行业，值是占比（%）。行业按全期平均超配从高到低排。"""
    tilt = (share - pool.reindex(columns=share.columns).fillna(0)).T
    tilt = tilt.loc[tilt.mean(axis=1).sort_values(ascending=False).index]
    lim = max(5.0, float(np.nanpercentile(np.abs(tilt.to_numpy()), 97)))
    with plt.rc_context(STYLE):
        fig, ax = _figure(figsize=(11, 0.42 * len(tilt) + 1.6))
        sns.heatmap(tilt, ax=ax, cmap=TILT_CMAP, center=0, vmin=-lim, vmax=lim, annot=_annot(tilt, 0, sign=True), fmt="",
                    annot_kws={"fontsize": 7.5}, linewidths=1.5, linecolor=PANEL,
                    cbar_kws={"label": "Percentage points", "shrink": 0.8})
        ax.set_xlabel("")
        ax.set_ylabel("")
        ax.tick_params(axis="both", length=0)
        ax.set_yticklabels(ax.get_yticklabels(), rotation=0, color=TEXT)
        ax.set_xticklabels(ax.get_xticklabels(), rotation=0)
        ax.grid(False)
        ax.set_title(title)
        _note(fig, "Each cell = the sector's share in the S grade that year − its share in the universe; sectors sorted by full-period overweight")
        fig.tight_layout()
    return _done(fig)


def plot_lines(series: dict, title: str, ylabel: str, note: str | None = None):
    """几条按时间的线（最多三条），纵轴从 0 起；两条以上时线尾直接标名字。第一条用强调色，第二条用正文色，第三条用灰。
    series：{名字: Series（索引是年份或日期）}。"""
    colors = [ACCENT, TEXT, MUTED_2]
    with plt.rc_context(STYLE):
        fig, ax = _figure(figsize=(10, 3.2))
        for (name, s), color in zip(series.items(), colors, strict=False):
            s = s.dropna()
            ax.plot(s.index, s.to_numpy(), color=color, lw=2 if color == ACCENT else 1.6, marker="o", ms=4,
                    markeredgecolor=PANEL, markeredgewidth=1)
            if len(series) > 1:                                 # 只有一条线时标题已经说了是什么，不再标名字
                ax.annotate(f" {name} {s.iloc[-1]:.0f}", (s.index[-1], s.iloc[-1]), fontsize=8.5, color=TEXT_2,
                            va="center")
        ax.set_title(title)
        ax.set_ylabel(ylabel)
        ax.set_xlabel("")
        ax.margins(x=0.08)
        ax.set_ylim(bottom=0)                                   # 占比、比例从 0 画起，不放大小起伏
        idx = next(iter(series.values())).index
        if pd.api.types.is_integer_dtype(idx):
            ax.set_xticks(idx[:: max(1, len(idx) // 9)])
            ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}"))
        if note:
            _note(fig, note)
        fig.tight_layout()
    return _done(fig)


def plot_decay(curve: pd.DataFrame, noise: dict | None = None,
               title: str = "Main metric by horizon (S-grade share beating SPY − universe share)"):
    """因子的衰减曲线：每个因子一张小图，横轴是 horizon。curve：每行 factor、horizon、main、main_t、passed。
    竖线 = ±1.96 个 Newey-West 标准误（main / t），离开 0 大约就是 t ≥ 2；实心点 = 过线。
    noise：{horizon: (lo, hi)}，随机分档的 95% 范围，画成灰带。"""
    names = list(dict.fromkeys(curve["factor"]))
    hs = sorted(curve["horizon"].unique())
    xs = {h: i for i, h in enumerate(hs)}
    cols = 4
    rows_n = (len(names) + cols - 1) // cols
    with plt.rc_context(STYLE):
        fig, axes = _figure(rows_n, cols, figsize=(11, 2.9 * rows_n), squeeze=False, sharey=True)
        for ax, name in zip(axes.ravel(), names, strict=False):
            c = curve[curve["factor"] == name].sort_values("horizon")
            x = np.array([xs[h] for h in c["horizon"]])
            y = c["main"].to_numpy(float)
            se = np.abs(y / c["main_t"].to_numpy(float))
            if noise:
                ax.fill_between(range(len(hs)), [noise[h][0] for h in hs], [noise[h][1] for h in hs], color=SHADE,
                                lw=0, zorder=0)
            ax.axhline(0, color=BORDER, lw=1)
            ax.errorbar(x, y, yerr=1.96 * se, color=ACCENT, lw=1.6, capsize=3, elinewidth=1, zorder=2)
            passed = c["passed"].to_numpy(bool)
            ax.scatter(x[passed], y[passed], s=42, color=ACCENT, edgecolor=PANEL, linewidth=1.2, zorder=3)
            ax.scatter(x[~passed], y[~passed], s=42, facecolor=PANEL, edgecolor=ACCENT, linewidth=1.4, zorder=3)
            for xi, yi, ti in zip(x, y, c["main_t"].to_numpy(float), strict=True):
                ax.annotate(f"t {ti:+.1f}", (xi, yi), xytext=(5, 4), textcoords="offset points", fontsize=7.5,
                            color=TEXT_2)
            ax.set_xticks(range(len(hs)), [f"{h}m" for h in hs])
            ax.set_title(name, fontsize=9.5)
        for ax in axes.ravel()[len(names):]:
            ax.axis("off")
        for r in range(rows_n):
            axes[r, 0].set_ylabel("S minus universe (pp)")
        _suptitle(fig, title)
        _note(fig, "Bars: ±1.96 standard errors; filled dots: passes; grey band: 95% range of random gradings")
        fig.tight_layout()
    return _done(fig)


def _done(fig):
    """关掉 pyplot 对这张图的引用再返回：notebook 的内联显示不会再自动画一遍（不然每张图显示两次），
    返回的 Figure 放在格子最后一行照样显示，也能 savefig。"""
    plt.close(fig)
    return fig
