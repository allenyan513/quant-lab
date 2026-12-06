"""Configuration. Every environment variable the platform reads is here; nothing else touches os.environ.

    QUANTLAB_DATA            data directory (local disk). Default <repo>/data; in the cloud /tmp/quantlab-data
    QUANTLAB_DATA_ORIGIN     the source of truth for the data. If set, the data directory is its cache (quantlab/data/mirror.py). In the cloud it is gs://bucket (writable);
                             locally it can be gs://bucket or the address of the online service https://... (the read-only data entry point, no Google Cloud account needed)
    QCLAB_DATABASE_URL       Postgres (the qclab database on Neon). Keeps the variable name already configured on the online service
    QCLAB_API_TOKEN          API token (shared by the website, the CLI and the web UI). Not set = no check locally
    QCLAB_NEON_AUTH_URL      address of QuantLab's own Neon Auth. If set, the dashboard trusts the JWTs it issues (quantlab/api/identity.py)
    QCLAB_ADMIN_EMAILS       these emails are admin when they first sign in (comma separated); everyone else gets the default role
    QCLAB_READ_TOKEN         token of the read-only data entry point /files (quantlab/api/files.py). If set on the online service it is accepted (QCLAB_API_TOKEN is too);
                             when the local source of truth is the https:// data entry point, it is used to download
    FMP_API_KEY              the FMP key
    QUANTLAB_FMP_RATE        maximum FMP calls per minute (default 120)
    QUANTLAB_CODE_VERSION    code version. If not set (or the image default dev): in the cloud use K_REVISION, locally use git
    K_REVISION               set automatically by Cloud Run: the name of this revision (e.g. api-quant-lab-00003-abc). The console shows which image and commit it uses
    QUANTLAB_ENV_FILE        a file read on top of .env, e.g. .env.prod (Allen's). Set to empty = read no file at all

**`.env` files**: with no argument load() reads, in order
    1. `.env.dev`: in git **until the repository goes public** (2026-12-03), then deleted: low-privilege values only (the member database
       account, the read-only data endpoint and its token, the sign-in address). Its values move to `.env`
    2. `.env`: not in git. Once `.env.dev` is gone a teammate gets it from Allen; the names are in `.env.example`
    3. the file QUANTLAB_ENV_FILE points to (`.env.prod`: Allen's full-rights values), overriding both
    4. real environment variables: override the files (if not empty)
Files exist only on the local machine: not in the image (.dockerignore is a whitelist), in the cloud everything comes from the service's environment variables;
tests never read them (tests/conftest.py sets QUANTLAB_ENV_FILE to empty: no file is read), so tests cannot touch the online database.
"""
import os
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from .errors import ConfigError

REPO = Path(__file__).resolve().parents[2]


SERVICE_URL = "https://api-quant-lab-703253475033.us-east1.run.app"     # the production service (.claude/rules/deploy.md)
LOCAL_DASHBOARD = "http://localhost:5173/dashboard"                      # ./scripts/dev.sh with its default WEB_PORT

@dataclass(frozen=True, kw_only=True)
class Settings:
    data_root: Path
    database_url: str | None = None
    api_token: str | None = None
    fmp_api_key: str | None = None
    fmp_rate: int = 120
    fmp_budget_gb: float = 10.0          # the most FMP traffic one run may receive (FmpClient budget_bytes), not a 30-day quota
    code_version: str = "dev"
    data_origin: str | None = None       # QUANTLAB_DATA_ORIGIN; where the source of truth is (gs://bucket), the data directory is its cache
    env_file: Path | None = None             # the highest-priority file this config read (.env.dev, .env or .env.prod); empty if none was read
    read_token: str | None = None            # QCLAB_READ_TOKEN: can only read data (/files), cannot call other endpoints
    neon_auth_url: str | None = None         # QCLAB_NEON_AUTH_URL: QuantLab's own Neon Auth, for dashboard sign-in
    admin_emails: tuple[str, ...] = ()       # QCLAB_ADMIN_EMAILS: emails that are admin on their first sign-in (lowercase)
    api_url: str = SERVICE_URL            # the service, for `ql admin job start`
    dashboard_url: str = LOCAL_DASHBOARD  # the local dashboard the CLI prints links to (ql new, ql backtest)

    def db_url(self) -> str:
        if not self.database_url:
            raise ConfigError("QCLAB_DATABASE_URL is not set: this step needs the database")
        return self.database_url


ENV_FILE_VAR = "QUANTLAB_ENV_FILE"
DEV_FILE = REPO / ".env.dev"             # in git until the repository goes public, then deleted (its values move to .env)
BASE_FILE = REPO / ".env"                # not in git: the values Allen hands out (format: .env.example)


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
    Otherwise .env.dev and .env (each skipped if missing), then the file QUANTLAB_ENV_FILE points to (a relative path is from the
    repo root); that one missing raises, so you don't think it was read."""
    chosen = environ.get(ENV_FILE_VAR)
    if chosen is not None and not chosen.strip():
        return []
    files = [f for f in (DEV_FILE, BASE_FILE) if f.is_file()]
    if chosen is None:
        return files
    path = Path(chosen).expanduser()
    path = path if path.is_absolute() else REPO / path
    if not path.is_file():
        raise ConfigError(f"the file {ENV_FILE_VAR} points to does not exist: {path}",
                          fix=f"create {path.name}, or run without {ENV_FILE_VAR}")
    return files + ([path] if path not in files else [])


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
        code_version=_code_version(env),
        env_file=env_file,
        read_token=env.get("QCLAB_READ_TOKEN") or None,
        neon_auth_url=env.get("QCLAB_NEON_AUTH_URL") or None,
        admin_emails=tuple(e.strip().lower() for e in (env.get("QCLAB_ADMIN_EMAILS") or "").split(",") if e.strip()),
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
