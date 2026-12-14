"""self.object_store: store and fetch text or bytes by key; a / in the key is a subdirectory.

Backtest: writes go to the run's own directory (run_dir/objects/); reads look in the run directory first, then in the project's shared directory.
     So a backtest does not dirty the keys used by daily production, and two backtests do not interfere. In a backtest, deleting a key that exists only in the shared directory
     just hides it within this run; the files in the shared directory are untouched.
live_mode: reads and writes the project's shared directory directly.
There is no capacity limit.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath


class ObjectStore:
    def __init__(self, write_dir: Path, read_dirs: list[Path]):
        self._write = Path(write_dir)
        self._dirs = [self._write] + [Path(d) for d in read_dirs if Path(d) != self._write]
        self._hidden: set[str] = set()            # shared keys deleted in a backtest

    # -- Internal --

    @staticmethod
    def _norm(key: str) -> str:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("an object_store key cannot be empty")
        p = PurePosixPath(key.replace("\\", "/"))
        if p.is_absolute() or ".." in p.parts:
            raise ValueError(f"an object_store key cannot be an absolute path or contain ..: {key!r}")
        return str(p)

    def _find(self, key: str) -> Path | None:
        k = self._norm(key)
        for i, d in enumerate(self._dirs):
            if i > 0 and k in self._hidden:
                return None
            p = d / k
            if p.is_file():
                return p
        return None

    # -- The interface strategies use --

    def save(self, key: str, value=None) -> bool:
        k = self._norm(key)
        p = self._write / k
        p.parent.mkdir(parents=True, exist_ok=True)
        if value is None:
            value = b""
        if isinstance(value, str):
            p.write_text(value, encoding="utf-8")
        elif isinstance(value, bytes | bytearray):
            p.write_bytes(bytes(value))
        else:
            raise TypeError(f"object_store.save only accepts str or bytes, got {type(value).__name__} (use save_json for JSON)")
        self._hidden.discard(k)
        return True

    def save_string(self, key: str, text: str) -> bool:
        return self.save(key, str(text))

    def save_bytes(self, key: str, data: bytes) -> bool:
        return self.save(key, bytes(data))

    def save_json(self, key: str, obj) -> bool:
        return self.save(key, json.dumps(obj, ensure_ascii=False))

    def read(self, key: str) -> str:
        p = self._find(key)
        if p is None:
            raise KeyError(f"object_store has no key {key!r}")
        return p.read_text(encoding="utf-8")

    read_string = read

    def read_bytes(self, key: str) -> bytes:
        p = self._find(key)
        if p is None:
            raise KeyError(f"object_store has no key {key!r}")
        return p.read_bytes()

    def read_json(self, key: str):
        return json.loads(self.read(key))

    def contains_key(self, key: str) -> bool:
        return self._find(key) is not None

    def __contains__(self, key: str) -> bool:
        return self.contains_key(key)

    def delete(self, key: str) -> bool:
        k = self._norm(key)
        found = False
        p = self._write / k
        if p.is_file():
            p.unlink()
            found = True
        if any((d / k).is_file() for d in self._dirs[1:]) and k not in self._hidden:
            self._hidden.add(k)
            found = True
        return found

    def get_file_path(self, key: str) -> str:
        """The local file path for a key. For an existing one, where it is; for a new one, the place in the write directory (the directory is created first)."""
        p = self._find(key)
        if p is not None:
            return str(p)
        p = self._write / self._norm(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        return str(p)

    @property
    def keys(self) -> list[str]:
        out: set[str] = set()
        for i, d in enumerate(self._dirs):
            if not d.is_dir():
                continue
            for p in d.rglob("*"):
                if p.is_file():
                    k = p.relative_to(d).as_posix()
                    if i == 0 or k not in self._hidden:
                        out.add(k)
        return sorted(out)

    def __iter__(self):
        return iter(self.keys)
