"""评级产品：长期评级 grades 和短期评级 grades_short 是同一套代码，用 product 区分。

    daily.py     grade_day、validate：因子表的一天 → 发布的内容（纯函数）
    publish.py   publish：写进数据库，判重、判冲突
    job.py       plan、run_model：给一个版本算一天并发布（每日流水线调的就是它）
    admin.py     版本：登记、发布（换当前版本）
    store.py     grades_ 开头的几张表
    compare.py   两次发布的对比报告（接管线上时用）
    cli.py       ql grades、ql versions
"""
from quantlab.core import NY
from quantlab.products import registry

PRODUCTS = registry.keys()          # 策略的登记表在 quantlab/products/registry.py
TEST_SUFFIX = "-test"            # 测试运行的版本号后缀：不进网站的拉取列表，不占正式版本的位置

__all__ = ["NY", "PRODUCTS", "TEST_SUFFIX"]
