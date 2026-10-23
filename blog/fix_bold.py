"""Move punctuation out of **bold** spans where CommonMark would not close
(or open) them: a closing ** after punctuation must be followed by space or
punctuation; an opening ** before punctuation must follow space or
punctuation. Chinese text has no spaces, so '。**代码' stays unrendered."""
import re
import sys
import unicodedata


def punct(c: str) -> bool:
    return unicodedata.category(c)[0] in "PS"


def fix_line(line: str) -> tuple[str, int]:
    out, pos, n = [], 0, 0
    for m in re.finditer(r"\*\*(.+?)\*\*", line):
        body, start, end = m.group(1), m.start(), m.end()
        prev = line[start - 1] if start > 0 else " "
        nxt = line[end] if end < len(line) else " "
        lead = trail = ""
        if punct(body[-1]) and not (nxt.isspace() or punct(nxt)):
            if body[-1] in ")）" and ("(" in body or "（" in body):   # keep a bracket group whole
                cut = max(body.rfind("("), body.rfind("（"))
            else:
                cut = len(body) - 1          # one mark is enough: ** is then followed by punctuation
            body, trail = body[:cut], body[cut:]
        if body and punct(body[0]) and not (prev.isspace() or punct(prev)):
            lead, body = body[:1], body[1:]  # one mark: ** then follows punctuation
        if lead or trail:
            n += 1
        out.append(line[pos:start] + lead + f"**{body}**" + trail)
        pos = end
    out.append(line[pos:])
    return "".join(out), n


for path in sys.argv[1:]:
    text = open(path, encoding="utf-8").read().split("\n")
    total, fixed = 0, []
    for line in text:
        new, n = fix_line(line)
        total += n
        fixed.append(new)
    open(path, "w", encoding="utf-8").write("\n".join(fixed))
    print(f"{path}: {total} bold spans fixed")
