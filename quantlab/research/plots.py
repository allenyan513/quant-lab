"""Research charts (the ruler, model robustness). Drawn with seaborn, colours from the site's Terminal design system
(web/src/design/terminal.css).

Needs matplotlib and seaborn (dev dependencies, only in the research environment), so import this module only when you
need charts.
Every function returns a Figure and never calls plt.show(): put it on the last line of a notebook cell to display it;
tests can inspect it.

Colours:
- Grades S -> D: the same "green -> grey -> orange-red" as the site's grade badges (.grade-S ... .grade-D). The middle
  grey is lighter, and A and C are one step lighter than the ends;
  the five colours were checked with the dataviz validation script: adjacent grades are distinguishable under
  colour-blind and normal vision (delta E >= 9.5 / 15.1).
  A, B and C have under 3:1 contrast on white, so grade charts always label the letter and the value, not just the
  colour.
- Positive / negative (main metric above / below zero): the site's up / down colours --up / --down.
- Single series: the site's accent colour --accent; a comparison series uses the body text colour.
- Heatmaps: diverging colours with 0 as the midpoint (the two grade ends -> light grey); over- / under-weight uses blue
  <-> rose (no good/bad meaning, so no green or orange-red).
Fonts: CJK fonts (only ones installed on this machine); if none is found it falls back to the default font (CJK text
shows as boxes, but no error).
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

# Terminal design system colours (:root of web/src/design/terminal.css)
TEXT, TEXT_2, MUTED, MUTED_2 = "#101828", "#475467", "#5b6472", "#98a2b3"
BORDER, GRID, SHADE, PANEL = "#dde2ea", "#eef2f8", "#f4f6f9", "#ffffff"
ACCENT, UP, DOWN, MAGENTA = "#1f5eff", "#0f7b4f", "#c2410c", "#c11574"
GRADE_COLORS = dict(zip(GRADES, ["#0f7b4f", "#4dad80", "#aeb5c1", "#e8834f", "#c2410c"], strict=True))
GRADE_TEXT = {"S": "#ffffff", "A": TEXT, "B": TEXT, "C": TEXT, "D": "#ffffff"}
GRADE_CMAP = LinearSegmentedColormap.from_list("grade", [DOWN, "#e8834f", SHADE, "#4dad80", UP])     # negative -> positive
TILT_CMAP = LinearSegmentedColormap.from_list("tilt", [MAGENTA, "#e7a3c6", SHADE, "#8fadff", ACCENT])
BLUE, RED, INK = ACCENT, DOWN, TEXT                               # old names, may still be used in notebooks

CJK_FONTS = ["PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei"]
_INSTALLED = {f.name for f in font_manager.fontManager.ttflist}
# list only fonts installed on this machine: matplotlib logs one line per missing font on every draw
FONTS = [f for f in CJK_FONTS if f in _INSTALLED] + ["DejaVu Sans"]
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)   # do not print the missing-font-weight notice (it falls back to a nearby weight)

STYLE = {
    **sns.axes_style("white"),
    "figure.dpi": 110, "figure.facecolor": PANEL, "axes.facecolor": PANEL, "savefig.facecolor": PANEL,
    "font.size": 9.5,
    # Put the font in font.family (a concrete font name), not font.sans-serif: text objects record font.family when
    # created,
    # and a notebook draws after the rc_context has exited; with sans-serif it would look up the defaults then and CJK
    # turns into boxes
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
    """Numbers on a chart: anything that rounds to 0 has no minus sign (never shows "-0.0")."""
    if not np.isfinite(v):
        return ""
    text = f"{v:+.{digits}f}" if sign else f"{v:.{digits}f}"
    return f"{0:.{digits}f}" if float(text) == 0 else text


def _annot(table: pd.DataFrame, digits: int = 0, sign: bool = False) -> np.ndarray:
    return np.vectorize(lambda v: _fmt(v, digits, sign))(table.to_numpy(dtype=float))


def _figure(*args, **kw):
    """Create a figure under STYLE. The caller uses it inside `with plt.rc_context(STYLE)`."""
    return plt.subplots(*args, **kw)


def _note(fig, text: str) -> None:
    """A line of small grey caption text under the chart."""
    fig.text(0.01, -0.02, text, ha="left", va="top", fontsize=8, color=MUTED)


def _suptitle(fig, text: str) -> None:
    fig.suptitle(text, x=0.01, ha="left", fontsize=11, fontweight="bold", color=TEXT)


def _shade_recent(ax, x_max, as_year: bool = False) -> None:
    """Shade the span from 2021 onward light grey (the second segment of the ruler)."""
    start = SPLIT.year - 0.5 if as_year else pd.Timestamp(SPLIT)
    if x_max >= (SPLIT.year if as_year else pd.Timestamp(SPLIT)):
        end = x_max + 0.5 if as_year else x_max
        ax.axvspan(start, end, color=SHADE, zorder=0, lw=0)


def _grade_bars(ax, values, labels=True, baseline=None) -> None:
    """One group of S -> D bars: grade colours, value labelled on top. baseline: draw a dashed line for comparison (e.g.
    the stock pool)."""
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
    """Share of the whole stock pool beating SPY on each rating date: with random grading every grade equals this
    number.
    Thin line = each rating date, thick line = 12-rating-date moving average; dashed = full-period average; the span
    from 2021 onward is shaded light grey."""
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
    """Random grading: left is the distribution of the main metric (dashed lines = 95% range), right is the distribution
    of t (the side with t >= 2 is the "passed the t test by luck" part).
    grades: the share beating SPY in each grade over the random draws, shown in the title (with random grading every
    grade is about the same)."""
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
    """Share of each grade beating SPY for each model (or factor), as a heatmap: one row per model, one column per
    grade.
    Cells show the share beating (%), coloured by how much higher (green) or lower (orange-red) it is than the stock
    pool. The row label ends with the main metric and t.
    rows: {name: summarise numbers}, sorted by main metric from high to low."""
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
    """One row per model (or factor): the dot is the main metric, the horizontal line is +-1.96 Newey-West standard
    errors (main / t); filled dot = passed.
    noise: the 95% range of the main metric under random grading, drawn as a grey band. rows: {name: summarise
    numbers}."""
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
    """Main metric averaged by rating year. One model draws bars (positive green, negative orange-red, light grey from
    2021); several models draw a "model x year" heatmap.
    evs: {name: evaluate result}."""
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
    """Returns by grade, split by period: one row per measure (second level of the columns, e.g. "excess %" "median
    excess %"), one column per period (first level).
    table: rows are S ... D, columns are two levels (period, measure)."""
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
    """Share of each industry in grade S minus its share in the stock pool, as an "industry x year" heatmap: blue =
    overweight, rose = underweight.
    share, pool: rows are years, columns are industries, values are shares (%). Industries are sorted by full-period
    overweight from high to low."""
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
    """A few lines over time (at most three), y axis starts at 0; with two or more lines the names are labelled at the
    line ends. The first uses the accent colour, the second the body text colour, the third grey.
    series: {name: Series (indexed by year or date)}."""
    colors = [ACCENT, TEXT, MUTED_2]
    with plt.rc_context(STYLE):
        fig, ax = _figure(figsize=(10, 3.2))
        for (name, s), color in zip(series.items(), colors, strict=False):
            s = s.dropna()
            ax.plot(s.index, s.to_numpy(), color=color, lw=2 if color == ACCENT else 1.6, marker="o", ms=4,
                    markeredgecolor=PANEL, markeredgewidth=1)
            if len(series) > 1:                                 # with one line the title already says what it is, so no name label
                ax.annotate(f" {name} {s.iloc[-1]:.0f}", (s.index[-1], s.iloc[-1]), fontsize=8.5, color=TEXT_2,
                            va="center")
        ax.set_title(title)
        ax.set_ylabel(ylabel)
        ax.set_xlabel("")
        ax.margins(x=0.08)
        ax.set_ylim(bottom=0)                                   # shares and ratios start at 0, do not magnify small wiggles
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
    """Factor decay curves: one small chart per factor, the x axis is horizon. curve: one row per factor, horizon, main,
    main_t, passed.
    Vertical line = +-1.96 Newey-West standard errors (main / t); leaving 0 means roughly t >= 2; filled dot = passed.
    noise: {horizon: (lo, hi)}, the 95% range under random grading, drawn as a grey band."""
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
    """Drop pyplot's reference to this figure and return it: the notebook inline display will not draw it again
    automatically (otherwise every chart shows twice),
    the returned Figure on the last line of a cell still displays, and can still savefig."""
    plt.close(fig)
    return fig
