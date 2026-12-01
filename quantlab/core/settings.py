"""Configuration. Every environment variable the platform reads is here; nothing else touches os.environ.

    QUANTLAB_DATA            data directory (local disk). Default <repo>/data; in the cloud /tmp/quantlab-data
    QUANTLAB_DATA_ORIGIN     the source of truth for the data. If set, the data directory is its cache (quantlab/data/mirror.py). In the cloud it is gs://bucket (writable);
                             locally it can be gs://bucket or the address of the online service https://... (the read-only data entry point, no Google Cloud account needed)
    QCLAB_DATABASE_URL       Postgres (the qclab database on Neon). Keeps the variable name already configured on the online service
    QCLAB_API_TOKEN          API token (shared by the website, the CLI and the web UI). Not set = no check locally
    QCLAB_NEON_AUTH_URL      address of quant-lab's own Neon Auth. If set, the dashboard trusts the JWTs it issues (quantlab/api/identity.py)
    QCLAB_ADMIN_EMAILS       these emails are admin when they first sign in (comma separated); everyone else gets the default role
    QCLAB_API_URL            the service `ql job start` calls (default: the production service, SERVICE_URL below)
    QUANTLAB_DASHBOARD_URL   the local dashboard the CLI links to (default http://localhost:5173/dashboard, what ./scripts/dev.sh serves;
                             set it when you run dev.sh with another WEB_PORT)
    QCLAB_READ_TOKEN         token of the read-only data entry point /files (quantlab/api/files.py). If set on the online service it is accepted (QCLAB_API_TOKEN is too);
                             when the local source of truth is the https:// data entry point, it is used to download
    FMP_API_KEY              the FMP key
    QUANTLAB_FMP_RATE        maximum FMP calls per minute (default 120)
    QUANTLAB_FMP_BUDGET_GB   cap on FMP's rolling 30-day traffic; stop when exceeded (default 10)
    QUANTLAB_CODE_VERSION    code version. If not set (or the image default dev): in the cloud use K_REVISION, locally use git
    K_REVISION               set automatically by Cloud Run: the name of this revision (e.g. api-quant-lab-00003-abc). The console shows which image and commit it uses
    CLOUD_RUN_EXECUTION      set automatically by Cloud Run Jobs, recorded on every run record
    QUANTLAB_GCP_PROJECT     not set = local mode, jobs run as subprocesses
    QUANTLAB_GCP_REGION      default us-east1
    QUANTLAB_ENV_FILE        which file to fill in environment variables from. Not set = <repo>/.env; set to empty = read no file; set to a path = read that file

**`.env` files** (2026-11-21; made two layers on 2026-11-25): with no argument load() reads, in order
    1. `.env.dev`: in git, only low-privilege values: the database member account (qclab_member), the read-only data entry point and its token. Works right after cloning
    2. `.env` (or the file QUANTLAB_ENV_FILE points to, e.g. .env.prod): not in git, personal values, overrides `.env.dev`
    3. real environment variables: override the files (if not empty)
Files exist only on the local machine: not in the image (.dockerignore is a whitelist), in the cloud everything comes from the service's environment variables;
tests never read them (tests/conftest.py sets QUANTLAB_ENV_FILE to empty: neither layer is read), so tests cannot touch the online database.
See `.env.example` in the repo root for the file format.
"""
import os
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


SERVICE_URL = "https://api-quant-lab-703253475033.us-east1.run.app"     # the production service (.claude/rules/deploy.md)
LOCAL_DASHBOARD = "http://localhost:5173/dashboard"                      # ./scripts/dev.sh with its default WEB_PORT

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
    data_origin: str | None = None       # QUANTLAB_DATA_ORIGIN; where the source of truth is (gs://bucket), the data directory is its cache
    env_file: Path | None = None             # the highest-priority file this config read (.env, .env.prod...; if only .env.dev was read, that one); empty if none was read
    read_token: str | None = None            # QCLAB_READ_TOKEN: can only read data (/files), cannot call other endpoints (added last: positional arguments don't move)
    neon_auth_url: str | None = None         # QCLAB_NEON_AUTH_URL: quant-lab's own Neon Auth, for dashboard sign-in
    admin_emails: tuple[str, ...] = ()       # QCLAB_ADMIN_EMAILS: emails that are admin on their first sign-in (lowercase)
    api_url: str = SERVICE_URL            # QCLAB_API_URL; the service, for `ql job start` (default: the production service)
    dashboard_url: str = LOCAL_DASHBOARD  # QUANTLAB_DASHBOARD_URL; the local dashboard the CLI prints links to (ql new, ql backtest)

    def db_url(self) -> str:
        if not self.database_url:
            raise RuntimeError("QCLAB_DATABASE_URL is not set")
        return self.database_url


ENV_FILE_VAR = "QUANTLAB_ENV_FILE"
DEV_FILE = REPO / ".env.dev"             # the layer in git: database member account, read-only data entry point


def read_env_file(path: Path) -> dict[str, str]:
    """Read one .env file: each line is `name=value`. Blank lines and lines starting with # are skipped; a leading `export ` is dropped; a matching pair of quotes around the value is dropped.
    No variable substitution, and no trailing comments (a value may contain #)."""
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
    """Which files to read this time, in order (later ones override earlier ones). QUANTLAB_ENV_FILE set to empty: read none.
    Not set: .env.dev, then .env (skipped if missing). Set to a path: .env.dev, then that file (a relative path is from the repo root),
    and if it is missing, raise, so you don't think it was read."""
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
            raise RuntimeError(f"the file {ENV_FILE_VAR} points to does not exist: {path}")
    return files + ([path] if path != DEV_FILE else [])


def load(environ=None) -> Settings:
    """Read the configuration. environ defaults to os.environ, in which case the .env files are used as the base (see the module docstring); in tests pass a dict, which is used alone and no file is read."""
    env_file = None
    if environ is None:
        files = _env_files(os.environ)
        base: dict[str, str] = {}
        for f in files:
            layer = read_env_file(f)
            base.update({k: v for k, v in layer.items() if v != ""})         # an empty value in a file does not override the layer below
        env_file = files[-1] if files else None
        env = {**base, **{k: v for k, v in os.environ.items() if v != ""}}     # real environment variables win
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
        neon_auth_url=env.get("QCLAB_NEON_AUTH_URL") or None,
        admin_emails=tuple(e.strip().lower() for e in (env.get("QCLAB_ADMIN_EMAILS") or "").split(",") if e.strip()),
        api_url=(env.get("QCLAB_API_URL") or SERVICE_URL).rstrip("/"),
        dashboard_url=(env.get("QUANTLAB_DASHBOARD_URL") or LOCAL_DASHBOARD).rstrip("/"),
    )


def _code_version(env) -> str:
    """The code version recorded on every run record. If QUANTLAB_CODE_VERSION is set use it; otherwise in the cloud use the Cloud Run revision name
    (the service is deployed manually in the console and the build does not pass a commit; the revision name matches the image and commit in the console), locally use git."""
    given = env.get("QUANTLAB_CODE_VERSION")
    if given and given != "dev":
        return given
    return env.get("K_REVISION") or git_version()


@cache
def git_version() -> str:
    """The current git commit (7 chars). Append -dirty if the working tree has uncommitted changes. Not in git or no git: dev."""
    try:
        head = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=REPO, capture_output=True, text=True,
                              timeout=5, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO, capture_output=True,
                               text=True, timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "dev"
    return f"{head}-dirty" if dirty else head or "dev"
