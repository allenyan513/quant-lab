"""证券主表和代码历史：FMP 只认代码，这里把代码对上不变的 sid。

来源：
- company-screener：美国三大交易所在交易的证券（代码、名字、交易所、是不是 ETF / 基金）。**它会漏**：
  2026-11-18 实测没有 GOOGL。所以另有一张补充名单 EXTRA。
- profile：每只证券一次调用，给 CIK、是不是 ADR、上市日期。只对新出现的代码调。
- symbol-change：最近的代码变更。

规则都在纯函数里：classify（这是什么证券）、assign（今天的名单怎么对上已有的 sid）。
"""
import re
from datetime import date

import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient

from . import BENCHMARKS, Context, current_symbols

EXCHANGES = ("NASDAQ", "NYSE", "AMEX")
PROFILE_COLUMNS = ["symbol", "name", "exchange", "cik", "is_adr", "is_etf", "is_fund", "ipo_date", "sector", "industry"]
MAX_NEW = 100                    # 一次更新最多接纳多少只新证券。平时一天只有几只；多出来的留到下一次
# 筛选器漏掉的代码。2026-11-18 拿旧系统当天的股票池（2,683 只）对了一遍：除了封闭式基金（本来就不评级），
# 漏的主要是双重股权公司的另一类股票（筛选器每家公司只留一类），外加两三只原因不明的。
# "一家公司只留成交最多的一类"要两类都在才选得对，网站用户搜的也常是被漏掉的那一类（GOOGL、FOXA）。
# 以后发现新的漏网之鱼就加在这里；以后可以做成自动发现（用 stock-list 找同一家公司的其他代码）。
EXTRA = ["GOOGL", "FOXA", "HEI-A", "LBTYA", "NWSA", "UAA", "ITGR", "INDV", "QNCX"]

_PREFERRED = re.compile(r"-P[A-Z]?$")
_UNIT = re.compile(r"(-UN|-U)$")
_WARRANT = re.compile(r"(-WT|-WS|-W)$")
_RIGHT = re.compile(r"(-RT|-R)$")
_CLASS_SUFFIX = re.compile(r"-([A-Z])$")
_CLASS_NAME = re.compile(r"\bClass ([A-Z])\b")
_ADR_NAME = re.compile(r"American Depositary|\bADS\b|\bADR\b", re.I)
_PREFERRED_NAME = re.compile(r"Preferred (Stock|Shares?)|Depositary Shares?,? each representing|\d% .*(Notes|Debentures)", re.I)
# 纳斯达克 5 个字母代码的第五个字母（见 classify）
_FIFTH_PREFERRED = set("PONM")
_FIFTH_OTHER = set("GHILRTUVWZ")
FIVE_LETTER_COMMON = {"GOOGL"}


def classify(symbol: str, name: str | None, is_etf: bool, is_fund: bool, is_adr: bool) -> tuple[str, bool, str | None]:
    """(security_type, is_adr, share_class)。security_type：common、etf、fund、preferred、other。

    FMP 的筛选器把优先股、权证、单位、权利都和普通股混在一起，而且它们和母公司共用一个 CIK，
    profile 里也没有字段区分，只能从代码和名字认：
    - 代码带 -P、-PA 这类后缀，或者名字里写明 Preferred Stock：优先股。
    - 代码带 -UN、-WT、-RT 后缀：单位、权证、权利。
    - 5 个字母的代码按纳斯达克第五个字母的约定：P、O、N、M 是优先股；G、H、I、L 是债券和票据，
      R 是权利，T 是带权证或权利的组合，U 是单位，V 是待发行（when-issued），W 是权证，Z 是其他（多是权证）：
      都不是普通股。A、B、K 这类是股票类别，F 是外国公司，Q 是破产中，D 是新发行：仍是普通股。
      例外只有 FIVE_LETTER_COMMON 里的（GOOGL 是历史遗留，以 L 结尾的普通股）。
      2026-11-19 核对：退市名单里补进来的 4,516 只中有约 1,370 只按这条不是普通股（多是 SPAC 的单位和权证，
      FMP 给的名字里常常不写 Units / Warrants，原来只看名字认不出来）；在跟踪的里也有 9 只。
    """
    name = name or ""
    adr = bool(is_adr) or bool(_ADR_NAME.search(name))
    share_class = None
    m = _CLASS_SUFFIX.search(symbol) or _CLASS_NAME.search(name)
    if m:
        share_class = m.group(1)
    if is_etf:
        return "etf", False, None
    if is_fund:
        return "fund", False, None
    if _PREFERRED.search(symbol) or (_PREFERRED_NAME.search(name) and not adr):
        return "preferred", adr, None
    if _UNIT.search(symbol) or _WARRANT.search(symbol) or _RIGHT.search(symbol):
        return "other", adr, None
    if re.fullmatch(r"[A-Z]{5}", symbol) and symbol not in FIVE_LETTER_COMMON:
        if symbol[-1] in _FIFTH_PREFERRED:
            return "preferred", adr, None
        if symbol[-1] in _FIFTH_OTHER:
            return "other", adr, None
    return "common", adr, share_class


