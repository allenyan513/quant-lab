"""Engine test tools for the account (tests/engine/test_short_selling.py, test_margin_call.py): a strategy written from a list
of orders, and `reconcile`, which rebuilds the account day by day from what a run wrote (trades.csv) and the data (raw closes,
splits, dividends), with the cash rules written out independently of the broker:

    at the open      splits (shares x ratio), dividends with ex-date that day (shares x amount: shorts pay), then the fills
    at the close     interest on the previous close's cash at the 1-month Treasury yield known then (BM, the latest
                     treasury_daily row dated on or before it): negative cash in a margin account pays BM + 1.5%, positive
                     cash earns max(BM - 0.5%, 0); then the borrow fee on the previous close's shorts: sum of
                     |shares| x close x rate; both x calendar days since / 360

    profit by side   each side's value change plus the cash it brought in that day: a fill that takes a holding across zero
                     counts its closing shares on the old side and the rest on the new one (fee by shares), dividends go to the
                     side that held, the borrow fee to the short side; interest on cash is the third part

It must agree with equity.csv to the cent on every day: cash, holdings (shares x close) and equity = cash + holdings; and the
long and short columns (sum of positive / negative shares x close) and long_pnl, short_pnl, interest_pnl (which add up to
equity - starting cash), which a run has exactly when it held a short. A rule the
broker breaks in a case no test names still shows up as a day that does not add up. Works on the real store too.
"""
import bisect
import csv
import math
from collections import defaultdict
from datetime import date

import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.engine.brokerage import (
    CREDIT_SPREAD,
    DEBIT_SPREAD,
    INTEREST_DAYS,
    MARGIN_INTEREST_RATE,
    SHORT_BORROW_RATE,
)

CASH = 100_000.0
NO_COST = "        self.set_security_initializer(lambda s: (s.set_fee_model(ConstantFeeModel(0)), s.set_slippage_model(NullSlippageModel())))\n"
MARGIN = "        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)\n"


