"""The grades_* tables (sql/001_init.sql, sql/010_grades_products.sql): version registry, release records (the role
table), published grade rows.

Moved from legends/qc-lab/qclab/grades/store.py. Each function takes an open connection and runs one statement; the
rules live in admin.py and job.py. Differences from the old version: models and roles have a product (long grades,
short grades_short) and are queried by product; add_model gained product and model_file.
grades_rows has no product column: version numbers never repeat across products (admin.add_model checks), so the
version tells them apart.
"""


def add_model(conn, model_version, product, schema_version, universe, description, model_file):
    conn.execute("insert into grades_models (model_version, product, schema_version, universe, description, model_file) "
                 "values (%s, %s, %s, %s, %s, %s)",
                 (model_version, product, schema_version, universe, description, model_file))


def model(conn, model_version):
    return conn.execute("select * from grades_models where model_version = %s", (model_version,)).fetchone()


def models(conn, product=None):
    if product is None:
        return conn.execute("select * from grades_models order by model_version").fetchall()
    return conn.execute("select * from grades_models where product = %s order by model_version", (product,)).fetchall()


def assignments(conn, model_version=None):
    if model_version is None:
        return conn.execute("select * from grades_role_assignments order by effective_from, id").fetchall()
    return conn.execute("select * from grades_role_assignments where model_version = %s order by effective_from, id",
                        (model_version,)).fetchall()


def open_assignment(conn, product, role=None, model_version=None):
    """A product's role record still in effect (effective_to is null), by role or by model. None if there is none."""
    where, args = ["product = %s", "effective_to is null"], [product]
    if role is not None:
        where.append("role = %s")
        args.append(role)
    if model_version is not None:
        where.append("model_version = %s")
        args.append(model_version)
    return conn.execute(f"select * from grades_role_assignments where {' and '.join(where)} "
                        "order by effective_from desc limit 1", args).fetchone()


def open_assignments(conn, product):
    """All of a strategy's records still in effect (the current version, plus shadows left from before 2026-11-25)."""
    return conn.execute("select * from grades_role_assignments where product = %s and effective_to is null "
                        "order by effective_from, id", (product,)).fetchall()


def close_assignment(conn, assignment_id, effective_to):
    conn.execute("update grades_role_assignments set effective_to = %s where id = %s", (effective_to, assignment_id))


def add_assignment(conn, product, role, model_version, effective_from, set_by, note):
    conn.execute("insert into grades_role_assignments (product, role, model_version, effective_from, set_by, note) "
                 "values (%s, %s, %s, %s, %s, %s)", (product, role, model_version, effective_from, set_by, note))


def on_day(conn, product, as_of):
    """This strategy's versions with a record on as_of, current version first (old data also has shadows):
    [{model_version, role, schema_version, universe, model_file, qc_model}]."""
    return conn.execute(
        "select a.model_version, a.role, m.schema_version, m.universe, m.model_file, m.qc_model "
        "from grades_role_assignments a join grades_models m using (model_version) "
        "where a.product = %(p)s and a.effective_from <= %(d)s and (a.effective_to is null or a.effective_to >= %(d)s) "
        "order by (a.role = 'primary') desc, a.model_version", {"p": product, "d": as_of}).fetchall()


def primary_on(conn, product, as_of):
    rows = [r for r in on_day(conn, product, as_of) if r["role"] == "primary"]
    return rows[0] if rows else None


def write_rows(conn, body):
    """Every row of published content, for lookups by ticker."""
    rows = [(body["as_of"], body["model_version"], r["ticker"], r["rank"], r["percentile"], r["grade"], r.get("reason"))
            for r in body["grades"]]
    with conn.cursor() as cur:
        cur.executemany("insert into grades_rows (as_of, model_version, ticker, rank, percentile, grade, reason) "
                        "values (%s, %s, %s, %s, %s, %s, %s)", rows)


