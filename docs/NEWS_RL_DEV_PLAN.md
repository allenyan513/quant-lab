# News-Aware RL Trader — Development Plan (for Codex)

## Changelog

### v2 — 2026-12-04

- **C01:** Separate prototype findings from confirmatory research; correct all-agents-lost claim and include trial 003.
- **C02:** Add T0.0 archive/push/second-machine prerequisite; keep raw data excluded and version manifests.
- **C03:** Add T0.3 embargoed rolling inner validation and prohibit reporting inspected 2015 as test.
- **C04:** Audit the incomplete final-year guard and require coverage of every loader; AGENTS creation remains a future task.
- **C05:** Specify manifest-backed cash interest and excess Sharpe consistently across broker, benchmarks and RL.
- **C06:** Pin market-relative open-to-open labels with raw-return diagnostics and explicit label maturity.
- **C07:** Add T0.4 historical universe audit and a rules-based 2016 fallback with disclosed survivorship limits.
- **C08:** Require paired uncertainty estimates, sample counts and block-bootstrap comparisons.
- **C09:** Include neutral no-news rows and separate all/news/no-news evaluation.
- **C10:** Pin matched LightGBM search budgets, seeds, folds and full model/config manifests.
- **C11:** Add ranking-model baselines and record that the published artifact is trained through 2026-11-10.
- **C12:** Specify continuous-action PPO, discrete/turnover ablations, at least 200k steps and five seeds.
- **C13:** Retain a mandatory independent environment/backtester P&L equivalence test.
- **C14:** Make event context and Noah-authored headline labels required for the news contribution.
- **C15:** Add T0.5 two-machine environment setup; reuse the existing uv.lock.
- **C16:** Require confirmed experiment registration for non-prototype reportable runs.
- **C17:** Gate Alpaca implementation on account-specific access/coverage/rate-limit verification.
- **C18:** Add scope tiers, a dated scope decision and outstanding instructor requirements.
- **C19:** Add a verified source-to-target prototype reuse map; distinguish research docs from package code.
- **C20:** Replace the next-session sequence with environment/hygiene/conventions/data prerequisites.

**Project:** Final project, NSCC AI Graduate Certificate
**Base repo:** `quant-lab` (existing: historical market data, financial features, backtester with trading costs, performance reporting, 7-day ranking model, custom-dataset support)
**Working split:** Noah starts each task; Codex implements that task only. This v2 review edits the plan document only. It does not create AGENTS.md, install packages, move modules, register experiments, commit or push. The authorized prototype task completed immediately before this review is preserved separately.

**Canonical plan:** this file supersedes the informal next-step list in `research/04_news_rl/README.md`. Prototype results remain historical evidence, not completion of the formal tasks below. **Current next task: T0.5** to resolve the remaining T0.0 environment/second-machine acceptance. The prototype archive is now published on its feature branch; T0.0 is not fully accepted until those checks pass. No new implementation starts during this plan review.

---

## 0. How to use this plan

1. Put this file in the repo at `docs/NEWS_RL_DEV_PLAN.md`.
2. Copy section 1 into `AGENTS.md` at the repo root. Codex reads that file automatically, so the rules apply to every session.
3. Run the tasks in order. Each task contains a **Codex prompt** to paste, a list of **deliverables**, and **acceptance checks** that you verify yourself before starting the next task.
4. Do not start a task until the previous one passes its checks. When the corresponding implementation task is explicitly started, commit after its acceptance checks pass, using the task ID in the message (for example `T2.1: point-in-time news alignment`).

---

## 1. Ground rules for Codex (copy into AGENTS.md)

```markdown
# AGENTS.md — quant-lab news/RL extension

## Scope discipline
- Implement ONLY the task named in the prompt. Do not refactor unrelated code.
- If the task needs a change to existing quant-lab modules, stop and describe the change first.
- Every new module gets meaningful tests under tests/. The full `pytest -q` and required Store/Parquet checks are acceptance gates. If unavailable or failing, record the blocker and do not mark the task accepted; isolated passes do not substitute for them.
- Changes to shared loader/engine modules require the concrete impact to be described before editing, within the task's authorized scope. This plan-review phase changes documentation only.

## Data and leakage rules (non-negotiable)
- Every feature row carries `available_at` (UTC timestamp when ALL its inputs were knowable).
- A feature may be used for a decision at time t only if available_at <= t.
- `published_at` is the ORIGINAL publish/created timestamp, never `updated_at`. Publication time alone does not prove historical availability of today's text.
- `available_at` is the latest of original publication, documented feed observation/delivery, and the availability of the exact content version used, plus any declared operational latency. Preserve timestamp provenance. Never invent a historical first-seen time.
- A revised headline/body cannot be backdated to its original creation time. If original text/version availability is unverifiable, exclude it from clean historical inference or flag a separate retrospective experiment. A download captured today is known today, not years ago.
- Labels (forward returns) are computed from an achievable entry: the first tradable
  price STRICTLY AFTER available_at (see docs/conventions.md).
- Never fit scalers, encoders, vocabularies, thresholds or hyperparameters on validation or test data.
- The FINAL TEST window is locked. Code that loads dates inside it must raise unless
  the env var QL_FINAL_EVAL=1 is set. Never set it yourself.

## Reproducibility
- All randomness is seeded from config. Configs live in configs/*.yaml; no unexplained magic numbers in non-prototype code.
- Every non-prototype run is registered through quant-lab's existing experiment database with config hash, git commit, data-manifest hashes and metrics. Require a confirmed registration receipt; `register=True` alone is insufficient if the database is unavailable.
- Unregistered runs cannot be cited in formal research comparisons. Clearly marked local prototype/shakedown reports are an explicit historical exception; do not relabel them as registered evidence.
- Raw downloaded data is immutable (data/raw/). Derived data goes to data/processed/ with a
  manifest (source, query params, row counts, date range, git hash).
- API keys come from environment variables only. Never commit .env.

## Reporting
- End each session with: files changed, how to run, test results, known limitations.
```

---

## 2. Fixed decisions (lock these before T1)

