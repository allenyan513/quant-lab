"""GET /api/notes: the research P0-P14 as a timeline, read from the two files
that already tell it - research/README.md (the roadmap table: what each
stage did, its core idea, its status) and docs/research-notes.md (each
stage's conclusions, kept as written). Nothing is copied: edit those files
and the page follows.

Each stage gets an outline (the bold heading of each numbered conclusion),
the full text as Markdown with relative links pointed at GitHub, which data
it used, and links to the pages that carry it on (a factor, a strategy)."""

from __future__ import annotations

import posixpath
import re
import subprocess

from fastapi import APIRouter

from qf import paths

router = APIRouter()
README = paths.ROOT / "research" / "README.md"
NOTES = paths.ROOT / "docs" / "research-notes.md"

# Which data each stage's numbers come from (research/README.md, the notes' own words).
DATA = {**{f"P{i}": "Kaggle 年度数据（2014–2018 的年报）" for i in range(6)},
        **{f"P{i}": "P6 月度面板（FMP，2021-01 起；P6 市值修正之后重跑）" for i in range(6, 10)},
        "P10": "P6 月度面板 + FMP 财报公告（EPS / 营收的实际和预期）",
        "P11": "P6 月度面板 + FMP 分析师评级变动",
        "P12": "P6 月度面板 + SEC EDGAR 财报 8-K 新闻稿",
        "P13": "qf 自己的数据仓库 data/qf/（从 P6 / P10 导入，FMP 每月更新）",
        "P14": "P6 月度面板 + Interactive Brokers 的每日 30 天 IV / HV（只有幸存者）"}

# The pages that carry a stage's conclusion on.
PAGES = {
    "P6": [("数据质量：手工判定的市值", "/data-quality"), ("股票池", "/universe")],
    "P7": [("因子研究：动量 12-1", "/factors/momentum_12_1"), ("因子研究：波动率", "/factors/volatility_12m")],
    "P8": [("因子研究：18 个因子", "/factors"), ("因子研究：投入资本回报率", "/factors/return_on_capital")],
    "P9": [("策略：ridge_factors（P9 的 Ridge）", "/strategies/ridge_factors")],
    "P10": [("因子研究：SUE", "/factors/sue"), ("策略：sue_large_caps", "/strategies/sue_large_caps"),
            ("策略：roc_large_caps（P10 第 7 条）", "/strategies/roc_large_caps")],
    "P13": [("策略", "/strategies"), ("回测", "/backtests"), ("模拟盘", "/paper")],
    "P14": [("数据质量：P14 挑出的假大公司", "/data-quality")],
}

HEAD = re.compile(r"^## (P\d+) 结论（`([^`]+)`）\s*$")
ITEM = re.compile(r"^(?:\*\*)?(\d+)\.\s+(?:\*\*)?(.+)$")
LINK = re.compile(r"\]\((?!https?://|#)([^)]+)\)")


def github() -> str | None:
    """https://github.com/<owner>/<repo>/blob/main/ from the origin remote."""
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=paths.ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
    except Exception:
        return None
    m = re.search(r"github\.com[:/]([^/]+)/(.+?)(?:\.git)?$", url)
    return f"https://github.com/{m.group(1)}/{m.group(2)}/blob/main/" if m else None


def absolute(md: str, folder: str, base: str | None) -> str:
    """Relative links (from `folder` in the repo) as GitHub links."""
    if base is None:
        return md
    return LINK.sub(lambda m: f"]({base}{posixpath.normpath(posixpath.join(folder, m.group(1)))})", md)


def plain(s: str) -> str:
    return re.sub(r"\*\*|`", "", s).strip()


def outline(body: str) -> list[str]:
    """Each numbered conclusion's heading: its bold text when that says
    something, else the sentence it starts."""
    out = []
    for line in body.splitlines():
        m = ITEM.match(line)
        if not m:
            continue
        rest = m.group(2)
        bold = re.match(r"(.+?)\*\*", rest)
        text = plain(bold.group(1)) if bold and len(plain(bold.group(1))) >= 8 else plain(rest)
        text = text.rstrip("：:")
        cut = text.find("。")
        text = text[: cut + 1] if 0 < cut < len(text) - 1 else text
        out.append(text if len(text) <= 90 else text[:88] + "…")
    return out


def roadmap(md: str) -> list[dict]:
    """The rows of research/README.md's table, the stage name carried down."""
    rows, stage = [], ""
    for line in md.splitlines():
        if not line.startswith("| ") or line.startswith("| 阶段") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6:
            continue
        stage = cells[0] or stage
        if not re.fullmatch(r"P\d+", cells[1]):
            continue
        folder = re.search(r"\(([^)]+)\)", cells[2])
        rows.append({"id": cells[1], "stage": stage, "folder": folder.group(1) if folder else plain(cells[2]),
                     "what": plain(cells[3]), "concept": plain(cells[4]), "status": cells[5]})
    return rows


def sections(md: str) -> tuple[dict[str, dict], dict[str, str]]:
    """research-notes.md cut at its `## ` headings: each stage's notes by id,
    and the other sections (阶段一总结) by title."""
    notes, other, cur, title, body = {}, {}, None, None, []

    def close():
        if cur:
            notes[cur["id"]] = {**cur, "body": "\n".join(body).strip()}
        elif title:
            other[title] = "\n".join(body).strip()

    for line in md.splitlines():
        if line.startswith("## "):
            close()
            m = HEAD.match(line)
            cur = {"id": m.group(1), "code": m.group(2)} if m else None
            title, body = (None if m else line[3:].strip()), []
        elif cur or title:
            body.append(line)
    close()
    return notes, other


@router.get("/notes")
def get_notes() -> dict:
    base = github()
    intro_md = NOTES.read_text()
    notes, other = sections(intro_md)
    stages = []
    for r in roadmap(README.read_text()):
        n = notes.get(r["id"])
        body = absolute(n["body"], "docs", base) if n else None
        stages.append({**r, "folder_url": f"{base}research/{r['folder']}" if base and r["folder"].startswith("p") else None,
                       "code": n["code"] if n else None, "outline": outline(n["body"]) if n else [],
                       "body": body, "data": DATA.get(r["id"]),
                       "pages": [{"label": a, "to": b} for a, b in PAGES.get(r["id"], [])]})
    summaries = {t: absolute(b, "docs", base) for t, b in other.items()}
    return {"stages": stages, "summaries": summaries, "github": base,
            "sources": ["research/README.md", "docs/research-notes.md"]}
