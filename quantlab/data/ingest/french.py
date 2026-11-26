"""Fama-French 因子（ff_factors 表）：Ken French 数据库的五因子（2×3）、动量和无风险利率，月度和日度。

这是平台里唯一不来自 FMP 的数据（Allen 2026-11-20 确认）。只给研究和评估用：
表是 visible=False，DataPortal 读不到，因子和模型用不了。原因：French 晚 3–4 周发布、每年会改写历史。

来源：4 个 zip（五因子和动量，各有月度和日度），每个里面一个 CSV。CSV 的样子：
    几行说明
    ,Mkt-RF,SMB,HML,RMW,CMA,RF          ← 表头，以逗号开头
    196307,   -0.39,   -0.48, …          ← 月度：6 位日期（年月）；日度：8 位（年月日）。单位是百分比
    （空行）
     Annual Factors: January-December   ← 月度文件后面还有一段年度数据，日期是 4 位，不要
解析规则：表头是最近一个以逗号开头的行；只要日期是 6 位或 8 位的行。-99.99 和 -999 是缺失。

版本（和 statements 一样）：同一个 (freq, date) 第一次入库是版本 1；以后 French 改写了这一行（任何一个数不同），
加一行版本 n+1，known_date 是发现变化那天。旧版本永不删改。

更新：每日更新在每周第一个交易日调 ingest（表还没有时也调，这就是首次回填）；`ql data french` 随时手动跑一次。
下载、解析、和表里的最新版本比；没有变化就什么都不写，有变化才写新版本，并把原始 CSV 留档到 raw/french/。
"""
import io
import re
import urllib.request
import zipfile
from collections.abc import Callable
from datetime import date

import numpy as np
import pandas as pd

from quantlab.contracts.schemas import TABLES

from . import Context

BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FILES = {                                                  # (freq, 哪一组) -> 文件名
    ("M", "ff5"): "F-F_Research_Data_5_Factors_2x3_CSV.zip",
    ("M", "mom"): "F-F_Momentum_Factor_CSV.zip",
    ("D", "ff5"): "F-F_Research_Data_5_Factors_2x3_daily_CSV.zip",
    ("D", "mom"): "F-F_Momentum_Factor_daily_CSV.zip",
}
NAMES = {"Mkt-RF": "mkt_rf", "SMB": "smb", "HML": "hml", "RMW": "rmw", "CMA": "cma", "RF": "rf", "Mom": "mom"}
VALUES = ["mkt_rf", "smb", "hml", "rmw", "cma", "mom", "rf"]
COLUMNS = list(TABLES["ff_factors"].columns)
START = pd.Timestamp("1963-07-01")                         # 五因子从这里开始；动量更早的部分不要
MISSING = (-99.99, -999.0)
REVISED_SHARE = 0.05                                       # 一次改写超过 5% 的已有行：记一个问题，人来看
TIMEOUT = 60
DATE_ROW = re.compile(r"^\s*(\d{8}|\d{6})\s*,")

Fetcher = Callable[[str], bytes]                           # 文件名 -> zip 的内容。测试时换成假的


def download(name: str) -> bytes:
    """从 Ken French 的网站下载一个 zip。"""
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "quantlab"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def fetch(get: Fetcher = download) -> dict[str, str]:
    """4 个文件的 CSV 文本：文件名 -> 文本。有副作用（下载）。"""
    out = {}
    for name in FILES.values():
        with zipfile.ZipFile(io.BytesIO(get(name))) as z:
            out[name] = z.read(z.namelist()[0]).decode("latin-1")
    return out


def parse(text: str) -> pd.DataFrame:
    """一个 CSV 的文本 -> 行索引是日期（月度是那个月的最后一天）、列是我们的列名、单位是小数的表。纯函数。"""
    header, rows = None, []
    for line in text.splitlines():
        if line.startswith(","):
            header = [NAMES.get(h.strip(), h.strip()) for h in line.split(",")[1:]]
            continue
        m = DATE_ROW.match(line)
        if m is None or header is None:
            continue
        cells = [c.strip() for c in line.split(",")]
        if len(cells) - 1 != len(header):
            raise ValueError(f"French CSV row does not match the header: {line.strip()!r}")
        rows.append([cells[0], *[float(c) for c in cells[1:]]])
    if not rows:
        raise ValueError("French CSV has no data rows")
    d = pd.DataFrame(rows, columns=["raw", *header])
    monthly = d["raw"].str.len() == 6
    when = pd.to_datetime(d["raw"], format="%Y%m%d", errors="coerce")
    when[monthly] = pd.to_datetime(d.loc[monthly, "raw"], format="%Y%m") + pd.offsets.MonthEnd(0)
    values = d[header].mask(d[header].isin(MISSING)) / 100
    return values.set_index(pd.DatetimeIndex(when, name="date")).sort_index()


