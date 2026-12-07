# Turn on daily outputs

You will make your strategy publish its views every trading day: one result file per day that anyone with the read-only token can download. You check a day on your laptop; after your pull request is merged, the platform writes the files.

> [!TIP]
> **You get:** `outputs` turned on in your strategy's `config.json`, one day's result checked locally with `ql admin results try`, and, once merged, a file `results/<name>/<date>.json` every trading day, shown on the strategy's **Outputs** tab.
>
> **You need:** a strategy that backtests ([tutorial 3](3-first-strategy.md)), and a reason to follow it daily ([tutorial 4](4-study-a-feature.md) helps there).

## What a result file is

```mermaid
flowchart LR
    P["Daily pipeline<br/>evening of day D−1"] --> E["runs your strategy<br/>for day D, one day only"]
    E --> I["the insights it emitted"]
    I --> F["results/name/D.json<br/>written once"]
    F --> X["the dashboard's Outputs tab,<br/>anyone with the read token"]
```

A result file is the platform's only output. It says which stocks your strategy likes for one day and how much: exactly the **insights** your code emitted, wrapped with what produced them. Nothing grades, trades or publishes them further; whoever reads the file decides what to do with it.

Here is `long_12m`'s file for one day on the fake data (the list of 75 insights shortened to one):

```json
{
 "format": 1,
 "strategy": "long_12m",
 "version": "v5",
 "as_of": "2025-01-02",
 "data_through": "2024-12-31",
 "horizon": "12 个月",
 "generated_at": "2025-01-01T04:00:00Z",
 "code_version": "994ae3e-dirty",
 "data_version": "2026-12-02T1552Z-0543da",
 "params": {"version": "v5"},
 "insights": [
  {"symbol": "C005", "sid": 5, "direction": "up", "period_days": 365.0, "magnitude": 0.13522769344687152, "confidence": null,
   "weight": null, "tag": null, "source_model": "v5"}
 ]
}
```

| Field | Means |
|---|---|
| `as_of` | The day the views are for, the file's name. Written the evening before, after the previous close |
| `data_through` | The last close the strategy could see: the trading day before `as_of` |
| `version` | `parameters.version` from `config.json`. It names the logic that made the file (below: why) |
| `horizon` | What the views are about, from `outputs.horizon` (`12m` = 12 months, `7d` = 7 trading days). Format 1 writes it in Chinese |
| `params` | The parameters the run used |
| `insights` | One per stock: `direction` (`up`, `down`, `flat`), how long the view lasts, `magnitude` (bigger = more bullish), and a `tag` saying why when there is no score |

Each strategy also has `results/<name>/index.json`, rewritten daily: the days that exist, the latest one, and the current version. Readers check it to see what's new. The format is described at the top of `quantlab/live/outputs.py`.

## 1. Emit your views before the open

```mermaid
sequenceDiagram
    participant P as Pipeline, evening of D−1
    participant S as Your strategy, day D
    P->>S: run day D (data through D−1)
    S->>S: 09:00 scheduled event: read features, emit insights
    Note over S: no bars for D exist yet,<br/>so on_data and the alpha model never run
    S-->>P: insights for D, or nothing
```

The pipeline runs day D the evening before, when D's prices don't exist yet. So views must come from a **scheduled event before the open**, which reads that morning's features (computed from data up to the previous close) and calls `emit_insights`. An `AlphaModel` set with `set_alpha`, like the one in tutorial 3, only runs when a day's bars arrive, so on the pipeline's run it says nothing, and the day's file fails.

Here is tutorial 3's idea rewritten that way. The portfolio, risk and execution models are unchanged and still trade the insights in a backtest:

```python title="strategies/rsi_dip/main.py"
# region imports
from AlgorithmImports import *

# endregion


class RsiDip(QCAlgorithm):
    """Every trading day before the open: among the `pool` largest stocks in an uptrend, the lowest 14-day RSI scores highest."""

    def initialize(self):
        self.set_start_date(2020, 1, 1)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        self.pool = self.get_parameter("pool", 500)
        self.schedule.on(self.date_rules.every_day(spy), self.time_rules.at(9, 0), self.views)   # before the open
        self.set_portfolio_construction(TopRankPortfolioConstructionModel(self.get_parameter("top", 20), self.get_parameter("every", 5)))
        self.add_risk_management(MaximumSecurityWeight(0.10))
        self.set_execution(ImmediateExecutionModel())

    def views(self):
        f = self.features(names=["log_cap", "rsi_14", "ma_200"], grid="D")      # this morning's row: data up to yesterday's close
        if f.empty or f["date"].iloc[0].date() != self.time.date():
            self.error(f"{self.time.date()}: no features row for today; no views")
            return
        big = f.nlargest(self.pool, "log_cap")
        picks = big[(big["ma_200"] > 0) & big["rsi_14"].notna()]
        self.emit_insights([Insight.price(s, timedelta(days=10), InsightDirection.UP, magnitude=100 - rsi,
                                          source_model=self.get_parameter("version", "v1"))
                            for s, rsi in picks["rsi_14"].items()])
```

