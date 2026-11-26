# Li (2025): intangible investment intensity INTAN

**Conclusion: failed.** Trading the paper's rule doesn't make money: not inside the paper's sample period, not after it, not with alternative definitions. As a long-term grade it doesn't pass the bar either.
The paper's own univariate sort was never significant (t = -0.32); we just reproduced that on FMP data.
The paper's strongest number is a 0.6% monthly alpha for the INTAN factor after the Fama-French five factors (t 15). We built the factor the same way
and regressed it on the Ken French data downloaded by the old project: **the alpha is 0** (+0.01% / month, t 0.1), both inside and outside the paper's sample period.

(2026-11-20, the first try of the "paper → YAML → code → backtest" process on one paper.)

## What the paper says

- Article: Lin Li, *The role of intangible investment in predicting stock returns: Six decades of evidence*,
  Financial Management 2025, arXiv 2505.16336 (public 2025-05-22). Sample: all US stocks, 1963–2022.
- Factor: INTAN = (R&D + the "investment" part of SG&A) ÷ average total assets.
  The "investment" part = actual SG&A - the "SG&A normal operations should have" from an industry regression.
- Claim: after 1993, companies with more intangible investment earn higher returns, and INTAN subsumes book-to-market and profitability.
- Full formulas, rules, the authors' reported results and our changes: [paper.yaml](paper.yaml).

## What we did

| Step | File | Result |
|---|---|---|
| Copy the formulas | [paper.yaml](paper.yaml) | The original spelled out, plus our 8 changes (quarterly TTM, FMP industry in place of SIC, 1% winsorising…) |
| Write the code | [intan.py](intan.py) | The real implementation (vectorised) and a dumb method (loop over companies + normal equations); the two share no computation |
| Check answers | [check_formula.py](check_formula.py) | 200 sets of random data, 17,127 values, max difference 5e-15; the hand-computed example matches |
| Compute the factor | [build.py](build.py) | 2008-01 to 2026-11, 227 grade dates, 32 seconds; universe coverage 86–97% |
| Backtest and stress tests | [evaluate.py](evaluate.py) | Numbers in [out/results.json](out/results.json), figure below |

The core algorithm (`intan.py`):

```python
d["sga_ta"] = sga_ttm / avg_ta;  d["rev_ta"] = rev_ttm / avg_ta;  d["rd_ta"] = rd_ttm / avg_ta   # three ratios, winsorised at 1%/99%
d["dec"]  = rev_ttm < rev_ttm_last_year     # revenue decline
d["loss"] = ni_ttm < 0                      # loss
# per industry (fewer than 15 companies falls back to sector): sga_ta ~ 1 + rev_ta + dec + loss, take the residual
intan = rd_ta + residual
```

## Results

![INTAN](out/intan.png)

**The paper's rule** (monthly INTAN quintiles, equal weight, top - bottom, minus 10bp one-way commission plus slippage):