| Decision | Choice | Why |
|---|---|---|
| Decision frequency | Daily, executed at next session open | Fits the existing engine. Avoids intraday execution modeling. |
| Horizons | 1, 3, 5 trading days | Matches the outline |
| Universe | About 50–100 liquid US large caps selected point-in-time under T0.4; historical S&P 100 membership only if verified | Never use today's members retrospectively or choose stocks by hand. A fixed fallback uses rules and information available on 2016-01-01. |
| RL universe | 10–20 names plus cash, selected by predeclared availability/liquidity rules | No hindsight stock picking; use the same eligible assets for matched strategy comparisons. |
| Train | 2016-01-01 → 2024-11-30 | Older history |
| Validation | 2024-12-09 → 2025-11-21 | Used for model selection. The 5-trading-day gaps act as embargo. |
| **Final test (locked)** | **2025-12-01 → 2026-11-30** | The most recent year, untouched until the design is frozen |
| Costs | Existing cost model, calibrated/documented for the data, plus 2× sensitivity | Prototype 5+5 bps is only a scenario. |
| Cash | Daily manifest-backed risk-free accrual on uninvested cash in every account | Use locally stored DTB3 or an equivalent source, with availability-aware lag and documented day-count/yield conversion. |
| Primary labels | Market-relative adjusted open(t) → open(t+h), h=1/3/5 sessions | Equal-weight eligible universe benchmark; SPY alternative. Raw returns are diagnostic. |
| Tuning | Rolling inner CV inside train; fixed validation year for final model choice | All tuning, feature/checkpoint selection and design changes use train or validation only. Inspected 2015 is never a test. |

The final-test dates above remain locked. Do not slide the window in response to outcomes or data access. Any instructor-required change needs Noah's explicit decision before final evaluation and an archived reason.

Cash interest must apply identically to broker, rule strategies, benchmarks and RL. Store source/query/date-range hashes. Convert the quoted yield using its actual convention: DTB3 is a discount-basis quote, not automatically an effective annual return divided by 252. Choose and document a consistent conversion, accrual over elapsed calendar days and publication lag. Compute Sharpe on daily strategy return minus contemporaneously available risk-free return. The prototype's 0% cash was a simplification; do not assert it is harmless or assume a future year's rate.

### News source recommendation

| Source | Coverage | Timestamps | Verdict |
|---|---|---|---|
| **Alpaca News API (Benzinga)** | Candidate source; historical depth, entitlement and account-specific limits must be verified in T1.1 | Audit created/updated fields, original content versions and historical availability provenance | **Provisional primary**, subject to access and coverage gates; no free-access or full-history guarantee is assumed. |
| FNSPID | Historical candidate; verify version/license/date range before use | Aggregated provenance and date-only records need conservative treatment | Secondary/robustness only; an archive ending in 2023 cannot cover the proposed validation/test. |
| Other vendor archives | Verify actual entitlement, history and per-year coverage if the primary fails | Do not assume reliable timestamps or immutable content | Not an automatic fallback; record an explicit source decision. |

The T1.2 coverage audit confirms or rejects Alpaca before you build on it.

---

## 0.5 Prototype findings (Dec 2026)

- StockNet social posts, AAPL/MSFT/JPM/XOM; fit 2014 and inspect Jan–Sep 2015.
- Ridge text features modestly improve 3/5-session direction accuracy but worsen magnitude error; no dependable edge is established.
- The homemade 13-action policy-gradient learner uses only 2,400 daily steps per run; this is not a test of full-scale PPO.
- At each cost scenario, every RL group's mean return is negative; **some individual seeds are positive**, including a controlled agent at +2.96% at base costs. “Every agent lost” would be incorrect.
- Five-session decisions plus a 10-point basket deadband reduce mean fills by about 72%/81%; only 3 of 6 paired seed/input comparisons improve.
- Trial 003 adds two bounded 2014 quarters and locked family selection. Buy-and-hold wins (+8.36% compounded versus RL +4.32%/+4.91%); its later 2015 replay loses 5.41%. This is still development evidence.
- Carry over tested timing/provenance and dedup patterns, broker reuse, turnover-control options, reporting and verification patterns, with formal integration tests before promotion.
- Test history: 54 isolated checks after trial 002; **61 now pass**, plus artifact audits. Full pytest/Store integration remains unverified.
- Retire StockNet, its assumed 24-hour delay, hashed-word features and homemade learner from the formal pipeline; preserve them only as archived shakedown artifacts.
- No causal, semantic or general RL conclusion is drawn; 2015 is inspected and cannot be a clean test. No intended recent-year final test was evaluated.

Placement note: this findings section follows decisions to satisfy the requested rules → decisions → findings → phases reading order. The requested “0.5” heading is retained; no task ID changes.

---

## 3. Phases at a glance

| Phase | Goal | Rough timing* |
|---|---|---|
| P0 | Understand quant-lab and set conventions | Week 1 |
| P1 | News ingestion and coverage audit | Weeks 1–2 |
| P2 | Point-in-time dataset with labels | Weeks 3–4 |
| P3 | News/event features | Weeks 4–6 |
| P4 | **Milestone 1:** market-only vs. market+news baseline | Weeks 6–8 |
| P5 | Simple trading rules in the backtester | Weeks 8–9 |
| P6 | RL environment and agent | Weeks 10–14 |
| P7 | Freeze design, run final test once, write up | Weeks 15–17 |

*Assumes a deadline around April 2027. Adjust to the real date. P4 is the go/no-go point. If news adds nothing there, that is still a valid result, and the RL agent then trains on market features only.

---

## 3.5 Scope tiers

- **Tier 1 — must pass:** P0–P4 on clean data with confidence intervals and a write-up addressing question 1. Event/context work and human labels remain required for the news contribution.
- **Tier 2 — target:** P5 on validation and, after freeze/authorization, the final test; address question 2.
- **Tier 3 — stretch:** P6 full-scale RL and its comparisons; address question 3 only if resources and acceptance gates permit.
- **Scope decision:** by **2027-03-01**, or six weeks before the confirmed deadline if earlier, decide whether Tier 3 can finish. Otherwise freeze at Tier 2. Tier 1 alone must be described honestly as the achieved scope.

> TODO (Noah): confirm deadline, rubric, demo/presentation and report format with the instructor. If RL is a course requirement, revise the tier decision before starting implementation; do not silently drop it.

