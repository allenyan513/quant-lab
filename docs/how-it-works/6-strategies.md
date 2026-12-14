# Strategies are folders

A strategy is a folder in `strategies/`. Its name is the folder's name, its code is the folder's `main.py`, and a `config.json` beside it says who wrote it and how the platform runs it. This page explains that folder, where a backtest of it is kept, the fingerprint that says which code a run used, and the daily result files a strategy can publish.

## A folder is a strategy

```mermaid
flowchart LR
    F["strategies/my_idea/<br/>main.py · research.ipynb · config.json · README.md"] --> L["ql list<br/>lists your working copy"]
    F -->|"pull request merged<br/>into main"| O["the daily pipeline<br/>runs main's folders"]
    F --> B["ql backtest my_idea"]
```

Nothing is registered anywhere: `ql list` lists the folders in your copy of the code, so a strategy shows there as soon as the folder exists, and the daily pipeline runs it once it is merged into `main`. Its backtests are found by name.

| Rule | Why |
|---|---|
| The name is a lowercase letter, then lowercase letters, digits and underscores (at most 63 characters), e.g. `news_sentiment` | It is used in paths, URLs and result files |
| `main.py` has exactly one subclass of `QCAlgorithm` | The engine has to know which class to run |
| Other `.py` files and packages in the folder can be imported from `main.py` (`import grades`) | Same as QuantConnect's project layout. They are unloaded after the run, so two strategies can both have a `grades.py` |
| The folder name is the name everywhere: `ql list`, backtests, result files | There is no separate display title |

`ql backtest` also takes a path to any folder with a `main.py` (`ql backtest ./scratch/idea`), which is handy for throwaway experiments; its backtests are recorded under the folder's name.

## config.json, field by field

```mermaid
flowchart LR
    C["config.json"] --> R["one reader:<br/>strategy_config.py"]
    R -->|ok| U["ql list, ql backtest,<br/>the daily pipeline"]
    R -->|"unknown key,<br/>wrong type"| X["ConfigError<br/>naming the file and the key"]
```

Every place that needs a strategy's settings reads `config.json` through `quantlab/engine/strategy_config.py`. A key it doesn't know is an error, not ignored: a typo like `"output"` must not quietly drop a strategy out of the daily run. `tests/engine/test_strategy_config.py` reads every `config.json` in git, so a broken one fails the tests.

```json title="strategies/long_12m/config.json"
{
  "author": "…",
  "author_email": "…",
  "description": "Long term: ranking of the stocks most likely to beat SPY over the next 12 months; backtests trade the top-ranked stocks",
  "parameters": {"version": "v5"},
  "outputs": {"enabled": true, "schedule": "daily", "format": 1, "horizon": "12m"},
  "live_trade": {"enabled": false}
}
```

| Key | Type | Means |
|---|---|---|
| `author`, `author_email` | string | Who wrote it. `ql new` takes them from `git config user.name` and `user.email` |
| `description` | string | One sentence, shown by `ql list` |
| `parameters` | object of strings or numbers | Defaults for `self.get_parameter(...)`. Stored as strings |
| `outputs.enabled` | true / false | Whether the daily pipeline writes a result file for it every trading day. Default false |
| `outputs.schedule` | `"daily"` | When. Only `daily` exists: each trading day after the US close |
| `outputs.format` | `1` | The result file format. A new format will be a new number |
| `outputs.horizon` | `"12m"` or `"7d"` | What the views are about: `<n>m` months or `<n>d` trading days. Required when outputs are on |
| `live_trade.enabled` | must be false | Live trading is not built yet |

Every section is optional; a missing one means "off". Outputs on also needs `parameters.version`: it is written into every result file. Four old keys are refused with a hint: `title` (the folder name is the name), `live` (now `outputs.enabled`), `horizon` (now `outputs.horizon`) and `paper_trade` (paper trading runs on your laptop: [Paper trading](11-paper-trading.md)).

## Create one: ql new

```bash
uv run ql new                                                       # asks each step
uv run ql new my_idea --description "One sentence: how it makes money"   # or says it all at once
```

