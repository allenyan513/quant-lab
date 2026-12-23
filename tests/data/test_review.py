"""What a person may look at after an update, in one queue (quantlab/data/review.py, ql data review): what stopped an
update, what was left out because nobody could confirm it (high priority first), then the notes; and a laptop update
recording its checks the way the daily pipeline does (quantlab/jobs/setup.py catch_up)."""
import argparse
import json
import shutil
from datetime import date

import pandas as pd
import pytest

from quantlab.cli import data as data_cli
from quantlab.core.errors import DataCheckFailed, QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import quality as Q
from quantlab.data import review, settle
from quantlab.data import update as update_mod
from quantlab.data.blocked import blocked
from quantlab.data.store import Store
from quantlab.jobs import setup

DAY = pd.Timestamp("2024-09-04")


@pytest.fixture
def broken(store, tmp_path):
    """A copy of the fake data where a large company's close on 2024-09-04 is halved (back the next day), swept as an
    update sweeps it (the halved close is left out, unjudged), with one open note; settings point at it."""
    root = tmp_path / "data"
    shutil.copytree(store.root, root)
    s = Store(root)
    caps = s.read("market_cap", where="date = '2024-09-03'")
    big = int(caps.sort_values("market_cap").iloc[-1]["sid"])
    px = s.read("prices_daily", where="date >= '2024-01-01'")
    hit = (px["sid"] == big) & (px["date"] == DAY)
    px.loc[hit, ["open", "high", "low", "close"]] *= 0.5
    txn = s.begin("break it")
    txn.write("prices_daily", px)
    s = Store(root, txn.commit())
    settings = Settings(data_root=root, code_version="test")
    settle.sweep(settings, s, Q.FileReviews(settings), log=lambda m: None)
    Q.record_issues(settings, [{"kind": "new_security", "sid": 3, "detail": {"symbol": "NEWCO", "name": "New Co"}}])
    return settings, s, big


def judged(settings) -> pd.DataFrame:
    """The verdicts a person or an agent recorded (not what the sweep left out, unjudged)."""
    t = Q.read_reviews(settings)
    return t[t["set_by"] != settle.UNJUDGED].reset_index(drop=True)


def test_the_queue_holds_suspects_and_notes_with_the_prices_around(broken):
    settings, s, big = broken
    items = review.queue(settings, s)
    price = [i for i in items if i.kind == "price" and i.sid == big]
    assert len(price) == 1 and price[0].first == DAY.date() and price[0].left_out
    [note] = [i for i in items if i.kind == "note"]
    assert note.symbol == "NEWCO" and note.reason.startswith("New security") and note.note_id == 1
    assert review.counts(items)["note"] == 1 and items[-1].kind == "note"          # notes come last

    around = review.around(s, price[0])
    assert around["flagged"].sum() == 1 and len(around) == 1 + 2 * review.AROUND   # the day, and 3 on each side
    assert around[around["flagged"]]["date"].iloc[0] == DAY
    assert around["market_cap"].notna().all()

    assert review.judge(settings, price[0], "wrong", "tester") == 1
    assert review.close_note(settings, 1, "tester") and not review.close_note(settings, 1, "tester")
    left = review.queue(settings, s)
    assert not [i for i in left if i.kind == "price" and i.sid == big] and not [i for i in left if i.kind == "note"]
    assert judged(settings)[["kind", "sid", "verdict"]].values.tolist() == [["price", big, "wrong"]]
    with pytest.raises(ValueError):
        review.judge(settings, note, "real", "tester")


def _args(**kw):
    return argparse.Namespace(**{"list": False, "json": False, "apply": None, **kw})


@pytest.fixture(autouse=True)
def _judge(monkeypatch):
    monkeypatch.setattr(data_cli, "_git_name", lambda: "tester")          # who judges: the git user name


def test_the_command_asks_item_by_item(broken, capsys):
    settings, s, big = broken
    items = review.queue(settings, s)
    # wrong for the halved price; s is skip for the other suspects and seen for the note; "x" is not an answer: asked again
    answers = iter(["x"] + ["w" if i.kind == "price" and i.sid == big else "s" for i in items])
    asked = []

    def read(prompt):
        asked.append(prompt)
        return next(answers)

    assert data_cli._data_review(_args(), settings, read=read) == 0
    out = capsys.readouterr().out
    assert f"[1/{len(items)}]" in out and "Price left out" in out and "> 2024-09-04" in out and "q stops" in out
    assert "1 notes closed" in out and "1 wrong" in out
    assert len(asked) == len(items) + 1
    assert review.queue(settings, s) == [i for i in items
                                                                 if i.kind != "note" and not (i.kind == "price" and i.sid == big)]