---

## P0 — Reconnaissance and conventions

### T0.0 Repo hygiene and prototype preservation
**Codex prompt:**
> When this task is started, archive the prototype on `feature/news-price-baseline`, commit with the task ID and push to the authorized repository. Include all necessary source/tests under `quantlab/research/` and `tests/research/`, research docs, aggregate results and manifests/hashes for trials 001–003. Raw archives and large run artifacts stay excluded; preserve a manifest/reference for `data/runs/turnover_development_002/` and the latest trial. Verify source-snapshot provenance. Never force-add keys, credentials or large raw data. Then document a fresh-clone reproduction on the second machine.

**Acceptance:** the branch exists remotely; a fresh second-machine clone can install dependencies and run `pytest -q` for the prototype checks; manifests identify every cited run and required data. Coordinate with T0.5 if setup is a blocker. A blocked environment is not a passed T0.0.

> Status (T0.0 preservation work): published archive commit `f84c296b584c6ed0d5dc53511447f4cce82f5fc1` on `feature/news-price-baseline`; the GitHub tree equals the reviewed local tree. Source/tests, aggregate results, the exact raw-source manifest, four detailed-run inventories and verified historical source snapshots are preserved. All 61 isolated tests pass from a separate same-machine clone without original data. See `docs/PROTOTYPE_HANDOFF.md`. No raw archives or credentials are included. Full pytest fails before collection because dependencies are unavailable; an actual second-machine check remains pending. Next prerequisite: T0.5.

### T0.5 Reproducible environment on two machines
**Codex prompt:**
> Reuse and audit the existing `pyproject.toml` and `uv.lock`; pin any new required dependencies through the same workflow. Add Makefile/justfile `setup`, `test` and `report` targets. Install the full application and test dependencies, run the full repository suite and Store/Parquet integration, and reproduce on desktop and laptop. Resolve failures before calling the task complete; do not replace application tests with prototype-only unittest checks.

**Acceptance:** `make setup && make test` (or equivalent documented just targets) passes on both machines; report generation works from the same locked environment. Record OS/Python/tool versions and any unavailable private data access.

> Status: `uv.lock` and `pyproject.toml` exist; pytest/ruff are declared dev dependencies. The current runtime still lacks pytest, ruff and several application dependencies; terminal DNS prevents installation/shared pulls here. No Makefile/justfile was found. ReportLab is available in this runtime but must be captured as a report dependency for reproducible setup. Two-machine acceptance is pending.


### T0.1 Map quant-lab
**Codex prompt:**
> Read the quant-lab repository without changing any code. Write `docs/ARCHITECTURE_NOTES.md` covering: (1) how market data is stored and loaded (formats, frequency, adjustment for splits/dividends, timezone); (2) how the existing financial features are computed and whether each has an availability timestamp; (3) the backtester's interface: how a strategy supplies signals/weights, when orders fill, and how costs are applied; (4) how a custom dataset is registered; (5) how the 7-day ranking model is trained and how its train/test split is defined; (6) whether the universe is point-in-time (survivorship-bias-free) or a fixed current list. Quote file paths and function names. List anything that looks like a lookahead risk.

**Acceptance:** You can answer all six questions from the notes. Lookahead risks are listed, even if the list says "none found."

### T0.2 Conventions doc, final-year lock and cash interest
**Codex prompt:**
> Create `docs/conventions.md` and `configs/splits.yaml` from section 2. Implement `quantlab/guards.py::assert_not_final_test(dates)`, raising on any interval overlapping the locked year unless Noah explicitly sets `QL_FINAL_EVAL=1` for T7.2. Never set that variable yourself. Apply the guard at every market/news/feature/label/RL data-loader entry point, including bulk interval reads, cached paths, indirect calls and missing-date defaults. Document narrowly scoped non-outcome metadata/calendar exceptions if required; do not bypass the guard via a generic Store reader. Create root AGENTS.md from section 1 if missing, as part of this implementation task.

> Pin the entry convention: decision after the previous session close, with inputs strictly available before the executable next open; realized labels are adjusted open(t) → adjusted open(t+h), h=1/3/5 exchange sessions. General timestamp alignment uses the first session open strictly after `available_at`; at-the-open equality goes to the following session. If a daily 09:00 cutoff is imposed, later arrivals wait for the next eligible decision rather than being backdated. Use this same order timing in features, labels, rules and RL.

> Implement `quantlab/data/risk_free.py` using manifest-backed locally stored yields, their availability lag and documented yield/day-count conversion. Test daily compounding across weekends/holidays, no future-rate fill, missing-rate policy, equity effects and excess Sharpe consistency. A contemporaneous adjusted yield series must not be substituted for historical values without a revision audit.

**Acceptance:** a test inventories every loader entry point and proves each rejects a final-window date and an overlapping range. Test 15:59 ET, 09:31 ET, exactly-at-open, holiday/DST and the operational decision cutoff. No final-window outcome is loaded to test the guard. Full pytest and Store/Parquet checks pass. Create AGENTS.md if absent.

> Status: no root AGENTS.md, `quantlab/guards.py`, `assert_not_final_test`, or `QL_FINAL_EVAL` integration was found. `quantlab/research/news_cli.py` exposes an explicit `--evaluate-test` output gate; it does not guard every loader. `DataPortal.at()`/`mine()` enforce known-date/session visibility, which is not a final-year prohibition. `public_stocknet` is fixed to old data and the prototype learner rejects training outside 2014, but neither substitutes for a universal guard. Inventory `Store.read`, `DataPortal` readers, acquisition clients, panel builders, labels and RL adapters during implementation.

> Status: `quantlab/engine/statistics.py` currently documents risk-free rate zero; broker documentation has no cash interest. No DTB3/risk-free accrual pipeline was found in the inspected paths. Implementing interest changes shared accounting and must include the equivalence tests in T6.1.

### T0.3 Rolling inner validation with an embargo
**Codex prompt:**
> Implement `quantlab/eval/splits.py::walk_forward(train_range, n_folds, embargo)` using expanding training windows and a five-session embargo before each evaluation block. Bound preprocessing and fitting to the fold's training rows. Purge labels whose outcome windows overlap the fold evaluation, regardless of the calendar gap. P4/P6 tune only within these training folds; the fixed validation year selects the final candidate. Export explicit date/sample membership and configuration to every manifest.

