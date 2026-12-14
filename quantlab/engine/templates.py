"""What `ql new` asks, how each answer is checked, and how the strategy folder is made from the answers (2026-12-03).

ql new never asks for a template (2026-12-11): a new strategy starts as a copy of DEFAULT, strategies/stock_bonds_7030/, the
simplest one that trades. `--template` takes another: "ml", or any strategy's name.

    template(name, root=None) -> Template    the one called name; ValueError with the list when there is none
    templates(root=None) -> list[Template]   "ml" (built in), then every strategy in strategies/: any one can be copied
    check_name(raw, root=None) -> str         each check returns the clean value or raises ValueError saying why, so the
    check_author(raw) -> str                  command line can print the reason and ask again (course rubric P3); the same
    check_email(raw) -> str | None            checks run on the options of a non-interactive `ql new <name> --template ...`
    check_description(raw) -> str
    check_param(key, default, raw) -> str
    create(spec, root=None) -> Path           write strategies/<name>/; nothing is written until every answer is checked

The questions themselves (and their order) are in quantlab/cli/strategy.py: this module never reads input or prints.

A copy of a strategy takes its code (main.py and any other .py file) and its research.ipynb (with none, it gets
registry.STUDY: a notebook that studies the features the strategy reads and saves nothing), but not:
  - its model_<version>.py files: a version is unique across all strategies (quantlab/models), and main.py finds the
    original's file by version, so the copy scores with the same frozen model;
  - its outputs: a copy never publishes daily results (outputs.enabled false), so it can't clash with the original's.
It gets a new README.md and config.json from the answers.
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from quantlab import models

from . import registry

DEFAULT = "stock_bonds_7030"          # the strategy folder a new strategy starts from
BUILTIN = "ml"
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_DESCRIPTION = 200


@dataclass(frozen=True)
class Template:
    name: str
    description: str
    parameters: dict = field(default_factory=dict)     # name -> default value, as config.json keeps them (text)
    builtin: bool = False


ML = Template(BUILTIN, "Machine learning: research.ipynb trains a model on 2010-2023 and saves it; main.py loads it and trades its "
                       "top picks from 2024", {"top": "20", "max_weight": "0.1"}, builtin=True)


@dataclass(frozen=True)
class Spec:
    name: str
    template: str
    author: str
    email: str | None
    description: str
    parameters: dict


def templates(root: Path | None = None) -> list[Template]:
    """The built-in template first, then each strategy folder with a main.py, by name. A config.json that can't be read only
    leaves the description and parameters empty: a copy gets a new config.json anyway."""
    base = Path(root or registry.STRATEGIES)
    out = [ML]
    for d in sorted(base.iterdir()) if base.is_dir() else []:
        if not (registry.NAME.match(d.name) and (d / "main.py").is_file()):
            continue
        try:
            raw = json.loads((d / "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        params = raw.get("parameters") if isinstance(raw.get("parameters"), dict) else {}
        text = raw.get("description") if isinstance(raw.get("description"), str) else ""
        out.append(Template(d.name, text, {str(k): str(v) for k, v in params.items()}))
    return out


def template(name: str, root: Path | None = None) -> Template:
    found = {t.name: t for t in templates(root)}
    if name not in found:
        raise ValueError(f"no template {name!r}: one of {', '.join(found)}")
    return found[name]


def check_name(raw: str, root: Path | None = None) -> str:
    """Lowercase, then the folder rule (registry.NAME); a name already taken is refused."""
    name = (raw or "").strip().lower()
    if not name:
        raise ValueError("a name is needed")
    if re.search(r"[\s-]", name):
        hint = re.sub(r"[\s-]+", "_", name)
        raise ValueError(f"no spaces or dashes: use underscores, e.g. {hint}")
    if not name[0].isalpha():
        raise ValueError("start with a letter, e.g. rsi_dip")
    if not registry.NAME.match(name):
        bad = sorted(set(re.sub(r"[a-z0-9_]", "", name)))
        raise ValueError(f"only letters, digits and underscores ({' '.join(bad)} not allowed)" if bad else "63 characters at most")
    if (Path(root or registry.STRATEGIES) / name).exists():
        raise ValueError(f"strategies/{name}/ already exists: pick another name")
    return name


def check_author(raw: str) -> str:
    author = " ".join((raw or "").split())
    if not author:
        raise ValueError("an author is needed: your name, as teammates know you")
    if len(author) > 80:
        raise ValueError("80 characters at most")
    return author


def check_email(raw: str) -> str | None:
    """Optional: empty is fine."""
    email = (raw or "").strip()
    if email and not EMAIL.match(email):
        raise ValueError(f"{email!r} is not an email address (empty is fine)")
    return email or None


def check_description(raw: str) -> str:
    """Optional: empty is fine (the README and main.py then say it is not written yet)."""
    text = " ".join((raw or "").split())
    if len(text) > MAX_DESCRIPTION:
        raise ValueError(f"{len(text)} characters: keep it to one sentence of {MAX_DESCRIPTION} at most")
    return text


def check_param(key: str, default: str, raw: str) -> str:
    """A parameter's new value, checked against its default: a whole number stays a whole number above 0, a decimal stays a
    number above 0, `version` must be a model version that exists, anything else is one word."""
    value = (raw or "").strip()
    if not value:
        raise ValueError(f"{key} needs a value")
    if key == "version":
        versions = models.all_versions()
        if value not in versions:
            raise ValueError(f"no model version {value!r}: one of {', '.join(versions)}")
        return value
    if _is(int, default):
        if not _is(int, value) or int(value) <= 0:
            raise ValueError(f"{key} is a whole number above 0, like {default}")
        return str(int(value))
    if _is(float, default):
        if not _is(float, value) or float(value) <= 0:
            raise ValueError(f"{key} is a number above 0, like {default}")
        return value
    if re.search(r"\s", value):
        raise ValueError(f"{key} is one word, without spaces")
    return value


def _is(kind, text: str) -> bool:
    try:
        kind(text)
    except (TypeError, ValueError):
        return False
    return True


def create(spec: Spec, root: Path | None = None) -> Path:
    """strategies/<name>/ from the answers: the built-in template through registry.scaffold, any other by copying that
    strategy's code (see the module docstring), then config.json with the answers."""
    base = Path(root or registry.STRATEGIES)
    if spec.template == BUILTIN:
        d = registry.scaffold(spec.name, spec.description, spec.author, root=base, owner_email=spec.email)
    else:
        src = base / spec.template
        if not (src / "main.py").is_file():
            raise ValueError(f"no strategy {spec.template!r} to copy")
        d = base / spec.name
        d.mkdir(parents=True)
        for f in sorted(src.iterdir()):
            if f.is_file() and ((f.suffix == ".py" and not f.name.startswith("model_")) or f.name == "research.ipynb"):
                shutil.copy2(f, d / f.name)
        if not (d / "research.ipynb").is_file():        # every strategy has one, so ql research <name> always finds it
            nb = registry.notebook(spec.name, registry.STUDY, template=spec.template)
            (d / "research.ipynb").write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        (d / "README.md").write_text(COPY_README.format(name=spec.name, owner=spec.author, template=spec.template,
                                                        description=spec.description or "(One sentence: how does this strategy make money?)"),
                                     encoding="utf-8")
    config = {"author": spec.author, "author_email": spec.email, "description": spec.description,
              "parameters": dict(spec.parameters), "outputs": {"enabled": False},
              "live_trade": {"enabled": False}}
    if not config["parameters"]:
        del config["parameters"]
    (d / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


COPY_README = '''# `{name}`

Author: {owner}. Copied from `strategies/{template}/`: its `main.py` still describes `{template}`; make it yours.

**Conclusion**: (Put this at the top: did it work? Give two or three key numbers: annual return, Sharpe ratio,
max drawdown, excess return over SPY. Write it even if it did not work.)

## How it makes money

{description}

## Results

```bash
uv run ql backtest {name}      # statistics here, the full report in report.html
```
'''