def test_the_list_counts_by_priority_and_asks_nothing(broken, capsys):
    settings, s, _ = broken
    assert data_cli._data_review(_args(list=True), settings) == 0
    out = capsys.readouterr().out
    c = review.counts(review.queue(settings, s))
    assert "NEWCO" in out and f"{c['high']} high, {c['medium']} medium, {c['low']} low priority left out" in out
    assert "1 notes" in out and judged(settings).empty and Q.open_issues(settings)       # nothing recorded


def test_data_never_swept_says_so(broken, capsys, monkeypatch):
    """Data pulled before the sweep (2026-12-15) and not updated since has nothing recorded: the queue says to update."""
    settings = broken[0]
    (settings.data_root / settle.SWEPT).unlink()
    assert not review.swept(settings)
    assert data_cli._data_review(_args(list=True), settings) == 0
    out = capsys.readouterr().out
    assert "never swept" in out and "uv run ql data update" in out
    monkeypatch.setattr(data_cli.mirror, "enabled", lambda settings: True)   # cloud mode: only the cloud's daily run updates
    monkeypatch.setattr(review, "swept", lambda settings: False)              # the bucket (read without one here)
    monkeypatch.setattr(review, "queue", lambda settings, store: [])
    assert data_cli._data_review(_args(list=True), settings) == 0
    out = capsys.readouterr().out
    assert "the next daily run in the cloud sweeps it" in out and "ql data update" not in out


def test_a_laptop_update_records_its_checks(broken, monkeypatch, capsys):
    """catch_up writes jobs/checks/ as the daily pipeline does, so ql admin data blocked and ql data update can say
    where it stopped (until 2026-12-14 only the pipeline wrote them, and the hint after a failure found nothing)."""
    settings = broken[0]
    monkeypatch.setattr(setup.loader, "last_settled_session", lambda: date(2025, 1, 2))      # the day after the fake data
    monkeypatch.setattr(setup, "build_features", lambda *a, **k: None)
    monkeypatch.setattr(setup, "_features_through", lambda root: date(2024, 12, 31))
    bad = Q.CheckResult("prices.coverage", "block", False, "only 50% of the stocks have a price")

    def fail(*a, **k):
        raise DataCheckFailed([bad], [{"kind": "price_gap", "sid": 5, "detail": {"last_price": "2024-12-20"}}])

    monkeypatch.setattr(update_mod, "update", fail)
    assert data_cli._catch_up(settings, setup, lambda m: None) == 1
    out = capsys.readouterr().out
    assert "Data is blocked for 2025-01-02" in out and "How to release" in out
    assert blocked(settings)["checks"][0]["name"] == "prices.coverage"

    ok = Q.CheckResult("prices.coverage", "block", True, "all present")
    monkeypatch.setattr(update_mod, "update", lambda store, day, *a, **k: update_mod.UpdateReport(day, "v2", checks=[ok]))
    assert data_cli._catch_up(settings, setup, lambda m: None) == 0
    assert blocked(settings) is None
    tries = json.loads((settings.data_root / "jobs/checks/2025-01-02.json").read_text())
    assert [t["data_version"] for t in tries] == [None, "v2"]
    out = capsys.readouterr().out
    assert "2 notes" in out and "ql data review" in out and "--notes" not in out


def test_a_stopped_update_puts_what_stopped_it_first_in_the_queue(broken):
    """The day that stopped is not in the data, so its items come from the check it recorded (jobs/checks/)."""
    settings, s, _ = broken
    split = {"kind": "split", "sid": 7, "symbol": "SPLT", "day": "2025-01-02", "ratio": 10.0, "close": 5.0,
             "prev_close": 20.0, "move": 2.5}
    price = {"kind": "price", "sid": 8, "symbol": "JUMP", "day": "2024-12-30", "last": "2024-12-31", "days": 2,
             "value": 1.0, "reason": "close 1.00, day before 10.00 (-90%)"}
    Q.record_checks(settings, date(2025, 1, 2), [
        Q.CheckResult("prices.suspects", "block", False, "1 suspect price", (price,)),
        Q.CheckResult("splits.consistent", "block", False, "1 split", (split,))])
    items = review.queue(settings, s)
    assert [(i.kind, i.symbol) for i in items[:2]] == [("split", "SPLT"), ("price", "JUMP")]
    assert "2.50x after the ratio" in items[0].reason and (items[1].first, items[1].last) == (date(2024, 12, 30), date(2024, 12, 31))
    review.judge(settings, items[0], "wrong", "tester")
    review.judge(settings, items[1], "real", "tester")
    assert not [i for i in review.queue(settings, s) if i.symbol in ("SPLT", "JUMP")]
    assert blocked(settings)["pending"] == 0                    # judged: the next update goes through


