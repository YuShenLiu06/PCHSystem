"""纯同步 Minecraft Anvil (.mca) 2D 表面解析、瓦片渲染与金字塔构建器。

全部函数均为无 DB / 无 async 纯同步逻辑（由 service 层通过 ``asyncio.to_thread`` 卸载，守 RS-7）：
- **仅提取 2D 表面层**：剥离洞穴与地下多层，保留顶层方块色、水深混合与高度坡度阴影。
- **按 `.mca` 区域文件批量读取**：同区域内多区块只打开一次文件（避免 256–20,000 次开关文件）。
- **按区块点亮迷雾**：``render_z0_tile_png`` 只绘制 ``lit_chunks`` 内的区块，未点亮区保持透明黑雾。
- **Anvil 安全解压**：严格校验压缩字节与解压上限（8MB/chunk），防 zlib 炸弹。
"""
from __future__ import annotations

import gzip
import io
import struct
import threading
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, BinaryIO, Iterable, Sequence

import nbtlib
import numpy as np
from PIL import Image

from app.services.worldmap.block_colors import (
    AIR_BLOCKS,
    WATER_BLOCKS,
    get_block_color,
)
from app.services.worldmap.mod_colors import default_resolver

TILE_PX = 256
CHUNK_SIZE = 16
PYRAMID_MIN_Z = -4  # z0 (256格) .. z-4 (4096格)
PNG_COMPRESS_LEVEL = 6

_SECTOR_BYTES = 4096
_MAX_COMPRESSED_CHUNK_BYTES = 2 * 1024 * 1024
_MAX_DECOMPRESSED_CHUNK_BYTES = 8 * 1024 * 1024
_NETHER_ROOF_Y = 120
_MCA_MTIME_MARGIN = timedelta(seconds=2)
_EMPTY_BLOCKS = frozenset(("minecraft:air", "minecraft:cave_air", "minecraft:void_air"))

# 无损 WebP 转换内存 LRU（按 content_hash 缓存，上限 256 张 ≈ 400KB，避免重复编码）
_WEBP_CACHE_MAX = 256
_WEBP_CACHE: OrderedDict[str, bytes] = OrderedDict()
_WEBP_CACHE_LOCK = threading.Lock()


@dataclass(frozen=True)
class ChunkSurface:
    """单个 16×16 区块的 2D 表面提取结果。"""

    cx: int
    cz: int
    rgb: np.ndarray  # shape (16, 16, 3) uint8，索引 [lz, lx]
    height: np.ndarray  # shape (16, 16) int16，索引 [lz, lx]
    has_surface: np.ndarray  # shape (16, 16) bool，排除整列为空气的渲染占位高度
    timestamp: datetime


def resolve_region_dir(mc_world_root: str, dimension_key: str) -> Path | None:
    """定位某维度对应的 ``region`` 目录（支持原版与 Paper/Fabric 多世界布局）。"""
    if not mc_world_root or not mc_world_root.strip():
        return None
    root = Path(mc_world_root).resolve()
    if not root.is_dir():
        return None

    dim = dimension_key.strip().lower()
    if dim in ("minecraft:overworld", "overworld"):
        candidates = [root / "region"]
    elif dim in ("minecraft:the_nether", "the_nether"):
        candidates = [
            root / "DIM-1" / "region",
            root.parent / f"{root.name}_nether" / "DIM-1" / "region",
        ]
    elif dim in ("minecraft:the_end", "the_end"):
        candidates = [
            root / "DIM1" / "region",
            root.parent / f"{root.name}_the_end" / "DIM1" / "region",
        ]
    else:
        ns, _, path = dim.partition(":")
        if not ns or ns in (".", "..") or any(part in ("", ".", "..") for part in path.split("/")):
            return None
        candidates = [root / "dimensions" / ns / path / "region"]

    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def _parse_mca_filename(name: str) -> tuple[int, int] | None:
    if not (name.startswith("r.") and name.endswith(".mca")):
        return None
    parts = name[2:-4].split(".")
    if len(parts) != 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def list_available_world_chunks(
    mc_world_root: str, dimension_key: str
) -> list[tuple[int, int, datetime]]:
    """仅扫描 ``r.<rx>.<rz>.mca`` 8KB 文件头，快速列出服务器存档中已生成的区块及修改时间。"""
    region_dir = resolve_region_dir(mc_world_root, dimension_key)
    if region_dir is None:
        return []

    found: list[tuple[int, int, datetime]] = []
    for mca_file in sorted(region_dir.iterdir()):
        if not mca_file.is_file():
            continue
        coords = _parse_mca_filename(mca_file.name)
        if coords is None:
            continue
        rx, rz = coords
        try:
            with mca_file.open("rb") as fh:
                header = fh.read(_SECTOR_BYTES * 2)
        except OSError:
            continue
        if len(header) < _SECTOR_BYTES * 2:
            continue

        file_mtime = datetime.fromtimestamp(mca_file.stat().st_mtime, tz=timezone.utc)
        for idx in range(1024):
            loc_off = idx * 4
            sector_offset = (
                (header[loc_off] << 16)
                | (header[loc_off + 1] << 8)
                | header[loc_off + 2]
            )
            sector_count = header[loc_off + 3]
            if sector_offset < 2 or sector_count == 0:
                continue
            ts_off = _SECTOR_BYTES + idx * 4
            ts_raw = struct.unpack(">I", header[ts_off : ts_off + 4])[0]
            ts = (
                datetime.fromtimestamp(ts_raw, tz=timezone.utc)
                if ts_raw > 0
                else file_mtime
            )
            lx = idx & 31
            lz = idx >> 5
            found.append(((rx << 5) + lx, (rz << 5) + lz, ts))
    return found


