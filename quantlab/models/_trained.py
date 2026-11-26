"""训练出来的模型：文件的格式、存取、打分。

长期评级的模型是几行公式，写在模块里就行。短期交易信号的模型是训练出来的一大堆决策树，放在文件里：

    <数据目录>/models/<版本>/model.json.gz

规矩（Allen 2026-11-22 定）：
- **一个版本一个文件，写了就不再改**。重新训练 = 新的版本号（short_v2……）和新的模型模块。
- 模型模块里写死这个文件的 sha256（MODEL_SHA256）。读的时候核对，对不上就报错：文件被换过的话评级会悄悄变，
  而发布出去的评级不能变。
- 文件不进 git。本机训练（ql study short-train），再传到云上的桶里。
- 打分不依赖 LightGBM：训练时把树导出成几个数组，这里用 numpy 自己走树。线上的镜像不用装 LightGBM，
  测试里和 LightGBM 自己的预测逐个对答案（tests/research/test_trained.py）。

文件内容（JSON）：format、version、features（列的顺序就是训练时的顺序）、boosters（几个模型取平均）、
meta（训练的参数、数据版本、训练用到哪一天……只是记录，打分不用）、trees（所有树的节点摊平成几个等长的数组）。
"""
import gzip
import hashlib
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.contracts.errors import GradeError

FORMAT = 1
MISSING = {"None": 0, "Zero": 1, "NaN": 2}       # LightGBM 对缺失值的三种处理
ZERO = 1e-35                                      # LightGBM 里"算作 0"的界限（kZeroThreshold）


def path(root: Path | str, version: str) -> Path:
    return Path(root) / "models" / version / "model.json.gz"


def sha256(file: Path) -> str:
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()


def pack(version: str, features: list[str], dumps: list[dict], meta: dict | None = None) -> dict:
    """dumps：每个 LightGBM 模型的 booster.dump_model()。返回可以存成文件的内容。
    只支持数值特征的回归树（split 都是"<="）；遇到别的就报错，不悄悄算错。"""
    t = {k: [] for k in ("feature", "threshold", "left", "right", "default_left", "missing", "value")}
    roots = []

    def add(node: dict) -> int:
        i = len(t["feature"])
        for k in t:
            t[k].append(0)
        if "leaf_value" in node and "split_feature" not in node:
            t["feature"][i], t["value"][i] = -1, float(node["leaf_value"])
            return i
        if node.get("decision_type") != "<=":
            raise ValueError(f"Unsupported split {node.get('decision_type')!r} (only <= on numeric features is supported)")
        t["feature"][i] = int(node["split_feature"])
        t["threshold"][i] = float(node["threshold"])
        t["default_left"][i] = int(bool(node["default_left"]))
        t["missing"][i] = MISSING[node["missing_type"]]
        t["left"][i] = add(node["left_child"])
        t["right"][i] = add(node["right_child"])
        return i

    for dump in dumps:
        if len(dump["feature_names"]) != len(features):
            raise ValueError(f"The model has {len(dump['feature_names'])} features, the list has {len(features)}")
        for tree in dump["tree_info"]:
            roots.append(add(tree["tree_structure"]))
    return {"format": FORMAT, "version": version, "features": list(features), "boosters": len(dumps),
            "meta": meta or {}, "trees": {**t, "roots": roots}}


def save(root: Path | str, version: str, content: dict) -> tuple[Path, str]:
    """写文件，返回（路径，sha256）。这个版本已经有文件了：内容相同就什么都不做，不同就报错（一个版本只写一次）。"""
    file = path(root, version)
    raw = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
    data = gzip.compress(raw, mtime=0)                    # mtime=0：同样的内容得到同样的文件、同样的哈希
    if file.exists():
        if file.read_bytes() == data:
            return file, sha256(file)
        raise FileExistsError(f"{file} already exists with different content. A version is written only once; retrain under a new version number")
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.rename(file)
    return file, sha256(file)


