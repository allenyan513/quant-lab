"""grades_ 开头的几张表（sql/001_init.sql、sql/010_grades_products.sql）：版本登记、发布记录（角色表）、已发布的评级行。

从 legends/qc-lab/qclab/grades/store.py 搬来。每个函数拿一个打开的连接，执行一条语句；规则在 admin.py 和 job.py。
和旧版的差别：模型和角色有了 product（长期 grades、短期 grades_short），按产品查询；add_model 的参数多了 product、model_file。
grades_rows 没有 product 列：模型版本号在两个产品之间不重复（admin.add_model 检查），按版本号就能分开。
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
    """一个产品里还在生效（effective_to 为空）的角色记录：按角色找或按模型找。没有就是 None。"""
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
    """一个策略里全部还在生效的记录（当前版本，加上 2026-11-25 以前留下的影子）。"""
    return conn.execute("select * from grades_role_assignments where product = %s and effective_to is null "
                        "order by effective_from, id", (product,)).fetchall()


def published_count(conn, model_version, since):
    """model_version 从 since 起发布过几天（任何角色）。发布前看它有没有一年的历史：网站个股页只画当前版本的。"""
    return conn.execute("select count(*)::int as n from job_runs where model_version = %s and as_of >= %s "
                        "and published_seq is not null", (model_version, since)).fetchone()["n"]


def close_assignment(conn, assignment_id, effective_to):
    conn.execute("update grades_role_assignments set effective_to = %s where id = %s", (effective_to, assignment_id))


def add_assignment(conn, product, role, model_version, effective_from, set_by, note):
    conn.execute("insert into grades_role_assignments (product, role, model_version, effective_from, set_by, note) "
                 "values (%s, %s, %s, %s, %s, %s)", (product, role, model_version, effective_from, set_by, note))


def on_day(conn, product, as_of):
    """这个策略在 as_of 这一天有记录的版本，当前版本在前（老数据里还有影子）：
    [{model_version, role, schema_version, universe, model_file, qc_model}]。"""
    return conn.execute(
        "select a.model_version, a.role, m.schema_version, m.universe, m.model_file, m.qc_model "
        "from grades_role_assignments a join grades_models m using (model_version) "
        "where a.product = %(p)s and a.effective_from <= %(d)s and (a.effective_to is null or a.effective_to >= %(d)s) "
        "order by (a.role = 'primary') desc, a.model_version", {"p": product, "d": as_of}).fetchall()


def primary_on(conn, product, as_of):
    rows = [r for r in on_day(conn, product, as_of) if r["role"] == "primary"]
    return rows[0] if rows else None


def write_rows(conn, body):
    """已发布内容的每一行，供按代码查询。"""
    rows = [(body["as_of"], body["model_version"], r["ticker"], r["rank"], r["percentile"], r["grade"], r.get("reason"))
            for r in body["grades"]]
    with conn.cursor() as cur:
        cur.executemany("insert into grades_rows (as_of, model_version, ticker, rank, percentile, grade, reason) "
                        "values (%s, %s, %s, %s, %s, %s, %s)", rows)


def _versions_clause(product):
    """把 grades_rows 限在一个产品上（grades_rows 自己没有 product 列）：去掉登记在别的产品下的模型。
    用"排除别的产品"而不是"只要这个产品"：旧库里可能有没登记过的版本的行，旧接口照样返回它们，这里也照样返回。
    带 -test 后缀的测试版本按去掉后缀的版本号归产品。product 为 None 时不限。"""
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
    """一个模型一天的评级，名次好的在前；grade = S A B C D 之一，或者 '-' 表示没评上级的。"""
    where, args = ["as_of = %s", "model_version = %s"], [as_of, model_version]
    if grade == "-":
        where.append("grade is null")
    elif grade:
        where.append("grade = %s")
        args.append(grade)
    return conn.execute(f"select ticker, grade, rank, percentile::float as percentile, reason from grades_rows "
                        f"where {' and '.join(where)} order by rank nulls last, ticker limit %s", (*args, limit)).fetchall()


def crosstab(conn, as_of, a, b):
    """[{grade_a, grade_b, n}]：两个模型在 as_of 都发布了的代码（空 = 没评上级）。"""
    return conn.execute(
        "select x.grade as grade_a, y.grade as grade_b, count(*)::int as n from grades_rows x "
        "join grades_rows y on y.as_of = x.as_of and y.ticker = x.ticker and y.model_version = %(b)s "
        "where x.as_of = %(d)s and x.model_version = %(a)s group by 1, 2", {"d": as_of, "a": a, "b": b}).fetchall()


def agreement(conn, a, b, first=None, last=None):
    """两个模型都发布了的每一天：两边都评上级的有几只、同档的比例、名次的相关系数（输入是名次，所以是秩相关）。
    旧的日子在前。"""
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
    """model_version 发布过评级行的日子，新的在前。

    从 job_runs 的发布记录里取（每个"日子 + 模型"最多一条，有索引），不在 grades_rows 上做 distinct：
    那张表一年就有上百万行，distinct 要扫一遍，Neon 上要 0.25 秒。grades_rows 只存发布了的运行，两边的日子一样。"""
    return [r["as_of"] for r in conn.execute("select as_of from job_runs where model_version = %s "
                                             "and published_seq is not null order by as_of desc limit %s",
                                             (model_version, limit)).fetchall()]


def rows_of(conn, as_of, model_version):
    """一次发布的全部评级行：{ticker: {grade, rank, percentile, reason}}。对比报告用。"""
    return {r["ticker"]: r for r in conn.execute(
        "select ticker, grade, rank, percentile::float as percentile, reason from grades_rows "
        "where as_of = %s and model_version = %s", (as_of, model_version)).fetchall()}