def read_mca_chunk_timestamps_batch(
    region_dir: Path,
    coords: Iterable[tuple[int, int]],
    *,
    min_rendered_by_coord: dict[tuple[int, int], datetime | None] | None = None,
) -> dict[tuple[int, int], datetime]:
    """按 ``r.<rx>.<rz>.mca`` 分组批量读取区块修改时间戳（每个 .mca 文件只打开一次）。

    若提供 ``min_rendered_by_coord`` 且某区域文件 ``stat().st_mtime`` 严格早于该区域内
    所有已点亮区块最早渲染时间超过 2 秒安全余量，则直接跳过打开该 ``.mca`` 文件。
    """
    grouped: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for cx, cz in coords:
        grouped.setdefault((cx >> 5, cz >> 5), []).append((cx, cz))

    result: dict[tuple[int, int], datetime] = {}
    for (rx, rz), items in grouped.items():
        mca_file = region_dir / f"r.{rx}.{rz}.mca"
        try:
            st = mca_file.stat()
        except OSError:
            continue
        file_mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)

        if min_rendered_by_coord is not None:
            rendered_times = [min_rendered_by_coord.get(c) for c in items]
            if all(t is not None for t in rendered_times):
                earliest_rendered = min(t for t in rendered_times if t is not None)
                if file_mtime + _MCA_MTIME_MARGIN < earliest_rendered:
                    continue

        try:
            with mca_file.open("rb") as fh:
                header = fh.read(_SECTOR_BYTES * 2)
        except OSError:
            continue
        if len(header) < _SECTOR_BYTES * 2:
            continue

        for cx, cz in items:
            idx = (cx & 31) + ((cz & 31) << 5)
            loc_off = idx * 4
            sector_offset = (
                (header[loc_off] << 16)
                | (header[loc_off + 1] << 8)
                | header[loc_off + 2]
            )
            if sector_offset < 2 or header[loc_off + 3] == 0:
                continue
            ts_off = _SECTOR_BYTES + idx * 4
            ts_raw = struct.unpack(">I", header[ts_off : ts_off + 4])[0]
            result[(cx, cz)] = (
                datetime.fromtimestamp(ts_raw, tz=timezone.utc)
                if ts_raw > 0
                else file_mtime
            )
    return result


def _decompress_bounded(comp_type: int, payload: bytes) -> bytes | None:
    if len(payload) > _MAX_COMPRESSED_CHUNK_BYTES:
        return None
    if comp_type == 2:  # zlib
        dec = zlib.decompressobj()
        out = dec.decompress(payload, _MAX_DECOMPRESSED_CHUNK_BYTES + 1)
        if len(out) > _MAX_DECOMPRESSED_CHUNK_BYTES:
            return None
        return out
    if comp_type == 1:  # gzip
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as gf:
            out = gf.read(_MAX_DECOMPRESSED_CHUNK_BYTES + 1)
            if len(out) > _MAX_DECOMPRESSED_CHUNK_BYTES:
                return None
            return out
    if comp_type == 3:  # uncompressed
        if len(payload) > _MAX_DECOMPRESSED_CHUNK_BYTES:
            return None
        return payload
    return None


