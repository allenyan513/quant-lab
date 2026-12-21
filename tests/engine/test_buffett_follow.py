"""strategies/buffett_strategy/main.py, mode follow13f: hold what Berkshire's latest public 13F holds (fake data and a fake 13F)."""
from datetime import date

import pandas as pd

from quantlab.data import mine
from quantlab.engine.api import STRATEGIES


def thirteen_f():
    """Two quarters: 2022 Q4 (RSP 3:1 IWM), filed 2023-02-14; 2023 Q1 (QQQ only), made public 2023-03-15."""
    return pd.DataFrame({
        "date": ["2022-12-31", "2022-12-31", "2023-03-31"],
        "known_date": ["2023-02-14", "2023-02-14", "2023-03-15"],
        "symbol": ["RSP", "IWM", "QQQ"], "value_usd": [300.0, 100.0, 500.0],
        "sh_prn": ["SH", "SH", "SH"], "put_call": ["", "", ""]})


def test_follow13f_holds_each_filing_only_once_it_is_public(runner, fresh_store):
    mine.save("berkshire_13f", thirteen_f(), fresh_store.root)
    params = {"mode": "follow13f", "cash_target": "0", "cash_etf": ""}
    r, out = runner.run(STRATEGIES / "buffett_strategy", date(2023, 2, 27), date(2023, 4, 10), store=fresh_store, params=params)
    assert r.status == "completed", r.error
    trades = pd.read_csv(out.run_dir / "trades.csv", parse_dates=["day"])
    before = trades[trades["day"] <= "2023-03-15"]             # the Q1 filing is public after the close of 03-15
    after = trades[trades["day"] > "2023-03-15"]
    assert set(before["symbol"]) == {"RSP", "IWM"} and (before["quantity"] > 0).all()
    assert "QQQ" not in set(before["symbol"])                  # not bought before its filing was public
    assert set(after["symbol"]) == {"RSP", "IWM", "QQQ"}       # switched: the old two sold, QQQ bought
    assert (after.loc[after["symbol"] != "QQQ", "quantity"] < 0).all()
    first = before.groupby("symbol").apply(lambda t: (t["quantity"] * t["price"]).sum(), include_groups=False)
    assert 2.5 < first["RSP"] / first["IWM"] < 3.5            # weighted by the filing's values, 3:1
