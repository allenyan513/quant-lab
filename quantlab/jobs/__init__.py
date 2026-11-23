"""每日流水线和云上任务。

    daily.py     每日流水线：更新数据 → 检查 → 因子 → 评级 → 发布。每一步是注入进来的函数（Deps）
    steps.py     每一步的真实现（把数据、因子、评级的函数装进 Deps）
    watchdog.py  截止检查
    alerts.py    告警：一行约定格式的日志
    gcs.py       在挂载的存储桶上写数据仓库
    cli.py       python -m quantlab.jobs …、ql job …
"""
