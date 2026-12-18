# `buffett_strategy`

Author: Ligang Yan. Copied from `strategies/stock_bonds_7030/`: its `main.py` still describes `stock_bonds_7030`; make it yours.

**Conclusion**: (Put this at the top: did it work? Give two or three key numbers: annual return, Sharpe ratio,
max drawdown, excess return over SPY. Write it even if it did not work.)

## How it makes money

Hold great businesses bought at fair prices for years, the way Buffett's long book does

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

The main strategy (`main.py`) is still the 70/30 template it was made from.

## Results

```bash
uv run ql backtest buffett_strategy      # statistics here, the full report in report.html
```
