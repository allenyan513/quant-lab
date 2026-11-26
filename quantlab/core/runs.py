"""job_runs：每个产品的每一次运行（表见 sql/001_init.sql 和 sql/005_job_runs_platform.sql）。

从 legends/qc-lab/qclab/core/runs.py 搬来。每个函数拿一个打开的连接，执行一条语句。
和旧版的差别：start 不再要 QC 的项目号，改成记代码版本和数据版本；note 能填的字段换了。

状态：running -> succeeded（已发布；或者做完了但没有东西要发布，比如数据更新）/ failed /
closed（不是交易日；QC 时期的记录里有）/ conflict（和已经发布的内容不同，永远不发布）/
duplicate（和已经发布的内容相同，不再发布）。

product 的取值：grades（长期评级）、grades_short（短期评级）、data（数据更新）、features（算因子）。
后两种的 model_version 填 "-"，role 填 "primary"。
"""
import uuid

from psycopg.types.json import Jsonb

FIELDS = ("data_through", "universe_name", "universe_size", "counts", "schema_version", "payload_hash",
          "data_version")
COLUMNS = ("run_id, product, as_of, model_version, role, status, attempt, execution, qc_project_id, compile_id, "
           "backtest_id, code_hash, started_at, finished_at, error_kind, error, data_through, selected_on, "
           "universe_name, universe_size, counts, schema_version, payload_hash, published_seq, published_at, "
           "code_version, data_version")


def start(conn, product, as_of, model_version, role, *, code_version, data_version=None, execution=None,
          started_at=None):
    """新建一条 running 的记录。第几次尝试接着同一个键（product、as_of、model_version）之前的次数往下数。
    started_at 默认用数据库的时钟。返回 (run_id, 第几次尝试)。"""
    attempt = conn.execute("select count(*) + 1 as n from job_runs where product = %s and as_of = %s and model_version = %s",
                           (product, as_of, model_version)).fetchone()["n"]
    run_id = uuid.uuid4()
    conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, execution, "
                 "code_version, data_version, started_at) "
                 "values (%s, %s, %s, %s, %s, 'running', %s, %s, %s, %s, coalesce(%s, now()))",
                 (run_id, product, as_of, model_version, role, attempt, execution, code_version, data_version,
                  started_at))
    return run_id, attempt


def note(conn, run_id, **fields):
    """把过程中知道的事实记到这条记录上（发布内容的头信息、数据版本）。"""
    bad = set(fields) - set(FIELDS)
    if bad:
        raise ValueError(f"not job_runs fields: {sorted(bad)}")
    if not fields:
        return
    names = sorted(fields)
    values = [Jsonb(fields[n]) if n == "counts" else fields[n] for n in names]
    conn.execute(f"update job_runs set {', '.join(f'{n} = %s' for n in names)} where run_id = %s", (*values, run_id))


def finish(conn, run_id, status, error_kind=None, error=None):
    """结束一次不发布东西的运行：failed、closed、conflict 或 duplicate。"""
    if status not in ("failed", "closed", "conflict", "duplicate"):
        raise ValueError(status)
    conn.execute("update job_runs set status = %s, error_kind = %s, error = %s, finished_at = now() where run_id = %s",
                 (status, error_kind, None if error is None else str(error)[:4000], run_id))


def succeed(conn, run_id):
    """把一次不发布东西的运行标成成功（数据更新、算因子）。"""
    conn.execute("update job_runs set status = 'succeeded', finished_at = now() where run_id = %s", (run_id,))


def publish(conn, run_id, payload_text):
    """把这次运行标成成功并发布，取下一个发布序号。同一个键已经发布过时，唯一索引会拒绝（UniqueViolation），
    由调用方判断是重复还是冲突。返回发布序号。"""
    return conn.execute("update job_runs set status = 'succeeded', payload = %s::json, finished_at = now(), "
                        "published_seq = nextval('job_runs_published_seq'), published_at = now() "
                        "where run_id = %s returning published_seq", (payload_text, run_id)).fetchone()["published_seq"]


def failed_attempts(conn, product, as_of, model_version, not_counted=()):
    """一个键失败过几次，不算 not_counted 里的那些失败种类。"""
    return conn.execute("select count(*) as n from job_runs where product = %s and as_of = %s and model_version = %s "
                        "and status = 'failed' and not (coalesce(error_kind, '') = any(%s))",
                        (product, as_of, model_version, list(not_counted))).fetchone()["n"]


def published(conn, product, as_of, model_version, with_payload=False):
    """一个键已发布的那次运行；没有就是 None。"""
    cols = COLUMNS + (", payload::text as payload_text" if with_payload else "")
    return conn.execute(f"select {cols} from job_runs where product = %s and as_of = %s and model_version = %s "
                        "and published_seq is not null", (product, as_of, model_version)).fetchone()


def latest_published(conn, product, role, with_payload=False):
    cols = COLUMNS + (", payload::text as payload_text" if with_payload else "")
    return conn.execute(f"select {cols} from job_runs where product = %s and role = %s and published_seq is not null "
                        "order by as_of desc, published_seq desc limit 1", (product, role)).fetchone()


def last_run(conn, product, as_of, model_version):
    """一个键最近的一次运行，不管什么状态；没有就是 None。"""
    return conn.execute(f"select {COLUMNS} from job_runs where product = %s and as_of = %s and model_version = %s "
                        "order by attempt desc limit 1", (product, as_of, model_version)).fetchone()


def feed(conn, product, after, roles, limit):
    """published_seq > after 的已发布运行，旧的在前。网站靠它同步。"""
    return conn.execute("select published_seq as seq, as_of, model_version, role, schema_version, payload_hash, published_at "
                        "from job_runs where product = %s and published_seq > %s and role = any(%s) "
                        "order by published_seq limit %s", (product, after, list(roles), limit)).fetchall()


def search(conn, product, first=None, last=None, model_version=None, status=None, limit=100, before=None):
    """运行记录，新的在前，可以筛选；before = 翻页用的 started_at。product=None：全部产品。"""
    where, args = (["product = %s"], [product]) if product is not None else (["true"], [])
    for cond, value in (("as_of >= %s", first), ("as_of <= %s", last), ("model_version = %s", model_version),
                        ("status = %s", status), ("started_at < %s", before)):
        if value is not None:
            where.append(cond)
            args.append(value)
    return conn.execute(f"select {COLUMNS} from job_runs where {' and '.join(where)} order by started_at desc limit %s",
                        (*args, limit)).fetchall()


def board(conn, product, first):
    """as_of 在 first 当天或之后的每个键一行，新的日子在前：有已发布的就取它（它之后可能又有失败的尝试），
    没有就取最后一次尝试。控制台按天排的格子图用。"""
    return conn.execute(
        "select distinct on (as_of, model_version) as_of, model_version, role, status, error_kind, error, attempt, "
        "started_at, finished_at, data_through, universe_size, counts, published_seq is not null as published "
        "from job_runs where product = %s and as_of >= %s "
        "order by as_of desc, model_version, published_seq is not null desc, attempt desc", (product, first)).fetchall()
