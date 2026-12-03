"""ql admin lab: the command line of the ablation tool. Mounted by quantlab/cli/research.py.

    ql admin lab ablate --add sue --horizon 3        # a column already in the features table
    ql admin lab ablate --add-file research/cols/x.py      # columns registered in a file with @column / @market
    ql admin lab presets                             # which presets exist

Charts are stored in the directory of this run (data/runs/<run id>/figures/). lightgbm and matplotlib are dev
dependencies, imported only when used.
"""
import sys


def register(user, admin) -> None:
    lab = admin.add_parser("lab", help="Ablation: add a column and compare against the model without it").add_subparsers(
        dest="lab_command", required=True)
    a = lab.add_parser("ablate", help="Run one ablation")
    a.add_argument("--add", action="append", default=[], help="A column of the features table (repeatable)")
    a.add_argument("--add-file", action="append", default=[], help="A .py file with @column / @market definitions (repeatable)")
    a.add_argument("--horizon", type=int, default=3, help="Horizon in months (default 3)")
    a.add_argument("--preset", default="binary_v1")
    a.add_argument("--grid", choices=["M", "D"], default="M")
    a.add_argument("--no-curve", action="store_true", help="Skip the learning curve (faster)")
    a.add_argument("--no-figures", action="store_true", help="Do not save figures")
    a.set_defaults(func=_ablate)
    p = lab.add_parser("presets", help="List presets")
    p.set_defaults(func=_presets)


def _ablate(args, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.research.lab import ablate

    if not args.add and not args.add_file:
        print("Give at least one --add or --add-file", file=sys.stderr)
        return 2
    store = Store(settings.data_root)
    r = ablate(args.add, add_files=args.add_file, horizon=args.horizon, preset=args.preset, grid=args.grid,
               store=store, settings=settings, curve=not args.no_curve)
    print(r.headline())
    print()
    print(r.summary().to_string(float_format=lambda v: f"{v:+.2f}"))
    if r.comparison.short is not None:
        print("\nShort-term grading rules:")
        print(r.comparison.short.to_string(float_format=lambda v: f"{v:.2f}"))
    if r.run_id and not args.no_figures:
        out = store.root / "runs" / r.run_id / "figures"
        out.mkdir(parents=True, exist_ok=True)
        for name, fig in r.figures().items():
            fig.savefig(out / f"{name}.png", dpi=130, bbox_inches="tight")
        print(f"\nFigures: {out}")
    print(f"Registered: {r.run_id}")
    return 0


def _presets(args, settings) -> int:
    from quantlab.research.lab.presets import PRESETS

    for p in PRESETS.values():
        print(f"{p.name}  {p.description}")
        print(f"    baseline features {', '.join(p.features)}; objective {p.objective}; {p.rounds} trees; seeds {list(p.seeds)}; "
              f"test years from {p.first_test_year}")
    return 0
