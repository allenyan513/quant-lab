# Study a feature

Before you build a strategy on a signal, check that it predicts returns at all. You will score an existing feature with the platform's ruler, compare it with pure luck, then write a new feature, compute it on your laptop, score it and register the study.

> [!TIP]
> **You get:** the ruler's verdict on `roic` and on a new feature, `momentum_6_1`; the range a random pick reaches; a registered study that the dashboard's **Features** page shows; and a pull request that adds the feature to the platform.
>
> **You need:** [tutorial 1](1-setup.md) and [tutorial 2](2-explore-data.md) done. No machine learning background: each step says what it measures.

## How the ruler works

```mermaid
flowchart LR
    A["grading day<br/>sort the pool<br/>by the feature"] --> G["5 grades<br/>S 10% · A 20% · B 40%<br/>C 20% · D 10%"]
    G --> W["wait h months"]
    W --> B["who beat SPY?"]
    B --> M["main metric =<br/>% of S that beat SPY<br/>− % of everyone"]
```

On every grading day (the first trading day of each month), the ruler sorts the stocks in the pool by the feature, biggest first, and cuts them into five grades: the top 10% are **S**, the bottom 10% are **D**. Then it looks at what happened next: over the following `h` months, did each stock beat SPY? If the feature knows something, more of the S stocks beat SPY than stocks in general.

That difference is the **main metric**, in percentage points: "share of S that beat SPY" minus "share of the whole pool that beat SPY". A feature that knows nothing scores about 0, because a random 10% of stocks beats SPY as often as all of them.

A feature **passes** when, decided before anyone looked at the result:

| Check | In plain words |
|---|---|
| main metric > 0 and **t ≥ 2** | The average is positive and clearly bigger than its own noise. `t` counts how many "noise widths" the average sits above zero. Answers of neighbouring months overlap (two 12-month windows a month apart share 11 months), so `t` uses the Newey-West correction, which doesn't count the same luck twice |
| > 0 **in both periods** | Before 2021 and from 2021 on. A signal that only worked in one era is probably that era's accident |

Two **guardrails** are checked but don't decide the verdict: S's average excess return must not be clearly negative, and fewer than 25% of stocks may change grade per month (otherwise the signal is mostly noise). All of this is `quantlab/research/grading.py`; its top comment holds the rules.

## 1. Score an existing feature

```bash
uv run ql admin study feature roic --horizon 3
```

On the real data leave out `--horizon` (the default is 12 months). The fake data spans only five years, so this page uses 3. It prints:

```text
roic (3 months)
  Main metric +1.34 pp, t +0.34; 2008–2020 -8.43, 2021 onward +3.95
  Share beating SPY by grade S 46.9  A 45.9  B 45.7  C 45.2  D 44.6  universe 45.6
  S minus D +2.32; grade changes 4.2%; coverage 97.3%
  Checks main>0,t>=2 ✗  两段都>0 ✗  ex_s_t>-2 ✓  changed<25 ✓
  Passes: no; guardrails: ok
  Registered as 20261202T155352-9ea2ae
```

Read it top down: S beat SPY 46.9% of the time against 45.6% for everyone, so the main metric is +1.34 points, but with `t` = 0.34 that is well inside the noise, and the early period is negative. Verdict: no evidence. (`两段都>0` is the "both periods > 0" check; the name is still in Chinese in the code.) The grades fall from S to D in order, which is what a real signal would also show, so look at `t` before you get excited.

Use `--negate` for a feature where smaller is better (low volatility, low RSI).

> [!WARNING]
> `ql admin study feature` always registers the study in the shared database: it shows on the dashboard for everyone and counts as one more attempt. Try ideas in a notebook with `register=False` (step 5) and run the command once your setup is final.

## 2. Compare with luck: the random baseline

```mermaid
flowchart LR
    R["grade at random<br/>200 or 1,000 times"] --> D["a spread of<br/>main metrics"]
    D --> Band["95% of them<br/>fall in this range"]
    F["your feature's<br/>main metric"] --> C{"outside<br/>the range?"}
    Band --> C
```

How big can the main metric get by luck alone? The random baseline answers that: it grades the stocks at random many times and records each run's main metric. If your feature's number sits inside that range, luck could have produced it.

```bash
uv run ql admin study baseline --draws 200 --horizon 3
```

```text
Random baseline: 200 draws, 3 months
  95% range of the main metric -5.24 .. +4.21 pp (mean -0.156)
  Share passing by luck 2.0%
  Registered as 20261202T155352-b93603
```

On the fake data, with only 75 stocks in the pool, luck alone reaches ±5 points, so `roic`'s +1.34 means nothing. With the real pool of up to 3,000 stocks the range is much narrower. "Share passing by luck" is how often a random grading passes the rules: here 2%, so the rules let luck through about one time in fifty.

## 3. Write a new feature

A feature is a function that only does arithmetic. The platform fetches its inputs point in time and calls it once per grading day `D`; it returns one number per stock (a pandas Series indexed by `sid`), bigger is better, empty when it can't be computed. Here is a 6-month momentum, skipping the latest month. Add it to `quantlab/features/price.py`, under `momentum_12_1`:

