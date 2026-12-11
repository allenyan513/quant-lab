"""Securities master and code history: FMP only knows codes; this maps codes to the stable sid.

Sources:
- company-screener: securities trading on the three US exchanges (code, name, exchange, whether ETF / fund). **It misses
  some**:
  GOOGL was missing in a 2026-11-18 test. So there is a supplementary list, EXTRA.
- profile: one call per security, giving CIK, whether it is an ADR, and listing date. Called for newly seen codes, and the daily update refreshes 1/20 of securities in rotation (sectors).
- symbol-change: recent code changes.

The rules are all in pure functions: classify (what kind of security this is), assign (how today's list maps to existing
sids).
"""
import re
from datetime import date

import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient

from . import BENCHMARKS, ETFS, Context, current_symbols

EXCHANGES = ("NASDAQ", "NYSE", "AMEX")
PROFILE_COLUMNS = ["symbol", "name", "exchange", "cik", "is_adr", "is_etf", "is_fund", "ipo_date", "sector", "industry"]
# at most this many new securities accepted in one update. Normally only a few a day; the excess waits for the next one
MAX_NEW = 100
# Codes the screener misses. On 2026-11-18 we compared against the old system's stock universe that day (2,683 stocks):
# apart from closed-end funds (never rated anyway),
# the misses are mainly the other share class of dual-class companies (the screener keeps only one class per company),
# plus two or three of unknown cause.
# "Keep only the most traded class per company" works only when both classes are present, and website users often search
# for exactly the missed class (GOOGL, FOXA).
# Add newly found escapees here; later this could become automatic discovery (use stock-list to find a company's other
# codes).
EXTRA = ["GOOGL", "FOXA", "HEI-A", "LBTYA", "NWSA", "UAA", "ITGR", "INDV", "QNCX"]

_PREFERRED = re.compile(r"-P[A-Z]?$")
_UNIT = re.compile(r"(-UN|-U)$")
_WARRANT = re.compile(r"(-WT|-WS|-W)$")
_RIGHT = re.compile(r"(-RT|-R)$")
_CLASS_SUFFIX = re.compile(r"-([A-Z])$")
_CLASS_NAME = re.compile(r"\bClass ([A-Z])\b")
_ADR_NAME = re.compile(r"American Depositary|\bADS\b|\bADR\b", re.I)
_PREFERRED_NAME = re.compile(r"Preferred (Stock|Shares?)|Depositary Shares?,? each representing|\d% .*(Notes|Debentures)", re.I)
# Fifth letter of 5-letter Nasdaq codes (see classify)
_FIFTH_PREFERRED = set("PONM")
_FIFTH_OTHER = set("GHILRTUVWZ")
FIVE_LETTER_COMMON = {"GOOGL"}


def classify(symbol: str, name: str | None, is_etf: bool, is_fund: bool, is_adr: bool) -> tuple[str, bool, str | None]:
    """(security_type, is_adr, share_class). security_type: common, etf, fund, preferred, other.

    The FMP screener mixes preferred stock, warrants, units and rights in with common stock, and they share a CIK with
    the parent company,
    and the profile has no field to tell them apart, so we can only tell from the code and the name:
    - A code with a suffix like -P, -PA, or a name that says Preferred Stock: preferred stock.
    - A code with a -UN, -WT, -RT suffix: units, warrants, rights.
    - 5-letter codes follow the Nasdaq fifth-letter convention: P, O, N, M are preferred; G, H, I, L are bonds and
      notes,
      R is rights, T is a package with warrants or rights, U is units, V is when-issued, W is warrants, Z is other
      (mostly warrants):
      none of these are common stock. A, B, K are share classes, F is a foreign company, Q is bankrupt, D is newly
      issued: still common stock.
      The only exceptions are those in FIVE_LETTER_COMMON (GOOGL is a legacy case, a common stock ending in L).
      Checked on 2026-11-19: of the 4,516 added from the delisted list, about 1,370 are not common stock by this rule
      (mostly SPAC units and warrants,
      whose names from FMP often do not say Units / Warrants, so going by name alone missed them); 9 among the tracked
      ones too.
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
    """External spelling: FMP's BRK-B is written BRK.B. This is the only rule."""
    return symbol_fmp.replace("-", ".")


def company_id(cik: str | None, sid: int) -> str:
    """Use the CIK if there is one (padded to 10 digits); if there is none or it is all zeros, use S<sid>."""
    digits = re.sub(r"\D", "", str(cik)) if cik is not None and not pd.isna(cik) else ""
    return digits.zfill(10) if digits and int(digits) > 0 else f"S{sid}"


def clean_cik(cik) -> str | None:
    digits = re.sub(r"\D", "", str(cik)) if cik is not None and not pd.isna(cik) else ""
    return digits.zfill(10) if digits and int(digits) > 0 else None


def tracked(securities: pd.DataFrame) -> pd.DataFrame:
    """Securities to fetch prices and statements for: common stock (excluding ADRs), plus ETFs (BENCHMARKS and ETFS).
    ADRs, preferred, warrants etc. are only registered, no data fetched."""
    etf = securities["security_type"].eq("etf")
    common = securities["security_type"].eq("common") & ~securities["is_adr"].astype(bool)
    return securities[common | etf]


# -- Fetch --