def pub_symbol(symbol_fmp: str) -> str:
    """对外的写法：FMP 的 BRK-B 写成 BRK.B。这是唯一的规则。"""
    return symbol_fmp.replace("-", ".")


def company_id(cik: str | None, sid: int) -> str:
    """有 CIK 用 CIK（补到 10 位），没有或全零的用 S<sid>。"""
    digits = re.sub(r"\D", "", str(cik)) if cik is not None and not pd.isna(cik) else ""
    return digits.zfill(10) if digits and int(digits) > 0 else f"S{sid}"


def clean_cik(cik) -> str | None:
    digits = re.sub(r"\D", "", str(cik)) if cik is not None and not pd.isna(cik) else ""
    return digits.zfill(10) if digits and int(digits) > 0 else None


def tracked(securities: pd.DataFrame) -> pd.DataFrame:
    """要取价格和财报的证券：普通股（不含 ADR），加上基准 ETF。ADR、优先股、权证等只登记，不取数据。"""
    etf = securities["security_type"].eq("etf")
    common = securities["security_type"].eq("common") & ~securities["is_adr"].astype(bool)
    return securities[common | etf]


# —— 取 ——

def fetch_listing(fmp: FmpClient) -> pd.DataFrame:
    """今天的证券名单：列 symbol、name、exchange、is_etf、is_fund。只要股票（不含 ETF 和基金）。"""
    rows = []
    for exchange in EXCHANGES:
        got = fmp.get("company-screener", exchange=exchange, isEtf="false", isFund="false",
                      isActivelyTrading="true", limit="10000")
        rows += [{"symbol": x["symbol"], "name": x.get("companyName"), "exchange": x.get("exchangeShortName") or exchange,
                  "is_etf": bool(x.get("isEtf")), "is_fund": bool(x.get("isFund"))} for x in got if x.get("symbol")]
    return pd.DataFrame(rows, columns=["symbol", "name", "exchange", "is_etf", "is_fund"]).drop_duplicates("symbol")


def fetch_profiles(fmp: FmpClient, symbols: list[str]) -> pd.DataFrame:
    """每个代码一次 profile。列 symbol、name、exchange、cik、is_adr、is_etf、is_fund、ipo_date、sector、industry。
    取不到的不在结果里。"""
    rows = []
    for params, got in fmp.get_many("profile", [{"symbol": s} for s in symbols]):
        if not got:
            continue
        p = got[0]
        rows.append({"symbol": params["symbol"], "name": p.get("companyName"), "exchange": p.get("exchange"),
                     "cik": clean_cik(p.get("cik")), "is_adr": bool(p.get("isAdr")), "is_etf": bool(p.get("isEtf")),
                     "is_fund": bool(p.get("isFund")), "ipo_date": p.get("ipoDate") or None,
                     "sector": p.get("sector") or None, "industry": p.get("industry") or None})
    return pd.DataFrame(rows, columns=PROFILE_COLUMNS)


def fetch_changes(fmp: FmpClient) -> pd.DataFrame:
    """最近的代码变更：列 date、old、new。"""
    got = fmp.get("symbol-change", limit="500")
    return pd.DataFrame([{"date": x.get("date"), "old": x.get("oldSymbol"), "new": x.get("newSymbol")} for x in got],
                        columns=["date", "old", "new"])


# —— 转 ——

