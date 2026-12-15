""".litematic 材料预览。nbtlib 读取 NBT，litemapy 解析方块状态和实体。

只需要调色板频数，避免 Schematic.from_nbt 创建可编辑的三维 Region 并逐格填充。
容器仅读 vanilla Items，Create 自有存储的限制见 Docs/architecture/api/parsing.md。
"""
from __future__ import annotations

import gzip
from collections import Counter
from io import BytesIO
from math import prod

import nbtlib
import numpy as np
from litemapy import BlockState, Entity, TileEntity

from app.services.parsing.models import MaterialEntry, ParseMeta, ParsedMaterialList
from app.services.parsing.normalize import SKIP_BLOCKS

from .base import MaterialParser
from .palette_counts import palette_counts


class LitematicParseError(Exception):
    """.litematic 解析失败，由批量接口转换为单文件错误。"""


# 部分 Create 转出的投影缺少这些列表，按 litemapy 约定补空（issue #8）。
_OPTIONAL_REGION_LIST_KEYS: tuple[str, ...] = (
    "Entities",
    "TileEntities",
    "PendingBlockTicks",
    "PendingFluidTicks",
)


def _ensure_optional_region_keys(nbt: nbtlib.Compound) -> None:
    """只补全本次上传的局部 NBT，避免深拷贝整棵树。"""
    regions = nbt.get("Regions")
    if not isinstance(regions, dict):
        return
    for region in regions.values():
        if not isinstance(region, dict):
            continue
        for key in _OPTIONAL_REGION_LIST_KEYS:
            if key not in region:
                region[key] = nbtlib.List[nbtlib.Compound]()


def _xyz(tag: nbtlib.Compound) -> tuple[int, int, int]:
    return int(tag["x"]), int(tag["y"]), int(tag["z"])


def _validate_structure(root: nbtlib.Compound) -> None:
    """保留 litemapy 的元数据与包围盒检查，不按不可信的尺寸分配数组。"""
    meta, regions = root["Metadata"], root["Regions"]
    for key in ("Version", "MinecraftDataVersion"):
        int(root[key])
    for key in ("TimeCreated", "TimeModified"):
        int(meta[key])
    if not {"Name", "Author", "Description"} <= meta.keys():
        raise ValueError("投影元数据不完整")
    if meta.get("RegionCount", len(regions)) != len(regions):
        raise ValueError("投影区域数量不匹配")

    lower = [float("inf")] * 3
    upper = [float("-inf")] * 3
    for region in regions.values():
        bounds = zip(_xyz(region["Position"]), _xyz(region["Size"]))
        for axis, (pos, size) in enumerate(bounds):
            if not size:
                raise ValueError("区域尺寸不能为零")
            lo, hi = pos + min(0, size + 1), pos + max(0, size - 1)
            lower[axis] = min(lower[axis], lo)
            upper[axis] = max(upper[axis], hi)
    enclosure = tuple(b - a + 1 for a, b in zip(lower, upper)) if regions else (0, 0, 0)
    if enclosure != _xyz(meta["EnclosingSize"]):
        raise ValueError("投影包围盒与区域尺寸不匹配")


class LitematicParser(MaterialParser):
    """解析 .litematic 字节流，分组统计材料和容器物品。"""

    def parse(self, data: bytes, filename: str) -> ParsedMaterialList:
        try:
            with gzip.GzipFile(fileobj=BytesIO(data), mode="rb") as stream:
                root = nbtlib.File.parse(stream)
            _ensure_optional_region_keys(root)
            _validate_structure(root)
            return self._materials(root, filename)
        except Exception as exc:
            # nbtlib、litemapy 及计数阶段的结构错误均只影响当前文件。
            raise LitematicParseError(str(exc)) from exc

    @staticmethod
    def _materials(root: nbtlib.Compound, filename: str) -> ParsedMaterialList:
        blocks_counter: Counter[str] = Counter()
        container_counter: Counter[str] = Counter()
        total_volume = 0

        for region in root["Regions"].values():
            shape = tuple(abs(n) for n in _xyz(region["Size"]))
            total_volume += prod(shape)
            palette = [BlockState.from_nbt(state).id for state in region["BlockStatePalette"]]
            words = np.asarray(region["BlockStates"])
            for index, count in palette_counts(words, shape, len(palette)):
                bid = palette[index]
                if bid not in SKIP_BLOCKS:
                    blocks_counter[bid] += count

            for entity in region["Entities"]:
                Entity.from_nbt(entity)
            for tile in region["TileEntities"]:
                items = TileEntity.from_nbt(tile).data.get("Items")
                if not items:
                    continue
                for it in items:
                    item_id = str(it.get("id", ""))
                    if not item_id:
                        continue
                    # 兼容经典 Count（Byte/Int）与新版小写 count
                    raw_count = it.get("Count", it.get("count", 1))
                    try:
                        count = int(raw_count)
                    except (TypeError, ValueError):
                        continue
                    if count > 0:
                        container_counter[item_id] += count

        blocks = tuple(
            MaterialEntry(item_id=i, count=c) for i, c in blocks_counter.most_common()
        )
        container_items = tuple(
            MaterialEntry(item_id=i, count=c) for i, c in container_counter.most_common()
        )
        meta = ParseMeta(
            filename=filename,
            schematic_name=str(root["Metadata"]["Name"]),
            author=str(root["Metadata"]["Author"]),
            region_count=len(root["Regions"]),
            total_blocks=sum(blocks_counter.values()),
            total_volume=total_volume,
        )
        return ParsedMaterialList(blocks=blocks, container_items=container_items, meta=meta)
