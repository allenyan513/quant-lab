# Research tools

Before you build a strategy on an idea, you want to know whether the idea predicts anything at all. QuantLab has one fixed ruler for that, a random baseline to tell skill from luck, a registry that keeps every attempt, and a few tools around them. This page explains each one in plain words, with what it measures and why it is built that way.

> [!TIP]
> New to this? Read the first three sections (the ruler, the baseline, the t-statistic) and then do [Study a feature](../tutorials/4-study-a-feature.md). The rest of the page is reference.

## The ruler

```mermaid
flowchart LR
    P["rating day D:<br/>every stock in the pool"] --> S["sort by your score,<br/>highest first"]
    S --> G["S top 10%<br/>A next 20%<br/>B middle 40%<br/>C next 20%<br/>D bottom 10%"]
    G --> W["h months later:<br/>did each stock<br/>beat SPY?"]
    W --> M["main metric =<br/>% of S that beat SPY<br/>− % of the whole pool"]
```

The ruler (`quantlab/research/grading.py`) answers one question: **do the stocks your score likes most beat the market more often than the average stock does?**

On every rating day (the first trading day of each month, on the monthly grid) it sorts the pool by your score and cuts it into five grades: S is the top 10%, then A 20%, B 40%, C 20%, D the bottom 10%. Then it looks ahead: for each stock, did its total return over the next h months (from that day's close) beat SPY's? That yes/no is the **answer**.

The **main metric** is, on each rating day, the share of grade S that beat SPY minus the share of the whole pool that beat SPY, in percentage points, averaged over all rating days. If the market is good and 60% of stocks beat SPY, a score that picks 63% winners in S gets +3, not 63. So the main metric is 0 for a useless score, whatever the market did.

A score **passes** when all of these hold (the rules were fixed before any result was seen, so nobody can bend them to fit):

| Check | In the output | Why |
|---|---|---|
| Main metric > 0 and its t ≥ 2 | `main>0,t>=2` | Better than the pool, and not by luck (next sections) |
| Main metric > 0 in both 2008–2020 and 2021 onward | `两段都>0` (both periods > 0) | An edge that only existed in one era is likely to be gone |

Two guardrails don't decide a pass, but a broken one is a warning:

| Guardrail | In the output | Why |
|---|---|---|
| Grade S's average excess return isn't clearly below the pool's (t > −2) | `ex_s_t>-2` | S could beat SPY often but lose big when it loses |
| Fewer than 25% of companies change grade from one rating day to the next | `changed<25` | A score that reshuffles every month would cost a fortune to trade |

It also reports S minus D (does the top beat the bottom?), the share beating SPY in each grade, and coverage (how much of the pool got a score).

## The random baseline

```mermaid
flowchart LR
    R["give every stock<br/>a random grade"] --> M1["main metric"]
    R2["again, 1,000 times"] --> M2["1,000 main metrics"]
    M2 --> B["the range luck<br/>can reach"]
    Y["your score's<br/>main metric"] --> C{"outside<br/>that range?"}
    B --> C
```

A score can look good by chance. The baseline shows how good chance looks: it grades the same pool at random, many times, and runs the ruler on each random grading. The spread of those main metrics is what luck alone produces. Your score is only interesting if it beats nearly all of them.

```bash
uv run ql admin study baseline --draws 1000 --horizon 12
```

On the fake data (80 companies, so luck has a lot of room):

```text
Random baseline: 200 draws, 3 months
  95% range of the main metric -5.24 .. +4.21 pp (mean -0.156)
  Share passing by luck 2.0%
  Registered as 20261202T155155-9b6234
```

So on this small pool, a main metric of +4 would mean nothing: random grades reach that one time in forty. "Share passing by luck" is how many random gradings pass the ruler's rules; it should be small, and it is.

## The t-statistic, in plain words

```mermaid
flowchart LR
    A["main metric<br/>on each rating day"] --> M["average"]
    A --> V["how much it<br/>jumps around"]
    M --> T["t = average ÷<br/>its uncertainty"]
    V --> T
    T --> R["t ≥ 2: unlikely<br/>to be luck"]
```

The main metric moves from month to month. The t-statistic asks whether its average is far from zero compared with how much it jumps around. Roughly, t ≥ 2 means a true average of zero would rarely produce what you see.

One complication: with a 12-month horizon, the answers of neighbouring months overlap by 11 months (January's and February's 12-month returns share most of their days), so the monthly numbers are not independent and a plain t would be too confident. The ruler uses a **Newey-West t**, which corrects for that overlap (its lag is the horizon). It needs at least 12 rating days.

> [!WARNING]
> Every attempt you make is another draw. Try 20 features and one will reach t ≥ 2 by luck. The registry counts how many parameter sets each study name has tried and prints it ("parameter set #7"): the more tries, the less one t of 2 means.

## Run the ruler

```bash
uv run ql admin study feature momentum_12_1 --horizon 12   # one feature (add --negate if smaller is better)
uv run ql admin study model v5 --horizon 12                # a model file: strategies/<name>/model_<version>.py
```

On the fake data, with a 3-month horizon:

```text
momentum_12_1 (3 months)
  Main metric -0.58 pp, t -0.30; 2008–2020 -0.93, 2021 onward -0.50
  Share beating SPY by grade S 44.9  A 47.0  B 45.3  C 45.3  D 44.1  universe 45.6
  S minus D +0.73; grade changes 34.8%; coverage 98.0%
  Checks main>0,t>=2 ✗  两段都>0 ✗  ex_s_t>-2 ✓  changed<25 ✗
  Passes: no; guardrails: broken
  Registered as 20261202T155154-9811a8
```

(The fake prices are random, so nothing passes on them. That is the right answer.) The feature must already be in the features table; the full results go to `evaluation.json` in the study's run folder.

## The study registry

```mermaid
flowchart LR
    S["with study(name, params)<br/>as run:"] --> F["run folder<br/>runs/&lt;run id&gt;/"]
    S --> D[("experiments<br/>kind = study")]
    F -->|on exit| U["uploaded through<br/>PUT /files/runs/…"]
    D --> W["ql admin study list<br/>--name"]
```

Every study, from the command line or a notebook, is recorded in the shared `experiments` table (`quantlab/research/experiments.py`), so the team sees what has been tried, including what failed:

```python
from quantlab.research.experiments import study
from quantlab.research.grading import evaluate, to_evaluation
from quantlab.research.panel import load_panel

with study("single_feature", params={"feature": "roic", "horizon": 12}) as run:
    d = load_panel(run.store, horizons=(12,), columns=["roic"])
    run.save_evaluation(to_evaluation(evaluate(d, d["roic"], horizon=12)))
```

- Entering the block makes a run folder and a row with status `running`; leaving it fills in `completed` (or `failed` with the error, and the exception still propagates) and uploads the folder.
- `run.save_evaluation(...)` writes `evaluation.json` and takes its summary; or set `run.summary = {...}` yourself. Charts written after the block: `run.upload()`.
- **Drafts:** `study(..., register=False)` writes only the local folder. Use it while exploring; run once for real when you are settled.
- **Names:** `ql admin study list --name <name>` lists studies by exact name, and the trial count is per name. Reuse a name for the same question with different parameters; start a family with a prefix, like `short_` for everything about the 7-day signal (`short_baseline_7d`, `short_ml_signal`).
- Database unreachable: one warning, the study still runs, it just isn't recorded this time.

```bash
uv run ql admin study list --name single_feature
```

## Panels and reads

```mermaid
flowchart LR
    F["features table<br/>pool rows, grid M"] --> P["panel"]
    X["prices after D<br/>(the future)"] --> A["answers:<br/>ret_hm, spy_hm,<br/>excess_hm, beat_hm"]
    A --> P
```

`load_panel(store, horizons=(12,), grid="M", columns=[...])` (`quantlab/research/panel.py`) gives one row per pool stock per rating day: the features table's columns plus the answers for each horizon h:

| Column | Means |
|---|---|
| `ret_<h>m` | Total return from the rating day's close to the close h months later (capped at +1,000% per month of horizon) |
| `spy_<h>m` | SPY's return over the same days |
| `excess_<h>m`, `beat_<h>m` | The difference, and 1 if it beat SPY, 0 if not, empty if not known yet |
| `period` | `2008-2020` or `2021+` |

"h months later" is the first trading day of the month h months on (monthly grid) or 21 × h trading days on (daily grid). A delisted stock keeps its last price. Rows whose answer isn't known yet (the last h months) are dropped.

For anything else, `read(table, columns=..., first=..., last=...)` (`quantlab/research/read.py`) reads one table with everything visible; `open_store()` opens the data directory.

> [!IMPORTANT]
> Research is the one place allowed to see the future, and only to compute answers. The inputs you score with must still be what was known on the rating day: use feature columns as they are, or `shift` your own series so row D only uses data up to D−1.

## Short horizons in trading days

```mermaid
flowchart LR
    W["wide tables:<br/>days × stocks<br/>(signal, pool, prices)"] --> T["top_bottom:<br/>each day, top 10% vs<br/>the day's median stock"]
    T --> Su["summarise:<br/>same pass rule as the ruler"]
    W --> RB["random_baseline:<br/>random top 10%"]
```

The monthly ruler doesn't fit a signal rated every day and held for a few days: tens of millions of rows. `quantlab/research/daily.py` measures the same thing on wide tables (rows are days, columns are stocks) for horizons of a few trading days (3, 7, 14):

- `top_bottom(signal, universe, px, bench, h)`: each day, the share of the top 10% that beat the benchmark minus the pool's share, the same for the bottom 10%, and the average excess returns (each stock capped at ±100%). With `bench=None` it compares with the day's median stock instead of SPY: for a trading signal what matters is where a stock ranks among all stocks.
- `summarise(table, h)`: the same pass rule as the ruler (main > 0, t ≥ 2, both periods > 0), with a Newey-West lag of h days.
- `random_baseline(...)`: the same numbers for random picks.

Your signal for day D must only use data to the D−1 close; this module doesn't check it for you.

## The short-signal dataset and rolling training

```mermaid
flowchart TB
    subgraph Y1["scoring 2015"]
        A1["train on rating days whose<br/>7-day answers were known<br/>before 2015-01-01"] --> B1["score every day<br/>of 2015"]
    end
    subgraph Y2["scoring 2016"]
        A2["train again, now including 2015"] --> B2["score every day<br/>of 2016"]
    end
    Y1 --> Y2
```

The 7-day trading signal (`short_7d`) is a machine-learning model: it learns from past rows (features → how the stock then ranked) and scores new ones. The model file it uses (`strategies/short_7d/model_short_v1.py`) was built by research code that was retired with the `research/` folder on 2026-12-07 (it is in git history before commit `e4df451`). It worked in two steps, and a strategy can still take both inside a backtest.

- **The dataset**: one row per pool stock per trading day from the daily grid of the features table (the same numbers the live strategy reads), with `fwd` (the return over the next 7 trading days) and `y` (its rank within that day's pool, 0 to 1). The model learns to predict `y`.
- **Rolling training**: to score year Y, train only on rating days whose answers were already known before year Y began, then score year Y; move on a year and train again. Each year's scores come from a model that could have existed at the time. A strategy can do the same inside a backtest with `self.train` and `self.training_data`, which make the same cut: [Training a model inside a backtest](5-engine.md#training-a-model-inside-a-backtest).

Why it matters: a model trained on all the data and then scored on the same data has seen the answers. It looks brilliant and is fiction, exactly like a backtest that reads tomorrow's prices. Rolling training keeps a wall between what the model learned from and what it is scored on. Training also uses only every 5th day, because neighbouring days' 7-day answers overlap almost entirely and add little new information.

The production model file is not retrained now: training it again needs the retired `short_train.py` back from git history.

## Event studies

```mermaid
flowchart LR
    E["events:<br/>sid, date"] --> P["event_paths:<br/>price path from day −1<br/>to day +63, and SPY's"]
    P --> X["excess(start, end):<br/>stock − SPY"]
    X --> G["prior_quantile_groups:<br/>5 groups, cut points from<br/>the previous quarter"]
    G --> Q["by_quarter:<br/>average per quarter, per group"]
```

How does a stock move after something happens: an earnings report, an analyst rating change? `quantlab/research/events.py`:

- `event_paths(store, events, before=1, after=63)`: for each event (a `sid` and a `date`; a non-trading day rolls to the next), the stock's and SPY's price relative to day −1.
- `excess(paths, start=3, end=66)`: buy at the day-3 close, sell at the day-66 close, minus SPY. Starting a few days after the event is a fair test that you could still act on it.
- `prior_quantile_groups(dates, signal)`: splits events into 5 groups by a signal, with cut points from the **previous** quarter's events. When an event happens, most companies in the same quarter haven't reported yet, so this quarter's cut points weren't knowable.
- `by_quarter(value, group, dates)`: averages per quarter first, then across quarters. Events bunch up in earnings season; this gives each quarter one vote.

## Ablation: does one more column help a model?

```mermaid
flowchart LR
    P["the same panel"] --> B["baseline model:<br/>preset's 8 features"]
    P --> A["baseline + your column"]
    B --> R1["ruler: main metric<br/>per rating day"]
    A --> R2["ruler: main metric<br/>per rating day"]
    R1 --> D["difference, day by day"]
    R2 --> D
    D --> V["useful if: mean > 0, t ≥ 2,<br/>> 0 in both periods,<br/>grade changes within the guardrail"]
```

Adding a feature to a model is the commonest research question, and the easiest to fool yourself with. `ql admin lab ablate` (`quantlab/research/lab/`) answers it the same way every time: it trains the preset's baseline model and the baseline plus your column, both with rolling training and several random seeds, scores both with the ruler, and compares them **rating day by rating day**. Subtracting on the same days cancels out "was it a good year for stocks", so the t of the difference is much more reliable than either model's own t.

```bash
uv run ql admin lab presets                          # what the baseline is
uv run ql admin lab ablate --add sue --horizon 3     # a column already in the features table
uv run ql admin lab ablate --add-file research/cols/<file>.py --horizon 3   # a prototype column defined with @column or @market
```

On the fake data (where nothing is real):

```text
Add log_cap (1 months, preset binary_v1): not useful. Main metric -1.39 → -0.32, difference +1.07 (t 0.61), …; failed: diff>0,t>=2, diff>0 in both periods; ablation #1 under this preset: the more tries, the less a t of 2 means
```

- A **preset** (only `binary_v1` today: 8 fundamental and price features, ranked within each day, a model learning "beats SPY or not") never changes once named. To change the setup, add a new preset, so old results stay comparable.
- A **prototype column** is a function in a file of yours, `@column("name")` returning one value per stock for a day, or `@market("name")` returning one value per day for everyone. It gets a portal at 00:00 of the rating day, so it can't see the future.
- The baseline's result is cached per data version and preset, so the second ablation only trains one side.
- Each ablation is registered as a study named `lab_ablate`, with figures in its run folder.

## Fama-French factors

`quantlab/research/ff.py` reads Ken French's factor returns (market, size, value, profitability, investment, momentum) and regresses a return series on them:

```python
from quantlab.research.ff import alpha, ff_factors
from quantlab.research.read import open_store

f = ff_factors(open_store())                    # monthly factor returns
r = alpha(monthly_long_short, f, model="ff5")   # {"alpha": …, "t": {…}, "t_nw": {…}, "coef": {…}, "r2": …}
```

The **alpha** is the return left after removing what the known factors explain. A strategy with a high return but no alpha is just holding, say, small value stocks. The `ff_factors` table is for research and evaluation only: strategies and features can't read it.

## Grading a backtest

```bash
uv run ql backtest long_12m --evaluate 12
```

```mermaid
flowchart LR
    B["backtest"] --> I["insights/*.json:<br/>UP insights with a magnitude"]
    I --> S["score = magnitude"]
    S --> R["the ruler, monthly panel,<br/>horizon in months"]
    R --> E["evaluation.json<br/>+ one line in the terminal"]
```

`--evaluate <months>` puts a backtest's own insights on the ruler: the `magnitude` of each `UP` insight is the score, and stocks without one count as unrated. It uses the monthly panel, so only insights issued on month-start days are graded. On the fake data:

```text
Evaluation: main 2.0, main_t 0.76, main_2008_2020 6.16, main_2021 0.89, s_d 2.22, s_d_t 0.48, ex_s_t 0.76, changed 8.1, coverage 97.3, passed False
```

This is how the ranking strategies are checked: the trading statistics say whether the portfolio made money; the ruler says whether the ranking itself was any good.

## Measuring an allocation

The ruler scores a ranking of stocks. A fixed mix of a few ETFs ranks nothing, so `quantlab/research/allocation.py` measures the whole portfolio instead: how much it made, and how rough the ride was. It reads the daily value that every backtest saves.

```python
from quantlab.research.allocation import compare, growth, measure, risk_free
from quantlab.research.read import open_store

rf = risk_free(open_store())
g = growth("data/runs/<run_id>")                 # columns Strategy and Benchmark, 1 at the start
measure(g["Strategy"], rf)                       # one portfolio: a dict of numbers
measure(g["Strategy"], rf, end="2017")           # only part of the history
compare({"mine": g["Strategy"], "SPY": g["Benchmark"]}, rf)      # a table, one row each
```

| Number | The question it answers |
|---|---|
| `sharpe` | How much did it earn **above cash** for each unit of ups and downs? |
| `sortino` | The same, but only the downs count as risk |
| `max_drawdown` | What was the worst fall from a high? |
| `calmar` | How many times that fall does it earn in a year? |
| `underwater_days` | What was the longest wait to get back to a previous high? `underwater_to` is empty if it is still waiting |
| `worst_year`, `worst_year_return` | Which calendar year hurt the most? Only complete years count |
| `worst_3y`, `median_3y`, `worst_5y`, `median_5y` | Had you held it for any 3 (or 5) years: the worst and the typical return per year |

**Why this Sharpe is not the one in the report.** The report takes the interest on cash as 0, so anything that behaves like cash looks brilliant. From January 2008 to September 2026:

| ETF | Sharpe in the report | Sharpe here |
|---|---|---|
| SHY (1–3 year Treasuries) | 1.05 | 0.14 |
| IEF (7–10 year Treasuries) | 0.41 | 0.21 |
| SPY | 0.64 | 0.57 |

By the first column, SHY beats the stock market. By the second, it barely beats cash, which is the truth.

The interest comes from the Fama-French data, which is published a couple of months late: for the days after it ends the last known month is used, and `rf_carried_days` says how many there were. `compare` refuses portfolios that don't cover the same days, because one that started after 2008 would look safer than it is.

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/research/grading.py` | The ruler, the pass rule, the random baseline, `evaluation.json` |
| `quantlab/research/panel.py` | `load_panel`: the pool's rows with the answers |
| `quantlab/research/read.py` | `read`, `open_store` for notebooks |
| `quantlab/research/experiments.py` | `study`, the `experiments` table |
| `quantlab/research/daily.py` | Short horizons in trading days |
| `quantlab/research/events.py` | Event studies |
| `quantlab/research/lab/` | `ql admin lab ablate`: presets, columns, training, comparison |
| `quantlab/research/ff.py` | Fama-French factors and alpha |
| `quantlab/research/allocation.py` | Risk and return of an asset allocation |
| `quantlab/research/evaluate.py` | `ql backtest --evaluate` |
| `quantlab/cli/study.py` | `ql admin study …` |
| `research/` | Your notebooks, one folder per topic |
