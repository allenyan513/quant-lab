"""self.object_store（M3 文档 9.1 节）：按键存取文本或字节，键里的 / 就是子目录。

回测：写进这次运行自己的目录（run_dir/objects/），读的时候先找运行目录、再找项目的公共目录。
     所以回测不会弄脏每日生产用的键，两次回测也不互相干扰。回测里 delete 一个只在公共目录里有的键，
     只是在这次运行里看不到它，公共目录的文件不动。
live_mode：直接读写项目的公共目录。
没有容量限制。
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath


class ObjectStore:
    def __init__(self, write_dir: Path, read_dirs: list[Path]):
        self._write = Path(write_dir)
        self._dirs = [self._write] + [Path(d) for d in read_dirs if Path(d) != self._write]
        self._hidden: set[str] = set()            # 回测里删掉的公共键
        self.saved: list[str] = []                # 这次运行里存过的键（引擎数评级日用）

    # —— 内部 ——

    @staticmethod
    def _norm(key: str) -> str:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("object_store 的键不能为空")
        p = PurePosixPath(key.replace("\\", "/"))
        if p.is_absolute() or ".." in p.parts:
            raise ValueError(f"object_store 的键不能是绝对路径，也不能有 ..：{key!r}")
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

    # —— QC 的接口 ——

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
            raise TypeError(f"object_store.save 只接受 str 或 bytes，收到 {type(value).__name__}（JSON 用 save_json）")
        self._hidden.discard(k)
        if k not in self.saved:
            self.saved.append(k)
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
            raise KeyError(f"object_store 里没有键 {key!r}")
        return p.read_text(encoding="utf-8")

    read_string = read

    def read_bytes(self, key: str) -> bytes:
        p = self._find(key)
        if p is None:
            raise KeyError(f"object_store 里没有键 {key!r}")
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
        """键对应的本地文件路径。已有的给它所在的位置；没有的给写入目录里的位置（目录先建好）。"""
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