def _unpack_section_indices(
    palette_len: int,
    data_longs: Sequence[int] | np.ndarray | None,
    *,
    padded_longs: bool = True,
) -> np.ndarray:
    """将 4096 个方块状态索引解包为 shape (16, 16, 16) [y, z, x] 的 int32 数组。

    Minecraft 1.16+ (``padded_longs=True``) 使用纯 NumPy 向量化位运算解包，消除 Python 内循环。
    """
    if palette_len <= 1 or data_longs is None or len(data_longs) == 0:
        return np.zeros((16, 16, 16), dtype=np.int32)

    bits = max(4, (palette_len - 1).bit_length())

    if padded_longs:
        # Minecraft 1.16+ Anvil 规范：方块状态索引不跨 64-bit long 边界
        values_per_long = 64 // bits
        needed_longs = (4096 + values_per_long - 1) // values_per_long
        arr = np.asarray(data_longs[:needed_longs], dtype=np.int64).view(np.uint64)
        shifts = np.arange(values_per_long, dtype=np.uint64) * np.uint64(bits)
        mask = np.uint64((1 << bits) - 1)
        unpacked = ((arr[:, None] >> shifts[None, :]) & mask).ravel()
        if unpacked.size >= 4096:
            return unpacked[:4096].astype(np.int32, copy=False).reshape((16, 16, 16))
        out = np.zeros(4096, dtype=np.int32)
        out[: unpacked.size] = unpacked.astype(np.int32, copy=False)
        return out.reshape((16, 16, 16))

    # 1.13–1.15 旧版紧密跨 long 编码
    mask_int = (1 << bits) - 1
    out = np.zeros(4096, dtype=np.int32)
    longs_u = np.asarray(data_longs, dtype=np.int64).view(np.uint64)
    n_longs = int(longs_u.size)
    for i in range(4096):
        bit_start = i * bits
        long_idx = bit_start >> 6
        bit_off = bit_start & 63
        if long_idx >= n_longs:
            break
        v = int(longs_u[long_idx]) >> bit_off
        if bit_off + bits > 64 and long_idx + 1 < n_longs:
            v |= int(longs_u[long_idx + 1]) << (64 - bit_off)
        out[i] = v & mask_int
    return out.reshape((16, 16, 16))


def _extract_raw_sections(
    root_nbt: nbtlib.Compound,
    air_blocks: frozenset[str],
) -> tuple[list[tuple[int, list[str], Any]], bool]:
    """惰性提取非纯空气 section 元数据（不提前解包 4096 索引），按 ``sec_y`` 降序返回。"""
    data_version = int(root_nbt.get("DataVersion", 3465))
    padded_longs = data_version >= 2529  # 1.16+ 不跨 long

    raw_sections = root_nbt.get("sections")
    if raw_sections is None and "Level" in root_nbt:
        level = root_nbt["Level"]
        raw_sections = level.get("Sections")
    if not raw_sections:
        return [], padded_longs

    parsed: list[tuple[int, list[str], Any]] = []
    for sec in raw_sections:
        if "Y" not in sec:
            continue
        sec_y = int(sec["Y"])
        block_states = sec.get("block_states")
        if block_states is not None:
            raw_palette = block_states.get("palette")
            raw_data = block_states.get("data")
        else:
            raw_palette = sec.get("Palette")
            raw_data = sec.get("BlockStates")

        if not raw_palette:
            continue
        palette_names = [
            str(entry.get("Name", "minecraft:air")).lower() for entry in raw_palette
        ]
        # 整层纯空气直接跳过（下界扫描会通过 sec_y 断层识别中间存在纯空气层）
        if len(palette_names) == 1 and palette_names[0] in air_blocks:
            continue
        parsed.append((sec_y, palette_names, raw_data))

    parsed.sort(key=lambda item: item[0], reverse=True)
    return parsed, padded_longs


