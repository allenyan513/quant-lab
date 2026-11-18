"""QC 写法的入口：策略文件开头的 `from AlgorithmImports import *`。

真正的内容由 M3（引擎）提供，到时这个文件只剩一行 `from quantlab.engine.exports import *`。
在那之前导入它会得到下面这个明确的报错。
"""
raise ImportError("AlgorithmImports 由 M3（引擎）提供，还没有实现。见 docs/milestones/M3-engine.md")