**Acceptance:** tests assert no evaluation row lies within the five-session gap after fitting, no training label matures into evaluation, fitting/scaling ignores mutated later data, and no final-test date enters a fold.

> Status: prototype `news_baseline.py` purges crossing outcomes; `inner_validation.py` has two fixed 2014 quarters with bounded scalers and no later-data fitting. It does **not** implement the requested five-session embargo or reusable `quantlab/eval/splits.py::walk_forward`. Trial 003 is reusable design experience, not completion of T0.3.

### T0.4 Point-in-time universe and membership audit
**Codex prompt:**
> Audit historical index membership and security identity data. If an adequately timestamped index history exists, implement `universe_asof(date)` against it. Otherwise use the existing point-in-time liquid-stock construction if its historical source coverage is auditable, or document a fixed universe selected by explicit rules using only information known on 2016-01-01 (for example the top100 by then-known market cap). Define the 10–20-stock RL subset without future coverage/returns selection. Keep delistings, missing exit outcomes and corporate actions visible in coverage diagnostics; no handpicked survivors.

**Acceptance:** sample past membership/security identity dates are verified; universe membership uses no future fundamentals or today's constituents; the fallback and remaining survivorship/source-revision risks are in conventions and every result.

> Status: `quantlab/features/universe.py::universe(portal,on)` builds `us_top3000_adv1m` from prior-visible data, market cap and liquidity; `quantlab/engine/universe.py` implements dynamic selection. No dedicated historical S&P100 constituent table/helper was identified in the inspected data paths. A constructed pool is not proof of historical index membership or complete delisted coverage; real historical data availability remains to be audited. StockNet's four manually chosen survivors are not the formal universe.

---

## P1 — News ingestion

### T1.1 Alpaca news downloader
**Codex prompt:**
> First verify the current Alpaca news API access terms, history depth, pagination and rate limits for Noah's actual account tier. Record official documentation, account entitlement evidence, licensing/retention limits, expected volume and estimated full-universe download time. If the estimate exceeds about 24 hours, propose a smaller rules-based universe and an explicit trade-off before downloading. Do not assume a free account provides the planned history. This access check is part of the future T1.1 implementation task, not completed by this plan review.

> Implement `quantlab/news/alpaca_client.py` and a CLI `scripts/download_news.py` that pull historical news from the Alpaca News API (`/v1beta1/news`) for a list of symbols and a date range. Requirements: keys from env vars; paging via page_token; rate limiting with backoff; resumable (checkpoint per symbol-month); write raw JSON lines to `data/raw/news/alpaca/{yyyy}/{mm}.jsonl` without modifying fields; and record `fetched_at`. Do not fetch dates in the final-test window yet (respect the guard). Write a manifest. Unit-test pagination and resume with a mocked HTTP client.

**Acceptance:** One month for 5 tickers downloads, and re-running it is a no-op.

> Status: an FMP capture/provenance adapter exists in the prototype, not an Alpaca downloader. No Alpaca account entitlement, original-text-version history or complete 2016–2026 news coverage has been verified. Use T1.1/T1.2 as an access/provenance gate; do not silently substitute creation timestamps for unavailable historical arrival times.

### T1.2 Coverage and timestamp audit (decision gate)
**Codex prompt:**
> Write `notebooks/01_news_coverage.ipynb` (or a script that outputs a markdown report) over the downloaded universe for train+validation: articles per ticker per month; % of ticker-days with ≥1 article; distribution of publish times by hour (ET); share of articles with created_at != updated_at and the typical gap; duplicate/near-duplicate headline rate; share of articles tagged with >5 tickers (roundups); any gaps longer than 7 days per ticker. Output `reports/news_coverage.md` with charts.

**Acceptance (you decide):**
- Do ≥30–40% of ticker-days in the universe have news? If not, narrow the universe to well-covered names.
- Are there any large gaps across the whole source? If so, exclude those periods or document them.
- Do timestamps look like real publish times (intraday distribution, pre-market spikes around earnings)?

**Additional gate:** verify that the text version and timestamp provenance are usable historically, not just that an article has a plausible created time. Coverage must not be audited by opening the final-year outcomes; the locked year remains guarded. Source limits may force a documented scope change rather than a falsely clean dataset.

### T1.3 Normalize and deduplicate
**Codex prompt:**
> Build `quantlab/news/normalize.py` that converts raw Alpaca records to a parquet table `news_items` with columns: news_id, ticker (one row per ticker mentioned), headline, summary, body (optional), source, author, published_at_utc (from created_at), updated_at_utc, n_tickers_tagged, is_primary_ticker (heuristic: ticker or company name in headline), dedup_cluster_id. Deduplicate near-identical headlines within 24h per ticker (normalized text + MinHash or TF-IDF cosine > 0.9); keep the earliest historically available version. Preserve original publication, revision, feed-observation/provenance, content hash and the as-of text snapshot. Do not take a later revised headline/body and assign it the original `created_at`. Expand historical ticker-to-SID mapping at the publication date, including symbol reuse. Tests cover dedup, repeated later events, ticker explosion/reuse and content-version timing.

---

## P2 — Point-in-time dataset with labels