def _blend_water_vec(seafloor_rgb: np.ndarray, depth: np.ndarray) -> np.ndarray:
    """向量化水深着色（与 ``block_colors.blend_water`` 公式完全一致）。"""
    d = depth.astype(np.float64)
    alpha = np.minimum(0.88, 0.42 + d * 0.045)
    inv = 1.0 - alpha
    darken = np.maximum(0.68, 1.0 - d * 0.022)
    water = np.array([42.0, 82.0, 168.0], dtype=np.float64)
    blended = (
        (seafloor_rgb.astype(np.float64) * inv[:, None] + water[None, :] * alpha[:, None])
        * darken[:, None]
    ).astype(np.int32)
    return np.clip(blended, 0, 255).astype(np.uint8)


def _parse_surface_from_nbt(
    cx: int,
    cz: int,
    raw_nbt: bytes,
    chunk_ts: datetime,
    *,
    dimension_key: str,
    air_blocks: frozenset[str],
    map_data_root: str = "",
    mc_mods_root: str = "",
) -> ChunkSurface | None:
    try:
        nbt_file = nbtlib.File.parse(io.BytesIO(raw_nbt))
    except Exception:
        return None

    raw_sections, padded_longs = _extract_raw_sections(nbt_file, air_blocks)
    rgb = np.zeros((CHUNK_SIZE, CHUNK_SIZE, 3), dtype=np.uint8)
    heights = np.full((CHUNK_SIZE, CHUNK_SIZE), -64, dtype=np.int16)
    found_solid = np.zeros((CHUNK_SIZE, CHUNK_SIZE), dtype=bool)

    if not raw_sections:
        return ChunkSurface(cx, cz, rgb, heights, found_solid, chunk_ts)

    is_nether = dimension_key.endswith("the_nether")

    water_depth = np.zeros((CHUNK_SIZE, CHUNK_SIZE), dtype=np.int32)
    water_top_y = np.full((CHUNK_SIZE, CHUNK_SIZE), -32768, dtype=np.int16)
    seen_air_under_roof = np.full((CHUNK_SIZE, CHUNK_SIZE), not is_nether, dtype=bool)
    prev_sec_y: int | None = None

    # 自顶向下按 section 惰性解包 + NumPy 向量化扫描：所有 256 列落底即止，绝不解包地下深层 section
    for sec_y, palette_names, raw_data in raw_sections:
        if found_solid.all():
            break
        base_y = sec_y * 16
        if is_nether and base_y >= 128:
            continue

        # 下界空洞检测：若跳过整层纯空气（sec_y 断层）且缺失空气层位于基岩顶之下，说明已穿过顶盖
        if is_nether and not seen_air_under_roof.all():
            if prev_sec_y is None and (base_y + 15) < _NETHER_ROOF_Y:
                seen_air_under_roof[:, :] = True
            elif prev_sec_y is not None and (prev_sec_y - sec_y) > 1:
                skipped_top_y = (prev_sec_y * 16) - 1
                if skipped_top_y < _NETHER_ROOF_Y or (base_y + 16) < _NETHER_ROOF_Y:
                    seen_air_under_roof[:, :] = True
        prev_sec_y = sec_y

        pal_len = len(palette_names)
        extra_colors = (
            default_resolver.resolve_missing(
                palette_names,
                map_data_root=map_data_root,
                mc_mods_root=mc_mods_root,
            )
            if (map_data_root or mc_mods_root)
            else None
        )
        pal_air = np.array([name in air_blocks for name in palette_names], dtype=bool)
        pal_water = np.array([name in WATER_BLOCKS for name in palette_names], dtype=bool)
        pal_rgb = np.array(
            [get_block_color(name, extra_colors=extra_colors) for name in palette_names],
            dtype=np.uint8,
        )

        # 单一色板快捷路径（无需分配/解包 4096 索引）
        if pal_len == 1:
            if pal_water[0]:
                eligible = (~found_solid) & seen_air_under_roof
                if eligible.any():
                    top_wy = min(base_y + 15, _NETHER_ROOF_Y - 1) if is_nether else base_y + 15
                    layers = top_wy - base_y + 1
                    if layers > 0:
                        unset_top = eligible & (water_top_y == -32768)
                        water_top_y[unset_top] = top_wy
                        water_depth[eligible] += layers
            elif not pal_air[0]:
                eligible = (~found_solid) & seen_air_under_roof
                if eligible.any():
                    top_wy = min(base_y + 15, _NETHER_ROOF_Y - 1) if is_nether else base_y + 15
                    if top_wy >= base_y:
                        rgb[eligible] = pal_rgb[0]
                        heights[eligible] = top_wy
                        found_solid |= eligible
            continue

        indices = _unpack_section_indices(pal_len, raw_data, padded_longs=padded_longs)
        # 容错：防畸形索引越界
        valid_mask = (indices >= 0) & (indices < pal_len)
        safe_idx = np.where(valid_mask, indices, 0)
        is_air_arr = np.where(valid_mask, pal_air[safe_idx], True)
        is_water_arr = np.where(valid_mask, pal_water[safe_idx], False)
        is_solid_arr = valid_mask & (~is_air_arr) & (~is_water_arr)

        for ly in range(15, -1, -1):
            wy = base_y + ly
            if is_nether and wy >= _NETHER_ROOF_Y:
                continue

            active = ~found_solid
            if not active.any():
                break

            if is_nether and not seen_air_under_roof.all():
                looking_for_air = active & (~seen_air_under_roof)
                if looking_for_air.any():
                    seen_air_under_roof |= looking_for_air & is_air_arr[ly]
                ready = active & seen_air_under_roof
            else:
                ready = active

            if not ready.any():
                continue

            water_hit = ready & is_water_arr[ly]
            if water_hit.any():
                unset_top = water_hit & (water_top_y == -32768)
                water_top_y[unset_top] = wy
                water_depth[water_hit] += 1

            solid_hit = ready & is_solid_arr[ly]
            if solid_hit.any():
                rgb[solid_hit] = pal_rgb[safe_idx[ly][solid_hit]]
                heights[solid_hit] = wy
                found_solid |= solid_hit

    # 统一向量化混合水体颜色与水面高度
    has_water_solid = found_solid & (water_depth > 0)
    if has_water_solid.any():
        rgb[has_water_solid] = _blend_water_vec(rgb[has_water_solid], water_depth[has_water_solid])
        valid_wtop = has_water_solid & (water_top_y > -32768)
        heights[valid_wtop] = water_top_y[valid_wtop]

    water_only = (~found_solid) & (water_depth > 0)
    if water_only.any():
        fallback_floor = np.broadcast_to(
            np.array([56, 78, 96], dtype=np.uint8), (int(np.count_nonzero(water_only)), 3)
        )
        rgb[water_only] = _blend_water_vec(fallback_floor, water_depth[water_only])
        heights[water_only] = np.where(water_top_y[water_only] > -32768, water_top_y[water_only], 62)

    return ChunkSurface(cx, cz, rgb, heights, found_solid | water_only, chunk_ts)