def factor_rows(texts: dict[str, str]) -> pd.DataFrame:
    """4 个 CSV -> ff_factors 的行（不含 version、known_date）。五因子和动量按日期合成一行，从 1963-07 起。纯函数。"""
    out = []
    for freq in ("M", "D"):
        ff5 = parse(texts[FILES[(freq, "ff5")]])
        mom = parse(texts[FILES[(freq, "mom")]])[["mom"]]
        x = ff5.join(mom, how="left")
        x = x[x.index >= START].reset_index()
        x.insert(0, "freq", freq)
        out.append(x)
    return pd.concat(out, ignore_index=True)[["freq", "date", *VALUES]]


def new_versions(existing: pd.DataFrame, fresh: pd.DataFrame, day: date) -> tuple[pd.DataFrame, int]:
    """和表里每个 (freq, date) 的最新版本比，返回 (要写的行, 其中改写已有行的个数)。纯函数。
    新出现的日期是版本 1；数值有任何不同（空值和空值算相同）的是版本 n+1。known_date 都是 day。"""
    known = pd.Timestamp(day)
    if existing.empty:
        return fresh.assign(version=1, known_date=known)[COLUMNS], 0
    latest = (existing.sort_values("version").drop_duplicates(["freq", "date"], keep="last")
              .assign(date=lambda t: pd.to_datetime(t["date"])))
    m = fresh.merge(latest, on=["freq", "date"], how="left", suffixes=("", "_old"), indicator=True)
    new = m["_merge"] == "left_only"
    a, b = m[VALUES].to_numpy(float), m[[f"{c}_old" for c in VALUES]].to_numpy(float)
    same = (np.isclose(a, b, rtol=0, atol=1e-12) | (np.isnan(a) & np.isnan(b))).all(axis=1)
    changed = ~new & ~same
    m["version"] = np.where(new, 1, m["version"].fillna(0).astype(int) + 1)
    out = m[new | changed].assign(known_date=known)
    out["version"] = out["version"].astype("int32")
    return out[COLUMNS].reset_index(drop=True), int(changed.sum())


def ingest(ctx: Context, get: Fetcher = download) -> None:
    """下载、比对、写新版本。没有变化就什么都不写（也不留档）。改写的行超过已有的 5%：记问题 ff_revised。"""
    texts = fetch(get)
    fresh = factor_rows(texts)
    preview = ctx.txn.preview()
    existing = preview.read("ff_factors") if preview.has("ff_factors") else pd.DataFrame(columns=COLUMNS)
    rows, changed = new_versions(existing, fresh, ctx.day)
    if rows.empty:
        ctx.log(f"Fama-French: no change (monthly to {_last(fresh, 'M')}, daily to {_last(fresh, 'D')})")
        return
    ctx.txn.raw("ken-french", [{"file": f, "text": t} for f, t in texts.items()], source="french")
    ctx.write("ff_factors", rows)
    old = existing.drop_duplicates(["freq", "date"]).shape[0]
    if old and changed / old > REVISED_SHARE:
        ctx.issue("ff_revised", None, rows=changed, share=round(changed / old, 3))
    ctx.log(f"Fama-French: wrote {len(rows):,} rows ({changed:,} rewritten); monthly to {_last(fresh, 'M')}, "
            f"daily to {_last(fresh, 'D')}")


def due(day: date, prev_session: date, has_table: bool) -> bool:
    """每日更新这天要不要取：表还没有，或者 day 是这一周的第一个交易日。"""
    return not has_table or prev_session.isocalendar()[:2] != day.isocalendar()[:2]


def _last(fresh: pd.DataFrame, freq: str) -> str:
    d = fresh.loc[fresh["freq"] == freq, "date"]
    return str(d.max().date()) if len(d) else "—"
