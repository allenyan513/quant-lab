"""Command-line output in one shape: a status line, blocks of aligned label/value rows, numbered next steps.

    ✓ Created strategy short_14

      Files   main.py  README.md  config.json
      Author  Ligang Yan

    Next
      1. Write your idea in  strategies/short_14/main.py
      2. Run a backtest:     uv run ql backtest short_14

      Folder     strategies/short_14/
      Dashboard  http://localhost:5173/dashboard/strategy/short_14
                 (needs ./scripts/dev.sh running)

A table (ql list): a bold header, columns as wide as their widest cell, the last one cut with … to the terminal width.

Where things are (Folder, Dashboard) always comes last, right above the prompt, so it is the first thing in sight.

Colour (green ✓, red ✗, bold titles, dim notes) only when the output is a terminal, so files, pipes and tests get plain text.
Every function takes `out` (default: sys.stdout at call time, so pytest's capsys sees it).

Progress: a one-line bar redrawn in place on stderr while a long loop runs (ql backtest), cleared when done;
nothing at all when stderr is not a terminal.

      Backtest  ██████████░░░░░░░░░░  1250/2993  2019-12-18  57s, ~1m 20s left
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

_GREEN, _RED, _BOLD, _DIM, _RESET = "\033[32m", "\033[31m", "\033[1m", "\033[2m", "\033[0m"
INDENT = "  "


def _out(out):
    return out or sys.stdout


def _paint(text: str, code: str, out) -> str:
    isatty = getattr(out, "isatty", None)
    return f"{code}{text}{_RESET}" if isatty and isatty() else text


def status(ok: bool, title: str, detail: str = "", out=None) -> None:
    """The first line: ✓ or ✗, the title in bold, then a detail such as the run id."""
    out = _out(out)
    mark = _paint("✓", _GREEN, out) if ok else _paint("✗", _RED, out)
    print(f"{mark} {_paint(title, _BOLD, out)}" + (f"  {detail}" if detail else ""), file=out)


def fields(rows, out=None, right: bool = False) -> None:
    """A blank line, then one row per (label, value) or (label, value, note), labels padded to one width.
    Rows whose value is None or "" are skipped. The note goes dim on the next line, under the value.
    right=True right-aligns the values (numbers such as the statistics)."""
    out = _out(out)
    rows = [r for r in rows if r[1] not in (None, "")]
    if not rows:
        return
    width = max(len(r[0]) for r in rows)
    vwidth = max(len(str(r[1])) for r in rows) if right else 0
    print(file=out)
    for label, value, *note in rows:
        value = f"{value!s:>{vwidth}}" if right else str(value)
        print(f"{INDENT}{label:<{width}}  {value}", file=out)
        if note and note[0]:
            print(f"{INDENT}{'':<{width}}  {_paint(note[0], _DIM, out)}", file=out)


def table(columns, rows, out=None) -> None:
    """Rows under a bold header, each column as wide as its widest cell; columns are (title, "<" or ">"). The last column is cut
    with … to fit the terminal's width, so a long description never wraps under the next row. A cell "-" is dim (nothing there)."""
    import shutil
    out = _out(out)
    rows = [[str(c) for c in r] for r in rows]
    widths = [max([len(t)] + [len(r[i]) for r in rows]) for i, (t, _) in enumerate(columns)]
    room = max(20, shutil.get_terminal_size((100, 24)).columns - sum(widths[:-1]) - 2 * (len(columns) - 1) - 1)
    widths[-1] = min(widths[-1], room)

    def line(cells, paint=None):
        parts = []
        for i, ((_, align), cell, w) in enumerate(zip(columns, cells, widths, strict=True)):
            if i == len(columns) - 1:
                cell = cell if len(cell) <= w else cell[:w - 1] + "…"
            text = f"{cell:{align}{w}}" if i < len(columns) - 1 else cell
            parts.append(_paint(text, paint or _DIM, out) if paint or cell == "-" else text)
        return "  ".join(parts)
    print(line([t for t, _ in columns], _BOLD), file=out)
    for r in rows:
        print(line(r), file=out)


def steps(items, title: str = "Next", out=None) -> None:
    """A blank line, the title, then numbered (what to do, the command or file) pairs with the second column aligned."""
    out = _out(out)
    width = max(len(what) for what, _ in items)
    print(f"\n{_paint(title, _BOLD, out)}", file=out)
    for i, (what, how) in enumerate(items, 1):
        print(f"{INDENT}{i}. {what:<{width}}  {how}", file=out)


def lines(title: str, text_lines, out=None) -> None:
    """A blank line, the title, then the lines indented and dim (e.g. the last lines of a log)."""
    out = _out(out)
    print(f"\n{_paint(title, _BOLD, out)}", file=out)
    for line in text_lines:
        print(f"{INDENT}{_paint(line, _DIM, out)}", file=out)


def rel(path, folder: bool = False) -> str:
    """The path relative to the current directory when it is under it (shorter, no wrapping); a folder ends with /."""
    p = Path(path)
    try:
        p = p.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        pass
    return f"{p}/" if folder else str(p)


class Progress:
    """Call it as on_day(done, total, day) after each step; it redraws at most every `every` seconds (and on the last step).
    Time left = time so far × steps left / steps done (a backtest's days take about the same time each).
    clear() wipes the line: call it before printing anything else while the bar is up, and when the loop ends."""

    WIDTH = 20

    def __init__(self, label: str, out=None, every: float = 0.1):
        self.out = out or sys.stderr
        self.label, self.every = label, every
        self.on = bool(getattr(self.out, "isatty", None) and self.out.isatty())
        self.started = time.monotonic()
        self.last = float("-inf")
        self.shown = False

    def __call__(self, done: int, total: int, day=None) -> None:
        now = time.monotonic()
        if not self.on or total <= 0 or (done < total and now - self.last < self.every):
            return
        self.last = now
        filled = round(self.WIDTH * done / total)
        elapsed = now - self.started
        when = f"  {day}" if day is not None else ""
        timing = _duration(elapsed)
        if done >= max(1, total // 50):                    # the first steps carry the warm-up: estimate from 2% on
            timing += f", ~{_duration(elapsed * (total - done) / done)} left"
        timing = _paint(timing, _DIM, self.out)
        self.out.write(f"\r\033[K{INDENT}{self.label}  {'█' * filled}{'░' * (self.WIDTH - filled)}  {done}/{total}{when}  {timing}")
        self.out.flush()
        self.shown = True

    def clear(self) -> None:
        if self.shown:
            self.out.write("\r\033[K")
            self.out.flush()
            self.shown = False


def _duration(seconds: float) -> str:
    s = round(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {s % 3600 // 60:02d}m"
