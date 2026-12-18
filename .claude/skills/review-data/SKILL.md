---
name: review-data
description: Judge the suspect data values QuantLab's updates left out (splits that don't add up, suspect market caps, prices and dividends) by looking each one up, then record the verdicts with `ql data review --apply`. Use when the user asks to review, judge or clear the data review queue, mentions `ql data review`, or `ql data update` / a daily run reported values left out.
---

# Review the data queue

QuantLab's rules flag suspect values and **leave them out by default**: an item with no verdict stays out of the data, which is safe. A
verdict changes that: `real` puts the values back into every backtest, `wrong` keeps them out for good. You look each item up and write
verdicts; QuantLab records them. How the queue works: `docs/how-it-works/4-daily-pipeline.md`, "Letting an AI agent judge them".

## 1. Get the queue

```bash
uv run ql data review --json > "${TMPDIR:-/tmp}/quantlab-queue.json"
```

The queue is everything left out, in order: what stopped an update, then the high priority items (the most traded stocks), medium and
low, then the notes. It can hold a couple of thousand items: read the file with a script (count by `priority`, take the first ones), never
print it whole. Work in queue order. An empty `items` list: tell the user there is nothing to judge and stop. In cloud mode (`QUANTLAB_MODE=cloud`)
the queue comes from the bucket; you don't need to know which mode it is.

Each item has `kind` (`split`, `cap`, `price`, `dividend`, or `note`), `symbol`, `from` / `to` (the days), `reason` (what the rule saw), `prices` (closes,
market caps, split ratios and dividends a few trading days around it, its own days `flagged`), and `meaning` (what `real` and `wrong` would do).
`answer.format` is the format of your answer and `answer.rules` the rules below. More than about 30 items: say how many there are at each priority and ask
whether to do the high priority ones, or the first 30.

## 2. Look each item up

The question each kind asks, and where the answer usually is:

| kind | The question | Look for |
|---|---|---|
| `split` | Did this split happen on this day, with this ratio? (It was left out because the price didn't move by the ratio.) | The company's press release or SEC 8-K, the exchange's corporate actions notice, news of a reverse split |
| `cap` | Is the market cap right? Usually the share count is the broken part | Shares outstanding on the cover of the latest 10-Q / 10-K; does shares × close give this cap? |
| `price` | Did the stock really close there that day? | Another source's daily history for that day; news (earnings, halt, delisting, a merger) that explains the jump |
| `dividend` | Was this amount paid per share, going ex on this day? (It was left out because it is at or above the close before it.) `from` is the ex-date | The company's dividend declaration (press release, 8-K); a spin-off or liquidating distribution can be that large. Off by 1,000x (WHLR's $340 for $0.34) is wrong |
| `note` | Informational (a new security, a symbol change) | Close it only once you understand it |

Also ask whether the security is a common stock at all. A bond, a note, a preferred or a fund listed as a stock answers as kind `stock`, verdict
`wrong`, which makes QuantLab stop tracking it.

Search with the symbol, the company name and the date only. **Never paste the queue's prices or caps into a search or another service**:
they are FMP's data and QuantLab doesn't pass them on.

## 3. Decide

- **`real`** only when a source confirms it directly (the 8-K naming the split and its date; the 10-Q's share count matching the cap). Put
  that source's URL in `source`. Without one, QuantLab refuses the entry.
- **`wrong`** when what you found contradicts the value (the filing's share count is 75 million, not 7.1 billion; another source's close is
  $40.95, not $20). Say what you found in `note`.
- **No verdict** when you couldn't settle it: leave the item out of the file. It stays left out, which is the safe default. Never guess, and
  never cite a source you didn't open.

## 4. Write the answer and show it

Write `${TMPDIR:-/tmp}/quantlab-verdicts.json` in the format of `answer.format`, with `"by": "agent:claude"`. Copy `kind`, `symbol`, `from` and `to`
from the item as they are (a split takes `from` only; a dividend is one day, its ex-date).

```json
{"by": "agent:claude",
 "verdicts": [{"kind": "cap", "symbol": "XYZ", "from": "2026-11-12", "to": "2026-11-12", "verdict": "wrong",
               "note": "10-Q cover: 75.2M shares outstanding, not 7.1B"},
              {"kind": "split", "symbol": "ABC", "from": "2026-12-01", "verdict": "real",
               "source": "https://www.sec.gov/…", "note": "8-K: 1-for-10 reverse split effective 2026-12-01"}],
 "close_notes": []}
```

Before recording anything, show the user a table: symbol, kind, days, your verdict, the reason in one line, the source. List the items you
left without a verdict and why. Then ask whether to record them. In cloud mode the verdicts go to the shared bucket and the next daily run
acts on them, so wait for a yes.

## 5. Record them

```bash
uv run ql data review --apply "${TMPDIR:-/tmp}/quantlab-verdicts.json"
```

- `Nothing was recorded: …`: the file has a problem (each one is listed). Fix those entries and run it again; nothing was written.
- `The daily pipeline … is running`: the lock is held. Nothing was written; tell the user to run this step again when the run has finished
  (in the cloud it starts weekdays at 17:00 US Eastern and takes about 40 minutes).
- Done: tell the user how many verdicts were recorded and when they take effect (the command says: the next update, or the next daily run in
  the cloud).