def _versions_clause(product):
    """Limit grades_rows to one product (grades_rows has no product column): drop models registered under other
    products. "Exclude other products" rather than "only this product": the old database may have rows of versions
    never registered; the old API returned them, so this does too.
    Test versions with the -test suffix belong to the product of the version without the suffix. product None: no
    limit."""
    if product is None:
        return "", []
    return ("regexp_replace(model_version, '-test$', '') not in "
            "(select model_version from grades_models where product <> %s)"), [product]


def ticker_history(conn, ticker, first=None, last=None, model_version=None, limit=1000, product=None):
    where, args = ["ticker = %s"], [ticker]
    for cond, value in (("as_of >= %s", first), ("as_of <= %s", last), ("model_version = %s", model_version)):
        if value is not None:
            where.append(cond)
            args.append(value)
    clause, extra = _versions_clause(product)
    if clause:
        where.append(clause)
        args += extra
    return conn.execute(f"select as_of, model_version, grade, rank, percentile::float as percentile, reason "
                        f"from grades_rows where {' and '.join(where)} order by as_of desc, model_version limit %s",
                        (*args, limit)).fetchall()


def day_rows(conn, as_of, model_version, grade=None, limit=5000):
    """One model's grades for one day, best rank first; grade = one of S A B C D, or '-' for ungraded."""
    where, args = ["as_of = %s", "model_version = %s"], [as_of, model_version]
    if grade == "-":
        where.append("grade is null")
    elif grade:
        where.append("grade = %s")
        args.append(grade)
    return conn.execute(f"select ticker, grade, rank, percentile::float as percentile, reason from grades_rows "
                        f"where {' and '.join(where)} order by rank nulls last, ticker limit %s", (*args, limit)).fetchall()


def crosstab(conn, as_of, a, b):
    """[{grade_a, grade_b, n}]: tickers both models published on as_of (empty = ungraded)."""
    return conn.execute(
        "select x.grade as grade_a, y.grade as grade_b, count(*)::int as n from grades_rows x "
        "join grades_rows y on y.as_of = x.as_of and y.ticker = x.ticker and y.model_version = %(b)s "
        "where x.as_of = %(d)s and x.model_version = %(a)s group by 1, 2", {"d": as_of, "a": a, "b": b}).fetchall()


def agreement(conn, a, b, first=None, last=None):
    """Every day both models published: how many both graded, share in the same grade, rank correlation (inputs are
    ranks, so it is a rank correlation). Oldest day first."""
    where, args = ["x.model_version = %(a)s"], {"a": a, "b": b}
    if first is not None:
        where.append("x.as_of >= %(first)s")
        args["first"] = first
    if last is not None:
        where.append("x.as_of <= %(last)s")
        args["last"] = last
    return conn.execute(
        "select x.as_of, count(*)::int as both_graded, "
        "avg((x.grade = y.grade)::int)::float as same_grade, corr(x.rank, y.rank)::float as rank_corr "
        "from grades_rows x join grades_rows y on y.as_of = x.as_of and y.ticker = x.ticker "
        "and y.model_version = %(b)s and y.grade is not null "
        f"where {' and '.join(where)} and x.grade is not null group by x.as_of order by x.as_of", args).fetchall()


def published_days(conn, model_version, limit=60):
    """Days model_version published grade rows, newest first.

    Taken from the release records in job_runs (at most one per "day + model", indexed), not a distinct over
    grades_rows: that table gets millions of rows a year and a distinct scans it, 0.25 s on Neon. grades_rows only
    holds published runs, so the days are the same."""
    return [r["as_of"] for r in conn.execute("select as_of from job_runs where model_version = %s "
                                             "and published_seq is not null order by as_of desc limit %s",
                                             (model_version, limit)).fetchall()]


def rows_of(conn, as_of, model_version):
    """All grade rows of one publication: {ticker: {grade, rank, percentile, reason}}. For the comparison report."""
    return {r["ticker"]: r for r in conn.execute(
        "select ticker, grade, rank, percentile::float as percentile, reason from grades_rows "
        "where as_of = %s and model_version = %s", (as_of, model_version)).fetchall()}
