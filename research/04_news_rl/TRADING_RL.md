# First trading and reinforcement-learning trial

**Conclusion: the first RL policies do not add value in this development sample.** The price-plus-text rule returns **−0.63%**,
price-plus-text RL **−19.41%**, and cash **0.00%** after the declared costs. High turnover/cost drag is a concrete issue to address.
This is a four-stock 2015 development comparison, not evidence about current markets. The recent-year final test is untouched.

## Execution and accounting

The existing `quantlab.engine.brokerage.Broker` handles orders/fills and `quantlab.engine.statistics.summarize` handles portfolio metrics.
Core engine files are unchanged. A research-only Broker subclass clips unaffordable buys at the execution price to prevent margin.
The policy never sees the current open before deciding. Targets are long-only, <=45% per stock and <=90% total;
realized weights can drift after price gaps. These are target limits, not intraday stop orders.

StockNet lacks a raw corporate-action ledger, so the adapter trades dividend-adjusted synthetic units. Dividends are embedded in
price returns and not separately paid again. Commission and slippage each cost **5 bps per side**: an explicit scenario, not a calibrated
live broker quote. The last session is reserved for liquidation at the open, including exit costs. Cash earns zero interest.

The simple rule uses the frozen three-day supervised forecasts, rebalances every three sessions, and buys up to two stocks with
predicted return >0.2%, targeting 45% per selected stock. Market-only and market-plus-text variants use the same settings.
Buy-and-hold starts at 22.5% in each of the four stocks, with 10% cash. All choices were written to `config.json` before trading results were observed.

## First RL learner

The learner is a small categorical policy-gradient implementation with reward-to-go and a learned value baseline, following the
[policy-gradient formulation](https://spinningup.openai.com/en/latest/spinningup/rl_intro3.html). It is an educational first agent, not PPO.

| Setting | Fixed value |
|---|---|
| Training data | 2014 only |
| Validation | January–September 2015, already inspected during prediction development |
| Policy | 16-unit tanh network; categorical action probabilities |
| Observations | Prior-known market features, optional social features, holdings weights, cash weight |
| Actions | 13: cash, keep shares, single-stock/pair allocations, equal-weight basket |
| Reward | Daily log portfolio return after costs, including overnight returns on earlier holdings |
| Episodes | 40 random windows of 60 sessions; same date sampler for both input variants |
| Random seed | 42; a single first-pass seed, not a stability study |
| Learning rate / discount / entropy | 0.003 / 0.99 / 0.01 |

Feature imputation/scaling is fitted only on 2014. The final forced-liquidation action is excluded from the actor gradient.
Validation uses deterministic frozen policies: zero validation updates, no best-checkpoint selection, and no early stopping on validation.
No October-2015-or-later period is evaluated, and this dataset does not contain the intended December-2025–November-2026 final year.

## Development results

| Strategy | Net return | Max drawdown | Fills | Commission fees |
|---|---:|---:|---:|---:|
| Cash | 0.00% | 0.00% | 0 | $0 |
| Equal-weight buy-and-hold | −5.41% | −14.69% | 8 | $87 |
| Price-only prediction rule | −5.99% | −17.30% | 144 | $1,459 |
| Price + text prediction rule | −0.63% | −12.52% | 147 | $1,836 |
| Price-only RL | −9.91% | −12.77% | 353 | $4,798 |
| Price + text RL | −19.41% | −23.80% | 525 | $5,138 |

Slippage is additionally embedded in fill prices and net returns; the fee column reports commissions only.
The RL agents trade heavily and underperform the simpler strategies here. No statistical significance or profitability is claimed.
The result does not yet show that a model understands news events or their causal impact.

The same source limitations remain: four retrospectively selected stocks, archived Yahoo price adjustments/revisions,
social rather than curated company news, and creation + assumed 24-hour arrival delay. Numerical implementation checks
do not remove those data limitations.

## Reproduction and saved artifacts

```bash
python -m quantlab.research.trading_experiment \
  --data data/mine/public_stocknet_v1 \
  --supervised data/runs/stocknet_development_001_verified \
  --output data/runs/trading_development_001
```

Use a new output directory for a rerun. This local draft needs numpy/pandas and the existing local public dataset.
No shared database upload, paper/live trading, or GitHub publication is performed.

The run keeps the pre-run configuration, status record, code hashes, equity curves, trades, actions, statistics, and RL training logs.
Each RL strategy's `policy.json` contains inference weights, the training-only scaler, and the action definitions.
The tracked aggregate result is [out/trading_development_001.json](out/trading_development_001.json); detailed files are under
`data/runs/trading_development_001_verified/`. A same-seed repeat matched all six strategy-statistics reports and both saved policy artifacts exactly.

## Verification and next work

**49 isolated tests pass**, including 11 new execution/RL checks. The new checks include independent finite differences for the neural
policy gradient, positive-advantage action learning, exact reward/account reconciliation, final liquidation, affordable execution,
and proof that changing validation values does not change training weights. The full application lint/pytest and Store/Parquet
integration remain blocked by unavailable dependencies.

Next: specify turnover control and cost sensitivity before another trial; introduce inner validation inside the training years;
then test seed stability and expand the data. Do not choose a model by repeatedly inspecting the recent-year final test.