def _read_chunk_from_open_mca(
    fh: BinaryIO,
    header: bytes,
    file_mtime: datetime,
    cx: int,
    cz: int,
    *,
    dimension_key: str,
    air_blocks: frozenset[str],
    map_data_root: str = "",
    mc_mods_root: str = "",
) -> ChunkSurface | None:
    idx = (cx & 31) + ((cz & 31) << 5)
    loc_off = idx * 4
    sector_offset = (
        (header[loc_off] << 16) | (header[loc_off + 1] << 8) | header[loc_off + 2]
    )
    if sector_offset < 2 or header[loc_off + 3] == 0:
        return None

    ts_off = _SECTOR_BYTES + idx * 4
    ts_raw = struct.unpack(">I", header[ts_off : ts_off + 4])[0]
    chunk_ts = (
        datetime.fromtimestamp(ts_raw, tz=timezone.utc) if ts_raw > 0 else file_mtime
    )

    try:
        fh.seek(sector_offset * _SECTOR_BYTES)
        length_bytes = fh.read(5)
        if len(length_bytes) < 5:
            return None
        length = struct.unpack(">I", length_bytes[:4])[0]
        comp_type = length_bytes[4]
        if length <= 1 or length > _MAX_COMPRESSED_CHUNK_BYTES:
            return None
        payload = fh.read(length - 1)
        if len(payload) != length - 1:
            return None
        raw_nbt = _decompress_bounded(comp_type, payload)
    except (OSError, EOFError, zlib.error):
        return None

    if raw_nbt is None:
        return None
    return _parse_surface_from_nbt(
        cx,
        cz,
        raw_nbt,
        chunk_ts,
        dimension_key=dimension_key,
        air_blocks=air_blocks,
        map_data_root=map_data_root,
        mc_mods_root=mc_mods_root,
    )


