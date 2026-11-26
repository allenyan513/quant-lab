"""Publishing: each "product + date + model version" is published once. Republishing is refused: same content ->
duplicate, different content -> conflict, the published one stays; when two connections publish the same key at once,
only one succeeds."""
import threading
from datetime import date

import psycopg
import pytest

from quantlab.core import runs
from quantlab.sweetvaluelab import store
from quantlab.sweetvaluelab.publish import publish

from .conftest import D, body_for

P = "grades"


def _run(connect, as_of=D, version="v1", role="primary"):
    with connect() as c:
        return runs.start(c, P, as_of, version, role, code_version="test")[0]


def test_first_publish_then_duplicate_then_conflict(connect):
    body = body_for(D)
    first = _run(connect)
    with connect() as c:
        p1 = publish(c, P, body, first)
    assert p1.state == "published" and p1.seq is not None

    again = _run(connect)
    with connect() as c:                                        # same content (a different generated_at still counts as the same)
        p2 = publish(c, P, {**body, "generated_at": "2030-01-01T00:00:00Z"}, again)
    assert (p2.state, p2.seq, p2.payload_hash) == ("duplicate", None, p1.payload_hash)

    other = _run(connect)
    changed = body_for(D, ranks={f"T{i:03d}": 251 - i for i in range(1, 251)})
    with connect() as c:
        p3 = publish(c, P, changed, other)
    assert p3.state == "conflict" and p3.seq is None and p3.payload_hash != p1.payload_hash

    with connect() as c:
        kept = runs.published(c, P, D, "v1", with_payload=True)
        assert kept["run_id"] == first and kept["published_seq"] == p1.seq
        assert kept["payload_hash"] == p1.payload_hash                      # the published one is unchanged
        assert store.day_rows(c, D, "v1", "S")[0]["ticker"] == "T001"          # the grade rows are also the first ones
        assert runs.last_run(c, P, D, "v1")["status"] == "conflict"
        statuses = {r["run_id"]: (r["status"], r["error"]) for r in runs.search(c, P)}
    assert statuses[first] == ("succeeded", None)
    assert statuses[again] == ("duplicate", None)
    assert statuses[other][0] == "conflict" and str(first) in statuses[other][1]


def test_seq_increases_and_rows_are_written(connect):
    seqs = []
    for d in (date(2026, 11, 2), D):
        for v, role in (("v1", "primary"), ("v2", "shadow")):
            with connect() as c:
                seqs.append(publish(c, P, body_for(d, v, role=role), _run(connect, d, v, role)).seq)
    assert seqs == sorted(seqs) and len(set(seqs)) == 4
    with connect() as c:
        assert len(store.day_rows(c, D, "v2")) == 252
        run = runs.published(c, P, D, "v2")
        assert run["counts"] == {"S": 25, "A": 50, "B": 100, "C": 50, "D": 25, "ungraded": 2}
        assert (run["universe_size"], run["schema_version"], str(run["data_through"])) == (252, 2, "2026-11-02")


def test_the_same_key_of_another_product_is_separate(connect):
    """The unique key includes product: a short grade with the same day and version number (shouldn't happen, but the
    database splits by product) doesn't block the long one."""
    with connect() as c:
        assert publish(c, P, body_for(D), _run(connect)).state == "published"
        rid = runs.start(c, "grades_short", D, "v1x", "test", code_version="test")[0]
        assert publish(c, "grades_short", body_for(D, "v1x"), rid).state == "published"


def test_the_database_refuses_a_second_publication(connect):
    """Even writing directly past publish's check, the unique index stops it."""
    with connect() as c:
        publish(c, P, body_for(D), _run(connect))
    second = _run(connect)
    with pytest.raises(psycopg.errors.UniqueViolation), connect() as c:
        runs.publish(c, second, "{}")


def test_concurrent_publish_only_one_wins(connect, monkeypatch):
    """Two connections publish the same key at once: both first find "not published", then both write; the unique
    index fails the later write, and publish catches it and decides duplicate by content. Only one published."""
    body = body_for(D)
    run_ids = [_run(connect), _run(connect)]
    checked = threading.Barrier(2)
    real = runs.published

    def published_then_wait(conn, product, as_of, version, with_payload=False):
        row = real(conn, product, as_of, version, with_payload)
        if row is None and threading.current_thread().name.startswith("pub"):
            try:
                checked.wait(timeout=5)            # both have checked, neither has written
            except threading.BrokenBarrierError:
                pass
        return row

    monkeypatch.setattr(runs, "published", published_then_wait)
    results = {}

    def go(i):
        with connect() as c:
            results[i] = publish(c, P, body, run_ids[i])

    threads = [threading.Thread(target=go, args=(i,), name=f"pub{i}") for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert sorted(r.state for r in results.values()) == ["duplicate", "published"]
    monkeypatch.undo()
    with connect() as c:
        assert len([r for r in runs.search(c, P) if r["published_seq"] is not None]) == 1
        assert len(store.day_rows(c, D, "v1")) == 252
