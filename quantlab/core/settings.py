"""配置。平台读的每一个环境变量都在这里，别处不碰 os.environ。

    QUANTLAB_DATA            数据目录（本地盘）。默认 <仓库>/data；云上是 /tmp/quantlab-data
    QUANTLAB_DATA_ORIGIN     数据的正本。配了，数据目录就是它的缓存（quantlab/data/mirror.py）。云上是 gs://桶（能写）；
                             本机可以是 gs://桶，也可以是线上服务的地址 https://…（只读的数据入口，不要谷歌云账号）
    QCLAB_DATABASE_URL       Postgres（Neon 的 qclab 库）。沿用线上服务已经配好的变量名
    QCLAB_API_TOKEN          接口的令牌（网站、命令行、Web 界面共用）。没配 = 本地不校验
    QCLAB_NEON_AUTH_URL      Neon Auth 的地址（和 sweetvaluelab.com 共用的账号）。配了，后台认它发的 JWT（quantlab/api/identity.py）
    QCLAB_INVITE_CODE        邀请码：第一次进实验室后台要填。没配 = 谁都加入不了（已经是成员的照常）
    QCLAB_ADMIN_EMAILS       这些邮箱加入时是 admin（逗号分隔），别人是 member
    QCLAB_READ_TOKEN         只读数据入口 /files 的令牌（quantlab/api/files.py）。线上服务配了就认它（也认 QCLAB_API_TOKEN）；
                             本机的正本是 https:// 的数据入口时，用它去下载
    FMP_API_KEY              FMP 的密钥
    QUANTLAB_FMP_RATE        每分钟最多调用 FMP 几次（默认 120）
    QUANTLAB_FMP_BUDGET_GB   FMP 30 天滚动流量的上限，超了就停（默认 10）
    QUANTLAB_CODE_VERSION    代码版本。没配（或者是镜像里的默认值 dev）时：云上取 K_REVISION，本地取 git
    K_REVISION               Cloud Run 自动设置：这个修订版本的名字（如 api-quant-lab-00003-abc）。在控制台里能查到它用的镜像和提交
    CLOUD_RUN_EXECUTION      Cloud Run Job 自动设置，记在每条运行记录上
    QUANTLAB_GCP_PROJECT     没配 = 本地模式，任务用子进程跑
    QUANTLAB_GCP_REGION      默认 us-east1
    QUANTLAB_ENV_FILE        从哪个文件补环境变量。没设 = <仓库>/.env；设成空 = 不读文件；设成路径 = 读那个文件

**`.env` 文件**（2026-11-21，2026-11-25 改成两层）：load() 不带参数时依次读
    1. `.env.dev`：进 git，只放低权限的值——开发库（Neon 的 dev 分支）、只读的数据入口和它的令牌。拉下项目就能用
    2. `.env`（或 QUANTLAB_ENV_FILE 指的文件，例如 .env.prod）：不进 git，个人的值，盖过 `.env.dev`
    3. 真正的环境变量：盖过文件（它不是空的话）
文件只在本机有：镜像里没有（.dockerignore 是白名单），云上全靠服务的环境变量；
测试里一律不读（tests/conftest.py 把 QUANTLAB_ENV_FILE 设成空：两层都不读），所以测试碰不到开发库和线上库。
文件的写法见仓库根目录的 `.env.example`。
"""
import os
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    data_root: Path
    database_url: str | None = None
    api_token: str | None = None
    fmp_api_key: str | None = None
    fmp_rate: int = 120
    fmp_budget_gb: float = 10.0
    code_version: str = "dev"
    execution: str | None = None
    gcp_project: str | None = None
    gcp_region: str = "us-east1"
    data_origin: str | None = None       # QUANTLAB_DATA_ORIGIN；数据的正本在哪（gs://桶），数据目录是它的缓存
    env_file: Path | None = None             # 这次配置读的、优先级最高的那个文件（.env、.env.prod…；只读了 .env.dev 就是它）；没读就是空
    read_token: str | None = None            # QCLAB_READ_TOKEN：只能读数据（/files），不能调别的接口（加在最后：不改位置参数）
    dev_database: bool = False               # 连的就是 .env.dev 里写的开发库（ql web 据此默认迁移它）
    neon_auth_url: str | None = None         # QCLAB_NEON_AUTH_URL：后台登录用的 Neon Auth（和 sweetvaluelab 共用）
    invite_code: str | None = None           # QCLAB_INVITE_CODE：加入实验室要填的邀请码
    admin_emails: tuple[str, ...] = ()       # QCLAB_ADMIN_EMAILS：加入时就是 admin 的邮箱（小写）

    def db_url(self) -> str:
        if not self.database_url:
            raise RuntimeError("没有配置 QCLAB_DATABASE_URL")
        return self.database_url


