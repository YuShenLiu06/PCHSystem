"""对 NBT LongArray 中连续存储的调色板索引分片计数。"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from math import prod

import numpy as np

# 每片是 64 个索引的整数倍，任意位宽下分片都恰好落在 long 边界。
_CHUNK_SIZE = 256 * 1024
_MAX_WORKERS = 4
# 进程内共享，首次提交任务时才创建线程。并发请求不会各自再开四条线程。
_POOL = ThreadPoolExecutor(max_workers=_MAX_WORKERS, thread_name_prefix="litematic")


def _worker_count(volume: int) -> int:
    # 后端启动时可能设置了 CPU 亲和性，按实际可用的核心数分配任务。
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1
    chunks = (volume + _CHUNK_SIZE - 1) // _CHUNK_SIZE
    return min(chunks, cpus, _MAX_WORKERS)


def _histogram(
    words: np.ndarray,
    shape: tuple[int, int, int],
    palette_size: int,
    bits: int,
    offsets: range,
) -> tuple[np.ndarray, np.ndarray]:
    """只读共享的压缩数据，返回本片每个状态的数量和首次出现次序。"""
    width, height, length = shape
    volume = prod(shape)
    first = np.full(palette_size, volume, dtype=np.int64)
    counts = np.zeros(palette_size, dtype=np.int64)
    weights = 1 << np.arange(bits, dtype=np.min_scalar_type((1 << bits) - 1))
    # 若第一个方块的索引为 0，就已知该状态的首次位置。稀疏场景中可省去
    # 对大量 0 的坐标换算，但仍计入其数量，是否跳过由材料 ID 决定。
    zero_first = int(words[0]) & ((1 << bits) - 1) == 0
    if zero_first:
        first[0] = 0
    for offset in offsets:
        size = min(_CHUNK_SIZE, volume - offset)
        chunk = words[offset * bits // 64 : ((offset + size) * bits + 63) // 64]
        if zero_first and not np.any(chunk):
            counts[0] += size
            continue
        # nbtlib 的 long 为大端有符号数。转小端字节后按低位在前连续展开，
        # 只取有效位，去掉最后一个 long 的填充。跨 long 的状态无需特殊处理。
        raw = chunk.astype("<i8", copy=False).view(np.uint8)
        binary = np.unpackbits(raw, bitorder="little", count=size * bits).reshape(size, bits)
        indices = binary @ weights
        if indices.max() >= palette_size:
            raise ValueError("方块索引超出调色板范围")
        counts += np.bincount(indices, minlength=palette_size)
        if zero_first:
            positions = np.flatnonzero(indices)
            indices = indices[positions]
        else:
            positions = np.arange(size)
        order = _visit_order(positions + offset, width, height, length)
        np.minimum.at(first, indices, order)
    return counts, first


def _visit_order(index: np.ndarray, width: int, height: int, length: int) -> np.ndarray:
    # 存储顺序为 y,z,x，litemapy 的 block_positions() 按 x,y,z 访问。
    # 同数材料沿用原先首次遇到的顺序，避免并行完成次序影响预览。
    yz, x = divmod(index, width)
    y, z = divmod(yz, length)
    return (x * height + y) * length + z


def palette_counts(
    words: np.ndarray, shape: tuple[int, int, int], palette_size: int
) -> list[tuple[int, int]]:
    """返回按首次访问顺序排列的 (调色板索引, 数量)，不构建整张三维方块表。"""
    volume = prod(shape)
    bits = max(2, (palette_size - 1).bit_length())
    if words.ndim != 1 or words.dtype.kind not in "iu":
        raise ValueError("方块数据必须是一维整数数组")
    if not palette_size or not volume or len(words) != (volume * bits + 63) // 64:
        raise ValueError("区域尺寸、调色板或方块数组长度有误")

    workers = _worker_count(volume)

    def count(worker: int) -> tuple[np.ndarray, np.ndarray]:
        # 轮流分配连续切片，避免空白集中在某一侧时工作量过于悬殊。
        offsets = range(worker * _CHUNK_SIZE, volume, workers * _CHUNK_SIZE)
        return _histogram(words, shape, palette_size, bits, offsets)

    if workers == 1:
        counts, first = count(0)
    else:
        parts = _POOL.map(count, range(workers))
        counts, first = next(parts)
        for part_counts, part_first in parts:
            counts += part_counts
            np.minimum(first, part_first, out=first)
    return [(int(i), int(counts[i])) for i in np.argsort(first) if counts[i]]