```python title="quantlab/features/price.py"
HALF_YEAR = 126


@feature("momentum_6_1", bars=HALF_YEAR + 1, source="Jegadeesh & Titman 1993 (6-month version)")
def momentum_6_1(x):
    """Return over the past 6 months, skipping the latest month: 126 trading days ago to 21 trading days ago."""
    c = x.close
    if c is None or len(c) < HALF_YEAR + 1:
        return pd.Series(np.nan, index=x.base.index)
    return (c.iloc[-(MONTH + 1)] / c.iloc[-(HALF_YEAR + 1)] - 1).reindex(x.base.index)
```

- `@feature("momentum_6_1", bars=127)`: the name becomes the column in the features table; `bars` asks for the last 127 daily closes.
- `x.close`: a table of closes adjusted for splits and dividends, one row per trading day **up to the day before `D`**, one column per stock. `D`'s own close is never in it, so the feature can't peek. Statements come through `quarters=` and `x.item(...)` / `x.ttm(...)`; see `quantlab/features/registry.py`.
- `x.base.index`: the stocks to answer for.

Then refresh the feature list the dashboard reads, and check it is registered:

```bash
uv run python -m quantlab.features.catalog
uv run ql admin features list
```

```text
…
momentum_6_1         needs 127 daily bars  source: Jegadeesh & Titman 1993 (6-month version)
                     Return over the past 6 months, skipping the latest month: 126 trading days ago to 21 trading days ago.
```

## 4. Compute it on your laptop

```mermaid
flowchart TB
    B["ql admin features build ..."] --> DR["--dry-run<br/>compute, print coverage"]
    B --> ST["--stage folder<br/>compute, save one file per year"]
    B --> W["no flag: write into the data"]
    P["ql admin features push folder"]
    DR --> OK1["works on your laptop"]
    ST --> OK2["works on your laptop"]
    W --> NO["refused: data/ is read only"]
    P --> NO
```

Your laptop can compute any feature over any stretch of history, but it can't put the result into the shared features table. First a quick look at coverage:

```bash
uv run ql admin features build --grid M --from 2024-01-01 --to 2024-12-31 --only momentum_6_1 --dry-run
```

```text
2024-01-02  candidates    77  universe    75  momentum_6_1 100%
…
2024-12-02  candidates    77  universe    75  momentum_6_1 100%
2024-01-02 to 2024-12-02: 12 days, 924 rows, 0 s (dry run, nothing written)
```

`candidates` are all stocks considered, `universe` the ones in the pool; the percentage is how many in the pool got a value. Then compute the whole history into a folder of your own:

```bash
uv run ql admin features build --grid M --from 2020-01-01 --to 2024-12-31 --only momentum_6_1 --stage data/stage/momentum_6_1
```

```text
2020: 12 days, 924 rows, 0 MB, 0 s (data version 2026-12-02T1550Z-18a0cf)
…
2024: 12 days, 924 rows, 0 MB, 0 s (data version 2026-12-02T1550Z-18a0cf)
All built. Upload with: ql admin features push data/stage/momentum_6_1
```

On the real data start at 2008-01-01, where the studies start. One Parquet file per year lands in the folder; if it stops halfway, run it again and finished years are skipped. Ignore the last line: `ql admin features push` writes the shared data and is refused on your laptop, like a build without `--dry-run` or `--stage`. Use `--grid D` for the daily grid, which the 7-day signal needs; it is about 21 times as many days.

For a short stretch you can also skip the files and compute in the notebook with `build_features(portal, days, grid="M", names=["momentum_6_1"])` from `quantlab.features.api`.

## 5. Score it in a notebook, as a draft

The panel (`load_panel`) is the features table plus the answers: each stock's return over the next `h` months and whether it beat SPY. Your new column isn't in the shared table yet, so join the staged files onto it:

```python
import pandas as pd

from quantlab.core.settings import REPO
import quantlab.research.experiments as E
import quantlab.research.grading as G
from quantlab.research.panel import load_panel
from quantlab.research.read import open_store

store = open_store()
staged = pd.read_parquet(REPO / "data/stage/momentum_6_1")          # every year's file in the folder
d = load_panel(store, horizons=(3,)).merge(
    staged[["sid", "date", "grid", "momentum_6_1"]], on=["sid", "date", "grid"], how="left")

with E.study("single_feature", {"feature": "momentum_6_1", "horizon": 3, "grid": "M"}, store=store, register=False) as run:
    ev = G.evaluate(d, d["momentum_6_1"], horizon=3)
    result = G.to_evaluation(ev, grid="M")
    run.save_evaluation(result)
print({k: result["summary"][k] for k in ("main", "main_t", "main_2008_2020", "main_2021", "coverage", "passed")})
print(run.run_id, sorted(p.name for p in run.run_dir.iterdir()))
```

```text
{'main': -3.04, 'main_t': -1.41, 'main_2008_2020': -1.13, 'main_2021': -3.55, 'coverage': 99.9, 'passed': False}
20261202T155901-baeeff ['evaluation.json', 'run.json']
```