def test_not_a_stock_drops_every_item_of_that_security(broken, capsys, tmp_path):
    """n: the security is not a stock (a bond listed as common, like ELC on 2026-12-15): its other items are not asked
    about, the queue leaves it out, and the update stops tracking it (tests/data/test_watch_small.py)."""
    settings, s, big = broken
    items = review.queue(settings, s)
    answers = iter(["n" if i.kind != "note" and i.sid == big else "s" for i in items])
    assert data_cli._data_review(_args(), settings, read=lambda p: next(answers)) == 0
    assert "1 not a stock" in capsys.readouterr().out
    assert Q.not_stocks(Q.FileReviews(settings)) == {big}
    assert not [i for i in review.queue(settings, s) if i.sid == big]
    symbol = next(i.symbol for i in items if i.sid == big)
    undo = tmp_path / "undo.json"                                               # by hand: a small file for --apply
    undo.write_text(json.dumps({"verdicts": [{"kind": "stock", "symbol": symbol, "from": "2024-09-05", "verdict": "real",
                                              "source": "its 10-K: common stock"}]}))
    assert data_cli._data_review(_args(apply=undo), settings) == 0
    assert Q.not_stocks(Q.FileReviews(settings)) == set()                       # a later "real" undoes it
    assert judged(settings)["set_by"].tolist()[-1] == "tester"                  # no "by" in the file: the git user name
    undo.write_text(json.dumps({"verdicts": [{"kind": "stock", "symbol": symbol, "verdict": "wrong"}]}))   # no from needed
    assert data_cli._data_review(_args(apply=undo), settings) == 0
    assert Q.not_stocks(Q.FileReviews(settings)) == {big}


def test_what_was_left_out_is_listed_by_priority_and_a_person_can_put_it_back(broken, capsys, monkeypatch):
    """Left out by default (reviews.csv, set_by unjudged), most traded stock first (median daily dollar volume), every
    priority listed. r puts one back."""
    settings, s, big = broken
    small = int(s.read("market_cap", where="date = '2024-09-03'").sort_values("market_cap").iloc[0]["sid"])
    d1, d2, d3 = date(2024, 8, 5), date(2024, 8, 6), date(2024, 8, 7)
    Q.set_many(settings, [("cap", small, [d1, d2], "wrong", "unjudged", "cap 5x shares x close"),
                          ("cap", big, [d3], "wrong", "unjudged", "cap jumped 3x"),
                          ("split", big, [d1], "wrong", "unjudged", "split 10 on 2024-08-05: the price moved 2.50x")])
    dv = review._dollar_volume(s, {small, big})
    assert dv[big] > dv[small]
    monkeypatch.setattr(review, "PRIORITY", ((dv[big], "high"),))                # the big one is high priority
    left = [i for i in review.left_out(settings, s) if i.first <= d3]                # not the swept halved close
    assert [(i.kind, i.sid, i.first, i.last, i.priority) for i in left] == [
        ("split", big, d1, d1, "high"), ("cap", big, d3, d3, "high"), ("cap", small, d1, d2, "low")]
    assert left[0].title.startswith("Split left out") and all(i.left_out for i in left)
    queued = [i for i in review.queue(settings, s) if i.left_out]
    assert len(queued) == len(review.left_out(settings, s))                         # every priority, high first
    assert [i.priority for i in queued] == sorted((i.priority for i in queued), key=["high", "medium", "low"].index)
    review.judge(settings, left[0], "real", "tester")                    # the split is right: written back
    review.judge(settings, left[2], "real", "tester")                    # the small company's caps were right
    assert [(i.kind, i.sid) for i in review.left_out(settings, s) if i.first <= d3] == [("cap", big)]
    assert Q.FileReviews(settings).verdicts("split")["verdict"].tolist() == ["real"]
    data_cli._waiting(settings, s)
    n = len([i for i in review.left_out(settings, s) if i.kind != "split"])
    assert f"{n} run{'s' * (n != 1)} of values" in capsys.readouterr().out


