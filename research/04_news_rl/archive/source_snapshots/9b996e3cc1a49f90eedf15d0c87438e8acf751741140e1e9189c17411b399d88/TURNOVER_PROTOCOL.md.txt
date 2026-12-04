# Development trial 002: turnover control and cost sensitivity

Protocol written 4 December 2026, before running this trial. The 2015 development
period has already been inspected. These are follow-up diagnostics, not a fresh
holdout or a search for the best validation strategy.

## Fixed comparison

- Same four-stock StockNet sample, 2014 training and January–September 2015 evaluation.
- Same 16-unit policy-gradient learner, 40 episodes of 60 sessions, costs of 5 bps
  commission plus 5 bps slippage per side during training. Same 13 actions.
- Both price-only and price-plus-text inputs, seeds 42, 43 and 44; report every seed.
- Daily baseline versus controlled trading. Controlled agent may decide only on
  episode positions 0,5,10,...; on other days it keeps existing shares. On scheduled
  days, skip a proposed allocation when every position would change by less than
  10 percentage points of equity, measured at the previous close. This is a basket
  deadband, not a limit on every individual trade. Exact threshold changes execute.
- Apply the same controls during training and evaluation. Train a fresh agent for
  each mode/input/seed. Forced final-open liquidation overrides controls.
- Actor updates exclude skipped calendar decisions and terminal liquidation;
  daily rewards still include all days, with the existing daily discount 0.99.
  Scheduled proposals suppressed by the deadband remain policy decisions.
- Existing cash, 90%-invested equal-weight buy-and-hold and the two frozen
  three-session prediction rules remain references; do not change their settings.
- Evaluate frozen policies at 0+0, 5+5 and 10+10 bps commission+slippage per side.
  No retraining or selecting policies per cost scenario. Holdings-based feedback
  means cost changes can change later actions: this is scenario sensitivity,
  not a pure dollar-cost attribution with identical trades.
- Keep $100k initial cash, long-only targets, max45% per stock and max90% total.
- Preserve all model/scaler/config/trade/equity artifacts; record source hashes.

## Questions and interpretation

Report returns, maximum drawdown, fills and commissions per variant/cost/seed,
plus mean/min/max returns across the three seeds. Compare paired seeds; do not
select a winning seed or promote a variant using this period. Three seeds are a
small diagnostic, not a confidence interval or statistical significance test.
Controlled agents get fewer policy decisions within the same daily-step budget;
this tests the whole constrained setup, not turnover in isolation. Limited
training and four selected stocks remain major limitations. No semantic event or
causal claim, no intended recent-year final test, shared upload or live trading.

Next milestones remain training-only inner validation, wider/longer data and
richer event extraction before freezing a design for the recent-year final test.
