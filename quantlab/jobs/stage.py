"""首次装载：只把数据目录的当前版本整理出来，传到桶里（deploy/cutover.md 第 4 步）。

本机的数据目录里攒着历次装载留下的旧版本文件（2026-11-19：目录 26 GB，当前版本只用到约 0.6 GB）。
桶里只要当前版本：它引用的数据文件和原始响应、它的清单、CURRENT，再加 FMP 的流量账本。

    ql job stage <目标目录>          在目标目录里用硬链接摆好这些文件（不占额外的磁盘；跨磁盘时改成复制）
    gcloud storage rsync -r --exclude='^CURRENT$' <目标目录> gs://<桶>
    gcloud storage cp <目标目录>/CURRENT gs://<桶>/CURRENT          最后才切换

只读源目录，不改它。
"""
import json
import os
import shutil
from pathlib import Path

LEDGER = "raw/fmp/_usage.json"           # M1 的 FMP 流量账本，跨运行累计


def stage(src: str | Path, dst: str | Path) -> dict:
    """把 src 的当前版本摆到 dst（dst 必须不存在或是空的）。返回 {"version", "files", "bytes"}。"""
    src, dst = Path(src), Path(dst)
    if dst.exists() and any(dst.iterdir()):
        raise FileExistsError(f"{dst} 不是空的，换一个目录")
    version = (src / "CURRENT").read_text().strip()
    manifest_rel = f"manifests/{version}.json"
    manifest = json.loads((src / manifest_rel).read_text())
    rels = [manifest_rel]
    rels += [p["path"] for t in manifest["tables"].values() for p in t["partitions"].values()]
    rels += list(manifest.get("raw", []))
    if (src / LEDGER).exists():
        rels.append(LEDGER)
    size = 0
    for rel in rels:
        size += _place(src / rel, dst / rel)
    (dst / "CURRENT").write_text(version)            # 最后写：和数据目录自己的规矩一样
    return {"version": version, "files": len(rels) + 1, "bytes": size}


def _place(a: Path, b: Path) -> int:
    if not a.exists():
        raise FileNotFoundError(f"清单引用的 {a} 不存在：数据目录不完整，先别传")
    b.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(a, b)
    except OSError:                                  # 跨磁盘、文件系统不支持硬链接
        shutil.copy2(a, b)
    return a.stat().st_size