def read_chunks_surface_batch(
    region_dir: Path,
    coords: Iterable[tuple[int, int]],
    *,
    dimension_key: str = "minecraft:overworld",
    air_blocks: frozenset[str] = AIR_BLOCKS,
    map_data_root: str = "",
    mc_mods_root: str = "",
) -> dict[tuple[int, int], ChunkSurface]:
    """按 ``r.<rx>.<rz>.mca`` 分组批量解析 2D 地表层（每个 .mca 文件只打开一次）。"""
    grouped: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for cx, cz in coords:
        grouped.setdefault((cx >> 5, cz >> 5), []).append((cx, cz))

    surfaces: dict[tuple[int, int], ChunkSurface] = {}
    for (rx, rz), items in grouped.items():
        mca_file = region_dir / f"r.{rx}.{rz}.mca"
        if not mca_file.is_file():
            continue
        try:
            file_mtime = datetime.fromtimestamp(mca_file.stat().st_mtime, tz=timezone.utc)
            with mca_file.open("rb") as fh:
                header = fh.read(_SECTOR_BYTES * 2)
                if len(header) < _SECTOR_BYTES * 2:
                    continue
                for cx, cz in items:
                    surf = _read_chunk_from_open_mca(
                        fh, header, file_mtime, cx, cz,
                        dimension_key=dimension_key,
                        air_blocks=air_blocks,
                        map_data_root=map_data_root,
                        mc_mods_root=mc_mods_root,
                    )
                    if surf is not None:
                        surfaces[(cx, cz)] = surf
        except OSError:
            continue
    return surfaces


def read_chunk_surface(
    region_dir: Path,
    cx: int,
    cz: int,
    *,
    dimension_key: str = "minecraft:overworld",
    air_blocks: frozenset[str] = AIR_BLOCKS,
) -> ChunkSurface | None:
    """读取单个区块的 2D 地表层（便捷包装，内部复用批量实现）。"""
    return read_chunks_surface_batch(
        region_dir, [(cx, cz)], dimension_key=dimension_key, air_blocks=air_blocks
    ).get((cx, cz))


def read_waypoint_surface_y(
    mc_world_root: str, dimension_key: str, x: int, z: int
) -> int | None:
    """读取地图使用的地表高度，并返回其上一格的标点 Y。"""
    region_dir = resolve_region_dir(mc_world_root, dimension_key)
    if region_dir is None:
        return None
    cx, lx = divmod(x, CHUNK_SIZE)
    cz, lz = divmod(z, CHUNK_SIZE)
    # 地图可以隐藏屏障等不可见方块，实际放置标点时仍需避开。
    surface = read_chunk_surface(
        region_dir, cx, cz, dimension_key=dimension_key, air_blocks=_EMPTY_BLOCKS
    )
    if surface is None or not surface.has_surface[lz, lx]:
        return None
    return int(surface.height[lz, lx]) + 1


def _paint_unrendered_lit_placeholder(
    rgba: np.ndarray,
    heights: np.ndarray,
    px_x: int,
    px_z: int,
    cx: int,
    cz: int,
) -> None:
    """当服务器未挂 ``.mca`` 存档时，为已点亮区块绘制清爽的深板岩网格占位，区别于未点亮黑雾。"""
    base = (48, 62, 78) if ((cx + cz) & 1) == 0 else (42, 55, 70)
    rgba[px_z : px_z + 16, px_x : px_x + 16, 0] = base[0]
    rgba[px_z : px_z + 16, px_x : px_x + 16, 1] = base[1]
    rgba[px_z : px_z + 16, px_x : px_x + 16, 2] = base[2]
    rgba[px_z : px_z + 16, px_x : px_x + 16, 3] = 255
    rgba[px_z, px_x : px_x + 16, :3] = (62, 78, 96)
    rgba[px_z : px_z + 16, px_x, :3] = (62, 78, 96)
    heights[px_z : px_z + 16, px_x : px_x + 16] = 64


