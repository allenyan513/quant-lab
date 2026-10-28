"""The pages in web/ for `python -m qf web`: built when they are out of date,
or served live by Vite next to the api in --dev.

    qf web          builds web/dist/ first if web/src/ (or the config) is newer, then serves it
    qf web --dev    the api with reload on :8000 and `pnpm --dir web dev` on :5173, one Ctrl-C for both

The browser cannot run web/src/'s TypeScript: `pnpm build` compiles it into
web/dist/, which the api sends as it is. dist/ is not in git, so a pull or
an edit leaves it behind - this is the check that catches that.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from qf import paths

WEB = paths.ROOT / "web"
# What the built pages are made from: newer than dist/index.html = rebuild.
SOURCES = ("src", "public", "index.html", "package.json", "pnpm-lock.yaml", "vite.config.ts", "tsconfig.json")
DEV_PORT = 5173                     # web/vite.config.ts


def _newest(path: Path) -> float:
    if path.is_dir():
        return max((f.stat().st_mtime for f in path.rglob("*") if f.is_file()), default=0.0)
    return path.stat().st_mtime if path.exists() else 0.0


def stale(web: Path = WEB) -> str | None:
    """Why web/dist/ needs building, or None if it is up to date."""
    built = web / "dist" / "index.html"
    if not built.exists():
        return "web/dist/ 还没有构建"
    newer = [s for s in SOURCES if _newest(web / s) > built.stat().st_mtime]
    return f"{', '.join(newer)} 比 web/dist/ 新" if newer else None


def _pnpm() -> str:
    found = shutil.which("pnpm")
    if found is None:
        raise SystemExit("找不到 pnpm：装上以后再跑（https://pnpm.io/installation），或者用 --no-build 只用现有的 web/dist/")
    return found


def build(web: Path = WEB) -> None:
    """pnpm install (first time only) and pnpm build; a failed build stops here
    rather than serving pages that no longer match the code."""
    pnpm = _pnpm()
    if not (web / "node_modules").exists():
        subprocess.run([pnpm, "--dir", str(web), "install", "--frozen-lockfile"], check=True)
    if subprocess.run([pnpm, "--dir", str(web), "build"]).returncode != 0:
        raise SystemExit("页面构建失败（上面是 tsc / vite 的报错）：修好再启动，或者 --no-build 先用旧的 web/dist/")


def dev_server(api_port: int, web: Path = WEB) -> subprocess.Popen:
    """`pnpm --dir web dev` in the background, its /api sent to this api's port."""
    pnpm = _pnpm()
    if not (web / "node_modules").exists():
        subprocess.run([pnpm, "--dir", str(web), "install", "--frozen-lockfile"], check=True)
    return subprocess.Popen([pnpm, "--dir", str(web), "dev"], env={**os.environ, "QF_API_PORT": str(api_port)})


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
