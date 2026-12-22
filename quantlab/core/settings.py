"""Configuration. Every environment variable the platform reads is here; nothing else touches os.environ.

All names start with QUANTLAB_.

    QUANTLAB_FMP_API_KEY     your FMP key: QuantLab's data comes from FMP, pulled with your own key
    QUANTLAB_MODE            where the data's master copy is, the one switch between the two ways QuantLab runs (Allen 2026-12-17):
                             local (default, everyone on a laptop): the data directory is the only copy, filled by `ql data update`.
                             cloud (the owner's deployment): the master copy is QUANTLAB_DATA_ORIGIN and the data directory is its cache
                             (quantlab/data/mirror.py). Both the Cloud Run service (the image sets it, Dockerfile) and a laptop working on
                             the owner's bucket run in cloud mode. Nothing else decides it: not a file in the data directory, not
                             whether an address is set
    QUANTLAB_DATA_ORIGIN     cloud mode only, and required there: the master copy of the data (gs://bucket; a directory in tests).
                             Set in local mode it is refused, so a leftover line can't quietly make a laptop a copy of something
    QUANTLAB_READ_TOKEN      cloud only: token of the results entry /files (quantlab/cloud/files.py), for readers of the daily result files
    QUANTLAB_API_TOKEN       cloud only: the master token of the service (/tasks, and /files too). Not set = no check locally
    QUANTLAB_IB_ACCOUNT      your IBKR paper account (DU...), for `ql live` (quantlab/live/trade.py). Not set: ql live refuses
    QUANTLAB_IB_HOST         where IB Gateway is. Default 127.0.0.1 (this laptop). A node's container gets host.docker.internal, which is the
                             laptop seen from inside it (quantlab/live/docker.py). Not in .env.example: nobody sets it by hand
    GOOGLE_APPLICATION_CREDENTIALS   Google's own name, read by its libraries: the credentials file that reaches the bucket (cloud mode).
                             Read here only to find the file a node's container is given, read-only (quantlab/live/docker.py);
                             not set: the file `gcloud auth application-default login` leaves (GCLOUD_FILE)
    QUANTLAB_DATA            data directory (local disk). Default <repo>/data; in the cloud /tmp/quantlab-data. Not in .env.example: nobody sets it on a laptop
    QUANTLAB_CODE_VERSION    code version. If not set (or the image default dev): in the cloud use K_REVISION, locally use git
    K_REVISION               set automatically by Cloud Run: the name of this revision (e.g. api-quant-lab-00003-abc). The console shows which image and commit it uses
    QUANTLAB_ENV_FILE        a second file read on top of .env: Allen's full-rights values, kept outside the repository (~/.config/quantlab/prod.env).
                             Set to empty = read no file at all
The FMP rate is not a setting: FMP_RATE below (Allen 2026-12-06: fixed defaults are constants; change the code to change them).

**`.env` files** (no settings file in git; the repository is public): with no argument load() reads, in order
    1. `.env`: not in git. Copied from `.env.example`, with your FMP key filled in. Missing: `ql doctor` says what to do
    2. the file QUANTLAB_ENV_FILE points to (Allen's full-rights values), overriding `.env`
    3. real environment variables: override the files (if not empty)
Files exist only on the local machine: not in the image (.dockerignore is a whitelist), in the cloud everything comes from the service's environment variables;
tests never read them (tests/conftest.py sets QUANTLAB_ENV_FILE to empty: no file is read), so tests cannot touch the online data.
"""
import os
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from .errors import ConfigError

REPO = Path(__file__).resolve().parents[2]


LOCAL, CLOUD = "local", "cloud"         # QUANTLAB_MODE (module docstring)
MODES = (LOCAL, CLOUD)
FMP_RATE = 600                           # FMP calls per minute (the plan allows 750; leave headroom)
GCLOUD_FILE = Path("~/.config/gcloud/application_default_credentials.json")      # where gcloud keeps this machine's Google credentials
SERVICE_URL = "https://api-quant-lab-703253475033.us-east1.run.app"     # the production service (.claude/rules/deploy.md)

