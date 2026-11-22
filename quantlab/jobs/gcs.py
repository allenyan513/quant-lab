"""在挂载的存储桶上写数据仓库。

Cloud Run 把桶挂成一个目录（Cloud Storage FUSE）。读走挂载的目录没问题；写有两个要注意的地方：

1. 没有原子改名。本地的"写临时文件再改名"在桶上是复制再删除，中间状态别人看得见。所以这里不走挂载，
   直接用 google-cloud-storage 上传对象：一个对象的上传本身是原子的。
2. CURRENT 的切换要防并发。读出 CURRENT 这个对象的内容和代数（generation），内容还是"打开时的版本"才写，
   而且写的时候带条件"代数没变"。不满足就是有别人改过：抛 StoreConflict，什么都不改。

数据文件和清单的名字里带内容的哈希，同名就是同样的内容，所以"已经有了就不写"用条件"代数为 0"（对象不存在）
一步做到，不用先查。

装上：install(settings)。数据目录是挂载的桶（settings.data_bucket 有值）时，任务启动时调一次，
之后 quantlab.data.store 的写入都走这里。服务（api-quant-lab）只读，不装。
"""
from pathlib import Path

from google.api_core.exceptions import NotFound, PreconditionFailed

from quantlab.contracts.errors import StoreConflict

CHUNK = 8 * 1024 * 1024              # 大于 8 MB 的文件分块上传
UPLOAD_TIMEOUT = 600                 # 每一次请求（一块）最多等 10 分钟


class BucketWriter:
    """把数据目录 root 下的路径写成桶里的对象：对象名 = prefix + 相对 root 的路径。
    bucket：google.cloud.storage.Bucket（测试里传假的，只用到 blob(name)、get_blob(name)）。"""

    def __init__(self, root: str | Path, bucket, prefix: str = ""):
        self.root = Path(root).absolute()
        self.bucket = bucket
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""

    def name(self, path: str | Path) -> str:
        try:
            rel = Path(path).absolute().relative_to(self.root)
        except ValueError:
            raise ValueError(f"{path} 不在数据目录 {self.root} 下面，不能写进桶") from None
        return self.prefix + rel.as_posix()

    def put(self, path, data: bytes, overwrite: bool = False) -> None:
        """写一个对象。overwrite=False：已经有了就不写（同名 = 同内容）。
        大文件分块上传（可续传：网络慢也不会整块超时，断了按块重试）。2026-11-22 从家里传一年的因子表，
        整块上传 120 秒超时失败过。"""
        blob = self.bucket.blob(self.name(path))
        if len(data) > CHUNK:
            blob.chunk_size = CHUNK
        if overwrite:
            blob.upload_from_string(data, timeout=UPLOAD_TIMEOUT)
            return
        try:
            blob.upload_from_string(data, if_generation_match=0, timeout=UPLOAD_TIMEOUT)
        except PreconditionFailed:
            pass                                    # 已经有了：内容相同

    def swap(self, path, data: bytes, expect: str) -> None:
        """切换 CURRENT：它现在的内容是 expect 才写，并且带条件"代数没变"。否则抛 StoreConflict。"""
        name = self.name(path)
        blob = self.bucket.get_blob(name)
        if blob is None:
            raise StoreConflict(f"桶里没有 {name}：数据目录还没有初始化，或者被删了")
        generation = blob.generation
        try:
            current = blob.download_as_bytes(if_generation_match=generation).decode().strip()
        except (PreconditionFailed, NotFound):
            raise StoreConflict(f"{name} 在读的时候被别人改了") from None
        if current != expect:
            raise StoreConflict(f"打开时的版本是 {expect}，现在 CURRENT 是 {current}")
        try:
            self.bucket.blob(name).upload_from_string(data, if_generation_match=generation)
        except PreconditionFailed:
            raise StoreConflict(f"切换 {name} 时它被别人改了（代数不再是 {generation}）") from None

    def current(self, root: str | Path | None = None) -> str:
        """数据目录 root（默认就是挂载的那个）的 CURRENT 现在指向的版本。直接从存储接口读，不走挂载：
        刚提交的新版本，挂载的目录可能过几秒才看得见。"""
        name = self.name(Path(root or self.root) / "CURRENT")
        blob = self.bucket.get_blob(name)
        if blob is None:
            raise FileNotFoundError(f"桶里没有 {name}：数据目录还没有初始化")
        return blob.download_as_bytes().decode().strip()


def install(settings, bucket=None) -> BucketWriter | None:
    """数据目录是挂载的桶时，让 quantlab.data.store 的写入改走存储接口。返回装上的 writer；本地返回 None。
    QUANTLAB_DATA_BUCKET 可以写成 "桶名" 或 "桶名/前缀"。bucket：测试里传假的。"""
    if not settings.data_bucket:
        return None
    from quantlab.data import store as store_mod
    name, _, prefix = settings.data_bucket.removeprefix("gs://").partition("/")
    if bucket is None:
        from google.cloud import storage  # 只有真的在桶上时才导入、才建客户端
        bucket = storage.Client(project=settings.gcp_project).bucket(name)
    writer = BucketWriter(settings.data_root, bucket, prefix)
    store_mod._writer = writer
    return writer


def uninstall() -> None:
    from quantlab.data import store as store_mod
    store_mod._writer = None
