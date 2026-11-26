"""sweetvaluelab.com 的评级：长期评级 grades 和短期评级 grades_short 是同一套代码，用 product 区分。

**这一整个目录要交给 quant-trading（sweetvaluelab 的项目）**（Allen 2026-11-26）：quant-lab 是通用的量化平台，
只出每个策略每天的结果（quantlab/outputs.py，桶里的 results/<策略ID>/<日期>.json）；分五档、发布、/v1、
"发布出去不再变"的承诺都是网站自己的业务。交接前这里照常运行；平台只在几个接线点碰它
（tests/test_boundary.py 的 WIRING），交接完连同接线点一起删掉。交接的步骤和网站要改什么：HANDOFF.md。

    products.py  评级产品的登记表（长期、短期；换档上限、/v1 挂在哪、成绩的期限）
    contracts/   和网站的约定：输出格式 grades.py（从旧项目原样复制，一个字不改）、内容哈希 payload.py

    daily.py     grade_day、validate：因子表的一天 → 发布的内容（纯函数）
    publish.py   publish：写进数据库，判重、判冲突
    job.py       plan、run_model：给一个版本算一天并发布（每日流水线调的就是它）
    admin.py     版本：登记、发布（换当前版本）
    store.py     grades_ 开头的几张表
    compare.py   两次发布的对比报告（接管线上时用）
    cli.py       ql grades、ql versions
    v1.py        /v1、/v1/short：网站读评级的接口
    scores.py    版本的成绩：发布出去的评级等答案揭晓后对一遍（version_scores）
    watchdog.py  截止检查：当前版本到点没发布就告警
    console/     后台里评级、版本和成绩的接口
    testing.py   假的评级内容和数据库记录（测试、本地开发用）
"""
from quantlab.core import NY

from . import products as registry

PRODUCTS = registry.keys()          # 评级产品的登记表在 products.py
TEST_SUFFIX = "-test"            # 测试运行的版本号后缀：不进网站的拉取列表，不占正式版本的位置

__all__ = ["NY", "PRODUCTS", "TEST_SUFFIX"]
