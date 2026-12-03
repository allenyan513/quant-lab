"""task_calls: every call to a scheduled task (sql/049_task_calls.sql), written by the /tasks endpoints (quantlab/jobs/http.py).

job_runs only records a pipeline step that ran; a call that found nothing to do, a call that found the pipeline busy and every watchdog
check leave nothing there. This table keeps one row per call, so System > Pipeline can draw each night's calls and say which expected
call never came. Recording must never stop a task: begin/end log a warning and carry on when the database can't be written.

States: running, then for daily done | busy | waiting | failed | error (the run's own answer, jobs/daily.Outcome),
for watchdog ok | problems | error. http_status is what the caller got: 202 when /daily/start handed the run to a second request.
"""
import json
import uuid

from .log import log

SCHEDULER_AGENT = "Google-Cloud-Scheduler"     # the User-Agent Cloud Scheduler sends; any other caller is a manual call
COLUMNS = "call_id, task, source, called_at, as_of, state, http_status, finished_at, detail"


def source_of(user_agent: str | None) -> str:
    return "scheduler" if (user_agent or "").startswith(SCHEDULER_AGENT) else "manual"


def begin(connect, task, source, as_of=None):
    """Record that a call came in (state running). Returns its call_id, or None if it could not be written."""
    call_id = uuid.uuid4()
    try:
        with connect() as conn:
            conn.execute("insert into task_calls (call_id, task, source, as_of, state) values (%s, %s, %s, %s, 'running')",
                         (call_id, task, source, as_of))
    except Exception as e:  # noqa: BLE001 -- a record that can't be written must not stop the task
        log("task_calls.not_recorded", severity="WARNING", task=task, error=f"{type(e).__name__}: {e}")
        return None
    return call_id


def end(connect, call_id, state, http_status=None, detail=None):
    """Record how a call ended. No-op without a call_id."""
    if call_id is None:
        return
    try:
        with connect() as conn:
            conn.execute("update task_calls set state = %s, http_status = coalesce(%s, http_status), detail = %s::jsonb, "
                         "finished_at = now() where call_id = %s",
                         (state, http_status, None if detail is None else json.dumps(detail, default=str), call_id))
    except Exception as e:  # noqa: BLE001
        log("task_calls.not_recorded", severity="WARNING", call_id=str(call_id), error=f"{type(e).__name__}: {e}")


def between(conn, first, last):
    """The calls with first <= called_at < last, oldest first."""
    return conn.execute(f"select {COLUMNS} from task_calls where called_at >= %s and called_at < %s order by called_at",
                        (first, last)).fetchall()


def last_call(conn, task):
    """The most recent call of a task; None if there is none."""
    return conn.execute(f"select {COLUMNS} from task_calls where task = %s order by called_at desc limit 1", (task,)).fetchone()


def first_called_at(conn):
    """When the first call was recorded (nights before it have no call records); None if there is none."""
    return conn.execute("select min(called_at) as t from task_calls").fetchone()["t"]


def answered(connect, call_id, http_status):
    """/daily/start records the HTTP status it gave the caller. The run itself (/tasks/daily) records the state; if the service failed
    before the run could (state still running and not a 202), the call ends as error."""
    if call_id is None:
        return
    try:
        with connect() as conn:
            conn.execute("update task_calls set http_status = %s, "
                         "state = case when state = 'running' and %s <> 202 then 'error' else state end, "
                         "finished_at = case when state = 'running' and %s <> 202 then now() else finished_at end "
                         "where call_id = %s", (http_status, http_status, http_status, call_id))
    except Exception as e:  # noqa: BLE001
        log("task_calls.not_recorded", severity="WARNING", call_id=str(call_id), error=f"{type(e).__name__}: {e}")
