# Company news and an RL trader

**Status: the first trading/RL trial and the turnover-control/cost/seed follow-up are complete; no reliable trading edge is demonstrated.**
The follow-up reduces average fills by about 72%/81%, but average returns remain negative and only 3 of 6 paired seed/input comparisons improve.
The intended recent-year final test remains untouched. See [TURNOVER_RESULTS.md](TURNOVER_RESULTS.md) for the latest results,
[TRADING_RL.md](TRADING_RL.md) for the first trial, and the complete JSON records in `out/`.

This is the working development plan agreed on 2 December 2026; methods and scope can change in response to validation results.

## Latest prototype step: inner validation (4 December 2026)

Trial 003 adds bounded 2014 folds, three-seed ensemble candidates and a selection record saved before the 2015 replay. Buy-and-hold wins the inner rule (+8.36% compounded) and then loses 5.41% in the development replay; the RL ensembles lose 13.61% and 8.28%. See [INNER_VALIDATION_RESULTS.md](INNER_VALIDATION_RESULTS.md). Twelve new policies and 24 accounts are audited, and 61 isolated tests pass. This remains a prototype, not a conclusion about the formal research questions.

## Follow-up completed: 4 December 2026

The turnover/cost/seed trial is complete: 12 policies and 48 portfolio evaluations. Controls reduce mean fills by about 72%/81% and improve average returns, but only 3 of 6 paired seed/input comparisons improve. All four groups have negative mean returns even with zero execution costs. See [TURNOVER_RESULTS.md](TURNOVER_RESULTS.md), the pre-run [protocol](TURNOVER_PROTOCOL.md), and [aggregate results](out/turnover_development_002.json). Verification now totals 54 passing isolated tests plus an independent accounting/protocol audit of all 48 evaluations. No recent-year test or GitHub publication has occurred.

## Goal

Build a short-term trading agent that uses market information and company news to choose positions, eventually through reinforcement learning.
It should learn transferable event patterns: for example, an unexpected CEO departure versus a planned succession. Jensen's resignation was a hypothetical example, not a historical event or training label.

Three research questions, answered separately:

1. Does news improve future-return predictions beyond market features?
2. Can a simple strategy turn those predictions into returns after trading costs?
3. Does RL improve portfolio decisions relative to those simpler strategies?

Prediction from a news event does not prove the event caused a price change. Causal attribution needs separate event studies and controls.

## What is implemented

| Module | Job |
|---|---|
| `quantlab/research/news_signal.py` | Validate/import news, date-bounded exact-headline deduplication, point-in-time features, open-to-open labels |
| `quantlab/research/news_baseline.py` | Chronological splits with boundary purging, train-only imputation/scaling, ridge regression, prediction diagnostics |
| `quantlab/research/news_cli.py` | Synthetic demo, CSV import into `data/mine/`, real-data study runner |
| `quantlab/research/news_sources.py` | Bounded FMP acquisition, raw response hashes, historical ticker-to-SID mapping, honest observation times |
| `quantlab/research/news_audit.py` | Availability provenance, trading-calendar eligibility, split coverage, environment readiness |
| `quantlab/research/public_stocknet.py` | Fixed public social/price subset, source verification, exploratory development baseline |
| `quantlab/research/trading_env.py` | Existing-broker execution adapter, cash-only execution, risk-limited targets, and close-equity rewards |
| `quantlab/research/policy_gradient.py` | First small neural policy-gradient agent with training-only preprocessing |
| `quantlab/research/trading_experiment.py` | Fixed costed comparison: cash, buy-and-hold, prediction rules, and two RL policies |
| `tests/research/test_news_signal.py` | Timing, deduplication, labels, preprocessing, holdout isolation, and output checks |
| `tests/research/test_news_sources.py` | Provider pagination, archive integrity, reused tickers, provenance, and missing-coverage checks |
| `tests/research/test_public_stocknet.py` | Public-source integrity, price-feature timing, and explicit separation of assumed versus observed arrival times |
| `tests/research/test_trading_env.py` | Account reconciliation, costs/exits, cash limits, numerical gradients, and chronological RL isolation |

No production data, engine fill rules, published models, database schemas, or daily jobs are changed.
No pretrained language model is used: fixed keyword counts and 32 hashed word buckets are the first transparent text baseline.
This does not yet infer surprise, understand succession details, or resolve rumors.

The StockNet experiments now include social-text baselines and a first RL trader. Rich event/context understanding and evidence of profitable trading are still future work.

## What the group already researched