| | 2008–2022 (overlaps the paper) | 2023 on (outside the paper's sample) | 2025-06 on (after publication) |
|---|---|---|---|
| Before costs | -0.05% / month (t -0.3) | -0.05% (t -0.2) | -0.34% (t -0.7, only 17 months) |
| After costs | -0.09% (t -0.5) | -0.10% (t -0.3) | -0.39% (t -0.8) |

Mean monthly returns of the five groups, low to high, are 1.11, 1.06, 1.01, 1.01, 1.05 (%, 2008–2022): not monotonic.
On the chart it looks like a "growth / tech" bet: up in 2020, back down in 2021–2022.

**The platform's ruler** (12 months, five tiers S/A/B/C/D, how much more often the S tier beats SPY than the universe does): main metric -0.35 percentage points (t -0.2),
S - D -0.89 (t -0.5). **Didn't pass.** The two simplified formulas didn't pass either (no regression -0.59, R&D only -1.04).

**Stress tests**: of 14 variants, none has t above 2 in 2008–2022 (see `stress` in [out/results.json](out/results.json)):

- Double and quadruple costs: worse (monthly turnover 0.42, costs are small; the problem isn't costs).
- Value-weighted, large caps only, small caps only, terciles, deciles, annual rebalancing (the paper's way): all near 0.
- Excluding tech and healthcare / tech and healthcare only: neither significant.
- Only two cells have |t| > 2: in the 17 months after publication, "excluding tech and healthcare" (-1.19%, t -3.4) and "SG&A investment part only" (-1.77%, t -2.7),
  both in the **opposite** direction. About 60 cells were looked at in total, so two by chance is normal; not taken seriously.

**The paper's regression part** ([ff_check.py](ff_check.py), numbers in [out/ff_check.json](out/ff_check.json)): INTANFT built as in section 2.2 of the paper
(each July, split big / small by the NYSE market-cap median and into three INTAN groups 30/40/30, (small high + big high)/2 - (small low + big low)/2, value-weighted within groups),
regressed on FF5 from the Ken French data library. The French data comes from the platform's `ff_factors` table (`quantlab.research.ff`, through 2026-09).
On the first run the table didn't exist yet, so the file downloaded by the old project was read; the conclusion is unchanged with the table.

| | Intercept (alpha, monthly) | HML | RMW | R² |
|---|---|---|---|---|
| Paper, 1993–2022 | **+0.60% (t 15.2)** | -0.65 | -0.63 | 0.81 |
| Us, 2008–2022 | +0.01% (t 0.1) | -0.27 | -0.17 | 0.41 |
| Us, 2023-01 – 2026-09 | -0.05% (t -0.1) | -0.25 | -0.37 | 0.38 |
| Us, equal-weighted within groups, 2008–2022 | +0.08% (t 0.8) | -0.34 | -0.09 | 0.54 |

Adding the momentum factor doesn't change the result. The direction matches the paper (high-INTAN companies look "anti-value, anti-profitability"), but the loadings are half the paper's and the alpha is gone entirely.
The difference may come from: the paper uses all stocks (including many loss-making micro caps; RMW -0.63 looks like their doing), while we use only the top 3000;
the paper's sample includes 1993–2007 (around the dot-com bubble), while our data starts in 2008. So we can't say the paper is wrong,
only that **among tradable stocks after 2008, this alpha doesn't exist**. Also, a factor alpha with t 15 is rare in itself
(common anomalies are between 2 and 4); a number like that should raise suspicion first.

**Relation to existing factors**: rank correlation 0.22 with gross profit / assets, within ±0.1 with all others. It isn't an existing factor under a new name; it just doesn't work.

## Lessons for the process

1. **Look at the authors' own univariate results first.** This paper's selling point is "factor loadings", and the authors' own sorted returns aren't significant. Step 2 (screening by the abstract only)
   can't see this; it shows only in table 3. From now on, "is there a significant long-short return" should be the first gate when screening papers.
2. **"After publication" basically can't be tested**: for papers from the last two years there are only a year or two of data after publication, and for 12-month grades not even one full window.
   What can be tested is "after the paper's sample period" (for this one, from 2023, under 4 years).
3. **SSRN blocks programs** (403); only arXiv gives the full text. For automation, arXiv is effectively the only paper source left.
4. **Fama-French factors are essential**: most papers conclude "there is alpha after the FF factors". This time we first read the file downloaded by the old project;
   afterwards they were properly added to the platform (`ff_factors` table, `alpha()` in `quantlab.research.ff`, 2026-11-20).
5. Each paper needs quite a few changes (8 for this one), and each one can make the result differ from the original. So "failed" has two possible causes: the paper itself doesn't hold up,
   or we didn't reproduce it correctly. Here our result agrees with the paper's own non-significant sort, so we judge it to be the former.

## Rerun

```bash
uv run python research/03_paper_factors/li2025_intan/check_formula.py
QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/build.py /tmp/intan.parquet
QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/evaluate.py /tmp/intan.parquet research/03_paper_factors/li2025_intan/out
QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/ff_check.py /tmp/intan.parquet \
    research/03_paper_factors/li2025_intan/out
```

Data version `2026-11-20T1423Z-f7f050`. Nothing was written to the features table, and nothing was registered in the experiments table (no database configured locally).