def test_an_agent_reads_the_queue_as_json_and_answers_with_a_file(broken, capsys, tmp_path):
    """ql data review --json gives a program every item with the prices around it and the answer's format; --apply
    records a file of verdicts, all checked first: one bad entry and nothing is written; a real verdict needs a source."""
    settings, s, big = broken
    assert data_cli._data_review(_args(json=True), settings) == 0
    doc = json.loads(capsys.readouterr().out)                       # stdout is the JSON alone
    assert doc["data_version"] == s.version and doc["answer"]["command"].endswith("--apply <file.json>")
    [price] = [i for i in doc["items"] if i["kind"] == "price" and i["sid"] == big]
    assert price["from"] == "2024-09-04" and set(price["meaning"]) == {"real", "wrong"}
    assert sum(p["flagged"] for p in price["prices"]) == 1 and len(price["prices"]) == 1 + 2 * review.AROUND
    [note] = [i for i in doc["items"] if i["kind"] == "note"]

    wrong = {"kind": "price", "symbol": price["symbol"], "from": price["from"], "verdict": "wrong",
             "note": "the close was halved for one day, no split or news"}
    real = {"kind": "cap", "sid": big, "from": "2024-09-05", "to": "2024-09-06", "verdict": "real"}      # by sid, a range
    answers = tmp_path / "verdicts.json"
    answers.write_text(json.dumps({"by": "agent:test", "verdicts": [wrong, real, {"kind": "cap", "symbol": "NOPE",
                                                                                  "from": "2024-09-04", "verdict": "wrong"}],
                                   "close_notes": [note["note_id"], 99]}))
    with pytest.raises(QuantLabError) as e:
        data_cli._data_review(_args(apply=answers), settings)
    said = str(e.value)
    assert "verdicts[2]: a real verdict puts values back: give its source" in said
    assert "verdicts[3]: symbol 'NOPE' not found" in said and "no open note with id 99" in said
    assert judged(settings).empty and Q.open_issues(settings)                   # nothing written

    real["source"] = "https://example.com/filing"
    answers.write_text(json.dumps({"by": "agent:test", "verdicts": [wrong, real], "close_notes": [note["note_id"]]}))
    assert data_cli._data_review(_args(apply=answers), settings) == 0
    assert "2 verdicts recorded" in capsys.readouterr().out
    t = judged(settings)
    assert t[["kind", "sid", "day", "verdict", "set_by"]].values.tolist() == [
        ["cap", big, "2024-09-05", "real", "agent:test"], ["cap", big, "2024-09-06", "real", "agent:test"],
        ["price", big, "2024-09-04", "wrong", "agent:test"]]
    assert (t[t["kind"] == "cap"]["note"] == "source: https://example.com/filing").all()
    assert not Q.open_issues(settings)
    assert not [i for i in review.queue(settings, s) if i.kind == "price" and i.sid == big]


def test_no_verdict_is_written_while_the_pipeline_holds_the_lock(broken, tmp_path):
    """The daily pipeline rewrites reviews.csv and jobs/issues.json too: a person's or an agent's write waits for its lock
    instead of racing it (refused, with what to do)."""
    from quantlab.data import lock
    settings, s, big = broken
    [item] = [i for i in review.queue(settings, s) if i.kind == "price" and i.sid == big]
    answers = tmp_path / "verdicts.json"
    answers.write_text(json.dumps({"by": "agent:test", "verdicts": [
        {"kind": "price", "sid": big, "from": str(item.first), "verdict": "wrong"}]}))
    with lock.held(settings) as got:
        assert got
        for write in (lambda: review.judge(settings, item, "wrong", "tester"),
                      lambda: review.close_note(settings, 1, "tester"),
                      lambda: data_cli._data_review(_args(apply=answers), settings)):
            with pytest.raises(QuantLabError, match=r"pipeline .* is running"):
                write()
    assert judged(settings).empty and Q.open_issues(settings)
    assert review.judge(settings, item, "wrong", "tester") == 1                 # free again