ENV_FILE_VAR = "QUANTLAB_ENV_FILE"
DEV_FILE = REPO / ".env.dev"             # 进 git 的那一层：开发库、只读的数据入口


def read_env_file(path: Path) -> dict[str, str]:
    """读一个 .env 文件：每行 `名字=值`。空行和 # 开头的行跳过；行首的 `export ` 去掉；值两边成对的引号去掉。
    不做变量替换，不认行尾的注释（值里可以有 #）。"""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.removeprefix("export ").split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[name.strip()] = value
    return out


def _env_files(environ) -> list[Path]:
    """这次依次读哪些文件（后面的盖过前面的）。QUANTLAB_ENV_FILE 设成空：一个都不读。
    没设：.env.dev，再 .env（哪个不存在就跳过）。设成路径：.env.dev，再它（相对路径从仓库根目录算），
    它不在就报错，免得以为读到了。"""
    chosen = environ.get(ENV_FILE_VAR)
    if chosen is not None and not chosen.strip():
        return []
    files = [DEV_FILE] if DEV_FILE.is_file() else []
    if chosen is None:
        path = REPO / ".env"
        if not path.is_file():
            return files
    else:
        path = Path(chosen).expanduser()
        path = path if path.is_absolute() else REPO / path
        if not path.is_file():
            raise RuntimeError(f"{ENV_FILE_VAR} 指的文件不存在：{path}")
    return files + ([path] if path != DEV_FILE else [])


def load(environ=None) -> Settings:
    """读配置。environ 默认是 os.environ，这时先用 .env 文件垫底（见模块说明）；测试里传一个字典，只用字典、不读文件。"""
    env_file, dev_url = None, None
    if environ is None:
        files = _env_files(os.environ)
        base: dict[str, str] = {}
        for f in files:
            layer = read_env_file(f)
            if f == DEV_FILE:
                dev_url = layer.get("QCLAB_DATABASE_URL") or None
            base.update({k: v for k, v in layer.items() if v != ""})         # 文件里写了空值的不盖下面一层
        env_file = files[-1] if files else None
        env = {**base, **{k: v for k, v in os.environ.items() if v != ""}}     # 真正的环境变量优先
    else:
        env = environ
    return Settings(
        data_root=Path(env.get("QUANTLAB_DATA") or REPO / "data"),
        data_origin=env.get("QUANTLAB_DATA_ORIGIN") or None,
        database_url=env.get("QCLAB_DATABASE_URL") or None,
        api_token=env.get("QCLAB_API_TOKEN") or None,
        fmp_api_key=env.get("FMP_API_KEY") or None,
        fmp_rate=int(env.get("QUANTLAB_FMP_RATE") or 120),
        fmp_budget_gb=float(env.get("QUANTLAB_FMP_BUDGET_GB") or 10.0),
        code_version=_code_version(env),
        execution=env.get("CLOUD_RUN_EXECUTION") or None,
        gcp_project=env.get("QUANTLAB_GCP_PROJECT") or None,
        gcp_region=env.get("QUANTLAB_GCP_REGION") or "us-east1",
        env_file=env_file,
        read_token=env.get("QCLAB_READ_TOKEN") or None,
        dev_database=bool(dev_url) and env.get("QCLAB_DATABASE_URL") == dev_url,
        neon_auth_url=env.get("QCLAB_NEON_AUTH_URL") or None,
        invite_code=env.get("QCLAB_INVITE_CODE") or None,
        admin_emails=tuple(e.strip().lower() for e in (env.get("QCLAB_ADMIN_EMAILS") or "").split(",") if e.strip()),
    )


def _code_version(env) -> str:
    """每条运行记录上记的代码版本。明确配了 QUANTLAB_CODE_VERSION 就用它；否则云上用 Cloud Run 的修订版本名
    （服务是在控制台手动部署的，构建时不传提交号；修订版本名在控制台里对得上镜像和提交），本地用 git。"""
    given = env.get("QUANTLAB_CODE_VERSION")
    if given and given != "dev":
        return given
    return env.get("K_REVISION") or git_version()


@cache
def git_version() -> str:
    """当前的 git 提交号（7 位）。工作区有没提交的改动就加上 -dirty。不在 git 里或没有 git：dev。"""
    try:
        head = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=REPO, capture_output=True, text=True,
                              timeout=5, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO, capture_output=True,
                               text=True, timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "dev"
    return f"{head}-dirty" if dirty else head or "dev"
