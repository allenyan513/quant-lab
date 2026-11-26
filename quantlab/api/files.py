"""只读的数据入口：没有谷歌云账号的机器（队员的笔记本）从这里读正本（Allen 2026-11-25）。

    GET /files/<路径>        下载正本里的一个文件（一块一块转发，不整个放进内存）
    GET /files?prefix=<目录>  列出正本里一个目录下的文件：{"names": [...]}

要 `Authorization: Bearer <QCLAB_READ_TOKEN>`（或 QCLAB_API_TOKEN）。只能读：这里没有任何写的接口，
本机的 HttpRemote（quantlab/data/sync.py）也一律拒绝写。所以把正本配成这个入口的机器，怎么跑命令都改不了线上的数据。

能读的只有 CURRENT 和 manifests/、core/、features/、models/、runs/、results/ 下的文件；raw/（FMP 的原始响应，大，研究用不到）不给。
results/ 是策略每天的结果（quantlab/outputs.py）：外面的项目（sweetvaluelab）也用只读令牌从这里读。
正本：服务配了 QUANTLAB_DATA_ORIGIN（线上是 gs://桶）就读它；没配（本机开发）读本地的数据目录。
"""
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from quantlab.data import sync

PREFIXES = ("manifests/", "core/", "features/", "models/", "runs/", "results/")


def allowed(rel: str) -> bool:
    """这个路径能不能读：CURRENT，或者上面几个目录下面的东西；不许 .. 和绝对路径。"""
    parts = PurePosixPath(rel).parts
    if not rel or rel.startswith("/") or ".." in parts or "\\" in rel:
        return False
    return rel == "CURRENT" or rel.startswith(PREFIXES)


def build(settings, remote: sync.Remote | None = None) -> APIRouter:
    """remote：正本，测试里传自己的；默认按 settings 打开（用到时才打开）。"""
    router = APIRouter()
    cached: list[sync.Remote] = [remote] if remote is not None else []

    def origin() -> sync.Remote:
        if not cached:
            spec = settings.data_origin
            cached.append(sync.remote_of(spec) if spec else sync.LocalRemote(Path(settings.data_root)))
        return cached[0]

    @router.get("/files")
    def names(prefix: str = Query(...)):
        if not allowed(prefix):
            raise HTTPException(404, f"cannot list {prefix}")
        return {"names": origin().names(prefix)}

    @router.get("/files/{rel:path}")
    def read(rel: str):
        if not allowed(rel):
            raise HTTPException(404, f"not found: {rel}")
        chunks = origin().stream(rel)
        try:
            first = next(chunks)               # 先取第一块：文件不存在要回 404，不能等响应已经开始了才发现
        except FileNotFoundError:
            raise HTTPException(404, f"not found: {rel}") from None
        except StopIteration:
            first = b""

        def body():
            yield first
            yield from chunks

        # 不写 Content-Length：分块传输，Cloud Run 对这种响应没有 32 MB 的上限。完整性靠清单里的 sha256 核对
        return StreamingResponse(body(), media_type="application/octet-stream")

    return router