def rows(out, name):
    with open(out.run_dir / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def close(store, sid, day) -> float:
    px = DataPortal(store).prices([sid], ("close",), first=day, last=day, adjust="raw")
    return float(px["close"].iloc[0])


def ticker(store, sid) -> str:
    return str(DataPortal(store).securities().loc[sid, "symbol_pub"])


def strategy(store, orders: list[tuple[date, int, float]], *, rates: dict[int, float] | None = None, costs=False,
             margin=True, kind="market_order", leverage: dict[int, float] | None = None,
             maintenance: dict[int, float] | None = None, init: str = "", extra: str = "") -> str:
    """A strategy that places `orders` (day, sid, shares; or weight with kind="set_holdings") at 09:00 on those days.
    rates / leverage / maintenance: per stock set_borrow_rate / set_leverage / set_maintenance_margin; init: more lines for
    initialize (8 spaces in); extra: more methods."""
    sids = sorted({sid for _, sid, _ in orders} | set(rates or {}) | set(leverage or {}) | set(maintenance or {}))
    lines = ["\nclass T(Algorithm):\n    def initialize(self):\n        self.set_cash(100_000)\n",
             "" if costs else NO_COST, MARGIN if margin else "", "        self.s = {}\n"]
    for sid in sids:
        lines.append(f'        sec = self.add_equity("{ticker(store, sid)}")\n        self.s[{sid}] = sec.symbol\n')
        for setter, values in (("set_borrow_rate", rates), ("set_leverage", leverage), ("set_maintenance_margin", maintenance)):
            if values and sid in values:
                lines.append(f"        sec.{setter}({values[sid]!r})\n")
    lines.append(init)
    by_day = defaultdict(list)
    for day, sid, q in orders:
        by_day[day].append((sid, q))
    for i, day in enumerate(sorted(by_day)):
        lines.append(f"        self.schedule.on(self.date_rules.on({day.year}, {day.month}, {day.day}), self.time_rules.at(9, 0), self.go{i})\n")
    for i, (_, todo) in enumerate(sorted(by_day.items())):
        lines.append(f"    def go{i}(self):\n")
        lines += [f"        self.{kind}(self.s[{sid}], {q!r})\n" for sid, q in todo]
    return "".join(lines) + extra


def benchmark(store):
    """d -> the 1-month Treasury yield of the latest treasury_daily row dated on or before d (None before the first, or with
    no table): what the account's interest follows. Read straight from the table, not through the broker's reader."""
    t = DataPortal(store).table("treasury_daily", ["date", "month1"], order="date") if store.has("treasury_daily") else None
    days = [] if t is None else [pd.Timestamp(x).date() for x in t["date"]]
    values = [] if t is None else t["month1"].tolist()

    def at(d: date) -> float | None:
        i = bisect.bisect_right(days, d)
        return float(values[i - 1]) if i else None
    return at


def reconcile(store, out, rates: dict[int, float] | None = None, start_cash: float = CASH, margin: bool = True) -> dict:
    """Rebuild the account from trades.csv and the fake data, check every day of equity.csv against it, and return the totals:
    {"borrow": fees, "interest": interest paid, "earned": interest earned, "pnl": {"long", "short": each side's profit},
     "shares": {sid: shares at the end},
     "nightly": [(day, borrow fee charged that close)], "closes": [(day, equity, {sid: (shares, close)})] for every day}.
    margin=False: a cash account, whose negative cash (none by trading) pays nothing."""
    rates = rates or {}
    eq, trades = rows(out, "equity.csv"), rows(out, "trades.csv")
    days = [date.fromisoformat(r["day"]) for r in eq]
    sids = sorted({int(t["sid"]) for t in trades})
    fills = defaultdict(list)
    for t in trades:
        fills[date.fromisoformat(t["day"])].append((int(t["sid"]), float(t["quantity"]), float(t["price"]), float(t["fee"])))
    p = DataPortal(store)
    closes, splits, divs = {}, defaultdict(list), defaultdict(list)
    if sids:
        px = p.prices(sids, ("close",), first=days[0], last=days[-1], adjust="raw")["close"]
        closes = {(int(s), pd.Timestamp(d).date()): float(v) for (s, d), v in px.items() if math.isfinite(v)}
        inn = ",".join(map(str, sids))
        for r in p.table("splits", ["sid", "date", "ratio"], f"sid in ({inn}) and date between ? and ?", [days[0], days[-1]]).itertuples():
            splits[pd.Timestamp(r.date).date()].append((int(r.sid), float(r.ratio)))
        for r in p.table("dividends", ["sid", "ex_date", "amount"], f"sid in ({inn}) and ex_date between ? and ?", [days[0], days[-1]]).itertuples():
            divs[pd.Timestamp(r.ex_date).date()].append((int(r.sid), float(r.amount)))
    shares, last, bm = defaultdict(float), {}, benchmark(store)
    side = lambda x: "long" if x > 0 else "short"                       # noqa: E731
    pnl, flow, value = {"long": 0.0, "short": 0.0}, {"long": 0.0, "short": 0.0}, {"long": 0.0, "short": 0.0}
    cash, prev, per_year, borrow, interest, earned, nightly, daily, shorted = start_cash, None, 0.0, 0.0, 0.0, 0.0, [], [], False
    for row, d in zip(eq, days, strict=True):
        for sid, ratio in splits[d]:                                   # the open: corporate actions first
            new = shares[sid] * ratio
            assert new == math.trunc(new), "these cases never leave a fraction of a share"
            shares[sid] = new
        for sid, amount in divs[d]:
            cash += shares[sid] * amount
            if shares[sid]:
                flow[side(shares[sid])] += shares[sid] * amount
        for sid, q, price, fee in fills[d]:                            # then the fills
            cash -= q * price + fee
            before = shares[sid]
            closing = math.copysign(min(abs(q), abs(before)), q) if before * q < 0 else 0.0
            for part, who in ((closing, side(before)), (q - closing, side(q))):
                if part:
                    flow[who] -= part * price + fee * abs(part) / abs(q)
            shares[sid] += q
        nights = (d - prev[0]).days if prev else 0                     # the close
        rate = bm(prev[0]) if prev else None
        if prev and prev[1] < 0 and margin:
            paid = -prev[1] * (MARGIN_INTEREST_RATE if rate is None else rate + DEBIT_SPREAD) * nights / INTEREST_DAYS
            cash, interest = cash - paid, interest + paid
        elif prev and prev[1] > 0 and rate is not None:
            got = prev[1] * max(rate - CREDIT_SPREAD, 0.0) * nights / INTEREST_DAYS
            cash, earned = cash + got, earned + got
        paid = per_year * nights / INTEREST_DAYS
        cash, borrow = cash - paid, borrow + paid
        flow["short"] -= paid
        nightly.append((d, paid))
        for sid in shares:
            if (sid, d) in closes:
                last[sid] = closes[(sid, d)]
        holdings = sum(q * last[sid] for sid, q in shares.items() if q)
        per_year = sum(-q * last[sid] * rates.get(sid, SHORT_BORROW_RATE) for sid, q in shares.items() if q < 0)
        assert float(row["cash"]) == pytest.approx(cash, abs=1e-6), f"cash on {d}"
        assert float(row["holdings"]) == pytest.approx(holdings, abs=1e-6), f"holdings on {d}"
        assert float(row["equity"]) == pytest.approx(cash + holdings, abs=1e-6), f"equity on {d}"
        long = sum(q * last[sid] for sid, q in shares.items() if q > 0)
        short = sum(q * last[sid] for sid, q in shares.items() if q < 0)
        shorted = shorted or short < 0
        for who, now in (("long", long), ("short", short)):
            pnl[who] += now - value[who] + flow[who]
            flow[who], value[who] = 0.0, now
        if "short" in row:
            assert float(row["long"]) == pytest.approx(long, abs=1e-6), f"long on {d}"
            assert float(row["short"]) == pytest.approx(short, abs=1e-6), f"short on {d}"
            assert float(row["long_pnl"]) == pytest.approx(pnl["long"], abs=1e-6), f"long_pnl on {d}"
            assert float(row["short_pnl"]) == pytest.approx(pnl["short"], abs=1e-6), f"short_pnl on {d}"
            assert float(row["interest_pnl"]) == pytest.approx(earned - interest, abs=1e-6), f"interest_pnl on {d}"
            assert pnl["long"] + pnl["short"] + earned - interest == pytest.approx(cash + holdings - start_cash, abs=1e-6), d
        prev = (d, cash)
        daily.append((d, cash + holdings, {sid: (q, last[sid]) for sid, q in shares.items() if q}))
    assert not eq or ("short" in eq[0]) == shorted, "equity.csv has long and short columns exactly when the run held a short"
    return {"borrow": borrow, "interest": interest, "earned": earned, "pnl": pnl, "shares": {s: q for s, q in shares.items() if q}, "nightly": nightly,
            "closes": daily}


def stat(out, name):
    return out.run_json()["statistics"].get(name)
