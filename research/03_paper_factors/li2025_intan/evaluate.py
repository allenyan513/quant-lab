"""第 6、7 步：回测和压力测试。读 build.py 算好的 INTAN，配上平台的答案（load_panel），量三样东西：

1. 论文的交易规则：每月按 INTAN 五分组，等权，高组 − 低组，扣手续费和滑点（单边 10bp）。
2. 平台的尺子：12 个月 S/A/B/C/D 分档，S 档跑赢 SPY 的比例 − 股票池的比例（长期评级的过线标准）。
3. 压力测试：手续费翻倍、市值加权、只看大盘 / 小盘、去掉科技和医疗、按年调仓（论文的做法）、
   三分组 / 十分组、两个简化公式（不做回归、只用研发）。

时段：2008–2022 和论文样本重叠；2023 起是论文样本以外；2025-06 起是论文公开以后（只有 1 个月的答案够长）。

    QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/evaluate.py INTAN.parquet OUTDIR
"""
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from quantlab.core.settings import load  # noqa: E402
from quantlab.data.store import Store  # noqa: E402
from quantlab.research.grading import evaluate, newey_west_t, summarise  # noqa: E402
from quantlab.research.panel import load_panel  # noqa: E402
from quantlab.research.plots import STYLE  # noqa: E402

PAPER_END = pd.Timestamp("2023-01-01")          # 论文样本到 2022-12
PUBLISHED = pd.Timestamp("2025-06-01")          # arXiv 2025-05-22
COST = 0.0010                                   # 单边 10bp：佣金 + 滑点
OTHERS = ["gross_profitability", "roic", "earnings_yield", "low_volatility", "momentum_12_1"]


def periods(s: pd.Series) -> dict:
    """一个按月的序列在三个时段的均值和 t。"""
    out = {}
    for name, m in {"全部": slice(None), "2008–2022（和论文重叠）": s.index < PAPER_END,
                    "2023 起（论文样本外）": s.index >= PAPER_END, "2025-06 起（公开后）": s.index >= PUBLISHED}.items():
        x = s[m].dropna()
        out[name] = {"mean": float(x.mean()) if len(x) else None, "t": _f(newey_west_t(x, 3)), "n": int(len(x))}
    return out


def _f(v):
    return None if v is None or not np.isfinite(v) else float(v)


def long_short(d: pd.DataFrame, col: str, groups: int = 5, weight: str = "ew", cost: float = COST,
               annual: bool = False) -> pd.Series:
    """每月按 col 分 groups 组，最高组 − 最低组的月收益，扣掉换手 × 单边成本。annual=True：每年 1 月分组，持有 12 个月。"""
    x = d.dropna(subset=[col, "ret_1m"]).copy()
    x["g"] = x.groupby("date")[col].transform(lambda v: pd.qcut(v.rank(method="first"), groups, labels=False))
    if annual:
        jan = x[x["date"].dt.month == 1][["sid", "date", "g"]]
        jan = jan.assign(year=jan["date"].dt.year).drop(columns="date")
        x = x.drop(columns="g").assign(year=x["date"].dt.year).merge(jan, on=["sid", "year"])
    x["w0"] = x["market_cap"] if weight == "vw" else 1.0
    rows = []
    prev = {}
    for date, g in x.groupby("date"):
        r, turn = 0.0, 0.0
        for leg, sign in ((groups - 1, 1), (0, -1)):
            m = g[g["g"] == leg]
            w = (m["w0"] / m["w0"].sum()).set_axis(m["sid"])
            r += sign * float((w * m["ret_1m"].to_numpy()).sum())
            old = prev.get(leg, pd.Series(dtype=float))
            turn += float(w.sub(old, fill_value=0).abs().sum())
            prev[leg] = w
        rows.append((date, r - cost * turn, turn))
    s = pd.DataFrame(rows, columns=["date", "ret", "turn"]).set_index("date")
    s = s.iloc[1:]                                    # 第一个月是建仓，换手不算
    s.attrs["turnover"] = float(s["turn"].mean())
    return s["ret"]


def ruler(d: pd.DataFrame, col: str) -> dict:
    ev = evaluate(d, d[col], horizon=12)
    r, checks = summarise(ev)
    main = ev["main"]
    main.index = pd.to_datetime(main.index)
    return {"main": _f(r["main"]), "main_t": _f(r["main_t"]), "S-D": _f(r["S-D"]), "S-D_t": _f(r["S-D_t"]),
            "过线": r["过线"], "护栏": r["护栏"], "coverage": _f(r["coverage"]), "changed": _f(r["changed"]),
            "by_period": {k: v for k, v in periods(main).items() if not k.startswith("2025")},
            "hit": {g: _f(r[g]) for g in "SABCD"}, "base": _f(r["base"])}, main