def render_z0_tile_png(
    mc_world_root: str,
    dimension_key: str,
    tx: int,
    ty: int,
    lit_chunks: Iterable[tuple[int, int]],
    *,
    map_data_root: str = "",
    mc_mods_root: str = "",
) -> tuple[bytes, int, datetime | None]:
    """渲染单个 ``z0`` 256×256 RGBA PNG 瓦片（仅渲染已点亮区块，未点亮区全透明）。"""
    region_dir = resolve_region_dir(mc_world_root, dimension_key)
    in_tile = [(cx, cz) for cx, cz in lit_chunks if (cx >> 4) == tx and (cz >> 4) == ty]

    surfaces = (
        read_chunks_surface_batch(
            region_dir,
            in_tile,
            dimension_key=dimension_key,
            map_data_root=map_data_root,
            mc_mods_root=mc_mods_root,
        )
        if region_dir is not None and in_tile
        else {}
    )

    rgba = np.zeros((TILE_PX, TILE_PX, 4), dtype=np.uint8)
    heights = np.full((TILE_PX, TILE_PX), -32768, dtype=np.int16)
    lit_mask = np.zeros((TILE_PX, TILE_PX), dtype=bool)

    mca_rendered = 0
    latest_mca_ts: datetime | None = None

    for cx, cz in in_tile:
        px_x = (cx & 15) * CHUNK_SIZE
        px_z = (cz & 15) * CHUNK_SIZE
        surface = surfaces.get((cx, cz))
        if surface is not None:
            rgba[px_z : px_z + 16, px_x : px_x + 16, :3] = surface.rgb
            rgba[px_z : px_z + 16, px_x : px_x + 16, 3] = 255
            heights[px_z : px_z + 16, px_x : px_x + 16] = surface.height
            lit_mask[px_z : px_z + 16, px_x : px_x + 16] = True
            mca_rendered += 1
            if latest_mca_ts is None or surface.timestamp > latest_mca_ts:
                latest_mca_ts = surface.timestamp
        else:
            _paint_unrendered_lit_placeholder(rgba, heights, px_x, px_z, cx, cz)

    if mca_rendered > 0:
        valid = lit_mask & (heights > -32768)

        dh_n = np.zeros((TILE_PX, TILE_PX), dtype=np.int16)
        dh_n[1:, :] = heights[1:, :] - heights[:-1, :]
        valid_n = np.zeros((TILE_PX, TILE_PX), dtype=bool)
        valid_n[1:, :] = valid[1:, :] & valid[:-1, :]

        dh_w = np.zeros((TILE_PX, TILE_PX), dtype=np.int16)
        dh_w[:, 1:] = heights[:, 1:] - heights[:, :-1]
        valid_w = np.zeros((TILE_PX, TILE_PX), dtype=bool)
        valid_w[:, 1:] = valid[:, 1:] & valid[:, :-1]

        slope = np.where(valid_n, dh_n, 0) * 0.7 + np.where(valid_w, dh_w, 0) * 0.3
        shade = np.clip(1.0 + np.tanh(slope / 3.5) * 0.22, 0.76, 1.20)
        shaded_rgb = np.clip(
            rgba[:, :, :3].astype(np.float32) * shade[:, :, None], 0, 255
        ).astype(np.uint8)
        rgba[:, :, :3] = np.where(valid[:, :, None], shaded_rgb, rgba[:, :, :3])

    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(
        buf, format="PNG", compress_level=PNG_COMPRESS_LEVEL
    )
    return buf.getvalue(), mca_rendered, latest_mca_ts


def render_parent_tile_png(quadrants: dict[tuple[int, int], bytes]) -> bytes:
    """将最多 4 张子层瓦片 ``(dx, dy) ∈ {(0,0),(1,0),(0,1),(1,1)}`` 拼合降采样为 256×256 PNG。"""
    canvas = Image.new("RGBA", (TILE_PX * 2, TILE_PX * 2), (0, 0, 0, 0))
    for (dx, dy), png_bytes in quadrants.items():
        if dx not in (0, 1) or dy not in (0, 1):
            continue
        with Image.open(io.BytesIO(png_bytes)) as child:
            img = child.convert("RGBA")
            if img.size != (TILE_PX, TILE_PX):
                img = img.resize((TILE_PX, TILE_PX), Image.Resampling.NEAREST)
            canvas.paste(img, (dx * TILE_PX, dy * TILE_PX))

    downsampled = canvas.resize((TILE_PX, TILE_PX), Image.Resampling.BOX)
    buf = io.BytesIO()
    downsampled.save(buf, format="PNG", compress_level=PNG_COMPRESS_LEVEL)
    return buf.getvalue()


