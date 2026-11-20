"""从 quant-trading 的 globals.css 里取出后台要用的 Terminal 部分（按行号段 + 去掉网站专属的选择器）。

    python3 web/scripts/extract-terminal-css.py ~/Github/quant-trading/services/web/src/globals.css /tmp/terminal.body.css

输出的是 web/src/design/terminal.css 文件头注释以下的部分。行号段是 quant-trading 提交 c1f7bab4 的；
那边的 globals.css 变了，先核对 RANGES 再跑。
"""
import re
import sys

SRC = sys.argv[1]
OUT = sys.argv[2]
lines = open(SRC).read().split("\n")

# (起, 止) 都是 1 起的行号，含两端
RANGES = [
    (1, 219),      # 字体、:root token、基础样式
    (220, 319),    # App chrome（顶栏的桌面导航、手机菜单）
    (608, 693),    # 导航链接、标签条
    (851, 1112),   # 响应式网格、x-scroll、chip-row、cards-grid
    (1365, 1715),  # 原子（components/ui.tsx、tool-ui.tsx）
    (1716, 2095),  # 页面容器和外框（public-chrome.tsx、chrome/*）
    (2096, 2302),  # 从重复标记里移出来的静态样式（只留通用的）
    (2671, 2812),  # 评级档位（grade-tile、gbadge）
    (2813, len(lines)),  # 工具类（必须在最后）
]

DROP = re.compile(
    r"^\s*(\.island|\.app-search|\.search-|\.ai-btn|\.nav-write|\.app-signin|\.share|\.ph-actions|\.hub-|\.mrow|\.rb\b|\.rb-|"
    r"\.embed-|\.blog-|\.app-menu-write|\.app-menu-sub|\.acct-|\.ps\.ft-|\.ft-|\.bt-tk|\.light-|\.sl-item|\.iact-|\.own-strip|"
    r"\.cons-|\.nav-live|\.nav-drop|\.nav-mega|\.nav-chev|\.app-acc|\.app-menu-tool|\.dcf-|\.fin-|\.peer-|\.hf-help|\.prose-)"
)


def chunks(text):
    """顶层的块：(前面的注释和空行, 块本身)。块是一条规则或一个 @ 规则。"""
    out, i, n, pre = [], 0, len(text), ""
    while i < n:
        if text.startswith("/*", i):
            j = text.index("*/", i) + 2
            pre += text[i:j]
            i = j
            continue
        if text[i].isspace():
            pre += text[i]
            i += 1
            continue
        start, depth = i, 0
        while i < n:
            if text.startswith("/*", i):
                i = text.index("*/", i) + 2
                continue
            c = text[i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        out.append((pre, text[start:i]))
        pre = ""
    return out, pre


def keep(block):
    if block.startswith("@media"):
        head, body = block.split("{", 1)
        body = body.rsplit("}", 1)[0]
        inner, tail = chunks(body)
        kept = [(p, k) for p, b in inner if (k := keep(b)) is not None]
        if not kept:
            return None
        return head + "{" + "".join(p + b for p, b in kept) + tail.rstrip() + "\n}"
    if block.startswith("@"):
        return block
    selectors, rest = block.split("{", 1)
    parts = [s for s in selectors.split(",") if s.strip()]
    kept = [s for s in parts if not DROP.match(s)]
    if not kept:
        return None
    if len(kept) == len(parts):
        return block
    # 选择器列表里有网站专属的：只去掉那几个，规则留下
    return ",".join(kept).rstrip() + " {" + rest


pieces = []
for a, b in RANGES:
    text = "\n".join(lines[a - 1:b]) + "\n"
    blocks, tail = chunks(text)
    for pre, block in blocks:
        k = keep(block)
        if k is None:
            # 留下段落标题（/* ===== … */），丢掉只说明被删规则的注释
            heads = re.findall(r"/\* =====.*?\*/", pre, re.S)
            pieces.append("\n".join(heads) + ("\n" if heads else ""))
            continue
        pieces.append(pre + k)
    pieces.append(tail)

css = "".join(pieces)
css = css.replace('url("/fonts/', 'url("./fonts/')
css = re.sub(r"\n{3,}", "\n\n", css)
open(OUT, "w").write(css)
print(len(css.splitlines()), "lines")