@dataclass(frozen=True)
class Model:
    version: str
    features: tuple[str, ...]
    boosters: int
    meta: dict
    feature: np.ndarray
    threshold: np.ndarray
    left: np.ndarray
    right: np.ndarray
    default_left: np.ndarray
    missing: np.ndarray
    value: np.ndarray
    roots: np.ndarray

    def predict(self, x: np.ndarray) -> np.ndarray:
        """x：行 = 股票，列按 self.features 的顺序。返回每行的分数：每个模型把自己所有树的叶子值加起来，再对模型取平均。
        做法：所有树一起走。at[i, k] 是第 i 行在第 k 棵树里走到的节点，每一轮往下走一层，直到都到叶子。"""
        x = np.asarray(x, dtype="float64")
        if x.ndim != 2 or x.shape[1] != len(self.features):
            raise ValueError(f"Expected {len(self.features)} columns, got {x.shape}")
        at = np.tile(self.roots, (len(x), 1))
        rows = np.arange(len(x))[:, None]
        while True:
            f = self.feature[at]
            inner = f >= 0
            if not inner.any():
                break
            v = x[rows, np.where(inner, f, 0)]
            kind, default = self.missing[at], self.default_left[at].astype(bool)
            nan = np.isnan(v)
            v0 = np.where(nan, 0.0, v)                                         # 缺失按 0 比：None 的做法
            lost = (nan & (kind == 2)) | ((nan | (np.abs(v0) <= ZERO)) & (kind == 1))
            go_left = np.where(lost, default, v0 <= self.threshold[at])
            at = np.where(inner, np.where(go_left, self.left[at], self.right[at]), at)
        return self.value[at].sum(axis=1) / self.boosters


def read(file: Path | str, expect_sha256: str | None = None) -> Model:
    file = Path(file)
    if not file.exists():
        raise GradeError(f"Model file not found: {file}. Train it locally (ql study short-train) or fetch it from the bucket")
    if expect_sha256 is not None:
        got = sha256(file)
        if got != expect_sha256:
            raise GradeError(f"Model file {file} has sha256 {got[:12]}…, the model module says {expect_sha256[:12]}…: the file was replaced")
    c = json.loads(gzip.decompress(file.read_bytes()))
    if c.get("format") != FORMAT:
        raise GradeError(f"Model file {file} has format {c.get('format')}; this code only reads {FORMAT}")
    t = c["trees"]
    ints = {k: np.asarray(t[k], dtype="int64") for k in ("feature", "left", "right", "default_left", "missing", "roots")}
    return Model(c["version"], tuple(c["features"]), int(c["boosters"]), c["meta"], ints["feature"],
                 np.asarray(t["threshold"], dtype="float64"), ints["left"], ints["right"], ints["default_left"],
                 ints["missing"], np.asarray(t["value"], dtype="float64"), ints["roots"])


@cache
def _load(file: str, expect_sha256: str) -> Model:
    return read(file, expect_sha256)


def load(version: str, expect_sha256: str, root: Path | str | None = None) -> Model:
    """读这个版本的模型文件（核对 sha256）。同一个进程里只读一次。root 默认是配置里的数据目录。"""
    if root is None:
        from quantlab.core.settings import load as settings
        root = settings().data_root
    from quantlab.data.mirror import local_file  # 有正本、本地没有：先从正本下载
    file = local_file(root, path(root, version).relative_to(root).as_posix())
    return _load(str(file), expect_sha256)


def score(x: pd.DataFrame, version: str, features: list[str], expect_sha256: str,
          root: Path | str | None = None) -> tuple[pd.Series, dict[int, str]]:
    """模型模块的 score 调这个。x：一个评级日的因子表（行索引 sid，只含股票池）。每只都打分：树自己会处理缺的因子。"""
    model = load(version, expect_sha256, root)
    if list(model.features) != list(features):
        raise GradeError(f"{version}: the features in the model file differ from FEATURES in the module")
    return pd.Series(model.predict(x[list(features)].to_numpy("float64")), index=x.index, dtype="float64"), {}