`strategies/long_12m/main.py` is the full pattern, including `flat` insights with a reason for stocks it can't score.

## 2. Turn outputs on in config.json

```json title="strategies/rsi_dip/config.json"
{
  "author": "Your Name",
  "description": "Large caps in an uptrend that dipped hardest this week",
  "parameters": {"version": "v1", "pool": "500", "top": "20", "every": "5"},
  "outputs": {"enabled": true, "schedule": "daily", "format": 1, "horizon": "10d"}
}
```

| Key | Rule |
|---|---|
| `outputs.enabled` | `true`: the pipeline writes a file every trading day |
| `outputs.schedule` | Only `"daily"` exists: after each US close |
| `outputs.format` | Only `1` exists |
| `outputs.horizon` | Required when enabled: `<n>m` for months or `<n>d` for trading days |
| `parameters.version` | Required when enabled: written into every file |
| `paper_trade` | Paper trading, separate from outputs: [Paper trading](../how-it-works/11-paper-trading.md) |
| `live_trade` | Not built yet: leave it out or `false` |

The reader is strict: an unknown key, or a key dropped earlier (`title`, `live`, a top-level `horizon`), is an error that names the file and the fix, so a typo can't silently drop a strategy from the daily run. `quantlab/engine/strategy_config.py` holds the rules, and `tests/engine/test_strategy_config.py` checks every `config.json` in git.

See which strategies have outputs on in your working copy:

```bash
uv run ql admin results list
```

```text
long_12m  version v5  12 个月  Long term: ranking of the stocks most likely to beat SPY over the next 12 months; backtests trade the top-ranked stocks
short_7d  version short_v1  7 个交易日  Short term: ranking by return over the next 7 trading days; backtests trade the top-ranked stocks
```

That is the list on `main` today. With the `config.json` above, a line `rsi_dip  version v1  10 个交易日  Large caps in…` joins it. A strategy whose `config.json` the reader refuses is left out of this list (and of the daily run) with a warning.

## 3. Check a day on your laptop

`ql admin results try` runs your strategy for one day exactly as the pipeline will, and keeps the result in a run folder instead of publishing it:

```bash
uv run ql admin results try rsi_dip
```

Without `--date` it runs the next day that is due a result: today before the close, the next trading day after it. That is the pipeline's case, data through the last close. On the fake data, which ends on 2024-12-31, the same case is `--date 2025-01-02`:

```bash
uv run ql admin results try rsi_dip --date 2025-01-02
```

```text
✓ Live day completed  20261202T160108-c16d56
…
  Folder  data/runs/20261202T160108-c16d56/
```

Ignore the statistics it prints; one day has none worth reading. Look in the folder instead:

| File | What to check |
|---|---|
| `insights/2025-01-02.json` | It exists, and holds your views: `{"as_of": "2025-01-02", "data_through": "2024-12-31", "insights": [50 of them]}`. This list becomes the result file's `insights` |
| `log.txt` | Your `self.log` and `self.error` lines, and the engine's |

> [!WARNING]
> `ql admin results try` says **completed** even when the strategy emitted nothing. If `insights/` is missing or has no file for the day, the pipeline would fail that day. On the fake data, a strategy that only emits from `on_data` shows exactly that for a day two sessions after the data ends (2025-01-03): D−1's bar isn't there, so `on_data` is skipped, and `log.txt` says `no daily bars on or after 2025-01-03, so on_data and on_end_of_day are skipped`.

Don't use `ql admin results produce` on your laptop. It is the pipeline's command; on your laptop it can't upload, and it leaves a file in your local copy of `results/` that then hides the real one from your local dashboard.

## 4. Open a pull request; after the merge