On the fake data it doesn't pass. `register=False` keeps this a draft: the run folder `data/runs/<run_id>/` is written, nothing goes to the database or the dashboard. Change and rerun as much as you like, but fix the parameters (feature, horizon, grid) **before** the real run: trying many settings and keeping the best one is how luck gets mistaken for a signal.

## 6. Register the study

Once the setup is final, run the same cell with `register=True` (the default). The study goes into the shared register with your data version and code version, and its folder is uploaded. Two names matter for the dashboard:

- Name it `single_feature` with `"feature": "<name>"` in the parameters, and the **Features** page shows it as that feature's latest study.
- Other studies get a prefix by direction (`short_` for the 7-day signal, `baseline`, `ml_lgbm_`…): the **All studies** page groups by name.

Write the conclusion as the notebook's first cell, commit the notebook with its outputs, and look up what is registered with:

```bash
uv run ql admin study list --name single_feature
```

## 7. Open a pull request; the backfill comes after the merge

```mermaid
sequenceDiagram
    participant You
    participant A as Allen
    participant P as Daily pipeline
    You->>A: PR into dev: price.py, catalog.json, your notebook
    A->>A: review, merge, release to main
    P->>P: every trading day from then on:<br/>computes momentum_6_1 for that day
    A->>P: backfills the history<br/>(ql admin features build --stage, then push)
    Note over You,P: now everyone's features table has the column,<br/>and ql admin study feature momentum_6_1 works
```

The pull request carries the feature, the regenerated `quantlab/features/catalog.json` (a test fails if you forget it) and your notebook. Run `./scripts/check.sh` before you open it (Claude does this by itself).

After the release the daily pipeline computes every registered feature for each new grading day, so the column fills in from that day on. The years before stay empty until someone backfills them, and only Allen can: it writes the shared data, which needs the owner's settings (`~/.config/quantlab/prod.env`). He runs the same `--stage` build you did, then `ql admin features push`, outside the pipeline's evening hours (17:00 to 22:30 New York time). After that the feature is in everyone's `data/` and in `self.features(...)` inside strategies. Ask for it in the PR.

## For the 7-day signal

The short-term product ranks stocks by their return over the next **7 trading days**, graded every day, against the median stock instead of SPY. Its ruler is `quantlab/research/daily.py` and its data comes from `short_signal.dataset`, which reads the daily grid of the features table:

```python
import quantlab.research.daily as DY
import short_signal as SS          # research/02_grades_short/short_signal.py: run this in a notebook in that folder

data = SS.dataset(store, first="2024-11-18")     # one row per stock per day, with the answer y
t = DY.top_bottom(SS.to_wide(data, data.d["rsi_14"]), data.universe, data.px, None, data.horizon, min_names=50)
print(DY.summarise(t, data.horizon))
```

On the fake data (24 days, 75 stocks; the real default is `min_names=500`) `rsi_14` gives a main metric of −3.0 with `t` −1.2: no signal. `research/02_grades_short/6_baseline_7d.ipynb` is the full version, with its random baseline.

### Combining features: rolling training

```mermaid
timeline
    title Rolling training: each year is scored by a model that never saw it
    2008–2011 : train only
    2012 : score with a model trained on 2008–2011
    2013 : retrain on 2008–2012, score 2013
    2014 : retrain on 2008–2013, score 2014
```

No single feature passes the 7-day ruler; a machine-learning model that combines about 25 of them does. A model learns from examples where the answer is known, so it must never be scored on days it learned from: that would be grading a student on the exam they studied. **Rolling training** (`short_signal.walk_forward`) trains one model per year, using only days whose 7-day answers were already known before that year began, scores that year, then moves on. Every score is then "out of sample", like a trader who could only use the past. `research/02_grades_short/5_ml_short_signal.ipynb` walks through it with figures. On the fake data there are too few days to train anything.

## If something goes wrong

- **`Feature momentum_6_1 is not in the features table. Run ql admin features build --grid D … first`** from `ql admin study feature`: the feature is only in your code, not in the shared table, until it is merged and backfilled. Score it from your staged files (step 5).
- **`StoreReadOnly: Local data is a read-only copy of https://…`** (after a traceback): you ran `ql admin features build` without `--dry-run` or `--stage`, or `ql admin features push`. That is the read-only copy doing its job.
- **`ValueError: Feature momentum_6_1 is registered twice`**: two features share a name, or a notebook cell that defines a feature with `@feature` ran twice. Restart the kernel.
- **`KeyError: The features table has no columns [...]`** from `short_signal.dataset`: same cause as the first item; it reads only the shared table.
- **`top_bottom` returns nothing, or the summary is all NaN**: it skips days with fewer than `min_names` stocks (500 by default). A small pool, or a filter, leaves no days.
- **`test_the_console_catalog_matches_the_registry` fails**: run `uv run python -m quantlab.features.catalog` and commit `quantlab/features/catalog.json`.

## Next

[Turn on daily outputs](5-daily-outputs.md): once a strategy is worth following, let the platform run it every trading day.
