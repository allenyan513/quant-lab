# region imports
from AlgorithmImports import *
# endregion
# —— quant-lab 的改动（M3 文档 10.1 节）：从 legends/qc-lab/quantconnect/04_stock_grades/main.py 复制，只改和 QC 平台有关的部分 ——
# | # | 改了什么 | 为什么 |
# |---|---|---|
# | 1 | _publish：回测里每个评级日都存 stock_grades/backtest/<as_of>.json | 引擎把它们收进运行目录的 grades/，交给 M2 的评估器 |
# | 2 | _validate 只记"这个月评过了"，不再记各档的成员 | 各档收益由评估器算（M2 的 evaluate_run） |
# | 3 | on_end_of_algorithm：删掉回测结束时自己算各档收益、S−D 和 t 的那段 | 同上 |
# | 4 | initialize：回测（不是 live、不是 as_of 单日）的选股只在每月第一个交易日跑 | 新平台每天给 6,000 只证券重建基本面横截面，每天约 0.5 秒；回测只在月初评级，其余日子选出来也用不上。评级不变，2008 年至今约 25 分钟 → 约 3 分钟 |
# 其余不动：notify.web 在新平台上只记日志；分块重新取基本面对象的写法留着；store.py 换成读平台因子表的替身。
"""
QuantConnect (LEAN) algorithm, not a qf strategy. 04_stock_grades: every day before the open, gives a list of stocks a
multi-factor score, splits them by rank into five grades S/A/B/C/D and pushes them to sweetvaluelab. Places no orders.

Input (parameter universe):
  list: the Object Store's stock_grades/universe.csv (first column ticker, other columns ignored), reread every day. The
        placeholder list is the S&P 500 (qc-lab data/universe_sp500.csv, 2026-10-30). Model 0's default.
  qc:   QC picks it every day, by the same rules as the research (00_research/06_grades_models/ruler.py, Allen chose
        "method B" on 2026-10-31): primary common shares (no ADRs; one share per company, the most traded), the top 3,000
        by market cap at price >= $1, then drop those whose median "close x volume" over the 60 trading days before the
        grading day is under $1M (also those with fewer than 20 traded days). About 2,200-2,700. Models 1 and 2's default.
        Selection keeps only the tickers and the fields the model needs, with no data subscriptions; dollar volume and
        closes are taken with history at 9:00.
  features: a model that lists FEATURES (model_v3: profit_stability) also gets those columns of the data store's
        features table (datasets, Object Store data/features/, read with store.py), joined by sid from the grading
        month's row, or the month before while that month is not in the store yet (Allen, 2026-11-03).
Output: the fixed format set by grades.py. Parameter schema: 1 = five grades of 20% each (v0), 2 = 10/20/40/20/10 with
      grade_cuts (the default from v1 on; integration notes in qc-lab docs/sweetvaluelab_grades_schema_2.md). Whatever the
      model, the format stays the same.
      Live: notify.web POST to the url in Object Store stock_grades/push.json (the header carries its token), and also saved
      to Object Store stock_grades/latest.json and stock_grades/daily/<as_of>.json.
      Backtest: no push; only the last day's result is saved, to stock_grades/backtest/latest.json and
      stock_grades/backtest/<as_of>.json (a second copy under the date: the research container caches a key's old content,
      and the 2026-10-31 reconciliation read the previous backtest's result).

Files:
    main.py      scheduling, reading the list, fetching data, producing the result, pushing; in backtests it also checks
                 each grade's return over the next month
    grades.py    the output contract: score -> rank, percentile, grade -> JSON
    model_v0.py  placeholder model (12-1 momentum + earnings yield), only to make the pipeline run
    model_v1.py  ROIC (the first model to beat the baseline, chosen in #7)
    model_v2.py  ROIC + earnings yield, equal-weight percentiles (#9, Allen's pick in a tie)
    model_v3.py  v2 with its top 30% re-ranked by profit stability (#41, #42)
    store.py     reads the data store: a copy of datasets/store.py (tests/test_shared_copies.py keeps them equal)
    Later models: model_v4.py ..., switched with the parameter model; old files are kept

Time: every trading day at 9:00 New York time (30 minutes before the open), using the previous trading day's close and
      the Morningstar data of that moment. as_of is that day; data_through is the last close used.

Backtest check (not run live): grades only on the first trading day of each month and records each grade's members; at
      the next month's grading it computes each grade's equal-weight return for the month, and at the end prints the mean
      monthly S minus D spread and its t. Delisted stocks drop out of the next month's returns, which slightly overstates
      each grade's return.

Parameters: model (default 0), schema, universe (list / qc), universe_name, start, end (YYYY-MM-DD), probe (1 = log
      memory), as_of (YYYY-MM-DD: the daily batch, below), suffix (model_version suffix, e.g. -test).
Daily batch (since 2026-10-31, replacing the live node; Allen's choice): a GitHub scheduled job runs one backtest through
      the API every trading-day morning, start = 7 days before as_of, end = as_of. The backtest does not grade every day,
      only once at the end, for as_of (if as_of is not a trading day it logs BATCH|CLOSED); the result is written to the
      log (_batch_log), and the job reads it back and pushes it. The live node L-MICRO has only 0.5 GB and v1 needs about
      2.6 GB; the backtest node has 8 GB.
The push url and token are not parameters (parameters go into config.json and git): they are in Object Store
stock_grades/push.json, {"url": ..., "token": ...}, read before each push. The Object Store cannot be downloaded, so the
token stays in QC.
Testing: upload stock_grades/test_now (any content); live checks for it every minute and, if it is there, grades once,
with as_of = the next trading day and model_version v0-test (it does not take the real v0's place), no archive, deleting
the key before grading. Whether an upload made while it runs is seen needs a real test (one in place before deployment
always is).
QC rules: logs carry counts and statistics only, never prices or fundamental values.

Criteria for a model to go live (plan: GitHub epic allenyan513/qc-lab#11; research in 00_research/06_grades_models/):
- Goal: grade S = the 10% most likely to beat SPY (dividends included) over the next 12 months (Allen, 2026-10-31).
  Compared with the share of the whole universe beating SPY at the time, not with 50%.
- Proportions S 10% / A 20% / B 40% / C 20% / D 10% (output schema 2, #8; v0 is still schema 1, five equal fifths).
- No market-cap bands (2026-10-31, Allen: the definition of S has no market cap in it). "The top 500 must also pass on
  their own", set on 2026-10-30, is withdrawn.

Versions:
| Version | Model | What changed | Result |
|---|---|---|---|
| v0 | model_v0 | Skeleton: list, fifths, push, backtest check | Pipeline check only |
| v1 | model_v1 | ROIC; a universe QC picks itself (universe=qc); schema 2 (10/20/40/20/10) | Research: main metric +3.1, t 2.8 (#7). Backtest reconciliation on 2026-07-01: 99.5% overlap with the research, 99.7% same grade (00_research/06_grades_models/3_v1_latest). Peak memory about 2.6 GB: does not fit the live L-MICRO (0.5 GB), so it runs as the daily batch instead (backtest node + qclab); primary model 2026-10-30 -> 11-02, keeps running as shadow from 11-03 |
| v2 | model_v2 | ROIC and earnings yield, each ranked as a percentile, equal-weight average; no ROIC = not graded; universe and schema as in v1 | Research (#9, 4_multi_factor): main metric +3.1, t 2.5, +3.7 since 2021; month by month only +0.04 over ROIC (t 0.0), so not better by the rule; tied overall, Allen chose by preference (weighs 2021+ more, depends less on large companies). Backtest reconciliation on 2026-07-01: 99.5% overlap with the research, 99.8% same grade (00_research/06_grades_models/5_v2_check). On the same day only 66% have the same grade as v1, and 127 of 230 in S are replaced. **Primary model from 2026-11-03** (qclab registry admin set-primary, #10) |
| v3 | model_v3 | v2's top 30% (S + A) re-ranked by profit stability (the data store's features: the grading month's row, or the month before while it is missing); B / C / D exactly v2's; universe and schema as in v2 | Research (#41, 7_rerank_top30): S minus A +2.89 points (t 2.09, both periods > 0), main metric +5.0 (t 4.0); a style bet (steady, large, defensive S: behind A when volatile stocks lead a rally). Backtest reconciliation: 00_research/06_grades_models/8_v3_check (#42), then shadow |
"""
import json
from datetime import date, datetime, timedelta

