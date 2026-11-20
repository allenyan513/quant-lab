"""每日流水线和云上任务（M5，docs/milestones/M5-cloud-ops.md）。

    daily.py     每日流水线：更新数据 → 检查 → 因子 → 评级 → 发布。每一步是注入进来的函数（Deps）
    steps.py     每一步的真实现（唯一导入别的里程碑的文件，都在函数内部导入）
    watchdog.py  截止检查
    alerts.py    告警：一行约定格式的日志
    gcs.py       在挂载的存储桶上写数据仓库
    cli.py       python -m quantlab.jobs …、ql job …
"""
