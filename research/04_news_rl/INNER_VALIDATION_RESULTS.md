# Inner-validation development results (trial 003)

Completed 4 December 2026. Protocol: [INNER_VALIDATION_PROTOCOL.md](INNER_VALIDATION_PROTOCOL.md).

## Main result

The fixed 2014 inner rule selects buy-and-hold (+8.36% compounded versus +4.32% price RL and +4.91% text RL). In the already inspected 2015 replay, selected buy-and-hold returns -5.41%, versus -13.61% price ensemble and -8.28% text ensemble. No reliable edge demonstrated.

This adds an explicit training-period selection procedure. It does not retroactively make 2015 a pristine test: earlier results influenced the candidate family and research direction. The selected account is buy-and-hold, not the cash benchmark.

## Locked selection using 2014 only

| Candidate | July–September | October–December | Compounded | Eligible |
|---|---:|---:|---:|---|
| cash | 0.00% | 0.00% | 0.00% | True |
| buy_hold | 4.13% | 4.06% | 8.36% | True |
| rl_market_only | 1.96% | 2.31% | 4.32% | True |
| rl_market_plus_news | 2.72% | 2.14% | 4.91% | True |

## 2015 development replay

| Candidate | Net return | Drawdown | Fills | Commission |
|---|---:|---:|---:|---:|
| cash | 0.00% | 0.00% | 0 | $0 |
| buy_hold | -5.41% | -14.69% | 8 | $87 |
| rl_market_only | -13.61% | -19.80% | 79 | $1,158 |
| rl_market_plus_news | -8.28% | -13.28% | 81 | $1,308 |

## Method and verification

- Twelve fresh policies: two folds × two input sets × three seeds (42/43/44); each 40 episodes ×60 sessions. First fit ends June 2014; second ends September 2014. Preprocessing and trajectories are bounded to each fitting range.
- Three-seed ensembles average action probabilities, then apply one action to one account. Individual seed diagnostics are retained. No best seed is selected.
- Invested candidates must be positive in both quarters; eligible candidates rank by compounded net return. This hurdle is arbitrary and predeclared, not a statistical guarantee.
- Selection is saved before the 2015 replay. The replay reuses compatible full-2014 controlled policies from trial 002 rather than retraining identical weights. Selection does not use 2015 outcomes.
- Twenty inner accounts plus four replay accounts =24 evaluations, all at 5bps commission plus 5bps slippage each side. Same long-only constraints and final liquidation.
- 61 isolated tests pass (prior54 +7 new). The artifact audit checks all 24 accounts, 12 new training cutoffs, source/config/model hashes, and independently recomputes selection. Six ensemble equity curves reproduce from saved weights.
- The trial-002 source files were archived with verified hashes before extending bounded training, so earlier results retain their original implementation provenance.
- Full repository pytest/lint and Store/Parquet integration remain unavailable. All experiments remain local, unregistered prototype drafts. No recent-year final test, GitHub push or paper/live trading.

## Reproduction

```bash
python -m quantlab.research.inner_validation \
  --data data/mine/public_stocknet_v1 \
  --prior data/runs/turnover_development_002 \
  --output data/runs/inner_validation_development_003_replay
python research/04_news_rl/verify_inner_validation.py
python research/04_news_rl/build_report.py --output /absolute/path/Quant_Lab_Results.pdf
```

The verifier and report inspect the canonical run, while the replay command writes a new folder. Detailed artifacts: `data/runs/inner_validation_development_003/`. Aggregate: `out/inner_validation_development_003.json`.

Next milestone: wider and longer timestamp-audited data, validation across more regimes, and richer event/context features. The two inner quarters do not establish a general conclusion about RL or social/news information.
