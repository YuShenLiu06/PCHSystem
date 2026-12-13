"""标准 Minecraft 1.20+ Anvil (.mca) 测试存档写入器（仅测试与本地演示使用，不入生产代码）。"""
from __future__ import annotations

import io
import math
import struct
import zlib
from pathlib import Path

import nbtlib
import numpy as np

_SECTOR_BYTES = 4096


def _pack_section_indices(palette_len: int, indices_yzx: np.ndarray) -> list[int]:
    """按 Minecraft 1.16+ 非跨 long 规则打包 4096 个方块状态索引为 signed int64 列表。"""
    if palette_len <= 1:
        return []
    bits = max(4, (palette_len - 1).bit_length())
    values_per_long = 64 // bits
    flat = indices_yzx.reshape(4096)
    n_longs = math.ceil(4096 / values_per_long)
    packed: list[int] = []
    idx = 0
    for _ in range(n_longs):
        val = 0
        for slot in range(values_per_long):
            if idx >= 4096:
                break
            val |= (int(flat[idx]) & ((1 << bits) - 1)) << (slot * bits)
            idx += 1
        if val >= (1 << 63):
            val -= 1 << 64
        packed.append(val)
    return packed


def build_anvil_chunk_nbt(
    cx: int,
    cz: int,
    surface_blocks: list[list[str]],
    surface_heights: list[list[int]],
    *,
    water_level: int | None = None,
    nether_ceiling_y: int | None = None,
    data_version: int = 3465,
) -> bytes:
    """构造 100% 符合 Minecraft 1.20+ 规范的单个 Chunk NBT 字节流。

    - ``surface_blocks[lz][lx]`` 为地表顶层方块 registry id；``surface_heights[lz][lx]`` 为高度 y。
    - ``water_level`` 指定且 ``y < water_level`` 时在地表之上填水至 ``water_level``。
    - ``nether_ceiling_y`` 指定时在 ``nether_ceiling_y..127`` 填充基岩/地狱岩顶盖，
      中间空出的纯空气层不生成非空气方块（用于回归测试下界大空洞渲染）。
    """
    min_y = min(min(row) for row in surface_heights)
    max_y = max(max(row) for row in surface_heights)
    if water_level is not None:
        max_y = max(max_y, water_level)
    if nether_ceiling_y is not None:
        max_y = max(max_y, 127)

    min_sec = min_y // 16
    max_sec = max_y // 16
    sections_list = []

    for sec_y in range(min_sec, max_sec + 1):
        base_y = sec_y * 16
        palette: list[str] = ["minecraft:air"]
        palette_idx: dict[str, int] = {"minecraft:air": 0}
        grid = np.zeros((16, 16, 16), dtype=np.int32)

        def _pid(block_name: str) -> int:
            existing = palette_idx.get(block_name)
            if existing is not None:
                return existing
            new_i = len(palette)
            palette.append(block_name)
            palette_idx[block_name] = new_i
            return new_i

        for lz in range(16):
            for lx in range(16):
                sy = surface_heights[lz][lx]
                bname = surface_blocks[lz][lx]
                for ly in range(16):
                    wy = base_y + ly
                    if nether_ceiling_y is not None and wy >= nether_ceiling_y:
                        grid[ly, lz, lx] = _pid(
                            "minecraft:bedrock" if wy >= 125 else "minecraft:netherrack"
                        )
                    elif wy == sy:
                        grid[ly, lz, lx] = _pid(bname)
                    elif wy < sy:
                        grid[ly, lz, lx] = _pid("minecraft:stone")
                    elif water_level is not None and wy <= water_level:
                        grid[ly, lz, lx] = _pid("minecraft:water")

        palette_nbt = nbtlib.List[nbtlib.Compound](
            [nbtlib.Compound({"Name": nbtlib.String(name)}) for name in palette]
        )
        bs_compound = nbtlib.Compound({"palette": palette_nbt})
        if len(palette) > 1:
            bs_compound["data"] = nbtlib.LongArray(_pack_section_indices(len(palette), grid))
        sections_list.append(
            nbtlib.Compound(
                {
                    "Y": nbtlib.Byte(sec_y),
                    "block_states": bs_compound,
                }
            )
        )

    root = nbtlib.File(
        nbtlib.Compound(
            {
                "DataVersion": nbtlib.Int(data_version),
                "xPos": nbtlib.Int(cx),
                "zPos": nbtlib.Int(cz),
                "Status": nbtlib.String("minecraft:full"),
                "sections": nbtlib.List[nbtlib.Compound](sections_list),
            }
        )
    )
    buf = io.BytesIO()
    root.write(buf)
    return buf.getvalue()


def write_anvil_region_for_chunks(
    region_dir: Path,
    chunks: list[tuple[int, int, bytes, int]],
) -> list[Path]:
    """将 ``(cx, cz, raw_chunk_nbt_bytes, unix_timestamp)`` 批量写入标准 ``r.<rx>.<rz>.mca`` 文件。"""
    region_dir.mkdir(parents=True, exist_ok=True)
    grouped: dict[tuple[int, int], list[tuple[int, int, bytes, int]]] = {}
    for cx, cz, nbt_bytes, ts in chunks:
        grouped.setdefault((cx >> 5, cz >> 5), []).append((cx, cz, nbt_bytes, ts))

    written: list[Path] = []
    for (rx, rz), items in grouped.items():
        mca_path = region_dir / f"r.{rx}.{rz}.mca"
        locations = bytearray(_SECTOR_BYTES)
        timestamps = bytearray(_SECTOR_BYTES)
        sectors = bytearray()
        next_sector = 2

        for cx, cz, nbt_bytes, ts in items:
            compressed = zlib.compress(nbt_bytes, level=6)
            chunk_payload = struct.pack(">IB", len(compressed) + 1, 2) + compressed
            sector_count = math.ceil(len(chunk_payload) / _SECTOR_BYTES)
            padded = chunk_payload + b"\x00" * (sector_count * _SECTOR_BYTES - len(chunk_payload))

            idx = (cx & 31) + ((cz & 31) << 5)
            loc_off = idx * 4
            locations[loc_off] = (next_sector >> 16) & 0xFF
            locations[loc_off + 1] = (next_sector >> 8) & 0xFF
            locations[loc_off + 2] = next_sector & 0xFF
            locations[loc_off + 3] = sector_count & 0xFF
            struct.pack_into(">I", timestamps, loc_off, max(0, int(ts)))

            sectors.extend(padded)
            next_sector += sector_count

        mca_path.write_bytes(bytes(locations) + bytes(timestamps) + bytes(sectors))
        written.append(mca_path)

    return written