def new_rows(profiles: pd.DataFrame, next_sid: int, day: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """给一批新代码发 sid，返回 (securities 的行, symbols 的行)。按代码排序发号，所以结果是确定的。
    基准 ETF 排在最前面。first_date 和 known_date 用 profile 里的上市日期（顺延到交易日）；没有就填 day。
    取到价格以后，如果第一个有价格的日子更早，由 set_first_dates 往前改。"""
    order = {s: i for i, s in enumerate(BENCHMARKS)}
    p = profiles.assign(_k=[order.get(s, len(order)) for s in profiles["symbol"]]).sort_values(["_k", "symbol"])
    sec, sym = [], []
    for i, r in enumerate(p.itertuples(index=False)):
        sid = next_sid + i
        kind, adr, share_class = classify(r.symbol, r.name, r.is_etf, r.is_fund, r.is_adr)
        since = _listed_since(r.ipo_date, day)
        sec.append({"sid": sid, "company_id": company_id(r.cik, sid), "name": r.name, "exchange": r.exchange,
                    "security_type": kind, "is_adr": adr, "share_class": share_class, "cik": r.cik,
                    "first_date": since, "last_date": None, "known_date": since})
        sym.append({"sid": sid, "start_date": since, "end_date": None, "symbol_fmp": r.symbol,
                    "symbol_pub": pub_symbol(r.symbol), "known_date": since})
    return (pd.DataFrame(sec, columns=["sid", "company_id", "name", "exchange", "security_type", "is_adr",
                                       "share_class", "cik", "first_date", "last_date", "known_date"]),
            pd.DataFrame(sym, columns=["sid", "start_date", "end_date", "symbol_fmp", "symbol_pub", "known_date"]))


def _listed_since(ipo_date, day: date) -> date:
    """上市日期顺延到交易日；没有、读不出来、或者在 day 之后的，用 day。"""
    try:
        d = date.fromisoformat(str(ipo_date)[:10])
    except ValueError:
        return day
    if d >= day or d.year < 1962:
        return day
    return d if cal.is_session(d) else min(cal.next_session(d), day)


def match_renames(unknown: list[str], current: pd.Series, listed: set[str], changes: pd.DataFrame) -> dict[str, int]:
    """名单里出现了没见过的代码：其中哪些其实是已有的证券改了代码？返回 {新代码: sid}。
    条件：symbol-change 里有"旧代码 -> 新代码"，旧代码是某只证券现在在用的代码，而且旧代码已经不在今天的名单里。"""
    out = {}
    if changes.empty:
        return out
    latest = changes.dropna(subset=["old", "new"]).sort_values("date").drop_duplicates("new", keep="last")
    old_of = dict(zip(latest["new"], latest["old"], strict=True))
    for symbol in unknown:
        old = old_of.get(symbol)
        if old is not None and old in current.index and old not in listed:
            out[symbol] = int(current[old])
    return out


def rename_rows(symbols: pd.DataFrame, renames: dict[str, int], day: date, prev_day: date) -> pd.DataFrame:
    """改代码：旧代码那一行的 end_date 填前一个交易日，新加一行从 day 开始。返回要并进 symbols 的行。"""
    rows = []
    for new, sid in renames.items():
        old = symbols[(symbols["sid"] == sid) & symbols["end_date"].isna()]
        for r in old.itertuples(index=False):
            rows.append({**r._asdict(), "end_date": prev_day})
        rows.append({"sid": sid, "start_date": day, "end_date": None, "symbol_fmp": new,
                     "symbol_pub": pub_symbol(new), "known_date": day})
    return pd.DataFrame(rows, columns=["sid", "start_date", "end_date", "symbol_fmp", "symbol_pub", "known_date"])


def infer_renames(profiles: pd.DataFrame, securities: pd.DataFrame, current: pd.Series, listed: set[str]) -> dict[str, int]:
    """symbol-change 里没有，但 CIK 和股票类别都对得上一只"当前代码已经从名单里消失"的证券：当作改代码。
    这是推断，调用方要记一个问题让人确认。返回 {新代码: sid}。"""
    gone = {sid: sym for sym, sid in current.items() if sym not in listed}
    if not gone or profiles.empty:
        return {}
    cand = securities[securities["sid"].isin(list(gone)) & securities["cik"].notna()]
    out = {}
    for r in profiles.itertuples(index=False):
        if r.cik is None:
            continue
        kind, _adr, share_class = classify(r.symbol, r.name, r.is_etf, r.is_fund, r.is_adr)
        hit = cand[(cand["cik"] == r.cik) & (cand["security_type"] == kind)
                   & (cand["share_class"].fillna("") == (share_class or ""))]
        if len(hit) == 1 and int(hit["sid"].iloc[0]) not in out.values():
            out[r.symbol] = int(hit["sid"].iloc[0])
    return out


def set_first_dates(securities: pd.DataFrame, symbols: pd.DataFrame, first_price: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame]:
    """第一个有价格的日子比证券的 first_date 更早时，把 first_date / known_date 和它第一行代码的
    start_date / known_date 往前改到那一天。只往前改，不往后改。
    first_price：sid -> 日期。返回要并进去的 (securities 的行, symbols 的行)；symbols 要整张表替换（主键里有 start_date）。

    为什么：装载历史时，一只证券应该从它有价格的第一天起就"存在"，而不是从我们装载它的那天起。
    否则把时钟拨回过去时，DataPortal 里一只证券都看不到。"""
    first_price = pd.to_datetime(first_price)
    sec = securities[securities["sid"].isin(first_price.index)].copy()
    new_first = sec["sid"].map(first_price)
    changed = new_first < pd.to_datetime(sec["first_date"])
    sec = sec[changed].assign(first_date=new_first[changed], known_date=new_first[changed])
    sym = symbols.copy()
    is_first = sym["start_date"] == sym.groupby("sid")["start_date"].transform("min")
    target = sym["sid"].map(first_price)
    move = is_first & target.notna() & (target < pd.to_datetime(sym["start_date"]))
    sym.loc[move, "start_date"] = target[move]
    sym.loc[move, "known_date"] = target[move]
    return sec, sym


# —— 一次更新里这一步做什么 ——

def run(ctx: Context, prev_day: date) -> set[str]:
    """对上今天的名单：改代码的改代码，新出现的发 sid。已有证券今天不在名单里：不动它。
    返回今天名单里的代码（含补充名单和基准 ETF），退市的判断要用。"""
    securities, symbols = ctx.read("securities"), ctx.read("symbols")
    current = current_symbols(symbols)
    listing = fetch_listing(ctx.fmp)
    wanted = list(dict.fromkeys([*BENCHMARKS, *EXTRA, *listing["symbol"]]))
    listed = set(wanted)
    unknown = [s for s in wanted if s not in current.index]
    if not unknown:
        return listed
    renames = match_renames(unknown, current, listed, fetch_changes(ctx.fmp))
    rest = sorted(s for s in unknown if s not in renames)
    if len(rest) > MAX_NEW:
        # 名单里一下子多出很多没见过的代码：要么数据仓库只装了一部分，要么 FMP 的名单出了问题。
        # 每只新证券都要取几年的历史，全收进来会让这一次更新变成一次装载。只收一部分，其余的下次再说。
        ctx.issue("too_many_new", None, count=len(rest), taken=MAX_NEW)
        ctx.log(f"Securities: {len(rest):,} unseen symbols in the list, taking only {MAX_NEW} this time. To load them all at once use ql data load")
        rest = rest[:MAX_NEW]
    profiles = fetch_profiles(ctx.fmp, rest)
    inferred = infer_renames(profiles, securities, current, listed)
    for symbol, sid in inferred.items():
        ctx.issue("symbol_change_inferred", sid, new=symbol, old=str(current[current == sid].index[0]))
    renames.update(inferred)
    if renames:
        ctx.txn.write("symbols", _replace_rows(symbols, rename_rows(symbols, renames, ctx.day, prev_day)))
        ctx.rows["symbols"] = ctx.rows.get("symbols", 0) + 2 * len(renames)
        ctx.log(f"Securities: {len(renames)} changed symbol")
    fresh = profiles[~profiles["symbol"].isin(list(renames))]
    missing = [s for s in rest if s not in renames and s not in set(profiles["symbol"])]
    ctx.failed += missing
    if len(fresh):
        next_sid = int(securities["sid"].max()) + 1 if len(securities) else 1
        sec, sym = new_rows(fresh, next_sid, ctx.day)
        ctx.write("securities", sec)
        ctx.write("symbols", sym)
        symbol_of = dict(zip(sym["sid"], sym["symbol_fmp"], strict=True))
        ctx.profiles = fresh.assign(sid=fresh["symbol"].map({v: k for k, v in symbol_of.items()}))
        for r in sec.itertuples(index=False):
            ctx.issue("new_security", int(r.sid), symbol=symbol_of[r.sid], name=r.name, security_type=r.security_type)
        ctx.log(f"Securities: {len(sec)} added")
    return listed


def _replace_rows(symbols: pd.DataFrame, changed: pd.DataFrame) -> pd.DataFrame:
    """symbols 的主键是 (sid, start_date)。改 end_date 是改已有的行，按主键覆盖即可。"""
    both = pd.concat([symbols, changed], ignore_index=True)
    both["start_date"] = pd.to_datetime(both["start_date"])
    return both.drop_duplicates(["sid", "start_date"], keep="last")
