"""研究（M2）：尺子、评估器、读表接口、实验登记。

    panel.py        面板和答案（load_panel）。这里是平台里少数允许"看未来"的地方：答案要用评级日之后的价格
    grading.py      尺子：分档、主指标、过线规则、随机基准、evaluation.json
    short.py        短期评级的附加规则
    evaluate.py     评估器：一次回测的评级 → evaluation.json
    read.py         给 notebook 用的读表接口
    experiments.py  实验登记（experiments 表、runs/<run_id>/）
    plots.py        图（要 matplotlib，只在研究环境里用）
    cli.py          ql study …

看未来的读取一律用 DataPortal(store, as_of=None)。因子、模型、算法里不允许这样读（契约 K4）。
"""
