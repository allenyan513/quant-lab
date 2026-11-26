"""发布一天的评级：写内容原文、每只股票的评级行，取下一个发布序号；判重、判冲突。

**每个"产品 + 日期 + 模型版本"只发布一次**，这是对网站的承诺：发布出去的评级不再变，要更正就用新的版本号。
守这一条的是两层：
  1. 这里先查有没有发布过：有就比较内容哈希，相同记 duplicate，不同记 conflict，都不再发布；
  2. 数据库的唯一索引 job_runs_one_published（sql/001）：检查和写入之间被别人抢先发布时，写入被拒绝，
     这里接住 UniqueViolation 再按第 1 条判。
判重和判冲突的逻辑照旧 legends/qc-lab/qclab/grades/job.py 的 _finish_backtest 搬来。

内容哈希和规范写法在 quantlab/sweetvaluelab/contracts/payload.py（和网站的约定），这里只导入，不复制。
"""
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

import psycopg

from quantlab.core import runs
from quantlab.core.log import log
from quantlab.sweetvaluelab.contracts.payload import payload_hash, to_text

from . import store


@dataclass(frozen=True)
class Published:
    state: Literal["published", "duplicate", "conflict"]
    seq: int | None                  # 发布序号；只有 published 有
    payload_hash: str


def publish(conn, product: str, body: dict, run_id: UUID) -> Published:
    """在调用方的事务里发布 body，并把 run_id 这一行运行记录改成对应的状态。"""
    text, digest = to_text(body), payload_hash(body)
    as_of, version = date.fromisoformat(body["as_of"]), body["model_version"]
    runs.note(conn, run_id, data_through=date.fromisoformat(body["data_through"]),
              universe_name=body["universe"]["name"], universe_size=body["universe"]["size"],
              counts=body["counts"], schema_version=body["schema_version"], payload_hash=digest)
    existing = runs.published(conn, product, as_of, version)
    if existing is None:
        try:
            with conn.transaction():                     # 保存点：唯一索引冲突时只回滚这一小段
                seq = runs.publish(conn, run_id, text)
                store.write_rows(conn, body)
            log("grades.published", product=product, as_of=as_of, model_version=version, seq=seq,
                counts=body["counts"])
            return Published("published", seq, digest)
        except psycopg.errors.UniqueViolation:           # 检查和写入之间被别人抢先发布了
            existing = runs.published(conn, product, as_of, version)
            if existing is None:                         # 不是同一个键的冲突（不该发生）：原样抛出
                raise
    same = existing["payload_hash"] == digest
    runs.finish(conn, run_id, "duplicate" if same else "conflict",
                error=None if same else f"和已发布的那次运行 {existing['run_id']} 的内容不同")
    log("grades.duplicate" if same else "grades.conflict", severity="INFO" if same else "WARNING",
        product=product, as_of=as_of, model_version=version, published_run=existing["run_id"])
    return Published("duplicate" if same else "conflict", None, digest)