def fetch_listing(fmp: FmpClient) -> pd.DataFrame:
    """Today's securities list: columns symbol, name, exchange, is_etf, is_fund. Stocks only (no ETFs or funds)."""
    rows = []
    for exchange in EXCHANGES:
        got = fmp.get("company-screener", exchange=exchange, isEtf="false", isFund="false",
                      isActivelyTrading="true", limit="10000")
        rows += [{"symbol": x["symbol"], "name": x.get("companyName"), "exchange": x.get("exchangeShortName") or exchange,
                  "is_etf": bool(x.get("isEtf")), "is_fund": bool(x.get("isFund"))} for x in got if x.get("symbol")]
    return pd.DataFrame(rows, columns=["symbol", "name", "exchange", "is_etf", "is_fund"]).drop_duplicates("symbol")


def fetch_profiles(fmp: FmpClient, symbols: list[str]) -> pd.DataFrame:
    """One profile per code. Columns symbol, name, exchange, cik, is_adr, is_etf, is_fund, ipo_date, sector, industry.
    Those that could not be fetched are not in the result."""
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
    """Recent code changes: columns date, old, new."""
    got = fmp.get("symbol-change", limit="500")
    return pd.DataFrame([{"date": x.get("date"), "old": x.get("oldSymbol"), "new": x.get("newSymbol")} for x in got],
                        columns=["date", "old", "new"])


# -- Transform --

def new_rows(profiles: pd.DataFrame, next_sid: int, day: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Issue sids to a batch of new codes, returning (securities rows, symbols rows). Sids are issued in code order, so
    the result is deterministic.
    Benchmark ETFs come first. first_date and known_date use the listing date from the profile (rolled to a trading
    day); if there is none they use day.
    After prices are fetched, if the first day with a price is earlier, set_first_dates moves them back."""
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
    """Listing date rolled to a trading day; if missing, unreadable, or after day, use day."""
    try:
        d = date.fromisoformat(str(ipo_date)[:10])
    except ValueError:
        return day
    if d >= day or d.year < 1962:
        return day
    return d if cal.is_session(d) else min(cal.next_session(d), day)


def match_renames(unknown: list[str], current: pd.Series, listed: set[str], changes: pd.DataFrame) -> dict[str, int]:
    """A never-seen code appeared in the list: which of them are actually existing securities that changed code? Returns
    {new code: sid}.
    Condition: symbol-change has "old code -> new code", the old code is one a security currently uses, and the old code
    is no longer in today's list."""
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
    """Code change: the old code's row gets end_date set to the previous trading day, and a new row starts on day.
    Returns the rows to merge into symbols."""
    rows = []
    for new, sid in renames.items():
        old = symbols[(symbols["sid"] == sid) & symbols["end_date"].isna()]
        for r in old.itertuples(index=False):
            rows.append({**r._asdict(), "end_date": prev_day})
        rows.append({"sid": sid, "start_date": day, "end_date": None, "symbol_fmp": new,
                     "symbol_pub": pub_symbol(new), "known_date": day})
    return pd.DataFrame(rows, columns=["sid", "start_date", "end_date", "symbol_fmp", "symbol_pub", "known_date"])


def infer_renames(profiles: pd.DataFrame, securities: pd.DataFrame, current: pd.Series, listed: set[str]) -> dict[str, int]:
    """Not in symbol-change, but CIK and share class both match a security whose "current code has disappeared from the
    list": treat it as a code change.
    This is an inference, so the caller must record an issue for a human to confirm. Returns {new code: sid}."""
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
    """When the first day with a price is earlier than a security's first_date, move first_date / known_date and the
    start_date / known_date of its first code row back to that day. Only moves earlier, never later.
    first_price: sid -> date. Returns (securities rows, symbols rows) to merge in; symbols must replace the whole table
    (start_date is in the primary key).

    Why: when loading history, a security should "exist" from the first day it has a price, not from the day we loaded
    it.
    Otherwise, with the clock set back in time, DataPortal would not see a single security."""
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


# -- What this step does in one update --

def run(ctx: Context, prev_day: date) -> set[str]:
    """Match today's list: changed codes get updated, newly seen ones get sids. Existing securities not in today's list:
    left alone.
    Returns the codes in today's list (including the supplementary list and the ETFs), needed for the delisting
    decision."""
    securities, symbols = ctx.read("securities"), ctx.read("symbols")
    current = current_symbols(symbols)
    listing = fetch_listing(ctx.fmp)
    wanted = list(dict.fromkeys([*BENCHMARKS, *ETFS, *EXTRA, *listing["symbol"]]))
    listed = set(wanted)
    unknown = [s for s in wanted if s not in current.index]
    if not unknown:
        return listed
    renames = match_renames(unknown, current, listed, fetch_changes(ctx.fmp))
    rest = sorted(s for s in unknown if s not in renames)
    if len(rest) > MAX_NEW:
        # Many never-seen codes appeared in the list at once: either the store holds only part of the securities, or
        # FMP's list has a problem.
        # Every new security needs several years of history, so taking all of them would turn this update into a load.
        # Take only some, the rest next time.
        ctx.issue("too_many_new", None, count=len(rest), taken=MAX_NEW)
        ctx.log(f"Securities: {len(rest):,} unseen symbols in the list, taking only {MAX_NEW} this time; the next updates take the rest")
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
    """The primary key of symbols is (sid, start_date). Changing end_date changes an existing row, so overwriting by
    primary key is enough."""
    both = pd.concat([symbols, changed], ignore_index=True)
    both["start_date"] = pd.to_datetime(both["start_date"])
    return both.drop_duplicates(["sid", "start_date"], keep="last")
