"""strategies/<name>/config.json: one reader for every place that needs it (2026-12-01).

The folder name is the strategy's name (registry.NAME); config.json says who wrote it and how the platform runs it:

    {
      "author": "ligangyan",                 who wrote it (ql new takes it from git config user.name / user.email)
      "author_email": "...",
      "description": "one sentence",         shown on the site
      "parameters": {"version": "v5"},       defaults for get_parameter (strings)
      "outputs": {                           the daily result file (quantlab/live/outputs.py), the platform's only output
        "enabled": true,                     the daily pipeline writes results/<name>/<date>.json every trading day
        "schedule": "daily",                 when: only "daily" (each trading day after the US close) for now
        "format": 1,                         the result file format (outputs.FORMAT); a new format is a new number
        "horizon": "12m"                     what the views are about: <n>m months or <n>d trading days
      },
      "paper_trade": {"enabled": false},     true: run forward every night on simulated money (quantlab/live/paper.py)
      "live_trade": {"enabled": false}       not built yet: must stay false
    }

Every section is optional (a missing one is "off"). A key the reader doesn't know is an error, so a typo can't make a strategy
silently drop out of the daily run; tests/engine/test_strategy_config.py checks every config.json in git.
Dropped on 2026-12-01: title (the folder name is the name), live (now outputs.enabled), horizon (now outputs.horizon).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from quantlab.core.errors import QuantLabError

KNOWN = ("author", "author_email", "description", "parameters", "outputs", "paper_trade", "live_trade")
DROPPED = {
    "title": "the folder name is the name",
    "live": 'use "outputs": {"enabled": true, ...}',
    "horizon": 'it moved into "outputs" as "12m" (months) or "7d" (trading days)',
}
SCHEDULES = ("daily",)
FORMATS = (1,)
HORIZON = re.compile(r"^([1-9][0-9]{0,3})([md])$")


class ConfigError(QuantLabError):
    """A config.json the reader refuses, with the file and the reason."""


@dataclass(frozen=True)
class Outputs:
    enabled: bool = False
    schedule: str = "daily"
    format: int = 1
    horizon: str | None = None

    def horizon_text(self) -> str:
        """The horizon as format 1 result files have always written it ("12 个月", "7 个交易日"), so readers see no change."""
        m = HORIZON.match(self.horizon or "")
        if not m:
            return ""
        return f"{m.group(1)} 个月" if m.group(2) == "m" else f"{m.group(1)} 个交易日"


@dataclass(frozen=True)
class Mode:
    enabled: bool = False


@dataclass(frozen=True)
class StrategyConfig:
    name: str
    author: str | None = None
    author_email: str | None = None
    description: str = ""
    parameters: dict[str, str] = field(default_factory=dict)
    outputs: Outputs = field(default_factory=Outputs)
    paper_trade: Mode = field(default_factory=Mode)
    live_trade: Mode = field(default_factory=Mode)


def parse(name: str, raw) -> StrategyConfig:
    """The checked config of strategy `name` from the parsed JSON; ConfigError says what is wrong. Pure."""
    where = f"strategies/{name}/config.json"

    def fail(why: str):
        raise ConfigError(f"{where}: {why}")

    if not isinstance(raw, dict):
        fail("must be a JSON object")
    for key, instead in DROPPED.items():
        if key in raw:
            fail(f'"{key}" was dropped on 2026-12-01: {instead}')
    unknown = sorted(set(raw) - set(KNOWN))
    if unknown:
        fail(f"unknown key(s) {', '.join(unknown)}; allowed: {', '.join(KNOWN)}")

    def text(key: str) -> str | None:
        v = raw.get(key)
        if v is not None and not isinstance(v, str):
            fail(f'"{key}" must be a string')
        return v.strip() or None if v else None

    params = raw.get("parameters") or {}
    if not isinstance(params, dict) or any(isinstance(v, dict | list | bool) or v is None for v in params.values()):
        fail('"parameters" must be an object of strings or numbers')
    params = {str(k): str(v) for k, v in params.items()}

    def section(key: str, allowed: tuple[str, ...]) -> dict:
        got = raw.get(key) or {}
        if not isinstance(got, dict):
            fail(f'"{key}" must be an object')
        extra = sorted(set(got) - set(allowed))
        if extra:
            fail(f'"{key}" has unknown key(s) {", ".join(extra)}; allowed: {", ".join(allowed)}')
        if not isinstance(got.get("enabled", False), bool):
            fail(f'"{key}.enabled" must be true or false')
        return got

    o = section("outputs", ("enabled", "schedule", "format", "horizon"))
    outputs = Outputs(o.get("enabled", False), o.get("schedule", "daily"), o.get("format", 1), o.get("horizon"))
    if outputs.schedule not in SCHEDULES:
        fail(f'"outputs.schedule" must be one of {", ".join(SCHEDULES)}')
    if outputs.format not in FORMATS or isinstance(outputs.format, bool):
        fail(f'"outputs.format" must be one of {", ".join(map(str, FORMATS))}')
    if outputs.horizon is not None and not (isinstance(outputs.horizon, str) and HORIZON.match(outputs.horizon)):
        fail('"outputs.horizon" must look like "12m" (months) or "7d" (trading days)')
    if outputs.enabled and not outputs.horizon:
        fail('"outputs.enabled" needs "outputs.horizon"')
    if outputs.enabled and not params.get("version"):
        fail('"outputs.enabled" needs "parameters.version" (the version written into every result file)')

    modes = {}
    for key in ("paper_trade", "live_trade"):
        modes[key] = Mode(section(key, ("enabled",)).get("enabled", False))
        if key == "live_trade" and modes[key].enabled:
            fail(f'"{key}" is not built yet: "enabled" must stay false')
    return StrategyConfig(name, text("author"), text("author_email"), text("description") or "", params, outputs,
                          modes["paper_trade"], modes["live_trade"])


def load(folder: Path) -> StrategyConfig:
    """The config of strategies/<folder name>/; a folder without config.json gets the defaults (everything off)."""
    folder = Path(folder)
    f = folder / "config.json"
    if not f.is_file():
        return StrategyConfig(folder.name)
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"strategies/{folder.name}/config.json: not valid JSON ({e})") from e
    return parse(folder.name, raw)


def load_all(root: Path) -> tuple[list[StrategyConfig], dict[str, str]]:
    """Every strategy folder under root (a folder with a main.py), by name -> (configs that load, {name: error} for those that don't)."""
    good, bad = [], {}
    root = Path(root)
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if not (d / "main.py").is_file():
            continue
        try:
            good.append(load(d))
        except ConfigError as e:
            bad[d.name] = str(e)
    return good, bad


def set_paper_trade(folder: Path, enabled: bool = True) -> bool:
    """Turn paper trading on (or off) in strategies/<name>/config.json, keeping every other key and its order; the file is checked
    by parse() before it is written. Returns False if it was already so. ql admin paper enable. The nightly run picks it up only once the
    change is merged into main."""
    folder = Path(folder)
    f = folder / "config.json"
    raw = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    if (raw.get("paper_trade") or {}).get("enabled", False) is enabled:
        return False
    raw["paper_trade"] = {**(raw.get("paper_trade") or {}), "enabled": enabled}
    parse(folder.name, raw)
    f.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True
