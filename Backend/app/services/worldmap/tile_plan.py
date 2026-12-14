"""两种引擎共用的瓦片任务与逐区块写回条件。"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# id、cx、cz、revision、首次点亮/最新贡献/最近渲染的微秒时间、首次/最新贡献账号、脏标记。
RenderRow = tuple[int, int, int, int, int, int, int | None, int | None, int | None, bool]

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def from_epoch_us(value: int) -> datetime:
    return _EPOCH + timedelta(microseconds=value)


def to_epoch_us(value: datetime) -> int:
    return (value - _EPOCH) // timedelta(microseconds=1)


@dataclass(slots=True)
class TilePlan:
    tx: int
    ty: int
    coords: list[tuple[int, int]]
    chunk_ids: list[int]
    revisions: list[int]
    contributor: int | None
    source_us: int


def plan_tiles_python(rows: list[RenderRow], *, force: bool) -> list[TilePlan]:
    """Python 引擎按父瓦片成组，先未渲染再旧脏片。与 Rust 使用相同的平局规则。"""
    grouped: dict[tuple[int, int], list[RenderRow]] = defaultdict(list)
    for row in rows:
        grouped[row[1] >> 4, row[2] >> 4].append(row)

    priorities: dict[tuple[int, int], tuple[int, int]] = {}
    groups: dict[tuple[int, int], tuple[int, int]] = {}
    for key, chunks in grouped.items():
        if not force and all(not c[9] and c[6] is not None for c in chunks):
            continue
        priority = min((0, c[4]) if c[6] is None else (1, c[6]) for c in chunks)
        priorities[key] = priority
        group = (key[0] >> 1, key[1] >> 1)
        groups[group] = min(groups.get(group, priority), priority)

    def order(key: tuple[int, int]) -> tuple:
        group = (key[0] >> 1, key[1] >> 1)
        return groups[group], group, priorities[key], key

    plans = []
    for tx, ty in sorted(priorities, key=order):
        chunks = sorted(grouped[tx, ty], key=lambda c: c[0])
        latest = max(chunks, key=lambda c: c[5])
        plans.append(TilePlan(
            tx, ty, [(c[1], c[2]) for c in chunks],
            [c[0] for c in chunks], [c[3] for c in chunks],
            latest[8] if latest[8] is not None else latest[7], latest[5],
        ))
    return plans
