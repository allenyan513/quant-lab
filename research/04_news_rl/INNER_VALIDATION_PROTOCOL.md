# Development trial 003: training-period validation and locked family selection

Written 4 December 2026 before this trial's inner results are computed. Existing
2015 results have influenced the overall research direction: this procedure
cannot retroactively turn 2015 into a pristine test. It establishes a forward
selection discipline, not a claim of bias-free strategy discovery.

## Fixed design

1. Same four-stock archive and declared exploratory timing assumptions.
2. Expanding fold A: fit January–June 2014, evaluate July–September 2014.
   Expanding fold B: fit January–September 2014, evaluate October–December 2014.
   The two evaluation quarters do not overlap; their training ranges do.
3. Candidates: cash, 90%-targeted equal-weight buy-and-hold, controlled price-only
   RL, controlled price-plus-text RL. Daily trading and the supervised prediction
   rules are excluded from selection to keep a small, fixed candidate set.
4. Each RL fold/input fits fresh seeds 42/43/44, 40 episodes ×60 sessions, hidden16,
   lr0.003, gamma0.99, entropy0.01. Training and evaluation both use 5-session
   decisions, 10-percentage-point basket deadband, 5bps commission +5bps slippage
   each side. Initial equity $100k; original cash-only allocation limits remain.
5. Fit imputation/scaling only inside each fold's fitting range. No trajectory,
   reward or liquidation beyond its cutoff. No validation fitting, checkpoint
   selection, best seed, hyperparameter sweep or early stopping. The last session
   of every training/evaluation episode liquidates at the open.
6. Single-account RL ensemble: arithmetic mean of three frozen agents' action
   probabilities; argmax, lowest-index tie break. Members must have identical
   scalers/action definitions. Report all individual seed diagnostics as well.
7. Rank the four candidates using the sum of net log returns over the two inner
   quarters (equivalent to compounding quarterly returns). An invested candidate
   must return strictly more than 0 in BOTH quarters to be eligible. Otherwise
   use cash. Ties prefer cash, then buy-and-hold, price-only RL, text RL.
   This positive-quarter gate is an arbitrary predeclared hurdle, not a guarantee.
8. Save selection.json BEFORE loading final full-2014 policies or evaluating 2015.
   Retain all scores, even disqualified candidates. No use of 2015 rows in selection.
9. For a subsequent frozen development replay, reuse trial-002's saved controlled
   full-2014 members (same seeds/settings) rather than retraining identical models.
   Evaluate cash, buy-and-hold and both ensembles during Jan–Sep2015 at 5+5bps.
   Designate the locked candidate's actual single-account result. These replay
   returns remain previously inspected development evidence, not an untouched test.

## Size, preservation and limitations

12 new fitted policies; 20 inner portfolio evaluations (two folds × [cash,
buy-and-hold, two ensembles and six individual agents]); four 2015 replay
portfolios =24 evaluations. Preserve the protocol, code/config/source hashes,
scalers/policies/training logs, selection record, trades, actions and equity.
The three-seed member diagnostics are not independent market samples or a
confidence interval. Six months of initial fitting data and two quarters of
validation are insufficient to establish regime stability. No richer language
understanding or causal attribution is added. No recent-year final test, shared
upload, GitHub push, paper trading or live trading is performed.

Next milestone: wider/longer timestamp-audited data and rolling validation over
more regimes, followed by event/context features if the data supports them.