```mermaid
flowchart LR
    A["From 17:00, every 30 minutes<br/>until done (last try 22:30)"] --> B["New data, checks,<br/>features"]
    B --> C["One result file per strategy<br/>with outputs on,<br/>for the next trading day"]
    D["21:30 watchdog"] -.->|"a file missing?"| E["Alert email<br/>to the owner"]
```

Open the PR into `dev` as usual. Once Allen merges and releases it to `main`, the online pipeline picks up your `config.json`: from the next weekday evening it writes `results/rsi_dip/<next trading day>.json`, and your strategy's **Outputs** tab on the online dashboard shows the latest file. The overview's **Daily outputs** column says `Written` for the day, or why not.

If a day fails (your code raised, or emitted nothing), the pipeline marks the run failed, tries again on its next call that evening, and the watchdog alerts Allen at 21:30. System › Pipeline shows each call and each try with its error.

## 5. How others read the files

Anyone outside the team reads them from the online service with the read-only token (`QUANTLAB_READ_TOKEN`: teammates have it in their `.env`; outsiders get it from Allen):

```bash
curl -H "Authorization: Bearer $QUANTLAB_READ_TOKEN" https://api-quant-lab-703253475033.us-east1.run.app/files/results/rsi_dip/index.json
curl -H "Authorization: Bearer $QUANTLAB_READ_TOKEN" https://api-quant-lab-703253475033.us-east1.run.app/files/results/rsi_dip/2025-01-02.json
```

`index.json` first, to learn the latest day and version; then the day's file. The same token reads the data, but can't change anything except adding a backtest's own run files. Details: `quantlab/api/files.py`.

## 6. Files never change; versions do

```mermaid
flowchart LR
    A["v1 files<br/>…, Mar 3, Mar 4"] --> S{"switch on Mar 5"}
    H["history/v2/<br/>a year of v2 results,<br/>backfilled by Allen"] --> S
    S --> B["v2 files<br/>Mar 5, Mar 6, …"]
```

A result file is written once and never rewritten: the pipeline skips a day whose file exists, and the bucket refuses a second file with different content. Whoever read Monday's views must be able to trust they are still Monday's views.

So to change what a strategy says (new logic, a different filter, a bug fix), you don't fix old files: you bump the version.

1. In your PR, change `parameters.version` (`v1` → `v2`) together with the code.
2. Before it is merged, Allen backfills a stretch of past results for the new version, so readers have history to compare with: `ql admin results history rsi_dip --version v2 --from <a year before> --to <the day before the switch>`. It writes `results/rsi_dip/history/v2/`, with the same format plus `"history": true`.
3. From the switch day on, new files say `"version": "v2"` and so does `index.json`; a reader that sees the version change reads `history/v2/` once.

Changing code without bumping the version is allowed by the tools, but then one version name covers two different logics. Don't.

## What needs Allen

Your laptop can't write the bucket, by design, so these steps are his:

| Step | Why it needs him |
|---|---|
| Merge into `dev`, release to `main` | Only the code on `main` runs in the pipeline |
| Backfill history before a version switch (`ql admin results history`) | It writes the bucket; it is refused with the read-only settings in `.env` |
| Rerun a missed day (`ql admin job start daily --as-of <day>`) | It needs the service's master token |
| Give an outsider the read token | It is shared by hand |

## If something goes wrong

- **`strategies/rsi_dip/config.json: "outputs.enabled" needs "parameters.version" (the version written into every result file)`**, or `needs "outputs.horizon"`: add the missing key.
- **`"live" was dropped on 2026-12-01: use "outputs": {"enabled": true, ...}`**: an old `config.json`; the error says what replaces the key.
- **`ql admin results try` completed but there is no `insights/` folder**: nothing was emitted that day. Read `log.txt`: either the views come from `set_alpha` (step 1), or your own `self.error(...)` says the features table has no row for the day (your local data is behind: any `ql` command updates it, then run again).
- **`2024-12-01 is not a trading day`**: `--date` must be a trading day.
- **Your strategy reads `self.mine(...)`**: `data/mine/` exists only on your laptop, so online the table is missing and every day fails. Daily outputs can use only the shared data.
- **`short_7d` fails locally with `Model file not found: …/models/short_v1/model.json.gz`**: only on the fake data, which has no trained model. On the real data the file downloads by itself on first use.

## Next

[The daily pipeline](../how-it-works/4-daily-pipeline.md): what runs every evening, step by step, and what happens when a step fails.
