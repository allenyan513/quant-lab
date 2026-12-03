"""What a page opens on has something in it (#332 item 67). Three times a page opened empty because its default pointed at a model
that had never published (#131, #164, #192). The defaults are chosen by the API, so each one is followed here on the test world:
the day, account, run or grading date a page shows first must open and hold data."""


def test_what_pages_open_on_has_data(world):
    c = world.client()
    publishing = [s["name"] for s in c.get("/api/team/strategies").json()["strategies"] if s["outputs"]]
    assert publishing
    for name in publishing:                                          # Outputs tab: the latest result file
        index = c.get(f"/api/team/strategies/{name}/results").json()
        assert index["days"] and index["latest"] == max(index["days"]), (name, index)
        day = c.get(f"/api/team/strategies/{name}/results/{index['latest']}")
        assert day.status_code == 200 and day.json()["insights"], (name, index["latest"])

    for s in c.get("/api/overview").json()["strategies"]:            # Overview: each strategy's latest backtest
        if s["latest_backtest"]:
            got = c.get(f"/api/backtests/{s['latest_backtest']['run_id']}")
            assert got.status_code == 200, (s["name"], s["latest_backtest"])

    paper = c.get("/api/team/strategies/paper_demo/paper").json()   # Paper trade tab: the running account and its last day
    assert paper["account"] in {a["id"] for a in paper["accounts"]}
    assert paper["latest"] and paper["latest"]["day"] == paper["days"][-1]["day"]
    assert c.get(f"/api/team/strategies/paper_demo/paper/{paper['account']}/{paper['latest']['day']}").status_code == 200

    features = c.get("/api/features").json()                         # Features: coverage on the grading date it names
    assert features["on"] and any((f["coverage"] or 0) > 0 for f in features["features"]), features["on"]
