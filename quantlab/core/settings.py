"""配置（契约 K1）。平台读的每一个环境变量都在这里，别处不碰 os.environ。

    QUANTLAB_DATA            数据目录。默认 <仓库>/data；云上是挂载的存储桶的路径
    QUANTLAB_DATA_BUCKET     有值 = 数据目录是挂载的存储桶，写入走存储接口（M5）
    QCLAB_DATABASE_URL       Postgres（Neon 的 qclab 库）。沿用线上服务已经配好的变量名
    QCLAB_API_TOKEN          接口的令牌（网站、命令行、Web 界面共用）。没配 = 本地不校验
    FMP_API_KEY              FMP 的密钥
    QUANTLAB_FMP_RATE        每分钟最多调用 FMP 几次（默认 120）
    QUANTLAB_FMP_BUDGET_GB   FMP 30 天滚动流量的上限，超了就停（默认 10）
    QUANTLAB_CODE_VERSION    代码版本。构建镜像时写入 git 提交号；本地没配时取 git
    CLOUD_RUN_EXECUTION      Cloud Run Job 自动设置，记在每条运行记录上
    QUANTLAB_GCP_PROJECT     没配 = 本地模式，任务用子进程跑
    QUANTLAB_GCP_REGION      默认 us-east1
    QUANTLAB_CONSOLE         legacy = 即使有新界面也挂旧控制台（回退用）；默认 auto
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
    console: str = "auto"

    def db_url(self) -> str:
        if not self.database_url:
            raise RuntimeError("没有配置 QCLAB_DATABASE_URL")
        return self.database_url


def load(environ=None) -> Settings:
    """从环境变量读配置。environ 默认是 os.environ；测试里传一个字典。"""
    env = os.environ if environ is None else environ
    return Settings(
        data_root=Path(env.get("QUANTLAB_DATA") or REPO / "data"),
        data_bucket=env.get("QUANTLAB_DATA_BUCKET") or None,
        database_url=env.get("QCLAB_DATABASE_URL") or None,
        api_token=env.get("QCLAB_API_TOKEN") or None,
        fmp_api_key=env.get("FMP_API_KEY") or None,
        fmp_rate=int(env.get("QUANTLAB_FMP_RATE") or 120),
        fmp_budget_gb=float(env.get("QUANTLAB_FMP_BUDGET_GB") or 10.0),
        code_version=env.get("QUANTLAB_CODE_VERSION") or git_version(),
        execution=env.get("CLOUD_RUN_EXECUTION") or None,
        gcp_project=env.get("QUANTLAB_GCP_PROJECT") or None,
        gcp_region=env.get("QUANTLAB_GCP_REGION") or "us-east1",
        console=env.get("QUANTLAB_CONSOLE") or "auto",
    )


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