import grades
import model_v0
import model_v1
import model_v2
import model_v3
import store

MODELS = {"0": model_v0, "1": model_v1, "2": model_v2, "3": model_v3}
UNIVERSE_KEY = "stock_grades/universe.csv"
PUSH_KEY = "stock_grades/push.json"
TEST_KEY = "stock_grades/test_now"   # when this key exists live: grade once within minutes (model_version + -test), then delete it
OUT = "stock_grades"
COMMON = "ST00000001"                 # Morningstar security type: common stock
TOP_N, MIN_PRICE, MIN_ADV = 3000, 1.0, 1e6
ADV_DAYS, ADV_MIN_DAYS = 60, 20
READ_CHUNK, HISTORY_BATCH = 250, 500


def mem_mb():
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    return float("nan")


class StockGrades(QCAlgorithm):

    def initialize(self):
        self.set_start_date(*self._date("start", "2025-06-01"))
        self.set_end_date(*self._date("end", "2026-07-30"))     # old default: the org then had a 3-month backtest holdout (off since 2026-10-31)
        self.set_cash(100_000)
        key = self.get_parameter("model", "0")
        self._model = MODELS[key]
        self._schema = int(self.get_parameter("schema", "1" if key == "0" else "2"))
        self._qc = self.get_parameter("universe", "list" if key == "0" else "qc") == "qc"
        self._universe_name = self.get_parameter("universe_name", "us_top3000_adv1m" if self._qc else "sp500_placeholder")
        self._probe = self.get_parameter("probe", "0") == "1"
        self._batch = self.get_parameter("as_of", "")          # daily batch (backtest): grade this day only, result to the log (_batch_log)
        self._suffix = self.get_parameter("suffix", "")         # model_version suffix, -test for tests
        self._selected_on = None
        self._direct = self.get_parameter("lookup", "universe") == "direct"   # force the fallback path in a backtest

        self._spy = self.add_equity("SPY", Resolution.DAILY).symbol
        self.universe_settings.resolution = Resolution.DAILY
        if not self.live_mode and not self.get_parameter("as_of", ""):   # 改动 4：回测只在月初评级，选股也只在那天跑
            self.universe_settings.schedule.on(self.date_rules.month_start(self._spy))
        self.add_universe(self._select)

        self._tickers = []      # today's input list
        self._symbols = {}      # ticker -> Symbol, the ones found in QC
        self._snap = {}         # ticker -> the fields the model needs
        self._last_body = None
        self._held = None       # backtest check: (data_through, {grade: [ticker]}, grading month YYYY-MM)
        self._rows = []         # backtest check: one row a month, each grade's return

        if not self._batch:
            self.schedule.on(self.date_rules.every_day(self._spy),
                             self.time_rules.before_market_open(self._spy, 30), self._grade)
        if self.live_mode:                                       # check the test switch every minute (cheap: one key lookup)
            self.schedule.on(self.date_rules.every_day(), self.time_rules.every(timedelta(minutes=1)),
                             self._test_run)
            self.log(f"live start {self.time}, test switch {'on' if self.object_store.contains_key(TEST_KEY) else 'off'}")

    def _date(self, name, default):
        y, m, d = self.get_parameter(name, default).split("-")
        return int(y), int(m), int(d)

    # -- input: the list + the day's Morningstar -----------------------------------
    def _load_universe(self):
        if not self.object_store.contains_key(UNIVERSE_KEY):
            return []
        lines = self.object_store.read(UNIVERSE_KEY).splitlines()
        tickers = [ln.split(",")[0].strip().upper() for ln in lines[1:]]
        return sorted({t for t in tickers if t})

    def _select(self, fundamental):
        if self._qc:
            return self._take_qc(fundamental)
        self._tickers = self._load_universe()
        if self._direct:
            return []
        return self._take(fundamental)

    def _take_qc(self, fundamental):
        """universe=qc: the research universe before the $1M rule (that needs 60 sessions of volume, taken at 9:00)."""
        best = {}       # company -> (dollar volume, market cap, Symbol, price): its most traded primary share
        for f in fundamental:
            if not (f.has_fundamental_data and f.price > 0 and f.market_cap > 0):
                continue
            try:
                sr = f.security_reference
                if sr.security_type != COMMON or sr.is_depositary_receipt or not sr.is_primary_share:
                    continue
                company = str(f.company_reference.company_id)
            except Exception:
                continue
            dv = float(f.dollar_volume)
            if company not in best or dv > best[company][0]:
                best[company] = (dv, float(f.market_cap), f.symbol, float(f.price))
        kept = sorted((v for v in best.values() if v[3] >= MIN_PRICE), key=lambda v: -v[1])[:TOP_N]
        symbols, snap = {}, {}
        for i in range(0, len(kept), READ_CHUNK):          # fresh objects in chunks (05_data_store's memory lesson)
            for f in self.fundamentals([v[2] for v in kept[i:i + READ_CHUNK]]):
                if f is None or f.symbol.value in symbols:
                    continue
                symbols[f.symbol.value], snap[f.symbol.value] = f.symbol, self._model.snapshot(f)
        self._symbols, self._snap, self._tickers = symbols, snap, sorted(symbols)
        self._selected_on = self.time.date()
        if self._probe or self.live_mode:
            self.log(f"selection {self.time:%Y-%m-%d}: {len(best)} companies, top {len(kept)}, memory {mem_mb():.0f} MB")
        return []

    def _lookup(self):
        """Fallback: selection has not run yet (live just started, or it did not arrive before 9:00 one day), so look up
        the current fundamentals by ticker directly."""
        self._tickers = self._load_universe()
        symbols = [Symbol.create(t, SecurityType.EQUITY, Market.USA) for t in self._tickers]
        self._take(f for f in self.fundamentals(symbols) if f is not None)
        self.log(f"fallback lookup: {len(self._tickers)} on the list, {len(self._symbols)} found")

    def _take(self, fundamental):
        wanted = set(self._tickers)
        symbols, snap, volume = {}, {}, {}
        for f in fundamental:
            t = f.symbol.value
            if t not in wanted or not f.has_fundamental_data:
                continue
            if t in symbols and f.dollar_volume <= volume[t]:   # two shares with one ticker: take the more traded
                continue
            symbols[t], volume[t], snap[t] = f.symbol, f.dollar_volume, self._model.snapshot(f)
        self._symbols, self._snap = symbols, snap
        return list(symbols.values())

    def _closes(self, with_volume=False):
        """Adjusted daily closes (and, with with_volume, "close x volume"); rows are trading days (date), columns tickers."""
        syms = list(self._symbols.values())
        parts = []
        for i in range(0, len(syms), HISTORY_BATCH):
            h = self.history(syms[i:i + HISTORY_BATCH], timedelta(days=self._model.LOOKBACK_DAYS), Resolution.DAILY)
            if not h.empty:
                parts.append(h[["close", "volume"]])
        if not parts:
            return (pd.DataFrame(), pd.DataFrame()) if with_volume else pd.DataFrame()
        h = pd.concat(parts)
        out = []
        for col in (["close", "volume"] if with_volume else ["close"]):
            w = h[col].unstack(level=0)
            w.columns = [s.value for s in w.columns]
            w.index = (w.index - pd.Timedelta(hours=1)).date            # a bar's time is after the close
            out.append(w.sort_index())
        if not with_volume:
            return out[0]
        return out[0], out[0] * out[1]

    def _liquid(self, dollar_volume, before=None):
        """universe=qc: tickers whose median close x volume over the last 60 SPY sessions is >= $1M (>= 20 traded)."""
        spy = self.history(self._spy, timedelta(days=self._model.LOOKBACK_DAYS), Resolution.DAILY)
        days = sorted({(t - pd.Timedelta(hours=1)).date() for t in spy.index.get_level_values(-1)})
        days = [d for d in days if before is None or d < before][-ADV_DAYS:]
        w = dollar_volume.reindex(days)
        adv = w.median().where(w.count() >= ADV_MIN_DAYS)
        return sorted(adv.index[adv >= MIN_ADV])

    # -- test: grade once now, as_of = the next trading day, version + -test, not the real (as_of, v0) ----
    def _test_run(self):
        if not self.object_store.contains_key(TEST_KEY):
            return
        self.object_store.delete(TEST_KEY)                       # delete first, so a failure does not repeat every minute
        as_of = self.securities[self._spy].exchange.hours.get_next_market_open(self.time, False).date()
        self.log(f"test: start, as_of {as_of}")
        self._grade(as_of=as_of, version_suffix="-test")

    # -- every day before the open -------------------------------------------------
    def _with_features(self, snap, today):
        """snap with the model's FEATURES columns from the data store, joined by sid: the grading month's row, or the
        month before while the month is not in the store yet (the monthly update runs from its second trading day).
        None (no grading) when neither month is there."""
        m = today.year * 12 + today.month - 1
        cols = list(self._model.FEATURES)
        f = store.read(self, "features", columns=["sid", "month", *cols], first=store.month_str(m - 1),
                       last=store.month_str(m))
        use = m if (f["month"] == m).any() else m - 1
        f = f[f["month"] == use]
        if f.empty:
            self.error(f"{today}: features has no row for {store.month_str(m)} or the month before, no grading today")
            return None
        out = snap.join(f.drop(columns="month").set_index("sid"), on="sid")
        note = "" if use == m else f" (the month before: {store.month_str(m)} is not in the store yet)"
        self.log(f"{today} features {store.month_str(use)}{note}: {cols[0]} known for "
                 f"{int(out[cols[0]].notna().sum())} of {len(out)}")
        return out

    def _grade(self, as_of=None, version_suffix=""):
        today = as_of or self.time.date()
        if not self.live_mode and not self._batch and self._held is not None \
                and self._held[2] == self.time.strftime("%Y-%m"):
            return                                               # a backtest grades only the first trading day of each month
        if not self._symbols and not self._qc and (self.live_mode or self._direct):
            self._lookup()
        if not self._tickers:
            self.error(f"{today}: {UNIVERSE_KEY} does not exist or is empty, no grading today")
            return
        if not self._symbols:
            self.error(f"{today}: none of the stocks on the list was found in QC, no grading today")
            return
        if self._qc:
            closes, dollar_volume = self._closes(with_volume=True)
            if self._batch:                    # a replayed day's close is already in QC: use earlier days only, as before the open
                closes, dollar_volume = closes[closes.index < today], dollar_volume[dollar_volume.index < today]
            if closes.empty:
                self.error(f"{today}: no closes available, no grading today")
                return
            self._tickers = self._liquid(dollar_volume, before=today)
            closes = closes.reindex(columns=self._tickers)
        else:
            closes = self._closes()
            if closes.empty:
                self.error(f"{today}: no closes available, no grading today")
                return
        snap = pd.DataFrame.from_dict(self._snap, orient="index").reindex(self._tickers)
        if getattr(self._model, "FEATURES", None):
            snap = self._with_features(snap, today)
            if snap is None:
                return
        scores, reasons = self._model.score(snap, closes, today=pd.Timestamp(today))
        for t in self._tickers:
            if t not in self._symbols:
                reasons[t] = "not_found"
        graded = grades.assign(scores, schema=self._schema)
        body = grades.payload(today, closes.index[-1], self._model.VERSION + version_suffix, self._universe_name,
                              self._tickers, graded, reasons, schema=self._schema)
        self._publish(body, archive=not version_suffix)
        if self._batch:
            self._batch_log(body)
        fresh = int(closes.iloc[-1].notna().sum())
        self.log(f"{today} {body['model_version']}: data_through {body['data_through']} ({fresh} with a close that day, "
                 f"prices for {len(closes)} trading days, from {closes.index[0]}) {body['counts']}")
        if reasons:
            shown = sorted(reasons.items())
            self.log(f"not graded {len(shown)}: " + ", ".join(f"{t}({r})" for t, r in shown[:30])
                     + (" ……" if len(shown) > 30 else ""))
        if self._probe:
            self.log(f"memory {mem_mb():.0f} MB")
        if not self.live_mode and not self._batch:
            self._validate(closes, graded)

    def _publish(self, body, archive=True):
        text = json.dumps(body, separators=(",", ":"))
        self._last_body = text
        if not self.live_mode:
            self.object_store.save(f"{OUT}/backtest/{body['as_of']}.json", text)   # 改动 1
            return
        if archive:
            self.object_store.save(f"{OUT}/latest.json", text)
            self.object_store.save(f"{OUT}/daily/{body['as_of']}.json", text)
        push = json.loads(self.object_store.read(PUSH_KEY)) if self.object_store.contains_key(PUSH_KEY) else {}
        if not push.get("url") or not push.get("token"):
            self.error(f"{PUSH_KEY} does not exist or lacks url / token: saved to the Object Store only today, not pushed")
            return
        self.notify.web(push["url"], text, {"Authorization": f"Bearer {push['token']}",
                                            "Content-Type": "application/json"})
        self.log(f"pushed {body['as_of']} {body['model_version']}, {len(text)} bytes")

    # -- backtest check: each grade's equal-weight return over the next month --------
    def _validate(self, closes, graded):
        self._held = (closes.index[-1], None, self.time.strftime("%Y-%m"))   # 改动 2：只记评级的月份

    def _batch_log(self, body):
        """The daily batch's result goes into the log; the GitHub scheduled job (qc-lab .github/scripts/daily_grades.py)
        reads it back through the API, rebuilds the same JSON with grades.py and pushes it (notify.web sends nothing in a
        backtest). BATCH|HEAD|<the JSON without grades, plus selected_on>,
        BATCH|ROWS|k/n|TICKER:rank,TICKER:-:reason,... (100 per line). Only tickers and ranks, no data values."""
        head = {k: v for k, v in body.items() if k != "grades"}
        head["selected_on"] = None if self._selected_on is None else self._selected_on.isoformat()
        self.log("BATCH|HEAD|" + json.dumps(head, separators=(",", ":")))
        rows = [f"{r['ticker']}:{r['rank']}" if r["grade"] else f"{r['ticker']}:-:{r['reason']}" for r in body["grades"]]
        chunks = [rows[i:i + 100] for i in range(0, len(rows), 100)]
        for k, c in enumerate(chunks):
            self.log(f"BATCH|ROWS|{k + 1}/{len(chunks)}|" + ",".join(c))

    def on_end_of_algorithm(self):
        if self._batch:
            y, m, d = (int(x) for x in self._batch.split("-"))
            if self.securities[self._spy].exchange.hours.is_date_open(datetime(y, m, d)):
                self._grade(as_of=date(y, m, d), version_suffix=self._suffix)
            else:
                self.log(f"BATCH|CLOSED|{self._batch}")
        if self._probe:
            h = self.history(self._spy, timedelta(days=10), Resolution.DAILY)
            last = (h.index.get_level_values(-1)[-1] - pd.Timedelta(hours=1)).date() if not h.empty else None
            self.log(f"data: SPY's last daily bar {last}; backtest time {self.time}")
        if self._last_body is not None:
            self.object_store.save(f"{OUT}/backtest/latest.json", self._last_body)
            self.object_store.save(f"{OUT}/backtest/{json.loads(self._last_body)['as_of']}.json", self._last_body)