Checked current `dev` and `main`, the listed branches, current research code, and archived issues. The group's [research notes in issue #85](https://github.com/allenyan513/quant-lab/issues/85)
include early annual-data experiments, Kaggle comparisons, and the move to FMP monthly history after timing/survivorship problems were identified.
The current platform already provides shared read-only FMP market data; a teammate does not need their own FMP API key to pull that data.
Ken French factors are also available for research/evaluation, not as live predictive inputs. No reusable company-news/social corpus was found in the inspected project sources.
The public fallback is therefore for text-plus-price development, not a replacement for the platform's market-data design.

The shared market-data pull was attempted here and failed because application dependencies (initially `httpx`) were missing; terminal network access is also unavailable.
The public files were obtained through the connected GitHub reader and verified against their Git blob hashes.

## First public-data experiment (completed)

Source: [StockNet, Xu and Cohen (2018)](https://github.com/yumoxu/stocknet-dataset), pinned commit `330708b5ddc359961078bef469f43f48992fd6e4`.
The authors supply social posts and Yahoo price archives. The original README and MIT license are retained with the local raw data.

| Configuration | Fixed before inspecting model results |
|---|---|
| Stocks | AAPL, MSFT, JPM, XOM; a small development subset, not a point-in-time universe |
| Source files | 2,094 hash-verified files |
| Social posts | 18,349 after same-day/text deduplication |
| Market rows | 1,760 stock-session observations |
| Training | 2014; labels crossing into validation are purged |
| Validation | January–September 2015; labels beyond available prices remain missing |
| Later data | October 2015 onward is not evaluated; December 2025–November 2026 is not present in this dataset |
| Model | Ridge, alpha 10; identical market rows and parameters for the two input sets |
| Price features | Prior-session 1/5-day returns, 20-day volatility, 14-day RSI. Market cap is unavailable and is omitted, not fabricated |
| Social availability | Creation + **assumed 24-hour delay**, followed by the conservative session-date gate |

**Availability assumption:** the dataset has creation times, not our historical first-observed times. No `first_seen_at` is invented.
This exploratory path is separate from `run`'s strict provider-observation audit, labels itself in every result, and has no final-test switch.
It cannot establish historical live availability, causal event understanding, or current market performance. Yahoo archive revisions/adjustments,
retrospective stock selection, and social-post selection remain limitations. Inputs do not use the current day's or future price bars.

| Horizon | Market-only direction accuracy | With social text | Market-only MAE | With social text |
|---|---:|---:|---:|---:|
| 1 session | 48.13% | 48.13% | 1.141% | 1.168% |
| 3 sessions | 49.19% | 51.22% | 1.860% | 1.894% |
| 5 sessions | 50.41% | 51.64% | 2.364% | 2.368% |

MAE is mean absolute error in fractional-return predictions, expressed here as percentage points. Lower is better.
These are prediction diagnostics, not portfolio returns. No statistical significance or profitability is claimed from this small, correlated sample.
News coverage is 87.0% of training rows and 92.7% of validation rows. A provenance-only repeat produced identical numeric results.

Run with Python 3.12 and numpy/pandas installed (these commands do not require the other application dependencies):

```bash
python -m quantlab.research.public_stocknet fetch --output data/mine/public_stocknet_v1
python -m quantlab.research.public_stocknet run \
  --data data/mine/public_stocknet_v1 --output data/runs/stocknet_development_001
```

The data already exists in this workspace. Fetching needs external network access; the offline `run` command uses only those verified local files.
Choose a fresh output path when reproducing. Per-row validation predictions and fitted model parameters are under `data/runs/stocknet_development_001_verified/`.
The tracked aggregate result preserves metrics, data/source identifiers, assumptions, and implementation hashes; raw data and run files stay outside git.
This lightweight public trial writes local artifacts only and is not registered/uploaded to the team's experiment database; full application integration remains pending dependencies.

## Run the synthetic smoke test

From the repository root, after the usual `uv sync`:

```bash
uv run python -m quantlab.research.news_cli demo --output data/runs/news_demo_001
```

The demo needs only numpy and pandas. It uses six invented securities, the checked-in exchange calendar, a fixed random seed,
and an intentionally artificial news/return relationship. Its numbers are not evidence of an investment edge.
Use a fresh output directory for each run; existing results are not overwritten.

Outputs:

- `report.json`: prediction errors, direction accuracy, daily rank correlation, coverage, and split definitions.
- `predictions.csv`: validation predictions and outcomes only, unless the final test is explicitly opened.
- `models.json`: fitted coefficients and training-only imputation/scaling parameters.
- `manifest.json`: code version, dirty state, configuration, encoder, synthetic status, and limitations.

## Import historical news

Prepare a UTF-8 CSV with these columns:

| Column | Requirement |
|---|---|
| `sid` | Positive integer security identifier from QuantLab, not a current ticker |
| `headline` | Historical headline as it existed at that time |
| `source` | Feed/publisher identifier |
| `published_at` | ISO 8601 timestamp with explicit timezone, e.g. `2024-03-08T15:00:00Z` |
| `first_seen_at` | Historical feed's first observation timestamp, also with timezone |
| `url` | Optional original article URL |
| `availability_basis` | Required for an audited run: `provider_first_seen` for documented historical feed observations, or `local_capture` for actual local observations |

Availability is the later of publication and first observation. Do not invent historical observation times or substitute publication
time for a first-seen timestamp the provider does not supply. Downloading an archive today does not mean its contents were
observable to the hypothetical system years ago. Such a download can be stored with today's actual capture time and
`availability_basis=local_capture`; it cannot supply the old training signals. A provider and timestamp provenance still need to be selected and audited.
Do not feed retrospective explanations or revised headlines into earlier examples.

```bash
uv run python -m quantlab.research.news_cli import-news /path/to/historical_news.csv --name company_news_v1
```

This writes your table and an input-hash manifest under `data/mine/`. It refuses to overwrite an existing table; use a new versioned name.
Exact normalized headlines for the same sid and Eastern publication day are deduplicated using the earliest availability.
Recurring events on different days remain. Reworded or next-day syndicated copies need a future story-clustering step.

## Provider preparation and preflight

Check local prerequisites without printing credentials:

```bash
uv run python -m quantlab.research.news_cli doctor
```

### FMP adapter (optional source, not a historical-availability guarantee)

The [documented stock-news response](https://site.financialmodelingprep.com/developer/docs/stable/search-stock-news)
has publication dates, headlines and tickers; it does not document a historical first-seen field. The code therefore records actual
local observation times. No FMP API access is bundled into this project, and the shared read-only market-data token is not an FMP key.
If you already have suitable FMP access, configure `FMP_API_KEY` in your private `.env`.

```bash
uv run python -m quantlab.research.news_cli fetch-fmp \
  --symbols AAPL MSFT --first 2024-01-01 --last 2024-01-31 \
  --output data/mine/raw_news/fmp_202401_001

uv run python -m quantlab.research.news_cli export-symbols \
  --output data/mine/symbol_history_v1.csv

uv run python -m quantlab.research.news_cli prepare-fmp \
  data/mine/raw_news/fmp_202401_001 \
  --symbol-history data/mine/symbol_history_v1.csv \
  --output data/mine/prepared_news/fmp_202401_001
```

For naive publication timestamps, preparation rejects those records unless `--source-timezone <verified IANA zone>` is supplied.
No timezone is guessed. Obtain the provider's timezone definition first; an offset-bearing provider timestamp needs no override.

The fetcher reuses the platform's rate/budget/retry-aware FMP client, has explicit record/page caps, and stores raw pages plus hashes
without the API key. It stops only after an empty page; a short nonempty page is not assumed to end pagination. Hitting the page cap or
receiving repeated pages fails with an incomplete manifest rather than accepting silent truncation. Use smaller date ranges in new directories.
API pagination completion is not a claim of full news coverage or entitlement to all historical data.

Historical mappings require `symbol,sid,start_date,end_date,known_date`. Validity endpoints are inclusive; `end_date` may be empty.
Overlapping assignments and unknown tickers are rejected. News for a reused ticker is mapped at publication time, not to its current owner.
Preparation writes `news.csv` and `preparation_audit.json`. Rejected rows are counted with reasons; the command returns a nonzero status if any are rejected.

Audit either a prepared CSV or a provider-neutral historical file:

```bash
uv run python -m quantlab.research.news_cli audit-news \
  data/mine/prepared_news/fmp_202401_001/news.csv \
  --output data/runs/fmp_202401_availability_audit.json
```

This reports publication years separately from actual availability years, provenance, usable rows in each partition, and stories that
expire from the lookback before the daily gate admits them. A retrospective FMP download captured today is expected to fail coverage
for older train/validation periods. That is the correct result. It may support forward collection; it is not retroactive knowledge.
The audit returns status 2 for blockers. `run` also performs this audit and requires news coverage inside the actual market universe before fitting.
It saves `news_audit.json`, including a failed audit, in the study directory. No final-year return is evaluated by these checks.

## Run against official market data

Pull market data through the existing read-only workflow (`uv run ql data pull`). The selected range must have the official daily feature grid.
Do not backfill production data from this study. If daily history is absent, resolve coverage with the platform owner before choosing a range.

```bash
uv run python -m quantlab.research.news_cli run \
  --news-table company_news_v1 \
  --first 2015-01-01 --last 2026-11-30 \
  --validation-start 2024-12-01 --test-start 2025-12-01
```

Runs use `experiments.study("short_news_baseline", ..., register=False)` by default: local trial only.
Add `--register` once the configuration is settled to register/upload with the existing member permissions.
The console's monthly-tier ruler is not used to imply that daily numeric forecasts are a profitable trading strategy.

### Time and labels

- The decision is at 09:00 Eastern; the intended entry is that session's open. Market inputs are official daily features read through `DataPortal.at(day)`.
- News also comes through the dated portal's `mine()` method. Exact-time filtering is an additional check, not a replacement for the portal's conservative date gate.
- That gate can delay weekend, holiday, and same-morning news. This baseline is not a test of immediate headline reaction or intraday execution.
- Labels are adjusted open at entry to adjusted open 1, 3 or 5 exchange sessions later. They are return targets, not a simulated cash account.
- Future prices are used only for labels. Missing entry/exit prices remain missing; no forward fill or invented liquidation value. Reported coverage must be inspected:
  excluded missing outcomes, including delistings/halts, can bias the result. The production universe is point-in-time, but that alone does not solve missing-label bias.
- Fees and slippage are not deducted from prediction labels. Profitability is assessed later using the existing engine.

### Split and holdout

| Partition | Initial default |
|---|---|
| Training | Before 1 December 2024; entire return window must end before this boundary |
| Validation | 1 December 2024–30 November 2025; entire return window must end before the test boundary |
| Final test | 1 December 2025–30 November 2026; sealed by default |

No random row split. Imputation, standardization and coefficients are fitted only on training rows. Both baselines use the same rows and the same ridge penalty.
Validation is for development; this initial runner does not automatically refit on validation. After choosing a configuration, a separately recorded refit
up to the test cutoff can be added before the one-time final evaluation. Training labels must have matured before that cutoff.

Only after freezing the design, add `--evaluate-test` to the run command. This intentionally exposes final-test predictions and outcomes.
It is an explicit gate, not an access-control system; repeatedly changing the design after looking would turn this year into validation data.
A future pretrained text encoder must also have an appropriate training cutoff, not merely date-filtered input files.

## Next development milestones

1. Select an accessible historical news source, validate timestamps and SID mapping, audit coverage and revisions, and import a real dataset.
2. Run the preregistered market-only/news ablation on validation. Inspect news coverage, missing outcomes, errors by event type, and market/sector effects.
3. Add richer event/context extraction and semantic deduplication if supported by the data. Record each configuration; avoid tuning on the final year.
4. Initial costed rule comparison completed. Turnover controls, cost scenarios and three seeds are now evaluated in trial 002. Next: training-only inner validation and broader data.
5. Initial RL environment and two trained policies completed. The follow-up tests three seeds and constrained trading. Next: training-only inner validation and stability across wider historical periods.
6. Initial RL-versus-rule comparison completed and unfavorable to RL. Open the final year only after freezing a justified design; then consider forward paper trading.

Position limits and borrowing restrictions are enforced rules. Momentum, contrarian trading, and other trading beliefs are hypotheses to test, not guaranteed practices.

## Verification

```bash
uv run python -m unittest discover -s tests/research -p 'test_news*.py' -v
uv run ruff check
uv run pytest
```

The unittest command permits isolated verification of this numpy/pandas pipeline; the normal suite also discovers these tests.
The actual Store/Parquet integration and full repository suite additionally require the dependencies installed by `uv sync`.

Initial implementation verification (2 December 2026): 14 isolated tests passed, the synthetic demo completed for all three horizons,
and the final test remained closed. The real Store/Parquet test is included for the normal pytest suite but could not be executed here:
pytest, ruff, and several application dependencies were unavailable, and package installation was unavailable in this environment.
At that stage no real-data prediction or RL performance had been measured; the subsequent public-data experiment is documented above.

Provider-adapter development (2 December 2026): 32 isolated tests pass, including actual-capture timestamp preservation,
historical ticker reuse, incomplete/repeated pagination, archive mutation, and empty-history blockers. The synthetic demo still runs.
The environment check found no FMP key, no local market cache, and missing application dependencies. The shared market-data reader
is configured, but terminal DNS cannot reach external hosts. Real acquisition and training are pending source access and runtime/network availability.

Public-data development (2 December 2026): the first real older-data baseline and its exact numeric reproduction completed.
All 38 isolated tests pass (32 news/provider tests and 6 public-data tests). Full application lint/pytest and the actual Store/Parquet integration
remain unavailable in this runtime. At that stage no RL model or after-cost strategy had been run; the subsequent trial is documented in TRADING_RL.md.
No recent-year final evaluation has been run. The trading/RL extension adds 11 passing tests, bringing the isolated total to 49.
