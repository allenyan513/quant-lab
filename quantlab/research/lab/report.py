"""消融报告的图（docs/research-ablation.md 第 6 节）。样式用 quantlab/research/plots.py（Terminal 设计系统的颜色）。

    figures(r) -> {名字: Figure}：
      yearly      每年"加了 − 基准"的主指标
      deciles     两边按分数分十组的跑赢比例
      shape       新列的形状：股票列画偏依赖图；市场序列画"不同市场环境下，模型偏向哪类股票"
      importance  加了以后的模型里，每年各特征的重要性（新列标出来）
      curve       学习曲线：训练用过的日子 vs 没见过的年份，两边各一张
      profile     S 档画像：在每个特征上的平均名次，和超额收益的平均数 / 中位数
"""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

from .. import plots as P
from ..panel import SPLIT


def figures(r) -> dict:
    out = {"yearly": yearly(r), "deciles": deciles(r)}
    shape = shape_figure(r)
    if shape is not None:
        out["shape"] = shape
    out["importance"] = importance(r)
    if len(r.add_fit.curve) and len(r.base_fit.curve):
        out["curve"] = curve(r)
    out["profile"] = profile(r)
    return out


def _done(fig):
    plt.close(fig)
    return fig


def yearly(r):
    d = r.comparison.diff
    y = d.groupby(pd.DatetimeIndex(d.index).year).mean()
    with plt.rc_context(P.STYLE):
        fig, ax = plt.subplots(figsize=(10, 3.2))
        if int(y.index.max()) >= SPLIT.year:
            ax.axvspan(SPLIT.year - 0.5, y.index.max() + 0.5, color=P.SHADE, zorder=0, lw=0)
        ax.bar(y.index, y.to_numpy(), color=[P.UP if v >= 0 else P.DOWN for v in y.to_numpy()], width=0.72)
        ax.axhline(0, color=P.BORDER, lw=1)
        for xi, v in zip(y.index, y.to_numpy(), strict=True):
            ax.text(xi, v + (0.15 if v >= 0 else -0.15), f"{v:+.1f}", ha="center", va="bottom" if v >= 0 else "top",
                    fontsize=7.5, color=P.TEXT_2)
        ax.set_xticks(y.index, [str(v) for v in y.index])
        ax.tick_params(axis="x", length=0)
        pad = max(0.4, (y.max() - y.min()) * 0.15)              # 柱外的数字不压到坐标轴的年份上
        ax.set_ylim(min(0.0, y.min()) - pad, max(0.0, y.max()) + pad)
        ax.set_ylabel("百分点")
        c = r.comparison
        ax.set_title(f"加了 {', '.join(r.added)} 以后，主指标每年变了多少（平均 {c.diff_mean:+.2f}，t {c.diff_t:.2f}）")
        fig.text(0.01, -0.02, "绿 = 加了更好，橙红 = 加了更差；浅灰底：2021 年起", fontsize=8, color=P.MUTED)
        fig.tight_layout()
    return _done(fig)


def _deciles(panel, score, h):
    t = pd.DataFrame({"date": panel["date"], "s": score, "beat": panel[f"beat_{h}m"]}).dropna()
    t["g"] = (t.groupby("date")["s"].rank(pct=True) * 10).clip(upper=9.999).astype(int) + 1
    return t.groupby("g")["beat"].mean() * 100


def deciles(r):
    h, base = r.horizon, float(r.comparison.base["base"])
    with plt.rc_context(P.STYLE):
        fig, axes = plt.subplots(1, 2, figsize=(12, 3.6), sharey=True)
        for ax, (name, s) in zip(axes, {"基准": r.base_fit.score, "加了以后": r.add_fit.score}.items(), strict=True):
            q = _deciles(r.panel, s.loc[r.panel.index], h)
            ax.bar(q.index, q, color=[P.UP if v >= base else P.DOWN for v in q], width=0.7)
            ax.axhline(base, color=P.TEXT, lw=1, ls="--")
            for x, v in q.items():
                ax.text(x, v + 0.3, f"{v:.0f}", ha="center", fontsize=8, color=P.TEXT_2)
            ax.set_ylim(base - 10, base + 8)
            ax.set_xticks(range(1, 11))
            ax.set_xlabel("分数分组（1 = 最低，10 = 最高）")
            ax.set_title(name)
        axes[0].set_ylabel(f"{h} 个月跑赢 SPY 的比例（%）")
        fig.suptitle(f"按分数分十组；虚线 = 股票池 {base:.1f}%", x=0.01, ha="left", fontweight="bold")
        fig.tight_layout()
    return _done(fig)


def shape_figure(r):
    """股票列：偏依赖图；市场序列：不同市场环境下，模型偏向每个基准特征高的还是低的。"""
    fit = r.add_fit
    if not fit.models or fit.last_train.empty:
        return None
    sample = fit.last_train.sample(min(3000, len(fit.last_train)), random_state=0)
    cols = list(r.stock_added) + list(r.market_added)
    with plt.rc_context(P.STYLE):
        fig, axes = plt.subplots(1, len(cols), figsize=(4.6 * len(cols) + 1, 3.6), squeeze=False)
        for ax, name in zip(axes[0], cols, strict=True):
            if name in r.stock_added:
                from .train import partial_dependence
                s = partial_dependence(fit.models, sample, name, grid=np.linspace(0.02, 0.98, 25))
                ax.plot(s.index, s.to_numpy(), color=P.ACCENT, lw=2)
                ax.axhline(0, color=P.BORDER, lw=1)
                ax.set_xlabel(f"{name} 的名次（0 = 最低，1 = 最高）")
                ax.set_ylabel("分数（相对平均）")
                ax.set_title(f"{name}：模型怎么用它")
            else:
                _regimes(ax, r, name)
        fig.tight_layout()
    return _done(fig)


