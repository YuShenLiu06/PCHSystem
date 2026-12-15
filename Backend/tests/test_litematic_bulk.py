"""批量解码与 litemapy 逐坐标读取的结果（含同数量时的顺序）必须一致。"""
from __future__ import annotations

import gzip
from collections import Counter
from io import BytesIO

import nbtlib as nbt
import pytest
from litemapy import BlockState, Region, Schematic, TileEntity

from app.services.parsing.models import MaterialEntry
from app.services.parsing.normalize import SKIP_BLOCKS
from app.services.parsing.parsers.litematic import LitematicParseError, LitematicParser


def _parse(root):
    stream = BytesIO()
    nbt.File(root).write(stream)
    return LitematicParser().parse(gzip.compress(stream.getvalue()), "test.litematic")


def _compare_with_litemapy(root):
    schematic = Schematic.from_nbt(root)
    counts = Counter()
    for region in schematic.regions.values():
        for pos in region.block_positions():
            block_id = region[pos].id
            if block_id not in SKIP_BLOCKS:
                counts[block_id] += 1

    parsed = _parse(root)
    assert parsed.blocks == tuple(MaterialEntry(*pair) for pair in counts.most_common())
    assert parsed.meta.total_blocks == counts.total()
    assert parsed.meta.total_volume == sum(r.volume() for r in schematic.regions.values())
    assert parsed.meta.region_count == len(schematic.regions)
    return parsed


def test_negative_size_and_multiple_regions():
    main = Region(0, 0, 0, -11, 3, 3)
    # 沙子先写入调色板和打包数组，旧的 x、y、z 遍历顺序却先遇到箱子。
    main[-9, 0, 0] = BlockState("minecraft:sand")
    main[-10, 0, 1] = BlockState("minecraft:chest")
    main[0, 0, 1] = BlockState("minecraft:oak_log", axis="x")
    main[0, 0, 2] = BlockState("minecraft:oak_log", axis="z")
    main[-10, 0, 0] = BlockState("minecraft:stone")
    items = nbt.List[nbt.Compound]([
        nbt.Compound({"id": nbt.String("minecraft:stick"), "Count": nbt.Byte(3)}),
        nbt.Compound({"id": nbt.String("minecraft:stick"), "count": nbt.Int(5)}),
    ])
    main.tile_entities.append(TileEntity(nbt.Compound({"z": nbt.Int(1), "Items": items})))
    other = Region(1, 0, 0, 2, 1, 1)
    other[0, 0, 0] = BlockState("minecraft:oak_log", axis="x")
    other[1, 0, 0] = BlockState("minecraft:water")
    root = Schematic(regions={"main": main, "other": other}).to_nbt()
    # 索引 0 对应石头，索引 5 对应空气，跳过规则应按 ID 判断。
    palette = root["Regions"]["main"]["BlockStatePalette"]
    palette[0], palette[5] = palette[5], palette[0]

    parsed = _compare_with_litemapy(root)
    assert parsed.container_items == (MaterialEntry("minecraft:stick", 8),)
    assert parsed.blocks[1] == MaterialEntry("minecraft:oak_log", 3)


@pytest.mark.parametrize("states", [1, 4, 16, 17, 33, 256, 257])
def test_palette_width_and_last_partial_word(states):
    region = Region(0, 0, 0, 323, 1, 1)
    for i in range(1, 323):
        if i % states:
            region[i, 0, 0] = BlockState(f"test:block_{i % states}")
    _compare_with_litemapy(region.as_schematic().to_nbt())


def test_single_large_region_with_seven_bit_indices():
    # 81³ = 531441，108 个状态，覆盖跨 long、分片边界和不足 64 个体素的尾部。
    region = Region(0, 0, 0, 81, 81, 81)
    for i in range(1, 107):
        region[i % 81, 0, 1 + i // 81] = BlockState(f"test:block_{i}")
    for index in (262143, 262144, 524287, 524288, 81**3 - 1):
        y, zx = divmod(index, 81**2)
        z, x = divmod(zx, 81)
        region[x, y, z] = BlockState(f"test:block_{index % 106 + 1}")
    # 位于最后一个分片，但遍历时早于其余 x > 0 的方块。
    region[0, 80, 0] = BlockState("test:block_107")
    _compare_with_litemapy(region.as_schematic().to_nbt())


@pytest.mark.parametrize("damage", ["index", "length", "nested", "float", "enclosure", "region_count"])
def test_invalid_region_is_a_parse_error(damage):
    root = Schematic(regions={"main": Region(0, 0, 0, 2, 1, 1)}).to_nbt()
    region = root["Regions"]["main"]
    if damage == "index":
        region["BlockStates"][0] = 3
    elif damage == "length":
        region["BlockStates"] = nbt.LongArray([])
    elif damage == "nested":
        region["BlockStates"] = nbt.List[nbt.LongArray]([nbt.LongArray([0])])
    elif damage == "float":
        region["BlockStates"] = nbt.List[nbt.Float]([nbt.Float("nan")])
    elif damage == "enclosure":
        root["Metadata"]["EnclosingSize"]["x"] = nbt.Int(3)
    else:
        root["Metadata"]["RegionCount"] = nbt.Int(2)
    with pytest.raises(LitematicParseError):
        _parse(root)