With no name it asks, in order, and checks each answer before the next question (quantlab/engine/templates.py; the course
rubric's "bad input gets a clear message and a new prompt"):

| Step | Asks | Refused, with the reason |
|---|---|---|
| 1 | Name | Spaces or dashes (it suggests `rsi_dip` for `RSI Dip`), a first character that isn't a letter, other symbols, a folder that exists. Upper case is lowered |
| 2 | Author, email | An empty author; an email without `@` and a dot. Both default to your `git config` |
| 3 | Description (optional) | Longer than 200 characters |

Then it prints the answers and asks `Create it?`. Ctrl-C at any point stops with nothing written. Off a terminal it never
asks: give the name and options (`--description`, `--author`, `--email`, `--param k=v`), which go through
the same checks. `--param` refuses a whole number that isn't one (`top=abc`) or isn't above 0, a decimal that isn't a number,
and a `version` with no `model_<version>.py`.

It doesn't ask for a template: a new strategy is a copy of `strategies/stock_bonds_7030/`, 70% SPY and 30% IEF rebalanced every
six months, with an empty notebook. It backtests as it is. `--template` starts from something else:

| Template | What `strategies/<name>/` gets |
|---|---|
| `stock_bonds_7030` (default) | `main.py`: buy SPY and IEF at 70/30, and set them back to it on the first trading day of January and July. An empty `research.ipynb`. Plus `config.json` and `README.md`. Changing `strategies/stock_bonds_7030/` changes what every new strategy starts from |
| `ml` | `research.ipynb`: load the features, split by time (train to 2023-11, test from 2024), train a classifier, print the test numbers, save `model.pkl` to the strategy's object store. `main.py`: load `model.pkl` (never retrain), refuse a model trained past its start date, buy the top 20 each month from 2024. Plus `config.json` and `README.md` |
| Any strategy's name | A copy of its `main.py` (and other `.py` files), with a new `config.json` and `README.md`. Its `research.ipynb` if it has one; if not, a study notebook: the features the strategy reads (its model's, when `parameters.version` names one), split before and from 2024, and each feature's monthly rank correlation with the next month's return over SPY. It saves nothing, so the backtest is unchanged. Its `model_<version>.py` files are not copied: a version is unique across strategies, and `main.py` finds the original's by version. Outputs are always off in a copy, so it never publishes next to the original |

`config.json` gets your answers: author, email, description, parameters, paper trading, outputs and live trading off.

The notebook is not part of the strategy's code (see the code fingerprint below): rerunning it changes nothing in backtests or paper trading. Commit it with its outputs.
Research that is not about one strategy (a factor, the data) goes in `research/`.

It refuses a name that breaks the rule above or a folder that already exists. A step-by-step walk-through: [Write and backtest your first strategy](../tutorials/3-first-strategy.md).

## Parameters: get_parameter and --param

```mermaid
flowchart LR
    C["config.json<br/>parameters"] --> M["merged:<br/>--param wins"]
    P["--param top=30<br/>(command line)"] --> M
    M --> G["get_parameter('top', 20)<br/>→ 30, an int"]
```

Parameters are strings. `self.get_parameter(name, default)` turns the string into the type of the default you pass: `get_parameter("top", 20)` gives an int, `get_parameter("weight", 0.1)` a float, `get_parameter("short", False)` a bool (`1`, `true`, `yes` count as true). With no default you get the string, or `None` if the parameter isn't set anywhere.

```bash
uv run ql backtest momentum_framework --param top=30 --param max_weight=0.05
```

`--param` changes one run without touching `config.json`. The parameters actually used are recorded in the run's `run.json`, so you can tell which runs used which values. The backtest window is not a parameter: it lives only in `set_start_date` / `set_end_date` in `main.py`.

## Where a backtest is kept

A backtest stays on your laptop: its run folder `data/runs/<run id>/` holds `run.json` (the window, parameters, code and data versions, status, statistics), the equity and trades, the log, and `report.html`, which opens in any browser. Nothing is recorded in the database or uploaded (sharing backtests was removed on 2026-12-07). `ql admin backtest list` and `ql admin backtest show <run id>` read these folders, and `ql list` shows each strategy's last finished one.