def _decode_rgba_array(png_bytes: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(png_bytes)) as img:
        return np.asarray(img.convert("RGBA"), dtype=np.uint8)


def _encode_rgba_png(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGBA").save(
        buf, format="PNG", compress_level=PNG_COMPRESS_LEVEL
    )
    return buf.getvalue()


def encode_reverse_delta_png(old_png: bytes, new_png: bytes) -> tuple[bytes, int]:
    """将旧版本压缩为相对新版本的无损按位 RGBA XOR 逆向 Diff PNG。

    设计优势：
    - 100% 比特精确无损（支持 ``alpha=0`` 未点亮 ↔ ``alpha=255`` 点亮及任意半透明像素）。
    - 未变动像素全部归零 ``(0,0,0,0)``，经 PNG DEFLATE 压缩后小改动通常由 ~25KB 降至 ~0.5–2KB。
    - 逆向链（新→旧）使 Auto-GC 裁剪最旧版本时绝不破坏较新版本的还原链。
    """
    old_arr = _decode_rgba_array(old_png)
    new_arr = _decode_rgba_array(new_png)
    if old_arr.shape != new_arr.shape:
        raise ValueError(f"tile dimensions mismatch: {old_arr.shape} != {new_arr.shape}")
    delta = np.bitwise_xor(old_arr, new_arr)
    changed_pixels = int(np.count_nonzero(np.any(delta != 0, axis=2)))
    return _encode_rgba_png(delta), changed_pixels


def apply_reverse_delta_png(newer_png: bytes, delta_png: bytes) -> bytes:
    """用新版本全图与单步逆向 XOR Diff 还原上一版本全图 PNG。"""
    newer_arr = _decode_rgba_array(newer_png)
    delta_arr = _decode_rgba_array(delta_png)
    if newer_arr.shape != delta_arr.shape:
        raise ValueError(
            f"delta dimensions mismatch: {newer_arr.shape} != {delta_arr.shape}"
        )
    return _encode_rgba_png(np.bitwise_xor(newer_arr, delta_arr))


def reconstruct_reverse_delta_chain(
    anchor_full_png: bytes, deltas_newer_to_older: Iterable[bytes]
) -> bytes:
    """从最近全图锚点沿逆向 Diff 链一次性 XOR 还原目标历史版本（仅一次最终 PNG 编码）。"""
    acc = _decode_rgba_array(anchor_full_png).copy()
    for delta_bytes in deltas_newer_to_older:
        delta_arr = _decode_rgba_array(delta_bytes)
        if acc.shape != delta_arr.shape:
            raise ValueError(
                f"delta dimensions mismatch: {acc.shape} != {delta_arr.shape}"
            )
        np.bitwise_xor(acc, delta_arr, out=acc)
    return _encode_rgba_png(acc)


def convert_png_to_lossless_webp(content_hash: str, png_bytes: bytes) -> bytes:
    """将瓦片 PNG 转为无损 WebP（内存 LRU 按 ``content_hash`` 缓存，体积直降 ~65%）。"""
    with _WEBP_CACHE_LOCK:
        cached = _WEBP_CACHE.get(content_hash)
        if cached is not None:
            _WEBP_CACHE.move_to_end(content_hash)
            return cached

    with Image.open(io.BytesIO(png_bytes)) as img:
        buf = io.BytesIO()
        img.convert("RGBA").save(buf, format="WEBP", lossless=True, method=4)
        webp_bytes = buf.getvalue()

    with _WEBP_CACHE_LOCK:
        _WEBP_CACHE[content_hash] = webp_bytes
        _WEBP_CACHE.move_to_end(content_hash)
        while len(_WEBP_CACHE) > _WEBP_CACHE_MAX:
            _WEBP_CACHE.popitem(last=False)
    return webp_bytes


def clear_webp_cache() -> int:
    """清空内存中的无损 WebP 瓦片缓存，返回释放的条目数。"""
    with _WEBP_CACHE_LOCK:
        count = len(_WEBP_CACHE)
        _WEBP_CACHE.clear()
        return count