def main(src: str, outdir: str) -> int:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    store = Store(load().data_root)
    fac = pd.read_parquet(src)
    fac["date"] = pd.to_datetime(fac["date"])
    d = load_panel(store, horizons=(1, 12), columns=["market_cap", "universe_rank", *OTHERS])
    d["date"] = pd.to_datetime(d["date"])
    d = d.merge(fac[["date", "sid", "intan", "intan_raw", "rd_only", "sga_invest", "group", "sector"]],
                on=["date", "sid"], how="left")
    print(f"面板 {len(d)} 行，{d['date'].nunique()} 个评级日；INTAN 覆盖 {d['intan'].notna().mean():.1%}")
    res: dict = {"coverage": float(d["intan"].notna().mean()),
                 "coverage_by_sector": d.groupby("sector")["intan"].apply(lambda v: v.notna().mean()).round(3).to_dict()}

    # 和已有因子的相关性（每个评级日的秩相关，再平均）
    res["rank_corr"] = {c: float(d.groupby("date")[["intan", c]].apply(
        lambda g: g.corr(method="spearman").iloc[0, 1]).mean()) for c in OTHERS}

    # 1. 论文的规则
    base = long_short(d, "intan")
    res["paper_rule"] = {"turnover_per_month": base.attrs["turnover"], "periods": periods(base)}
    gross = long_short(d, "intan", cost=0.0)
    res["paper_rule_gross"] = periods(gross)
    q = d.dropna(subset=["intan", "ret_1m"]).copy()
    q["g"] = q.groupby("date")["intan"].transform(lambda v: pd.qcut(v.rank(method="first"), 5, labels=False))
    res["quintile_mean_ret"] = {
        name: (q[m].groupby(["date", "g"])["ret_1m"].mean().groupby("g").mean() * 100).round(3).tolist()
        for name, m in {"2008–2022": q["date"] < PAPER_END, "2023+": q["date"] >= PAPER_END}.items()}

    # 2. 平台的尺子
    res["ruler"], main_series = ruler(d, "intan")

    # 3. 压力测试
    big = d["universe_rank"] <= 1000
    no_tech = ~d["sector"].isin(["Technology", "Healthcare"])
    stress = {
        "基准：五分组 等权 单边10bp": base,
        "手续费翻倍（单边20bp）": long_short(d, "intan", cost=2 * COST),
        "手续费四倍（单边40bp）": long_short(d, "intan", cost=4 * COST),
        "市值加权": long_short(d, "intan", weight="vw"),
        "只看大盘（前1000）": long_short(d[big], "intan"),
        "只看小盘（1001–3000）": long_short(d[~big], "intan"),
        "去掉科技和医疗": long_short(d[no_tech], "intan"),
        "只看科技和医疗": long_short(d[~no_tech], "intan"),
        "按年调仓（论文的做法）": long_short(d, "intan", annual=True),
        "三分组": long_short(d, "intan", groups=3),
        "十分组": long_short(d, "intan", groups=10),
        "不做回归：(研发+全部SG&A)/资产": long_short(d, "intan_raw"),
        "只用研发/资产": long_short(d, "rd_only"),
        "只用SG&A投资部分（回归残差）": long_short(d, "sga_invest"),
    }
    res["stress"] = {k: periods(v) for k, v in stress.items()}
    res["ruler_variants"] = {c: ruler(d, c)[0] for c in ["intan_raw", "rd_only"]}

    (out / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    _plot(base, gross, main_series, out / "intan.png")
    _print(res)
    return 0


def _plot(net: pd.Series, gross: pd.Series, main: pd.Series, path: Path) -> None:
    with plt.rc_context(STYLE):
        fig, (a, b) = plt.subplots(2, 1, figsize=(8, 6.4), sharex=True)
        for s, label, ls in ((gross, "不扣成本", "--"), (net, "扣成本（单边 10bp）", "-")):
            a.plot((1 + s).cumprod(), ls, lw=1.4, label=label)
        a.axhline(1, color="0.6", lw=0.8)
        a.set_title("论文的规则：每月按 INTAN 五分组，高组 − 低组（等权），1 元的累计")
        a.legend(loc="upper left", frameon=False)
        yearly = main.groupby(main.index.year).mean()
        b.bar(pd.to_datetime([f"{y}-07-01" for y in yearly.index]), yearly.values, width=250,
              color=["#2f7d4f" if v > 0 else "#b4453a" for v in yearly.values])
        b.axhline(0, color="0.6", lw=0.8)
        b.set_title("平台的尺子：S 档一年后跑赢 SPY 的比例 − 股票池的比例（百分点，按评级年份平均）")
        for ax in (a, b):
            ax.axvline(PAPER_END, color="0.3", lw=0.8, ls=":")
            ax.axvline(PUBLISHED, color="0.3", lw=0.8, ls=":")
        a.text(PAPER_END, a.get_ylim()[1], " 论文样本结束", va="top", fontsize=8)
        a.text(PUBLISHED, a.get_ylim()[0], " 论文公开", va="bottom", fontsize=8)
        fig.tight_layout()
        fig.savefig(path)
        plt.close(fig)


def _print(res: dict) -> None:
    def line(name, p):
        cells = [f"{v['mean'] * 100:+.2f}% (t {v['t']:+.1f}, {v['n']}月)" if v["mean"] is not None and v["t"] is not None
                 else "—" for v in p.values()]
        print(f"  {name:<28}" + "  ".join(f"{c:<24}" for c in cells))
    print("\n多空月收益（高 − 低）：" + "  ".join(res["paper_rule"]["periods"]))
    line("不扣成本", res["paper_rule_gross"])
    for k, v in res["stress"].items():
        line(k, v)
    print(f"  每月换手（两条腿合计）{res['paper_rule']['turnover_per_month']:.2f}")
    print(f"五组平均月收益（低→高）：{res['quintile_mean_ret']}")
    r = res["ruler"]
    print(f"\n平台尺子（12 个月）：主指标 {r['main']:+.2f}（t {r['main_t']:+.2f}），S−D {r['S-D']:+.2f}（t {r['S-D_t']:+.2f}），"
          f"过线 {r['过线']}，护栏 {r['护栏']}，覆盖 {r['coverage']:.0f}%")
    for k, v in r["by_period"].items():
        print(f"  {k}: {v['mean']:+.2f}（t {_t(v['t'])}，{v['n']} 个评级日）")
    for c, v in res["ruler_variants"].items():
        print(f"  变体 {c}：主指标 {v['main']:+.2f}（t {v['main_t']:+.2f}），过线 {v['过线']}")
    print(f"\n和已有因子的秩相关：{ {k: round(v, 2) for k, v in res['rank_corr'].items()} }")


def _t(v):
    return "—" if v is None else f"{v:+.1f}"


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
