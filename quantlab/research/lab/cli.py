"""ql lab：消融工具的命令行（docs/research-ablation.md 第 2 节）。由 quantlab/research/cli.py 挂上。

    ql lab ablate --add sue --horizon 3              # features 表里已有的列
    ql lab ablate --add-file research/cols/x.py      # 文件里用 @column / @market 登记的列
    ql lab presets                                   # 有哪些预设

图存在这次运行的目录里（data/runs/<运行编号>/figures/）。lightgbm、matplotlib 是开发依赖，用到时才导入。
"""
import sys


def register(subparsers) -> None:
    lab = subparsers.add_parser("lab", help="消融工具：加一列，自动和不加比").add_subparsers(
        dest="lab_command", required=True)
    a = lab.add_parser("ablate", help="跑一次消融")
    a.add_argument("--add", action="append", default=[], help="features 表里的列（可以写多次）")
    a.add_argument("--add-file", action="append", default=[], help="写了 @column / @market 的 .py 文件（可以写多次）")
    a.add_argument("--horizon", type=int, default=3, help="几个月（默认 3）")
    a.add_argument("--preset", default="binary_v1")
    a.add_argument("--grid", choices=["M", "D"], default="M")
    a.add_argument("--no-curve", action="store_true", help="不画学习曲线（快一些）")
    a.add_argument("--no-figures", action="store_true", help="不存图")
    a.set_defaults(func=_ablate)
    p = lab.add_parser("presets", help="列出预设")
    p.set_defaults(func=_presets)


def _ablate(args, settings) -> int:
    from quantlab.data.store import Store

    from . import ablate

    if not args.add and not args.add_file:
        print("至少要 --add 或 --add-file 一个", file=sys.stderr)
        return 2
    store = Store(settings.data_root)
    r = ablate(args.add, add_files=args.add_file, horizon=args.horizon, preset=args.preset, grid=args.grid,
               store=store, settings=settings, curve=not args.no_curve)
    print(r.headline())
    print()
    print(r.summary().to_string(float_format=lambda v: f"{v:+.2f}"))
    if r.comparison.short is not None:
        print("\n短期评级的规则：")
        print(r.comparison.short.to_string(float_format=lambda v: f"{v:.2f}"))
    if r.run_id and not args.no_figures:
        out = store.root / "runs" / r.run_id / "figures"
        out.mkdir(parents=True, exist_ok=True)
        for name, fig in r.figures().items():
            fig.savefig(out / f"{name}.png", dpi=130, bbox_inches="tight")
        print(f"\n图：{out}")
    print(f"登记：{r.run_id}")
    return 0


def _presets(args, settings) -> int:
    from .presets import PRESETS

    for p in PRESETS.values():
        print(f"{p.name}  {p.description}")
        print(f"    基准特征 {', '.join(p.features)}；目标 {p.objective}；{p.rounds} 棵树；种子 {list(p.seeds)}；"
              f"测试年从 {p.first_test_year} 起")
    return 0