Studies are still registered in the database (`kind = study`): [Research tools](8-research-tools.md#the-study-registry).

## The code fingerprint

Two runs of one strategy are only comparable if they ran the same code under the same rules. So a paper account records two short fingerprints (`2-` and 12 hex characters of a SHA-256) with each segment and each day. Python files count by their syntax tree, so comments, docstrings and blank lines don't change them; any other file counts byte for byte.

| Fingerprint | Covers | Doesn't cover |
|---|---|---|
| `code` (`registry.code_fingerprint`) | Every file in the strategy folder, subfolders included (a CSV or JSON your code reads too), and the `parameters` section of `config.json` | Comments and docstrings, notes (`.md`), research notebooks (`.ipynb`), author, description, the `outputs` section, hidden files (`.DS_Store`) and `__pycache__` |
| `engine` (`registry.engine_fingerprint`) | Every file in `quantlab/engine/` that can change results: fills and fees, the clock, the event loop, the framework, history, universes, statistics…, and any file added there | The files that only record or show a run (`registry.NOT_RESULTS`: `backtest.py`, `results.py`, `paper.py`…) |

Compare two runs' fingerprints: when either differs, the two ran different code or different rules, and their numbers aren't comparable. Some things that change them:

- **A changed strategy.** A change to a strategy's `.py` files, data files or parameters changes its code fingerprint. A `--param` run doesn't: the fingerprint covers the defaults in `config.json`, not the values you pass on the command line.
- **A changed engine.** A pull request that changes how the engine trades or counts changes the engine fingerprint of every strategy. A comment or a docstring does not.

Paper trading uses the same code fingerprint to start a new segment when the code changes ([Paper trading](11-paper-trading.md)).

> [!NOTE]
> Fingerprints recorded before 2026-12-03 were made another way (the `.py` files byte for byte, two engine files). They can't be compared with today's.

## Daily result files

```mermaid
flowchart LR
    P["daily pipeline,<br/>every trading day"] --> L["a live day of each strategy<br/>with outputs on<br/>(as ql admin results try)"]
    L --> I["insights/D.json"]
    I --> W["wrap: format, version,<br/>as_of, data_through, …"]
    W --> R["results/&lt;name&gt;/D.json<br/>written once"]
    W --> X["results/&lt;name&gt;/index.json<br/>updated daily"]
    R --> O["readers: GET /files/results/…<br/>with the read token"]
```

A strategy with `"outputs": {"enabled": true, ...}` gets one result file per trading day. It is the platform's only output: other people's code reads it by strategy name and does the rest (QuantLab does no grading or publishing). Each trading day the daily pipeline ([The daily pipeline](4-daily-pipeline.md)) runs the strategy for the next trading day D in single-day live mode ([The engine](5-engine.md)), takes the insights it emitted, and writes:

```json title="results/long_12m/2026-11-27.json (format 1)"
{"format": 1, "strategy": "long_12m", "version": "v5", "as_of": "2026-11-27", "data_through": "2026-11-26",
 "horizon": "12 个月", "generated_at": "…Z", "code_version": "…", "data_version": "…", "params": {"version": "v5"},
 "insights": [{"symbol": "…", "sid": 123, "direction": "up", "period_days": 365.0, "magnitude": 0.135,
               "confidence": null, "weight": null, "tag": null, "source_model": "v5"}, …]}
```

| Field | Means |
|---|---|
| `as_of` | The day the views are for (D) |
| `data_through` | The last close the strategy could see (the trading day before D) |
| `version` | `parameters.version` from `config.json` (or `--param`) |
| `horizon` | From `outputs.horizon`, written the way format 1 always wrote it (`12m` → `12 个月`, `7d` → `7 个交易日`) |
| `insights` | Exactly what the engine recorded: for ranking strategies, `up` with the score in `magnitude` (higher = more favoured), and `flat` with the reason in `tag` for stocks that got no score |

The rules:

- **Written once, never rewritten.** If D's file exists (locally or in the bucket), the pipeline skips it; the bucket refuses to overwrite one with different content. To correct results, switch to a new version.
- **`index.json`** lists the days and the latest one and version; readers poll it to see whether there is something new.
- **A missed day** can be filled with `ql admin results produce <name> --date <day>` (owner only: it writes to the bucket).
- **A version switch** (say `v5` → `v6`) goes in this order: backfill the new version's features into the daily grid; run `ql admin results history <name> --version v6 --from <a year before the switch> --to <the day before>` (owner only), which writes `results/<name>/history/v6/` with `"history": true`; then change `version` in `config.json` and merge. Readers that see the version change read the history, so their charts stay continuous.
- **Missing at the deadline.** The watchdog checks at 21:30 US Eastern on weekdays that every strategy with outputs on has its file for the next trading day, and alerts if not.

```bash
uv run ql admin results list
```

```text
long_12m  version v5  12 个月  Long term: ranking of the stocks most likely to beat SPY over the next 12 months; backtests trade the top-ranked stocks
short_7d  version short_v1  7 个交易日  Short term: ranking by return over the next 7 trading days; backtests trade the top-ranked stocks
```

> [!IMPORTANT]
> On a live day there is no close yet, so the four-step framework doesn't run. A strategy with outputs on must emit its insights from a scheduled event before the open, with `self.emit_insights(...)`, the way `long_12m` and `short_7d` do. Try it with `ql admin results try <name>` before turning outputs on. Step by step: [Daily outputs](../tutorials/5-daily-outputs.md).

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/engine/registry.py` | The name rule, the `ml` template's files, the code and engine fingerprints |
| `quantlab/engine/templates.py` | `ql new`'s templates, the check of each answer, and making the folder from the answers |
| `quantlab/engine/strategy_config.py` | The one reader of `config.json` |
| `quantlab/engine/backtest.py` | What `ql backtest` does: run, compare trained models, write `report.html`; list past runs |
| `quantlab/engine/api.py` | Loading a strategy folder, merging parameters |
| `quantlab/research/experiments.py` | Run folders (`local_runs`), and the `experiments` table that studies register in |
| `quantlab/live/outputs.py` | Result files, `index.json`, history, `ql admin results` |
| `tests/engine/test_strategy_config.py`, `tests/engine/test_registry.py` | The tests for `config.json` and the fingerprints |