@dataclass(frozen=True, kw_only=True)
class Settings:
    data_root: Path
    api_token: str | None = None
    fmp_api_key: str | None = None
    fmp_rate: int = FMP_RATE
    fmp_budget_gb: float = 10.0          # the most FMP traffic one run may receive (the FMP client's budget_bytes), not a 30-day quota
    code_version: str = "dev"
    data_origin: str | None = None       # QUANTLAB_DATA_ORIGIN; where the source of truth is (gs://bucket), the data directory is its cache
    env_file: Path | None = None             # the highest-priority file this config read (.env or ~/.config/quantlab/prod.env); empty if none was read
    read_token: str | None = None            # QUANTLAB_READ_TOKEN: can only read data (/files), cannot call other endpoints
    ib_account: str | None = None            # QUANTLAB_IB_ACCOUNT: the IBKR paper account ql live trades (DU...)
    ib_host: str = "127.0.0.1"               # QUANTLAB_IB_HOST: IB Gateway's machine; the laptop itself, also from a node's container
    google_credentials: Path | None = None   # this machine's Google credentials file, if it has one (GOOGLE_APPLICATION_CREDENTIALS, else gcloud's)
    api_url: str = SERVICE_URL            # the service, for `ql admin job start`
    mode: str = LOCAL                     # QUANTLAB_MODE: LOCAL or CLOUD (module docstring)

    def __post_init__(self):
        check_mode(self.mode, self.data_origin)

    @property
    def cloud(self) -> bool:
        """Cloud mode: the data's master copy is data_origin, and the data directory is its cache."""
        return self.mode == CLOUD


def check_mode(mode: str, origin: str | None) -> None:
    """The mode and QUANTLAB_DATA_ORIGIN must agree: cloud needs a master copy, local has none. Raises ConfigError with the fix."""
    if mode not in MODES:
        raise ConfigError(f"QUANTLAB_MODE={mode}: must be {' or '.join(MODES)}", fix="leave it out on a laptop (local is the default)")
    if mode == CLOUD and not origin:
        raise ConfigError("QUANTLAB_MODE=cloud needs QUANTLAB_DATA_ORIGIN (the bucket holding the master copy, gs://...)",
                          fix="set QUANTLAB_DATA_ORIGIN, or leave QUANTLAB_MODE out to keep your own data")
    if mode == LOCAL and origin:
        old = " (the online data entry is gone since 2026-12-14)" if origin.startswith(("http://", "https://")) else ""
        raise ConfigError(f"QUANTLAB_DATA_ORIGIN={origin} is set, but QUANTLAB_MODE is local{old}: a laptop keeps its own data",
                          fix="delete QUANTLAB_DATA_ORIGIN from .env (or set QUANTLAB_MODE=cloud to work on the owner's bucket)")
    if origin and origin.startswith(("http://", "https://")):
        raise ConfigError(f"QUANTLAB_DATA_ORIGIN={origin}: the online data entry is gone (2026-12-14)",
                          fix="point QUANTLAB_DATA_ORIGIN at the bucket (gs://...)")


ENV_FILE_VAR = "QUANTLAB_ENV_FILE"
PROD_FILE = Path.home() / ".config" / "quantlab" / "prod.env"   # Allen's full-rights values, outside the repo (read only through QUANTLAB_ENV_FILE)
BASE_FILE = REPO / ".env"                # not in git: your own values (format: .env.example)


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
    Otherwise .env (skipped if missing), then the file QUANTLAB_ENV_FILE points to (a relative path is from the repo root);
    that one missing raises, so you don't think it was read."""
    chosen = environ.get(ENV_FILE_VAR)
    if chosen is not None and not chosen.strip():
        return []
    files = [BASE_FILE] if BASE_FILE.is_file() else []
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

    def get(name: str) -> str | None:
        return env.get(name) or None

    return Settings(
        data_root=Path(env.get("QUANTLAB_DATA") or REPO / "data"),
        data_origin=get("QUANTLAB_DATA_ORIGIN"),
        api_token=get("QUANTLAB_API_TOKEN"),
        fmp_api_key=get("QUANTLAB_FMP_API_KEY"),
        code_version=_code_version(env),
        env_file=env_file,
        read_token=get("QUANTLAB_READ_TOKEN"),
        ib_account=(get("QUANTLAB_IB_ACCOUNT") or "").strip() or None,
        ib_host=(get("QUANTLAB_IB_HOST") or "127.0.0.1").strip(),
        google_credentials=_google_credentials(get("GOOGLE_APPLICATION_CREDENTIALS"), look=environ is None),
        mode=(get("QUANTLAB_MODE") or LOCAL).strip().lower(),
    )


def _google_credentials(named: str | None, look: bool) -> Path | None:
    """The Google credentials file: the one named, else (look: not in tests) the one gcloud left. None when there is no such file."""
    path = Path(named).expanduser() if named else GCLOUD_FILE.expanduser() if look else None
    return path if path is not None and path.is_file() else None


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
