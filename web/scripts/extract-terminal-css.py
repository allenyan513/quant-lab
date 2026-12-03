"""Extract the Terminal part the console needs from quant-trading's globals.css (by line ranges, dropping site-specific selectors).

    python3 web/scripts/extract-terminal-css.py ~/Github/quant-trading/services/web/src/globals.css /tmp/terminal.body.css

The output is the part of web/src/design/terminal.css below the file header comment. The line ranges are from quant-trading commit c1f7bab4;
if globals.css there has changed, check RANGES before running.
"""
import re
import sys

SRC = sys.argv[1]
OUT = sys.argv[2]
with open(SRC) as f:
    lines = f.read().split("\n")

# (start, end) are 1-based line numbers, both inclusive
RANGES = [
    (1, 219),      # fonts, :root tokens, base styles
    (220, 319),    # App chrome (desktop nav of the top bar, mobile menu)
    (608, 693),    # nav links, tab strip
    (851, 1112),   # responsive grids, x-scroll, chip-row, cards-grid
    (1365, 1715),  # atoms (components/ui.tsx, tool-ui.tsx)
    (1716, 2095),  # page container and frame (public-chrome.tsx, chrome/*)
    (2096, 2302),  # static styles moved out of the repeated markers (only the generic ones kept)
    (2671, 2812),  # grade tiers (grade-tile, gbadge)
    (2813, len(lines)),  # utility classes (must be last)
]

DROP = re.compile(
    r"^\s*(\.island|\.app-search|\.search-|\.ai-btn|\.nav-write|\.app-signin|\.share|\.ph-actions|\.hub-|\.mrow|\.rb\b|\.rb-|"
    r"\.embed-|\.blog-|\.app-menu-write|\.app-menu-sub|\.acct-|\.ps\.ft-|\.ft-|\.bt-tk|\.light-|\.sl-item|\.iact-|\.own-strip|"
    r"\.cons-|\.nav-live|\.nav-drop|\.nav-mega|\.nav-chev|\.app-acc|\.app-menu-tool|\.dcf-|\.fin-|\.peer-|\.hf-help|\.prose-)"
)


def chunks(text):
    """Top-level blocks: (comments and blank lines before, the block itself). A block is a rule or an @ rule."""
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
    # the selector list has site-specific ones: drop only those, keep the rule
    return ",".join(kept).rstrip() + " {" + rest


pieces = []
for a, b in RANGES:
    text = "\n".join(lines[a - 1:b]) + "\n"
    blocks, tail = chunks(text)
    for pre, block in blocks:
        k = keep(block)
        if k is None:
            # keep section titles (/* ===== ... */), drop comments that only explain deleted rules
            heads = re.findall(r"/\* =====.*?\*/", pre, re.S)
            pieces.append("\n".join(heads) + ("\n" if heads else ""))
            continue
        pieces.append(pre + k)
    pieces.append(tail)

css = "".join(pieces)
css = css.replace('url("/fonts/', 'url("./fonts/')
css = re.sub(r"\n{3,}", "\n\n", css)
with open(OUT, "w") as f:
    f.write(css)
print(len(css.splitlines()), "lines")
