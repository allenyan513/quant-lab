# Li (2025)：无形投资强度 INTAN

**结论：失败。**把论文的规则拿来交易不赚钱：论文样本期内不赚，样本期以后不赚，换口径也不赚。拿去做长期评级也过不了线。
论文自己的单变量分组本来就不显著（t = −0.32），我们只是在 FMP 的数据上复现了这一点。
论文最强的数字是 INTAN 因子扣掉 Fama-French 五因子后每月还有 0.6% 的 alpha（t 15）。我们照样搭了这个因子，
用旧项目下载的 Ken French 数据回归：**alpha 是 0**（+0.01% / 月，t 0.1），论文样本期内外都是。

（2026-11-20，第一次照"论文 → YAML → 代码 → 回测"的流程试一篇。）

## 论文说了什么

- 文章：Lin Li，*The role of intangible investment in predicting stock returns: Six decades of evidence*，
  Financial Management 2025，arXiv 2505.16336（2025-05-22 公开）。样本：美国全部股票，1963–2022。
- 因子：INTAN =（研发 + SG&A 里"投资"的部分）÷ 平均总资产。
  "投资"的部分 = 实际的 SG&A − 按行业回归出的"正常经营该有的 SG&A"。
- 说法：1993 年以后，无形投资多的公司收益更高，INTAN 压过了市净率和盈利能力。
- 完整的公式、规则、作者报的结果、我们的改动：[paper.yaml](paper.yaml)。

## 做了什么

| 步骤 | 文件 | 结果 |
|---|---|---|
| 抄公式 | [paper.yaml](paper.yaml) | 写清楚原文和我们的 8 处改动（季度 TTM、FMP 行业代替 SIC、1% 截尾…） |
| 写代码 | [intan.py](intan.py) | 正式实现（向量化）和笨办法（逐家公司循环 + 正规方程），两套不共用计算 |
| 对答案 | [check_formula.py](check_formula.py) | 随机数据 200 组、17,127 个值，最大差 5e-15；手算的例子对上 |
| 算因子 | [build.py](build.py) | 2008-01 到 2026-11，227 个评级日，32 秒；股票池覆盖 86–97% |
| 回测和压力测试 | [evaluate.py](evaluate.py) | 数字在 [out/results.json](out/results.json)，图在下面 |

核心的算法（`intan.py`）：

```python
d["sga_ta"] = sga_ttm / avg_ta;  d["rev_ta"] = rev_ttm / avg_ta;  d["rd_ta"] = rd_ttm / avg_ta   # 三个比率，1%/99% 截尾
d["dec"]  = rev_ttm < rev_ttm_去年          # 收入下降
d["loss"] = ni_ttm < 0                      # 亏损
# 每个行业（不足 15 家退到 sector）：sga_ta ~ 1 + rev_ta + dec + loss，取残差
intan = rd_ta + 残差
```

## 结果

![INTAN](out/intan.png)

**论文的规则**（每月按 INTAN 五分组，等权，高组 − 低组，扣单边 10bp 的手续费加滑点）：

| | 2008–2022（和论文重叠） | 2023 起（论文样本外） | 2025-06 起（公开后） |
|---|---|---|---|
| 不扣成本 | −0.05% / 月（t −0.3） | −0.05%（t −0.2） | −0.34%（t −0.7，只有 17 个月） |
| 扣成本 | −0.09%（t −0.5） | −0.10%（t −0.3） | −0.39%（t −0.8） |

五组的平均月收益从低到高是 1.11、1.06、1.01、1.01、1.05（%，2008–2022）：没有单调性。
图上看，它像一个"成长股 / 科技股"的赌注：2020 年涨、2021–2022 年跌回去。

**平台的尺子**（12 个月、S/A/B/C/D 五档，看 S 档跑赢 SPY 的比例比股票池高多少）：主指标 −0.35 个百分点（t −0.2），
S − D −0.89（t −0.5）。**没过线**。两个简化公式也没过（不做回归 −0.59，只用研发 −1.04）。

**压力测试**：14 种变体里，没有一种在 2008–2022 年的 t 超过 2（见 [out/results.json](out/results.json) 的 `stress`）：

