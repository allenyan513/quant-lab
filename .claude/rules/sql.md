---
paths:
  - "sql/**"
---

# 数据库迁移：`sql/`

数据库是 Neon 上的 `qclab` 库，网站也在读。迁移由 `quantlab/core/db.py` 的 `migrate` 在服务启动时执行。

- **只加新文件，已有的迁移文件一个字不改**，哪怕是改错字。要改表就再加一个迁移。
- 编号放在对应领域的号段里，接着这一段最大的号往下排：

| 号段 | 领域 |
|---|---|
| 001–004 | 从旧项目原样复制的表（不再加） |
| 005–009 | 运行记录 `job_runs` |
| 010–019 | 评级 `grades_*` |
| 020–029 | 实验登记 `experiments` |
| 030–039 | 数据检查和复核 `data_checks`、`data_reviews`、`data_issues` |
| 040–049 | 云上任务 |
| 050–059 | 后台界面 |

- 新的领域放不进上面任何一段：在上面的表里加一段，和迁移文件在同一个 PR 里。
- 加表、加列在 PR 说明的"风险"里写清楚；改已有列的含义、删列、删表，单独写出来，Allen 看过再合。
- 网站读的表（`grades_*`）和网站的约定（`quantlab/contracts/grades.py`）对不上会让线上出错：动这些表前先读 `quantlab/api/v1.py` 和 `tests/grades/test_legacy_golden.py`。
- 用到数据库的测试：有 `QUANTLAB_TEST_DATABASE_URL` 就用它，没有就用本机的 `initdb` 临时起一个，迁移会全部跑一遍。
