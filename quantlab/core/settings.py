"""配置。平台读的每一个环境变量都在这里，别处不碰 os.environ。

    QUANTLAB_DATA            数据目录。默认 <仓库>/data；云上是挂载的存储桶的路径
    QUANTLAB_DATA_BUCKET     有值 = 数据目录是挂载的存储桶，写入走存储接口（quantlab/jobs/gcs.py）
    QCLAB_DATABASE_URL       Postgres（Neon 的 qclab 库）。沿用线上服务已经配好的变量名
    QCLAB_API_TOKEN          接口的令牌（网站、命令行、Web 界面共用）。没配 = 本地不校验
    FMP_API_KEY              FMP 的密钥
    QUANTLAB_FMP_RATE        每分钟最多调用 FMP 几次（默认 120）
    QUANTLAB_FMP_BUDGET_GB   FMP 30 天滚动流量的上限，超了就停（默认 10）
    QUANTLAB_CODE_VERSION    代码版本。没配（或者是镜像里的默认值 dev）时：云上取 K_REVISION，本地取 git
    K_REVISION               Cloud Run 自动设置：这个修订版本的名字（如 api-quant-lab-00003-abc）。在控制台里能查到它用的镜像和提交
    CLOUD_RUN_EXECUTION      Cloud Run Job 自动设置，记在每条运行记录上
    QUANTLAB_GCP_PROJECT     没配 = 本地模式，任务用子进程跑
    QUANTLAB_GCP_REGION      默认 us-east1
    QUANTLAB_ENV_FILE        从哪个文件补环境变量。没设 = <仓库>/.env；设成空 = 不读文件；设成路径 = 读那个文件

**`.env` 文件**（2026-11-21）：load() 不带参数时，先读 `.env`（或 QUANTLAB_ENV_FILE 指的文件），再读真正的环境变量；
两边都有的，以真正的环境变量为准（它不是空的话）。文件只在本机有：镜像里没有（.dockerignore），云上全靠服务的环境变量；
测试里一律不读（tests/conftest.py 把 QUANTLAB_ENV_FILE 设成空），所以测试碰不到 `.env` 里配的数据库。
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
    data_bucket: str | None = None
    database_url: str | None = None
    api_token: str | None = None
    fmp_api_key: str | None = None
    fmp_rate: int = 120
    fmp_budget_gb: float = 10.0
    code_version: str = "dev"
    execution: str | None = None
    gcp_project: str | None = None
    gcp_region: str = "us-east1"
    admin_email: str | None = None       # QUANTLAB_ADMIN_EMAIL；后台登录的邮箱（只有 Allen 一个人）
    admin_password: str | None = None    # QUANTLAB_ADMIN_PASSWORD；后台登录的密码。两个都配了页面才登录得上
    edge_secret: str | None = None       # QUANTLAB_EDGE_SECRET；配了：/api、/console 只认 Cloudflare Worker 转发来的请求
    data_origin: str | None = None       # QUANTLAB_DATA_ORIGIN；本机用：数据的正本在哪（gs://桶），本机的数据目录是它的只读副本
    env_file: Path | None = None             # 这次配置读了哪个 .env 文件；没读就是空

    def db_url(self) -> str:
        if not self.database_url:
            raise RuntimeError("没有配置 QCLAB_DATABASE_URL")
        return self.database_url


ENV_FILE_VAR = "QUANTLAB_ENV_FILE"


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


def _env_file(environ) -> Path | None:
    """这次该读哪个文件。没设 QUANTLAB_ENV_FILE：仓库里的 .env（没有这个文件就不读）。设成空：不读。
    设成路径：读它（相对路径从仓库根目录算），文件不在就报错，免得以为读到了。"""
    chosen = environ.get(ENV_FILE_VAR)
    if chosen is None:
        default = REPO / ".env"
        return default if default.is_file() else None
    if not chosen.strip():
        return None
    path = Path(chosen).expanduser()
    path = path if path.is_absolute() else REPO / path
    if not path.is_file():
        raise RuntimeError(f"{ENV_FILE_VAR} 指的文件不存在：{path}")
    return path


def load(environ=None) -> Settings:
    """读配置。environ 默认是 os.environ，这时先用 .env 文件垫底（见模块说明）；测试里传一个字典，只用字典、不读文件。"""
    env_file = None
    if environ is None:
        env_file = _env_file(os.environ)
        base = read_env_file(env_file) if env_file else {}
        env = {**base, **{k: v for k, v in os.environ.items() if v != ""}}     # 真正的环境变量优先
    else:
        env = environ
    return Settings(
        data_root=Path(env.get("QUANTLAB_DATA") or REPO / "data"),
        data_origin=env.get("QUANTLAB_DATA_ORIGIN") or None,
        data_bucket=env.get("QUANTLAB_DATA_BUCKET") or None,
        database_url=env.get("QCLAB_DATABASE_URL") or None,
        api_token=env.get("QCLAB_API_TOKEN") or None,
        fmp_api_key=env.get("FMP_API_KEY") or None,
        fmp_rate=int(env.get("QUANTLAB_FMP_RATE") or 120),
        fmp_budget_gb=float(env.get("QUANTLAB_FMP_BUDGET_GB") or 10.0),
        code_version=_code_version(env),
        execution=env.get("CLOUD_RUN_EXECUTION") or None,
        gcp_project=env.get("QUANTLAB_GCP_PROJECT") or None,
        gcp_region=env.get("QUANTLAB_GCP_REGION") or "us-east1",
        admin_email=env.get("QUANTLAB_ADMIN_EMAIL") or None,
        admin_password=env.get("QUANTLAB_ADMIN_PASSWORD") or None,
        edge_secret=env.get("QUANTLAB_EDGE_SECRET") or None,
        env_file=env_file,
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
