"""A data source's answers kept for one data day, so a rerun of the same update asks the source nothing it already asked
(2026-12-15: an update stopped by a check threw away 15 minutes of FMP calls, and the rerun made them all again).

One file per endpoint under data/stage/answers/<day>/ (JSON lines: params, data). The update keeps them while it is
stopped by a check or fails, and deletes them once it commits, when the source isn't ready yet (its answers would hold
no data for the day), or when another day is updated. `ql data update --fresh` starts with none, for when the source
has fixed something since.
"""
import json
import shutil
import threading
from pathlib import Path

ROOT = Path("stage") / "answers"          # under the data directory


class Answers:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._known: dict[tuple[str, str], object] = {}
        for f in sorted(self.folder.glob("*.jsonl")) if self.folder.exists() else []:
            endpoint = f.stem.replace("__", "/")
            with f.open(encoding="utf-8") as lines:
                for line in lines:
                    try:
                        x = json.loads(line)
                    except ValueError:            # a line cut short when the run was killed
                        continue
                    self._known[(endpoint, _key(x["params"]))] = x["data"]

    def __len__(self) -> int:
        return len(self._known)

    def get(self, endpoint: str, params: dict):
        """The kept answer, or None."""
        return self._known.get((endpoint, _key(params)))

    def put(self, endpoint: str, params: dict, data) -> None:
        line = json.dumps({"params": params, "data": data}, default=str)
        with self._lock:
            self._known[(endpoint, _key(params))] = data
            self.folder.mkdir(parents=True, exist_ok=True)
            with (self.folder / f"{endpoint.replace('/', '__')}.jsonl").open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def drop(self) -> None:
        with self._lock:
            self._known = {}
            shutil.rmtree(self.folder, ignore_errors=True)


def for_day(data_root: str | Path, day, fresh: bool = False) -> Answers:
    """The answers kept for this data day; those of other days are deleted (fresh: this day's too)."""
    root = Path(data_root) / ROOT
    if root.exists():
        for old in root.iterdir():
            if fresh or old.name != str(day):
                shutil.rmtree(old, ignore_errors=True)
    return Answers(root / str(day))


def _key(params: dict) -> str:
    return json.dumps(params, sort_keys=True, default=str)