- 手续费翻倍、四倍：更差（每月换手 0.42，成本不大，问题不在成本）。
- 市值加权、只看大盘、只看小盘、三分组、十分组、按年调仓（论文的做法）：都在 0 附近。
- 去掉科技和医疗 / 只看科技和医疗：都不显著。
- 只有两个格子 |t| > 2：公开后 17 个月里，"去掉科技和医疗"（−1.19%，t −3.4）和"只用 SG&A 投资部分"（−1.77%，t −2.7），
  方向都是**反的**。一共看了约 60 个格子，碰巧出两个是正常的，不当真。

**论文的回归部分**（[ff_check.py](ff_check.py)，数字在 [out/ff_check.json](out/ff_check.json)）：照论文 2.2 节搭 INTANFT
（每年 7 月按 NYSE 市值中位数分大小、按 INTAN 分 30/40/30 三组，(小高 + 大高)/2 − (小低 + 大低)/2，组内市值加权），
对 Ken French 数据库的 FF5 回归。French 的数据用的是旧项目下载的那份（`legends/quant-lab/data/reference/french_monthly.parquet`，到 2026-08）。

| | 截距（alpha，每月） | HML | RMW | R² |
|---|---|---|---|---|
| 论文，1993–2022 | **+0.60%（t 15.2）** | −0.65 | −0.63 | 0.81 |
| 我们，2008–2022 | +0.01%（t 0.1） | −0.27 | −0.17 | 0.41 |
| 我们，2023-01 – 2026-08 | +0.00%（t 0.0） | −0.26 | −0.39 | 0.39 |
| 我们，组内等权，2008–2022 | +0.08%（t 0.8） | −0.34 | −0.09 | 0.54 |

加上动量因子结果不变。方向和论文一致（INTAN 高的公司像"反价值、反盈利"），但载荷只有论文的一半，alpha 完全没有。
差别可能来自：论文用全部股票（含大量亏损的微型股，RMW −0.63 很像是它们带出来的），我们只用前 3000；
论文的样本包括 1993–2007（互联网泡沫前后），我们的数据从 2008 年开始。所以不能说论文算错了，
只能说**在能交易的股票、2008 年以后，这个 alpha 不存在**。另外，一个因子的 alpha 做到 t 15 本身就很少见
（常见的异象在 2–4 之间），看到这种数字应该先怀疑。

**和已有因子的关系**：和毛利 / 资产的秩相关 0.22，和其他因子都在 ±0.1 以内。它本身不是已有因子换了个名字，只是没用。

## 这次流程的教训

1. **先看作者自己的单变量结果**。这篇论文的卖点是"因子载荷"，作者自己的分组收益就不显著。第 2 步（只看摘要筛选）
   看不出这一点，读到表 3 才知道。以后筛论文时，"有没有显著的多空收益"应该当第一道门槛。
2. **"论文公开以后"基本测不了**：近两年的论文，公开后只有一两年的数据；12 个月的评级更是一个完整的窗口都没有。
   能测的是"论文样本期以后"（这篇是 2023 年起，4 年不到）。
3. **SSRN 不让程序抓**（403），只有 arXiv 拿得到全文。自动化的话，论文来源实际上只剩 arXiv。
4. **Fama-French 因子是必需的**：大多数论文的结论是"扣掉 FF 因子后还有 alpha"。平台只用 FMP，没有这份数据，
   这次是读旧项目下载的文件。要长期做论文复现，得正式接进来（Ken French 的网站免费、按月更新），这要按契约变更走。
5. 每篇论文要改的地方不少（这篇 8 处），每一处都可能让结果和原文不一样。所以"失败"有两种可能：论文本身不行，
   或者我们没复现对。这篇我们的结果和论文自己的不显著一致，所以判断是前者。

## 重跑

```bash
uv run python research/03_paper_factors/li2025_intan/check_formula.py
QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/build.py /tmp/intan.parquet
QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/evaluate.py /tmp/intan.parquet research/03_paper_factors/li2025_intan/out
QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/ff_check.py /tmp/intan.parquet \
    ~/Github/quant-lab/legends/quant-lab/data/reference/french_monthly.parquet research/03_paper_factors/li2025_intan/out
```

数据版本 `2026-11-20T1423Z-f7f050`。没写 features 表，也没在 experiments 表登记（本机没配数据库）。
