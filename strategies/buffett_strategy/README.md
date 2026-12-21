# `buffett_strategy`

Author: Ligang Yan.

**Conclusion**: copying Buffett's style as far as his record explains it does not beat a plain mix with the same cash.
2008-01 to 2026-12, seed 0: 6.8% a year (Sharpe 0.57, max drawdown −38%) against 8.1% for two-thirds SPY + one-third
SHY rebalanced each quarter (Sharpe 0.68, −36%), and 10.9% for SPY. Over ten seeds: 5.1% to 8.3% a year (median 6.7%),
Sharpe 0.43 to 0.64, max drawdown −33% to −38%; one seed of ten beat the mix. It kept up until about 2015 and fell
behind as cheap stocks lagged the market. The third in cash is what cuts the drawdown against SPY (−52%), not the
stock picking.

## How it makes money

It copies what `research.ipynb` found in Berkshire's 13F filings, with chance standing in for what the accounts can't
explain (`main.py`):

- **when**: once a quarter, on a trading day drawn at random within it (the first quarter: the first day).
- **buy**: empty places (of 20) are filled with companies drawn at random from the cheapest 10% by earnings yield
  among the 500 largest. His buys were cheap big companies, but no rule found picks which of them.
- **sell**: a holding kept a year or more that has lagged SPY since its first buy. No stop loss: he did not sell
  short-term losers (part 3c).
- **pace**: each buy or sell is spread over 1–3 quarters, drawn from how long his took (part 5d).
- **cash**: a third, in SHY (1–3 year Treasuries; the local data has no T-bill ETF and no `treasury_daily` yet). When
  rising prices push it below 28%, every holding is trimmed back: that stands in for the money Berkshire's businesses
  kept sending him, which a fixed account doesn't have.

Parameters (`config.json`): `slots`, `largest`, `pool`, `cash_target`, `band`, `hold_days`, `seed`, `cash_etf`
(`""` keeps the third as cash, which earns interest once the data has `treasury_daily`).

## Data: what Berkshire held, 2007 Q4 to now

Berkshire Hathaway's 13F filings at the SEC (FMP's plan here has no 13F endpoint), pulled into your own tables in
`data/mine/` (not in git):

```bash
uv run python strategies/buffett_strategy/pull_13f.py --user-agent "Your Name you@example.com"   # the SEC asks who is calling
```

| File | What it does |
|---|---|
| `sec13f.py` | Reads one filing (plain text until 2013, XML after) and checks its rows against the totals the filing states; puts a quarter together from the original filing plus the amendments that disclose positions kept secret for a while |
| `pull_13f.py` | Downloads the filings (kept in `data/mine/sec13f/`), maps each CUSIP to the ticker the local data uses, writes `berkshire_13f_filings` and `berkshire_13f` |
| `pull_cash.py` | Berkshire's cash and Treasury bills each quarter (`berkshire_cash`): the SEC's first-filed figures until 2016 Q3, FMP's cash + short-term investments from 2016 Q4, when Berkshire began showing T-bills on their own line. Run it like `pull_13f.py`; it needs your FMP key |
| `cusip_symbols.csv` | CUSIPs mapped by hand: companies renamed or given a new CUSIP, wrong answers from FMP's CUSIP search, and companies not in the local data (blank, so an old ticker can't match whoever uses it now) |

Every row has `known_date`, the day it became public (a 13F comes up to 45 days after the quarter, and a secret position
months later), so `portal.mine("berkshire_13f")` at a past day sees only what was public then.

As of the 2026 Q3 filing: 93 filings, 76 quarters, 185 CUSIPs. The local data prices 97% of the portfolio's value on
average (92% in 2007, 99% or more since 2019). What it can't price is mostly Liberty Media tracking stocks and companies
since bought out (Wesco, USG, DirecTV, Precision Castparts): the local data has few stocks that stopped trading before
2015, which also tilts any comparison with "all stocks at the time" towards survivors.

## Research: what he bought and sold, and why

`research.ipynb` (run it with `uv run ql research buffett_strategy`) looks for rules in the first 80% of his trades
(2008 Q1 to 2023 Q1) and checks them on the rest (2023 Q2 to 2026 Q3). Two rules hold, and neither picks his stocks; a third finding is about his cash:

- **buy**: cheap big companies. His buys sat at the 64th percentile of earnings yield among the 500 largest (69th in
  the test years), and were average on ROE, ROIC, steady profit and debt.
- **sell**: after a year, what has lagged SPY since his buy, sold about twice as often. Short-term lags (1 to 6
  months) make no difference. On the test years it holds under Buffett but not in 2026 under Greg Abel.
- **cash**: about a third (training median 36%, within ±5 points in 77% of quarters). New money kept coming in from
  Berkshire's businesses and he put about half of it into stocks; the jump to 55–60% after 2023 came from his own
  selling. He trades a little every quarter (about 4% of the stocks' value), often spread over two quarters.


## Taking it apart: `ablation.ipynb`

Each rule switched off in turn (ten seeds each), and Berkshire's real portfolio held from each 13F's filing day
(`mode=follow13f`), 2008 to now:

- **The ceiling is about SPY.** Following the 13F all in stocks made 10.3% a year (SPY 10.9%); with a third in SHY,
  7.6%, less than a point above `main.py` (6.8%). It beat SPY until about 2016 and fell behind after.
- **What costs what**: the third in cash about 2 points a year; 20 equal-weighted stocks instead of the index about
  2 more. "Cheap" makes no difference against any big company; the sell rule helps a little (0.7 points); trading
  slowly and on a random day are within the luck of the draws.

Run it with `uv run python -c "from quantlab.research.notebook import run; run('strategies/buffett_strategy/ablation.ipynb', timeout=3600)"`
(`ql research` runs only `research.ipynb`); the backtests are kept in `data/runs/` and read back when nothing changed.
The switches it uses are parameters of `main.py`: `pool_rule` (`cheap`/`any`), `sell`, `paced`, `random_day`,
`mode` (`style`/`follow13f`); their defaults are the strategy above.

## Results

```bash
uv run ql backtest buffett_strategy      # statistics here, the full report in report.html
```
