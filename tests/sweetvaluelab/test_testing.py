"""Fake grade content and database records (quantlab/sweetvaluelab/testing.py)."""
from datetime import date

from quantlab.sweetvaluelab.contracts import grades as contract
from quantlab.sweetvaluelab.testing import fake_payload, seed_database


def test_fake_payload_follows_the_contract(store):
    body = fake_payload(store, date(2025, 1, 2), "v4", role="primary")
    assert body["schema_version"] == 2 and body["as_of"] == "2025-01-02" and body["data_through"] == "2024-12-31"
    n = sum(body["counts"][g] for g in "SABCD")
    graded = [g for g in body["grades"] if g["grade"]]
    assert n == len(graded) and body["universe"]["size"] == len(body["grades"])
    assert [contract.GRADES[contract.grade_index(g["rank"] - 1, n, 2)] for g in graded] == [g["grade"] for g in graded]
    assert any(g["reason"] == "missing_data" for g in body["grades"] if not g["grade"])


def test_seed_database(db, fresh_store):
    out = seed_database(db, fresh_store, days=5)
    assert len(out["days"]) == 5 and out["runs"] == 12
    assert db.execute("select count(*) as n from job_runs where published_seq is not null").fetchone()["n"] == 10
    roles = {r["model_version"]: r["role"] for r in db.execute("select * from grades_role_assignments")}
    assert roles == {"v4": "primary"}
    n = db.execute("select count(*) as n from grades_rows where as_of = %s and model_version = 'v4'",
                   (out["days"][-1],)).fetchone()["n"]
    assert n >= 60
    assert seed_database(db, fresh_store) == {"days": [], "runs": 0}       # models already in the database: don't build again