def _regimes(ax, r, name):
    """市场序列按评级日分三档（低 / 中 / 高）；每档里，每个基准特征"前 20% − 后 20%"的平均分数差（名次）。"""
    panel = r.panel
    score = r.add_fit.score.loc[panel.index]
    day_value = panel.groupby("date")[name].first()
    tercile = pd.qcut(day_value.rank(method="first"), 3, labels=["低", "中", "高"])
    srank = score.groupby(panel["date"]).rank(pct=True)
    rows = {}
    for f in r.preset.features:
        fr = panel.groupby("date")[f].rank(pct=True)
        hi, lo = srank[fr >= 0.8].groupby(panel["date"]).mean(), srank[fr <= 0.2].groupby(panel["date"]).mean()
        gap = (hi - lo).rename("gap").to_frame().join(tercile.rename("t"))
        rows[f] = gap.groupby("t", observed=False)["gap"].mean()
    t = pd.DataFrame(rows).T
    sns.heatmap(t, ax=ax, cmap=P.GRADE_CMAP, center=0, annot=True, fmt="+.2f", annot_kws={"fontsize": 8},
                linewidths=1, linecolor=P.PANEL, cbar=False)
    ax.set_xlabel(f"{name} 的高低（按评级日分三档）")
    ax.set_ylabel("")
    ax.set_title(f"{name}：不同环境下模型偏向哪类股票")
    ax.tick_params(axis="both", length=0)


def importance(r):
    imp = r.add_fit.importance
    order = list(imp.mean().sort_values(ascending=False).index)
    with plt.rc_context(P.STYLE):
        fig, ax = plt.subplots(figsize=(11, 0.42 * len(order) + 1.6))
        sns.heatmap(imp[order].T, ax=ax, cmap="Blues", annot=True, fmt=".0f", annot_kws={"fontsize": 7.5},
                    linewidths=1, linecolor=P.PANEL, cbar_kws={"label": "%"})
        labels = [f"★ {t.get_text()}" if t.get_text() in r.added else t.get_text() for t in ax.get_yticklabels()]
        ax.set_yticklabels(labels, rotation=0)
        ax.set_xlabel("测试年")
        ax.set_ylabel("")
        ax.set_title("加了以后的模型：每年各特征的重要性（每年合计 100%，★ = 新加的）")
        fig.tight_layout()
    return _done(fig)


def curve(r):
    with plt.rc_context(P.STYLE):
        fig, axes = plt.subplots(1, 2, figsize=(11, 3.4), sharey=True)
        for ax, (name, fit) in zip(axes, {"基准": r.base_fit, "加了以后": r.add_fit}.items(), strict=True):
            c = fit.curve.groupby("trees")[["seen", "unseen"]].mean()
            ax.plot(c.index, c["seen"], marker="o", color=P.ACCENT, lw=2, label="训练用过的日子")
            ax.plot(c.index, c["unseen"], marker="o", color=P.TEXT, lw=2, label="没见过的那一年")
            ax.axhline(0, color=P.BORDER, lw=1)
            ax.set_xscale("log")
            ax.set_xticks(list(c.index), [str(k) for k in c.index])
            ax.set_xlabel("树的棵数")
            ax.set_title(name)
        axes[0].set_ylabel("主指标（百分点）")
        axes[0].legend(loc="upper left")
        fig.suptitle("学习曲线：两条线差得越远，越是在死记硬背", x=0.01, ha="left", fontweight="bold")
        fig.tight_layout()
    return _done(fig)


def profile(r):
    h, panel = r.horizon, r.panel
    feats = list(r.preset.features) + list(r.stock_added)
    ranks = panel.groupby("date")[feats].rank(pct=True)
    prof, ret = {}, {}
    for name, s in {"基准": r.base_fit.score, "加了以后": r.add_fit.score}.items():
        s = s.loc[panel.index]
        top = s.groupby(panel["date"]).rank(pct=True, ascending=False) <= 0.1
        prof[name] = ranks[top].mean()
        e = panel.loc[top, f"excess_{h}m"] * 100
        ret[f"{name} 的 S 档"] = {"平均数": e.mean(), "中位数": e.median()}
    e = panel[f"excess_{h}m"] * 100
    ret["股票池"] = {"平均数": e.mean(), "中位数": e.median()}
    prof, ret = pd.DataFrame(prof).T, pd.DataFrame(ret).T
    with plt.rc_context(P.STYLE):
        fig, (a, b) = plt.subplots(1, 2, figsize=(14, 3.4), gridspec_kw={"width_ratios": [1.7, 1]})
        sns.heatmap(prof, ax=a, cmap=P.GRADE_CMAP, center=0.5, vmin=0.15, vmax=0.85, annot=True, fmt=".2f",
                    annot_kws={"fontsize": 8}, linewidths=1.5, linecolor=P.PANEL, cbar=False)
        a.set_title("S 档在每个特征上的平均名次（0.5 = 股票池）")
        a.tick_params(axis="both", length=0)
        a.set_xticklabels([f"★ {n}" if n in r.added else n for n in prof.columns], rotation=30, ha="right")
        y = np.arange(len(ret))
        b.barh(y - 0.2, ret["平均数"], height=0.38, color=P.ACCENT, label="平均数")
        b.barh(y + 0.2, ret["中位数"], height=0.38, color=P.TEXT_2, label="中位数")
        b.axvline(0, color=P.BORDER, lw=1)
        b.set_yticks(y, ret.index)
        b.invert_yaxis()
        b.set_xlabel(f"{h} 个月超额收益（%）")
        b.set_title("S 档的超额收益：平均数 vs 中位数")
        b.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=2)
        fig.tight_layout()
    return _done(fig)
