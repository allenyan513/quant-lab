# blog/

画图脚本：生成 ligangyan.com 上《量化选股学习笔记》（六）到（九）的配图，图片直接写进博客仓库 `~/Github/ligangyan-com-2026/src/content/blog/_images/<slug>/`。从这个文件夹运行：`../../.venv/bin/python blog9_charts.py`。

`fix_bold.py <文章.md>`：把 `**…。**汉字` 这类不会渲染成粗体的写法改成 `**…**。汉字`（CommonMark 的规则：中文标点旁边的 `**` 需要空格才能闭合）。发布前跑一遍。