def test_a_dividend_left_out_is_one_day_in_the_queue_and_an_agent_can_put_it_back(broken, capsys, tmp_path):
    """A suspect dividend (its day is the ex-date) is listed on its own day with the dividend in the prices around it;
    a verdict on it covers that one day, and a real one needs a source."""
    from quantlab.testing import cases as K
    settings, s, _ = broken
    sid = K.DIVIDEND_PAYER
    ex = s.read("dividends", where="sid = ? and ex_date >= '2024-08-01' order by ex_date", params=[sid]).iloc[0]
    day = ex["ex_date"].date()
    Q.set_many(settings, [("dividend", sid, [day], "wrong", "unjudged", "dividend 340 a share is 30.0x the close")])
    [item] = [i for i in review.left_out(settings, s) if i.kind == "dividend"]
    assert (item.sid, item.first, item.last, item.title) == (sid, day, day, "Dividend left out")
    assert data_cli._data_review(_args(json=True), settings) == 0
    [row] = [i for i in json.loads(capsys.readouterr().out)["items"] if i["kind"] == "dividend"]
    assert set(row["meaning"]) == {"real", "wrong"} and row["from"] == row["to"] == str(day)
    [mark] = [p for p in row["prices"] if p["flagged"]]
    assert mark["date"] == str(day) and mark["dividend"] == pytest.approx(float(ex["amount"]))

    answers = tmp_path / "verdicts.json"
    entry = {"kind": "dividend", "sid": sid, "from": str(day), "to": "2024-12-31", "verdict": "real",
             "source": "https://example.com/8-k"}
    answers.write_text(json.dumps({"by": "agent:test", "verdicts": [entry, {**entry, "to": str(day), "source": ""}]}))
    with pytest.raises(QuantLabError) as e:
        data_cli._data_review(_args(apply=answers), settings)
    assert "verdicts[1]: a dividend has one day" in str(e.value) and "verdicts[2]: a real verdict" in str(e.value)
    answers.write_text(json.dumps({"by": "agent:test", "verdicts": [{**entry, "to": str(day)}]}))
    assert data_cli._data_review(_args(apply=answers), settings) == 0
    t = judged(settings)
    assert t[["kind", "sid", "day", "verdict", "set_by"]].values.tolist() == [["dividend", sid, str(day), "real", "agent:test"]]
    assert not [i for i in review.left_out(settings, s) if i.kind == "dividend"]


def test_the_prices_around_many_items_are_read_in_one_query_and_are_the_same(broken):
    settings, s, _ = broken
    items = [i for i in review.queue(settings, s) if i.kind != "note"]
    many = review.around_many(s, [*items, review.Item("note", None, None, None, None, "a note")])
    assert len(many) == len(items) + 1 and many[-1].empty
    for item, rows in zip(items, many[:-1], strict=True):
        pd.testing.assert_frame_equal(rows, review.around(s, item))
    assert many[0]["flagged"].sum() == 1 and len(many[0]) == 1 + 2 * review.AROUND


def test_a_verdict_can_be_taken_back_and_the_item_is_left_out_as_before(broken):
    settings, s, _ = broken
    [item] = [i for i in review.queue(settings, s) if i.kind == "price"]
    before = Q.read_reviews(settings)
    with pytest.raises(QuantLabError, match="no verdict of yours"):
        review.undo(settings, item, "real")                       # nobody judged it
    made = s.manifest["created_at"]
    assert review.judged_since(settings, made) == 0
    review.judge(settings, item, "real", "ada", "the exchange's history has this close")
    assert review.judged_since(settings, made) == 1 and review.judged_since(settings, "2999-01-01T00:00:00Z") == 0
    assert [i for i in review.queue(settings, s) if i.kind == "price"] == []
    assert review.undo(settings, item, "real") == 1
    after = Q.read_reviews(settings)
    cols = ["kind", "sid", "day", "verdict", "set_by", "note"]
    pd.testing.assert_frame_equal(after[cols], before[cols])       # the reason it had is back with it
    assert [i for i in review.queue(settings, s) if i.kind == "price"] == [item]

    review.not_a_stock(settings, item, "ada")
    assert [i for i in review.queue(settings, s) if i.kind == "price"] == []
    assert review.undo(settings, item, "not a stock") == 1
    assert [i for i in review.queue(settings, s) if i.kind == "price"] == [item]