### T2.1 News-to-session alignment
**Codex prompt:**
> Implement `quantlab/datasets/news_alignment.py`. For each news row, compute `decision_session` = first session whose open is strictly after the verified `available_at` of the exact content version (use quant-lab's checked-in exchange calendar first; add pandas_market_calendars only if needed and validate parity, including half-days). Aggregate news per (ticker, decision_session): count, list of news_ids, the latest verified availability across included inputs as `available_at`. Respect the configured operational decision cutoff, source latency and existing conservative DataPortal gate; original publish time alone is not a claim that the exact article text was known. Tests across a weekend, a holiday, a half-day, and DST changes.

### T2.2 Labels
**Codex prompt:**
> Implement `quantlab/datasets/labels.py`: for each (SID, session), use adjusted open(t) → adjusted open(t+h), h=1/3/5 exchange sessions. The primary target is stock return minus equal-weight eligible-universe return over that identical window, with SPY as an alternative. Keep raw returns as secondary diagnostics. The cohort is chosen as-of entry, and benchmark membership/weights and missing bars/delistings are explicitly handled without future-known selection. Record label_end_at and maturity; never forward-fill an unavailable exit. Use split/dividend-adjusted prices consistent with quant-lab. Also add the realized volatility of the horizon window for later risk-adjusted metrics. Never compute labels for the final-test window unless the guard allows it. Tests use a synthetic price series with known answers.

### T2.3 Assemble the experiment table
**Codex prompt:**
> Build `scripts/build_news_dataset.py`, which produces `data/processed/news_panel.parquet`: one row per (ticker, session) for the whole universe, including days WITHOUT news (has_news=0). Columns: market context features available at the prior close (returns 1/5/20d, volume z-score, 20d volatility, market and sector returns, and existing quant-lab features joined point-in-time), news aggregates from T2.1 (empty for no-news days), labels from T2.2, and available_at for every feature group. Use neutral no-news features on days without articles: zero counts, explicit `has_news=0`, missing sentiment handled by a training-fitted policy rather than fabricated positive/negative values. Preserve these rows during fitting and evaluation, and audit coverage. Prototype tweets covered 87.0%/92.7% of train/evaluation rows; real news may be much sparser. Add an automated leakage test: for a random sample of 1,000 rows, assert every feature's available_at < the decision session open. Write a manifest.

**Acceptance:** The leakage test passes. You spot-check five well-known events (for example a surprise CEO exit or a major earnings miss) by hand: the news lands on the right session, and the label matches the move you can see on a chart.

---

## P3 — News and event features

Start cheap and add complexity only if it helps on validation.

### T3.1 Baseline text signals
**Codex prompt:**
> Implement `quantlab/news/features_basic.py` producing per (ticker, session): news_count, abnormal_news_volume (count vs. trailing 60-session mean for that ticker), headline sentiment from FinBERT (ProsusAI/finbert) aggregated as mean/min/max and count-weighted, is_primary share, and novelty = 1 − max cosine similarity of today's headline embeddings to that ticker's prior 7 days of headlines (sentence-transformers, all-MiniLM-L6-v2). Cache model outputs per news_id. Batch on GPU if present, CPU otherwise.

### T3.2 Event taxonomy
**Codex prompt:**
> Implement `quantlab/news/event_types.py`, which classifies each headline into a fixed taxonomy: earnings, guidance, management_change, M&A, legal/regulatory, product, analyst_rating, capital_raise/buyback, macro/sector, other. Version 1: keyword/regex rules plus Benzinga channel tags if present. Version 2 (behind a config flag): zero-shot with a small NLI model. Output per-session counts per type. Build a small CLI/notebook labeling tool that shows a headline and records Noah's chosen class to CSV, with stable IDs, versioning and a resumable workflow. Noah supplies all 300 human labels: 150 for rule development and 150 held out for event-class evaluation. Codex must not fabricate labels or replace the held-out human assessment. Report precision/recall per class, class counts and disagreement/ambiguity handling.

> **T3.2 and T3.3 are required for the news/event contribution.** Hashed word counts cannot reliably distinguish an unexpected departure from a planned succession. Keep both tasks in Tier1; richer pretrained-model variants may remain optional.

> **Noah labels the 300 headlines personally.** It's tedious, but it gives the event-type features a measured accuracy, and that's something the write-up can stand on.

### T3.3 Context features for the "Jensen" case
**Codex prompt:**
> Add context features for management_change events: departure_unplanned (keywords: "abrupt", "effective immediately", "steps down", "resigns" vs. "retire", "succession plan", "transition"), successor_named, and role (CEO/CFO/other). Add earnings surprise if quant-lab has consensus estimates; otherwise skip and document it. Keep these as separate feature columns so their marginal value can be ablated.

### Leakage note for pretrained models (put this in the write-up)
- FinBERT, MiniLM and NLI models are small classifiers and encoders. Their names or small sizes do not establish an appropriate training cutoff. Pin artifact/version, training-corpus dates where available, tokenizer and license. Do not claim leakage is low without evidence; unknown or later pretraining must be disclosed and may require a separately flagged experiment.
- **Do not** use a modern LLM (GPT, Claude, etc.) to score or label news in the validation or test period. These models have read about those events and what happened next. If you add LLM features later, restrict them to models whose training cutoff predates the evaluation window, or report them as a clearly flagged, non-clean experiment.

---

## P4 — Milestone 1: does news help?

### T4.1 Matched baselines and the existing ranking model
**Codex prompt:**
> Implement `scripts/train_baselines.py`, which trains matched LightGBM models using exactly the same search space, trial budget, seeds and T0.3 inner folds in both arms. All hyperparameters/preprocessing are fitted inside the training folds, with the fixed validation year used for the final model choice: (A) market features only, (B) market + news features. Target: market-relative 1/3/5-day return (regression), plus a classification variant (top vs. bottom tercile). Use purged walk-forward CV inside train (expanding window, 5-session embargo). Report on validation: Pearson and Spearman IC per day (mean, t-stat, % positive days), hit rate, and long–short top/bottom-quintile return before and after costs. Also break out results for (i) news days only and (ii) by event type. Save models, configs and metrics to `runs/{timestamp}/`.

**Additional requirements:** report market-relative labels first; name LightGBM and its exact version in the report. Save full YAML configuration, model/search budget, CV membership, seeds and data/model hashes in the confirmed registered experiment. Report all days, news days only and no-news days only, including errors and sample sizes.

Add **C = the existing 7-day ranking-model architecture retrained cleanly**, and **D = its score plus news features** (same fitting/search controls). The question becomes whether news adds information beyond quant-lab's existing model. A seven-day rank target is not the same as a 1/3/5-session numeric return target: disclose the mismatch or add a matched-horizon arm. Training-fold score inputs for D and RL must be out-of-fold; validation/test scores must come from strictly earlier frozen fits. In-sample ranking scores are not clean training features.

> Status: `quantlab/models/short_v1.py::score` calls `_trained.score`; `_trained.load` reads SHA-checked `models/<version>/model.json.gz`. `short_v1.TRAINED_THROUGH` is **2026-11-10**, inside the proposed locked final year. `research/short_train.py::train` fits all supplied matured-label rows rather than a held-out-year split. The published artifact must not score the proposed historical evaluation as a clean baseline. Retrain new immutable versions on the specified train-only cutoffs; preserve the group's published artifact. This is verified source metadata, not a loaded final-year outcome.

> Status: `quantlab/research/experiments.py::study(...,register=True)` supports the existing DB and `record_start`/`record_end`, but falls back to local draft operation if the DB is unreachable. Non-prototype reporting therefore needs an explicit successful-registration check plus config/data hashes, not merely a requested registration flag. All current prototype runs are local drafts.

### T4.2 Is the difference real? (mandatory)
**Codex prompt:**
> Add `quantlab/eval/compare.py`: a paired block-bootstrap (block = 20 sessions) of the daily IC difference B − A, with a 95% CI; a Diebold–Mariano test on squared errors; and a feature ablation (drop each news feature group, re-evaluate). Output `reports/milestone1.md`. This task is mandatory before any formal answer to a research question. Use paired 20-session block resampling (plus predeclared block-length sensitivity), report confidence intervals, sample counts and serial-dependence/overlapping-label assumptions; do not call seeds or correlated stock-days independent periods. An event-subgroup result needs predeclared subgroup/multiple-comparison handling. Treat DM as a diagnostic with appropriate dependence-robust assumptions, not an automatic significance certificate.

**Go/no-go:**
- **B beats A** under the preregistered comparison with a 95% CI excluding zero, at least on news days or for specific event types → news signals go forward into P5/P6.
- **Inconclusive/no demonstrated improvement** → report the point estimate, CI, power/sample limits and event-subgroup evidence. A wide CI is not proof that news has no effect. Continue to RL on market features so you can still answer question 3.

---

## P5 — Simple trading rules

### T5.1 Signal strategies in the existing backtester
**Codex prompt:**
> Register the model B (and A) predictions as a quant-lab custom dataset. Implement three rule-based strategies on the RL universe: (1) top-k long-only by predicted 5-day return, rebalanced weekly; (2) the same, rebalanced daily with a no-trade band to cap turnover; (3) event rule: buy on positive-sentiment earnings/guidance news, hold 5 days, with a stop-out on unplanned management departures. Add benchmarks: equal-weight buy-and-hold and SPY. Run on validation with 1× and 2× costs. Report CAGR, Sharpe, max drawdown, turnover, and the per-year/per-quarter consistency table.

Also include the clean retrained ranking-model strategy as a baseline and accrual on all uninvested cash. Use the same risk-free series and excess-Sharpe convention in every strategy. An event stop-out triggered by an article can execute only at the next eligible tradable price after that article becomes available; do not simulate an unobservable intraday fill. Register all reportable runs and retain 1×/2× cost results.

These are the bars the RL agent has to beat.

---

## P6 — Reinforcement learning

### T6.1 Trading environment
**Codex prompt:**
> Implement `quantlab/rl/env.py` as a Gymnasium env. Observation: for each of N assets, the last L sessions of selected market features + news features + training-fold out-of-fold A/B predictions and the clean ranking-model score; plus current weights, cash fraction, and drawdown from peak. For validation/test, use the earlier frozen models; do not expose in-sample fitted predictions as a clean historical feature. Action: N+1 continuous logits → softmax weights (assets + cash), projected/validated against limits. Keep the prototype's discrete action set as a separate ablation. Enforce constraints in the env, not the agent: max weight per asset (e.g. 20%), long-only for v1 (no borrowing), and a minimum trade size. Transitions: the decision after the close of session t executes at the open of t+1 using quant-lab's cost model. Reward: log portfolio return including risk-free cash accrual and execution costs, minus λ·turnover; optional drawdown penalty (config). Episodes: random start dates within the split, length 126 sessions. Use the same fills and costs as the backtester. Write a test asserting that the env's P&L for a fixed weight sequence equals the backtester's P&L within 1e-6.

> Keep five-session scheduling and the 10-percentage-point deadband as separate config options, alongside λ·turnover. Evaluate no control, schedule, deadband and penalty arms with a fixed comparable tuning budget; disclose daily steps versus actual policy-decision counts. Do not silently choose one arm from inspected test returns. Cash uses the same risk-free accrual and reports excess Sharpe.

> The fixed-weight equivalence test must run the Gymnasium adapter and a separate backtester invocation, comparing the complete equity path, cash, holdings and final P&L to 1e-6 with fees, slippage, interest and final liquidation. Using the same broker helps but does not replace this independent path test.

> Status: `quantlab/research/trading_env.py::TradingEnv` delegates execution to `quantlab.engine.brokerage.Broker` via a research-only `CashBroker`. It uses adjusted synthetic units, zero-interest cash and scalar log-return rewards. Prototype accounting/numerical tests exist, but no independent Gymnasium-versus-backtester fixed-weight equivalence test including cash interest has been established. T6.1 remains pending.

> That equivalence test matters more than anything else in P6. If the environment and the backtester disagree, every RL result is suspect.

### T6.2 Agent training
**Codex prompt:**
> Train PPO (stable-baselines3) on the train split. Evaluate every configured K steps against T0.3's inner training folds and choose the checkpoint using a predeclared aggregate excess-Sharpe criterion there. Use the fixed validation year for the final candidate choice, rather than repeatedly changing designs/checkpoints against it. Use at least **200,000 environment steps per seed** and **five seeds**. Any larger budget or checkpoint choice must be predeclared or selected using the training-only inner folds, with one consistent final validation choice; no test-based changes. Log to TensorBoard and register every non-prototype run with config/git/data hashes. Name the training budget, network, action space and seed set in reports. Add sanity runs: (a) a required shuffled/time-permuted feature negative control, with train/evaluation randomization and seeds recorded; diagnose if it performs unusually well rather than assuming it must lose on every finite sample; (b) zero costs vs. real costs; (c) a reward-hacking check — inspect if turnover or concentration hits constraint limits.

### T6.3 Comparison
**Codex prompt:**
> Produce `reports/rl_vs_rules.md` comparing on validation: PPO (mean ± std over 5 seeds), the best P5 rule strategy, equal weight, and SPY. Metrics: Sharpe, CAGR, max drawdown, turnover, and per-quarter win rate vs. the best rule. Repeat with the observation stripped of news features to isolate news value inside RL. Report paired block-bootstrap 95% CIs for excess-Sharpe differences: RL minus the best preregistered rule, and price-plus-news minus price-only. Include point estimates, sample counts, effective independent-period/block descriptions, and dependence limits. Five seeds do not create five independent market histories. Do not answer question 3 without uncertainty estimates.

**Honest expectation:** PPO frequently fails to beat a good rule on daily equity data, because the signal-to-noise ratio is low. If that happens here, it answers research question 3 and is worth reporting. Don't tune on the test year to make it go away.

---

## P7 — Freeze and final evaluation

### T7.1 Freeze
Write `docs/FROZEN_DESIGN.md`: the exact configs, model checkpoints, feature list, and git commit for every strategy being evaluated. Tag the commit `v-frozen`. From this point on, no code changes except bug fixes, and every fix must be documented.

### T7.2 One-shot test run
**Codex prompt:**
> With QL_FINAL_EVAL=1, download news and prices for the final-test window, rebuild features with the frozen pipeline (fit nothing new), and run every frozen strategy once. Produce `reports/final_test.md` with the same tables as P4–P6 plus the 2× cost sensitivity. Include the paired block-bootstrap CIs for RL versus the best rule and price-plus-news versus price-only, with exact point estimates and independent-period/block counts. Every reportable run requires confirmed DB registration. Do not modify any model or config. Noah enables `QL_FINAL_EVAL=1` explicitly for this frozen task; Codex never enables it independently.

**Minimum scope:** Tier1 can report its validation research without pretending P5/P6 were completed. Tier2/3 final evaluation occurs only for the frozen, accepted scope and explicit final-year authorization.

### T7.3 Write-up structure
1. Question 1: does news improve predictions? (P4 results and bootstrap CIs)
2. Question 2: do those predictions survive trading costs? (P5)
3. Question 3: does RL beat simpler policies? (P6, multi-seed)
4. Leakage controls: timestamps, entry convention, locked test year, pretrained-model caveat
5. Every comparison: point estimate, 95% CI, eligible sample size and number/definition of independent periods; distinguish seeds from market periods.
6. Limitations: prediction isn't causation; daily granularity misses intraday reaction; single news vendor; universe/survivorship notes from T0.1

---

## 4. Risks to watch

| Risk | Where it bites | Mitigation |
|---|---|---|
| Revised text backdated to original creation, or updated time mistaken for publication | Historical content leaks | Separate publication, exact-version availability and feed observation; block unverified versions in T1/T2. |
| Survivorship bias in universe | Inflated returns everywhere | Check in T0.1; use point-in-time membership or disclose |
| Multi-ticker roundup articles | Noisy features | is_primary flag, n_tickers_tagged filter |
| Peeking at test year "just to check" | Invalidates the project | Code-level guard; only run T7.2 once |
| RL overfits via repeated checkpoint/design selection | Optimistic validation numbers | Tune checkpoints in embargoed training folds; fixed validation choice, reported uncertainty and one frozen final evaluation. |
| Scope creep (intraday, more sources, LLM features) | Missed deadline | Park ideas in `docs/FUTURE_WORK.md` |

---

## 5. Next sessions

1. **T0.0** — preserve/commit/push the prototype and verify a fresh clone on the second machine; coordinate T0.5 if setup blocks acceptance. This review does not execute the push.
2. **T0.5** — reuse the dependency lock; get the full suite and Store/Parquet integration running on both machines.
3. **T0.1** — refresh architecture notes, including C07/C11/C13/C16 findings below. Prior informal review is not a substitute for the required notes.
4. **T0.2 + T0.3 + T0.4** — implement conventions, the comprehensive final-year lock, cash interest, open-to-open market-relative targets, embargoed walk-forward folds and the historical universe. Stage individual changes within the one-task scope rule; this is an ordered group of tasks, not permission for an uncontrolled combined rewrite.
5. **T1.1 → T1.2** — first verify actual news access/terms/depth/rate limits, then download the allowed non-test history and run the timestamp/content/coverage audit. That gate decides whether the source is usable.

---

## Appendix A — Prototype code reuse

**Verified layout:** executable prototype modules live under `quantlab/research/`, not in the documentation directory `research/04_news_rl/`. The latter contains the report generator, verifiers, protocols and result JSON. The formal pipeline must not import executable research code from either location. Promotion is a future reviewed move into a supported package, preserving meaningful tests; it is not performed by this plan review.

| Actual source | Verdict | Target / reason |
|---|---|---|
| `quantlab/research/news_signal.py` | Promote selected timing/provenance and dedup helpers | `quantlab/news/normalize.py`, `quantlab/datasets/news_alignment.py`, `labels.py`; adapt to the formal convention; retire hashed text encoding. |
| `quantlab/research/news_sources.py` | Promote provider-neutral archive/mapping/provenance patterns | `quantlab/news/provenance.py`; retain FMP only as an optional audited adapter, not the default source. |
| `quantlab/research/news_audit.py` | Promote audit patterns | `quantlab/news/audit.py`; add article-version and source-access coverage. |
| `quantlab/research/news_baseline.py` | Retire prototype Ridge learner from formal research | Replace with matched LightGBM; promote independently reviewed purging/fit-isolation tests into `quantlab/eval/splits.py`. |
| `quantlab/research/news_cli.py` | Retire prototype command orchestration | New task-specific scripts call promoted modules and confirmed experiment registration; do not import the research CLI. |
| `quantlab/research/public_stocknet.py` | Retire from formal pipeline | Preserve immutable shakedown data/manifests only; no 24-hour arrival fiction in clean news inference. |
| `quantlab/research/trading_env.py` | Promote broker-adapter/accounting patterns | `quantlab/rl/env.py`; replace synthetic-unit shortcut with audited corporate-action handling and interest; equivalence gate first. |
| `quantlab/research/policy_gradient.py` | Retire homemade learner | PPO/stable-baselines3; keep numerical and isolation tests as historical references. |
| `quantlab/research/trading_experiment.py` | Retire prototype runner | Formal rule/RL runners use configs, guards and registered studies. |
| `quantlab/research/turnover_experiment.py` | Promote control concepts | `quantlab/rl/controls.py`; scheduling/deadband remain separately tested config arms. |
| `quantlab/research/inner_validation.py` | Retire fixed 2014 runner; promote validated design patterns | `quantlab/eval/splits.py` and formal selection code; add the missing five-session embargo and larger history. |
| `research/04_news_rl/build_report.py` | Reuse as-is for historical prototype reports | Archive it with run provenance; formal report builder must consume confirmed registered runs and corrected conventions. |
| `research/04_news_rl/verify_turnover.py` | Reuse as-is for trial002 audit | Keep immutable source-snapshot hash checks; not a production loader. |
| `research/04_news_rl/verify_inner_validation.py` | Reuse as-is for trial003 audit | Keep saved-equity and selection checks; formal validation requires the additional embargo/CIs. |
| Protocol/result Markdown and `out/*.json` in `research/04_news_rl/` | Reuse as-is as archival evidence | Cite explicitly as inspected/unregistered prototypes, not formal research answers. |

> Status: all paths above were inspected. No source was moved, deleted or imported into a new production package during this review. Existing source/test modifications visible in git belong to the already-authorized prototype work, not this documentation-only plan update.

---

## Appendix B — v2 application verification

Plan review completed 4 December 2026, after the previously authorized prototype/PDF task finished. All C01–C20 changes are applied with the factual corrections and placement resolution noted below.

| ID | Applied | Location in plan | Notes / repo findings |
|---|---|---|---|
| C01 | Y | §0.5 | Corrected the false every-agent-lost claim; updated 54 to current61 and added trial003. Findings follow decisions to resolve the requested ordering conflict. |
| C02 | Y | T0.0 | Local branch/uncommitted state and existing ignore rules recorded. No commit/push during this review. |
| C03 | Y | §2; T0.3 | Prototype bounded folds exist, but reusable five-session-embargo CV remains pending. |
| C04 | Y | T0.2 | No universal final-year guard or root AGENTS found; CLI flag/session gates do not cover all loaders. |
| C05 | Y | §2; T0.2; T5.1; T6.1 | Zero-interest broker/risk-free-zero statistics recorded; quote conversion and publication lag specified. |
| C06 | Y | §2; T0.2; T2.2; T4.1 | Removed open-to-close ambiguity; adjusted open-to-open market-relative labels are primary. |
| C07 | Y | §2; T0.4 | Prior-visible liquid-stock pool exists; historical S&P membership and source coverage remain unverified. |
| C08 | Y | T4.2; T6.3; T7.2–T7.3 | CIs mandatory for formal answers; no claim that seeds or overlapping observations are independent market periods. |
| C09 | Y | T2.3; T4.1 | Neutral no-news rows and all/news/no-news reporting required. |
| C10 | Y | T4.1 | Matched LightGBM version/search/folds/seeds and registered config/hash records required. |
| C11 | Y | T4.1; T5.1; T6.1 | Published short_v1 trained through 2026-11-10; retrain clean immutable versions and use out-of-fold score features. |
| C12 | Y | T6.1–T6.2 | Continuous PPO, discrete and control ablations, >=200k steps ×5 seeds, and required negative controls. |
| C13 | Y | T6.1 | Broker reuse verified; independent full-equity equivalence including interest is not yet implemented. |
| C14 | Y | T3.2–T3.3 | Human-labeled event/context contribution required; Codex builds the tool and Noah supplies labels. |
| C15 | Y | T0.5 | Existing uv.lock reused; full suite, integration and both-machine runs remain acceptance blockers. |
| C16 | Y | §1; T4.1; T6.2 | study(register=True) can fall back to drafts; a verified registration receipt is needed for formal reporting. |
| C17 | Y | T1.1–T1.2 | Account-specific access/history/rates/time estimate remain future gates, not claims verified in this review. |
| C18 | Y | §3.5 | Three scope tiers, dated decision and instructor deadline/rubric TODO added. |
| C19 | Y | Appendix A | Maps actual quantlab/research sources plus every reporting/verifier script and documentation artifacts. No moves performed. |
| C20 | Y | §5 | Next sequence begins T0.0/T0.5; no subsequent implementation started. |

- [x] Changelog `v2 — 2026-12-04` lists every ID C01–C20.
- [x] All 20 original task IDs and their relative order are retained; four prerequisite tasks are added without duplicates.
- [x] Every requested repo-verification item has a `> Status:` note: guard, cash accounting, universe, ranking-model provenance, broker equivalence, environment and registration.
- [x] Reading order is rules → decisions → prototype findings → phases → scope tiers → appendix. To resolve the change request's conflicting placement directions, the retained §0.5 heading appears after §2 rather than directly after §0.
- [x] A SHA-256 inventory comparison of **404 non-docs repository files** shows no additions, removals or content edits during the plan-review phase. Only `docs/NEWS_RL_DEV_PLAN.md` was created for this review.
- [ ] Global `git status` contains only docs changes: **not true**, because the already-authorized prototype work (completed before review) remains uncommitted. No such code was altered during the plan review, and none was reverted to manufacture a clean status.
- [ ] Full `pytest -q`, lint and Store/Parquet checks: not performed in this documentation-only review; missing runtime dependencies/network remain blockers. The immediately preceding prototype stage recorded 61 passing isolated tests and a passed 24-account/12-cutoff/six-ensemble artifact audit. These are not full-suite acceptance.

**Corrections and unresolved prerequisites:** individual prototype seeds sometimes profited, so the blanket all-agents-lost claim was corrected to negative group means; zero cash is not declared harmless; vendor entitlements and model pretraining dates are not assumed. The published ranking artifact overlaps the proposed test window and must be retrained. The final-year loader guard, cash accrual, embargoed generic folds, confirmed experiment registration, two-machine setup and human-label tool remain implementation tasks. No final-window outcomes were loaded, no AGENTS/code/config was created, and no commit or push was made in this review.

**Current next task after the T0.0 publication handoff:** T0.5, to resolve full-suite and second-machine acceptance. The T0.0 archive/publication is complete, but T0.0 acceptance remains open. Until then this v2 document, rather than the archived prototype's informal milestone list, is the working plan.
