# Turnover-control and cost-sensitivity results

Completed 4 December 2026. The fixed protocol is in [TURNOVER_PROTOCOL.md](TURNOVER_PROTOCOL.md).
This is follow-up development on the already inspected 2015 period, not the recent-year final test.

## Main findings

Controls cut average fills by about 72% (price-only) and 81% (price + text). At 5+5 bps per side, mean returns improve from −10.15% to −8.96% and from −11.26% to −4.79%, respectively. However, only **3 of 6 paired seed/input comparisons improve**. The controlled price-only range is −18.13% to +2.96%, and the controlled text range is −6.41% to −2.38%. No seed or variant is selected.

All four policy groups have negative average returns even at zero execution costs. Reducing costs/turnover alone does not solve the learning and data problems. Scenario changes can change later actions through account feedback, so these are not pure fixed-trade cost attributions.

## All group results

| Mode | Inputs | Commission + slippage (bps/side) | Mean return | Seed minimum | Seed maximum | Mean fills | Mean commission |
|---|---|---:|---:|---:|---:|---:|---:|
| daily | market_only | 0 + 0 | -3.57% | -5.53% | -0.59% | 311.3 | $0 |
| daily | market_only | 5 + 5 | -10.15% | -10.90% | -9.63% | 305.3 | $3,394 |
| daily | market_only | 10 + 10 | -16.26% | -18.38% | -14.40% | 310.0 | $6,544 |
| daily | market_plus_news | 0 + 0 | -2.40% | -9.68% | 9.42% | 382.3 | $0 |
| daily | market_plus_news | 5 + 5 | -11.26% | -19.41% | -1.58% | 383.7 | $4,460 |
| daily | market_plus_news | 10 + 10 | -19.30% | -28.09% | -11.50% | 381.7 | $8,503 |
| controlled | market_only | 0 + 0 | -6.34% | -15.63% | 5.34% | 86.0 | $0 |
| controlled | market_only | 5 + 5 | -8.96% | -18.13% | 2.96% | 84.7 | $1,370 |
| controlled | market_only | 10 + 10 | -11.52% | -20.55% | 0.61% | 85.0 | $2,704 |
| controlled | market_plus_news | 0 + 0 | -2.34% | -4.27% | 0.10% | 73.7 | $0 |
| controlled | market_plus_news | 5 + 5 | -4.79% | -6.41% | -2.38% | 73.7 | $1,268 |
| controlled | market_plus_news | 10 + 10 | -7.20% | -8.50% | -4.81% | 74.7 | $2,508 |

## What ran

- Twelve policies: daily/controlled × price-only/price-plus-text × seeds 42/43/44.
- Each trained only on 2014, for 40 episodes × 60 sessions. Controlled policies act every five sessions and use a 10-percentage-point basket deadband.
- Thirty-six frozen-policy evaluations plus twelve unchanged reference evaluations = 48 portfolio simulations.
- The same policy is evaluated at 0+0, 5+5 and 10+10 bps commission+slippage. Training always uses 5+5 bps.
- Same source/data limitations: four retrospectively selected stocks, social rather than curated news, assumed creation+24h arrival, and adjusted synthetic share units.
- Different decision counts under the same daily-step budget confound pure turnover attribution. Three seeds are a diagnostic, not a significance study.

## Verification and reproduction

54 isolated tests pass. Five new tests check schedule blocking, deadband thresholds, pre-open timing, invalid inputs and training/validation isolation. An independent artifact audit checked cash, final liquidation, fees, return reconciliation, schedule compliance and source/protocol hashes for all 48 evaluations (188 equity rows each). Both daily seed-42 policies/scalers and their portfolio statistics exactly match the original saved trial. Full application pytest/lint and Store/Parquet checks remain unavailable due missing dependencies.

```bash
python -m quantlab.research.turnover_experiment \
  --data data/mine/public_stocknet_v1 \
  --supervised data/runs/stocknet_development_001_verified \
  --output data/runs/turnover_development_002_replay
python research/04_news_rl/verify_turnover.py
python research/04_news_rl/build_report.py --output /absolute/path/Quant_Lab_Results.pdf
```

The verification/report scripts inspect the canonical `turnover_development_002` run; the replay command writes a fresh folder without overwriting it. Detailed policy/training/equity/trade/action/statistic artifacts remain under `data/runs/turnover_development_002/`; the complete aggregate is in `out/turnover_development_002.json`.

Next: training-only inner validation and rolling development periods, then wider/longer timestamp-audited data and richer event extraction. Do not select a seed from this period or open the recent-year final test yet. No shared database registration, GitHub push, paper trading or live trading occurred.
