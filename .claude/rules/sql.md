---
paths:
  - "sql/**"
---

# 数据库迁移：`sql/`

数据库是 Neon 上的 `qclab` 库，网站也在读。迁移由 `quantlab/core/db.py` 的 `migrate` 在服务启动时执行。

- **只加新文件，已有的迁移文件一个字不改**，哪怕是改错字。要改表就再加一个迁移。
- **编号接着最大的往下排**：看 `sql/` 里最大的编号，下一个加一。不分号段。
- 已有文件的编号也不改：线上库的 `schema_migrations` 按编号记着执行过哪些，改了编号会让它们再执行一遍。
- **队员账号 `qclab_member`**：新表自动能读（默认权限）。要队员写的表，在迁移里单独授权，而且要能在测试的临时库里跑
  （那里没有这个角色）：`do $$ begin if exists (select from pg_roles where rolname = 'qclab_member') then grant insert on … to qclab_member; end if; end $$;`
  成员名单这类不该给队员看的表，迁移里 `revoke all on … from qclab_member`。
- 加表、加列在 PR 说明的"风险"里写清楚；改已有列的含义、删列、删表，单独写出来，Allen 看过再合。
- 网站读的表（`grades_*`）和网站的约定（`quantlab/sweetvaluelab/contracts/grades.py`）对不上会让线上出错：动这些表前先读 `quantlab/sweetvaluelab/v1.py` 和 `tests/sweetvaluelab/test_legacy_golden.py`。
- 用到数据库的测试：有 `QUANTLAB_TEST_DATABASE_URL` 就用它，没有就用本机的 `initdb` 临时起一个，迁移会全部跑一遍。
