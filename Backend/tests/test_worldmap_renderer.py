"""纯同步测试：worldmap 磁盘 CAS 存储 + Anvil .mca 2D 表面解析（含下界空洞回归）与金字塔渲染。"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from PIL import Image

from app.services.worldmap.anvil_renderer import (
    TILE_PX,
    list_available_world_chunks,
    read_chunk_surface,
    read_waypoint_surface_y,
    render_parent_tile_png,
    render_z0_tile_png,
)
from app.services.worldmap.storage import (
    MapDataNotConfigured,
    cleanup_tile_file,
    read_tile_bytes,
    write_tile_cas,
)
from tests.helpers.anvil_writer import (
    build_anvil_chunk_nbt,
    write_anvil_region_for_chunks,
)


def test_storage_cas_atomic_and_path_traversal(tmp_path: Path):
    with pytest.raises(MapDataNotConfigured):
        write_tile_cas("", "minecraft:overworld", 0, 0, 0, b"png")

    rel1, h1, created1 = write_tile_cas(str(tmp_path), "minecraft:overworld", 0, 1, -2, b"tile-v1")
    assert created1 is True
    assert rel1.startswith("tiles/minecraft_overworld/z0/1_-2/")
    assert read_tile_bytes(str(tmp_path), rel1) == b"tile-v1"

    # 幂等：同内容再写不重复创建
    rel2, h2, created2 = write_tile_cas(str(tmp_path), "minecraft:overworld", 0, 1, -2, b"tile-v1")
    assert rel2 == rel1 and h2 == h1 and created2 is False

    # 路径穿越必须被拒
    with pytest.raises(ValueError, match="path traversal"):
        read_tile_bytes(str(tmp_path), "../../etc/passwd")

    cleanup_tile_file(str(tmp_path), rel1)
    assert read_tile_bytes(str(tmp_path), rel1) is None


def test_anvil_mca_roundtrip_and_fog_of_war(tmp_path: Path):
    world_root = tmp_path / "world"
    region_dir = world_root / "region"

    # 构造 2 个真实 Minecraft Anvil 1.20+ 区块：(0,0) 草地+水池，(1,0) 沙丘+石头建筑
    blocks_a = [["minecraft:grass_block"] * 16 for _ in range(16)]
    heights_a = [[68 + (x // 4) for x in range(16)] for _ in range(16)]
    for z in range(4, 10):
        for x in range(4, 10):
            blocks_a[z][x] = "minecraft:sand"
            heights_a[z][x] = 58  # 低于水面 63 → 水深着色

    blocks_b = [["minecraft:sand"] * 16 for _ in range(16)]
    heights_b = [[65] * 16 for _ in range(16)]
    blocks_b[8][8] = "create:brass_casing"
    heights_b[8][8] = 74

    ts_now = int(time.time())
    nbt_a = build_anvil_chunk_nbt(0, 0, blocks_a, heights_a, water_level=63)
    nbt_b = build_anvil_chunk_nbt(1, 0, blocks_b, heights_b, water_level=63)
    write_anvil_region_for_chunks(region_dir, [(0, 0, nbt_a, ts_now), (1, 0, nbt_b, ts_now + 10)])

    avail = list_available_world_chunks(str(world_root), "minecraft:overworld")
    assert {(c[0], c[1]) for c in avail} == {(0, 0), (1, 0)}

    surf_a = read_chunk_surface(region_dir, 0, 0)
    assert surf_a is not None
    # 水池像素偏蓝，草地像素偏绿
    assert int(surf_a.rgb[6, 6, 2]) > int(surf_a.rgb[6, 6, 0])
    assert int(surf_a.rgb[1, 1, 1]) > int(surf_a.rgb[1, 1, 2])

    # 只点亮 (0, 0)，不点亮 (1, 0)：验证严格战争迷雾（未点亮区块保持全透明 alpha=0）
    png_bytes, mca_cnt, latest_ts = render_z0_tile_png(
        str(world_root), "minecraft:overworld", 0, 0, [(0, 0)]
    )
    assert mca_cnt == 1
    assert latest_ts is not None

    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.size == (TILE_PX, TILE_PX)
        assert img.mode == "RGBA"
        # (0,0) 区块像素不透明
        assert img.getpixel((2, 2))[3] == 255
        # (1,0) 区块在 .mca 中存在但未点亮 → 必须保持全透明
        assert img.getpixel((20, 2))[3] == 0

    # 验证四叉树父级降采样
    parent_png = render_parent_tile_png({(0, 0): png_bytes})
    with Image.open(io.BytesIO(parent_png)) as pimg:
        assert pimg.size == (TILE_PX, TILE_PX)
        assert pimg.getpixel((1, 1))[3] > 0
        assert pimg.getpixel((200, 200))[3] == 0


def test_nether_skips_bedrock_roof_across_pure_air_sections(tmp_path: Path):
    """回归：下界顶盖下存在整层纯空气（如岩浆海上空 y=32..111）时，仍能正确穿过顶盖渲染岩浆与地形。"""
    world_root = tmp_path / "world"
    nether_region = world_root / "DIM-1" / "region"

    # y=31 岩浆海，y=112..127 为实心基岩/地狱岩顶盖，中间 sec_y=2..6 全部纯空气（会被跳过）
    blocks = [["minecraft:lava"] * 16 for _ in range(16)]
    heights = [[31] * 16 for _ in range(16)]
    nbt_nether = build_anvil_chunk_nbt(0, 0, blocks, heights, nether_ceiling_y=112)
    write_anvil_region_for_chunks(nether_region, [(0, 0, nbt_nether, int(time.time()))])

    surf = read_chunk_surface(nether_region, 0, 0, dimension_key="minecraft:the_nether")
    assert surf is not None
    r, g, b = int(surf.rgb[4, 4, 0]), int(surf.rgb[4, 4, 1]), int(surf.rgb[4, 4, 2])
    # 必须渲染出橙红岩浆色，而不是全黑 (0,0,0) 或灰基岩 (56,56,56)
    assert r > 180 and r > g > b
    assert int(surf.height[4, 4]) == 31
    assert read_waypoint_surface_y(str(world_root), "minecraft:the_nether", 4, 4) == 32


def test_waypoint_surface_handles_negative_coordinates_and_invisible_blocks(tmp_path: Path):
    blocks = [["minecraft:air"] * 16 for _ in range(16)]
    heights = [[-64] * 16 for _ in range(16)]
    blocks[15][15] = "minecraft:barrier"
    heights[15][15] = -62
    blocks[15][14] = "minecraft:bedrock"
    nbt = build_anvil_chunk_nbt(-1, -1, blocks, heights)
    write_anvil_region_for_chunks(tmp_path / "region", [(-1, -1, nbt, int(time.time()))])

    assert read_waypoint_surface_y(str(tmp_path), "minecraft:overworld", -1, -1) == -61
    assert read_waypoint_surface_y(str(tmp_path), "minecraft:overworld", -2, -1) == -63
    assert read_waypoint_surface_y(str(tmp_path), "minecraft:overworld", -3, -1) is None


def test_lazy_section_unpack_skips_underground_and_mca_mtime_prefilter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """验证惰性 section 解包跳过地下深层，且 .mca mtime 预筛跳过未变更区域文件。"""
    from datetime import datetime, timedelta, timezone
    import os
    from app.services.worldmap import anvil_renderer

    world_root = tmp_path / "world"
    region_dir = world_root / "region"

    # 地表全在 y=70 (sec_y=4)，sec_y=-4..3 为地下岩层，绝不应被解包！
    blocks = [["minecraft:grass_block"] * 16 for _ in range(16)]
    heights = [[70] * 16 for _ in range(16)]
    nbt = build_anvil_chunk_nbt(0, 0, blocks, heights)
    write_anvil_region_for_chunks(region_dir, [(0, 0, nbt, int(time.time()) - 100)])

    unpack_calls = 0
    orig_unpack = anvil_renderer._unpack_section_indices

    def _counting_unpack(*args, **kwargs):
        nonlocal unpack_calls
        unpack_calls += 1
        return orig_unpack(*args, **kwargs)

    monkeypatch.setattr(anvil_renderer, "_unpack_section_indices", _counting_unpack)
    surf = read_chunk_surface(region_dir, 0, 0)
    assert surf is not None
    assert int(surf.height[0, 0]) == 70
    # 仅解包地表所在 sec_y=4（1 次），地下 sec_y=-4..3 全部跳过
    assert unpack_calls == 1

    # 验证 .mca mtime 预筛：若 mca 文件 mtime 早于 last_rendered_at 超过 2 秒，不打开读取
    mca_path = region_dir / "r.0.0.mca"
    old_mtime = time.time() - 3600
    os.utime(mca_path, (old_mtime, old_mtime))
    now_utc = datetime.now(timezone.utc)
    ts_skipped = anvil_renderer.read_mca_chunk_timestamps_batch(
        region_dir, [(0, 0)], min_rendered_by_coord={(0, 0): now_utc}
    )
    assert ts_skipped == {}

    # 若未传 min_rendered_by_coord 或 last_rendered_at 更旧，则正常读出
    ts_read = anvil_renderer.read_mca_chunk_timestamps_batch(
        region_dir,
        [(0, 0)],
        min_rendered_by_coord={(0, 0): now_utc - timedelta(hours=2)},
    )
    assert (0, 0) in ts_read


def test_reverse_xor_pixel_delta_lossless_across_all_alpha_and_chain():
    """验证逆向 RGBA XOR 像素 Diff 在全透明/半透明/不透明间 100% 比特无损且大幅省体积。"""
    import numpy as np
    from app.services.worldmap.anvil_renderer import (
        apply_reverse_delta_png,
        convert_png_to_lossless_webp,
        encode_reverse_delta_png,
        reconstruct_reverse_delta_chain,
    )

    def _mk_png(arr: np.ndarray) -> bytes:
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, format="PNG", compress_level=6)
        return buf.getvalue()

    # v1：左半区已点亮含渐变噪声，右半区未点亮 (0,0,0,0)，加一条半透明 alpha=128
    rng = np.random.default_rng(42)
    a1 = np.zeros((256, 256, 4), dtype=np.uint8)
    a1[:, :128, :3] = rng.integers(30, 220, size=(256, 128, 3), dtype=np.uint8)
    a1[:, :128, 3] = 255
    a1[10:20, 10:20, 3] = 128

    # v2：小幅建筑改动（仅改 16×16 区块 + 点亮一块原透明区域）
    a2 = a1.copy()
    a2[32:48, 32:48] = [230, 190, 40, 255]
    a2[0:16, 128:144] = [98, 152, 67, 255]

    # v3：把原先一个已点亮小块退回透明 (alpha=0)，测 255 -> 0 还原
    a3 = a2.copy()
    a3[64:72, 64:72] = [0, 0, 0, 0]

    p1, p2, p3 = _mk_png(a1), _mk_png(a2), _mk_png(a3)
    d12, changed_12 = encode_reverse_delta_png(p1, p2)
    d23, changed_23 = encode_reverse_delta_png(p2, p3)

    assert changed_12 == 16 * 16 + 16 * 16
    assert changed_23 == 8 * 8
    # 小改动 Diff 必须远小于全图（>70% 压缩率）
    assert len(d12) < len(p1) * 0.25
    assert len(d23) < len(p2) * 0.20

    # 单步还原与多步链还原必须 100% 比特精确一致
    restored_p2 = apply_reverse_delta_png(p3, d23)
    assert np.array_equal(
        np.asarray(Image.open(io.BytesIO(restored_p2)).convert("RGBA")), a2
    )
    restored_p1 = reconstruct_reverse_delta_chain(p3, [d23, d12])
    assert np.array_equal(
        np.asarray(Image.open(io.BytesIO(restored_p1)).convert("RGBA")), a1
    )

    # 无损 WebP 像素 100% 一致
    webp_bytes = convert_png_to_lossless_webp("test-hash-v1", p1)
    assert webp_bytes[:4] == b"RIFF" and webp_bytes[8:12] == b"WEBP"
    assert np.array_equal(
        np.asarray(Image.open(io.BytesIO(webp_bytes)).convert("RGBA")), a1
    )


def test_mod_block_color_resolver_on_demand_and_negative_cache(tmp_path: Path):
    """验证按需扫 mods/*.jar 提取模组方块顶面色、负缓存防重复开包、以及中性灰兜底。"""
    import json
    import zipfile
    import numpy as np
    from app.services.worldmap.block_colors import get_block_color
    from app.services.worldmap.mod_colors import CACHE_FILENAME, ModBlockColorResolver

    map_data = tmp_path / "mapdata"
    mods_dir = tmp_path / "mods"
    mods_dir.mkdir()

    # 构造带 blockstate -> model -> 动画长条 PNG (16x32，首帧红、次帧蓝，含透明像素) 的模组 JAR
    tex_arr = np.zeros((32, 16, 4), dtype=np.uint8)
    tex_arr[0:8, :, :] = [200, 60, 40, 255]     # 第一帧上半：不透明红
    tex_arr[8:16, :, :] = [0, 0, 0, 0]          # 第一帧下半：透明（应被忽略）
    tex_arr[16:32, :, :] = [20, 40, 220, 255]   # 第二帧：蓝（动画只取第一帧，不应混入）
    buf = io.BytesIO()
    Image.fromarray(tex_arr, mode="RGBA").save(buf, format="PNG")
    png_bytes = buf.getvalue()

    jar_path = mods_dir / "railways-test.jar"
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr(
            "assets/railways/blockstates/fancy_track.json",
            json.dumps({"variants": {"": {"model": "railways:block/fancy_track"}}}),
        )
        zf.writestr(
            "assets/railways/models/block/fancy_track.json",
            json.dumps({"textures": {"up": "railways:block/fancy_track_top"}}),
        )
        zf.writestr("assets/railways/textures/block/fancy_track_top.png", png_bytes)

    resolver = ModBlockColorResolver()
    colors = resolver.resolve_missing(
        ["railways:fancy_track", "railways:invisible_gadget"],
        map_data_root=str(map_data),
        mc_mods_root=str(mods_dir),
    )
    assert colors["railways:fancy_track"] == (200, 60, 40)
    assert "railways:invisible_gadget" not in colors
    assert get_block_color("railways:fancy_track", extra_colors=colors) == (200, 60, 40)

    # 持久化文件含已解析色与负缓存
    saved = json.loads((map_data / CACHE_FILENAME).read_text(encoding="utf-8"))
    assert saved["colors"]["railways:fancy_track"] == [200, 60, 40]
    assert "railways:invisible_gadget" in saved["unresolved"]

    # 未命中方块退回低饱和中性灰（RGB 通道差 <= 6，无粉紫杂色）
    fallback_rgb = get_block_color("railways:invisible_gadget", extra_colors=colors)
    assert max(fallback_rgb) - min(fallback_rgb) <= 6

    # 新增 JAR 后指纹变化，自动清空负缓存并解析出原先缺失的方块
    jar2_path = mods_dir / "railways-addon.jar"
    green_buf = io.BytesIO()
    Image.new("RGBA", (16, 16), (30, 180, 90, 255)).save(green_buf, format="PNG")
    with zipfile.ZipFile(jar2_path, "w") as zf:
        zf.writestr("assets/railways/textures/block/invisible_gadget.png", green_buf.getvalue())

    colors2 = resolver.resolve_missing(
        ["railways:invisible_gadget"],
        map_data_root=str(map_data),
        mc_mods_root=str(mods_dir),
    )
    assert colors2["railways:invisible_gadget"] == (30, 180, 90)


def test_resolve_render_workers_clamping():
    from app.services.worldmap.service import _resolve_render_workers

    auto = _resolve_render_workers(0)
    assert 1 <= auto <= 4
    assert _resolve_render_workers(-3) == auto
    assert _resolve_render_workers(1) == 1
    assert _resolve_render_workers(6) == 6
    assert _resolve_render_workers(64) == 8


def test_group_and_order_dirty_tiles_aligns_2x2_and_prioritizes_unrendered():
    from datetime import datetime, timedelta, timezone
    from app.services.worldmap.service import _group_and_order_dirty_tiles

    base = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
    # 组 A (z-1=(0,0)): (0,0) 未渲染 t+10s, (1,1) 已渲染 t+1s -> 组 A 含未渲染，优先级最高且 2 张紧邻
    # 组 B (z-1=(2,0)): (4,0) 未渲染 t+20s, (5,0) 未渲染 t+25s -> 组 B 次之且 2 张紧邻
    # 组 C (z-1=(1,0)): (2,0) 已渲染 t+0s (脏) -> 组 C 排最后
    rows = [
        (1, 0, 0, 0, 0, 1, base + timedelta(seconds=10), base, None, None, None, True),
        (2, 32, 0, 2, 0, 1, base, base, base, None, None, True),
        (3, 64, 0, 4, 0, 1, base + timedelta(seconds=20), base, None, None, None, True),
        (4, 16, 16, 1, 1, 1, base, base, base + timedelta(seconds=1), None, None, True),
        (5, 80, 0, 5, 0, 1, base + timedelta(seconds=25), base, None, None, None, True),
    ]
    _, ordered = _group_and_order_dirty_tiles(rows, force=False)
    assert ordered == [(0, 0), (1, 1), (4, 0), (5, 0), (2, 0)]


def test_multiprocess_spawn_workers_render_z0_and_parent(tmp_path: Path):
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor
    from app.services.worldmap.service import (
        _init_render_worker,
        _render_and_write_parent_worker,
        _render_and_write_z0_worker,
    )
    from app.services.worldmap.storage import read_tile_bytes

    map_data = str(tmp_path / "mapdata")
    dim = "minecraft:the_end"
    z0_coords = [(0, 0), (1, 0), (0, 1), (1, 1)]

    with ProcessPoolExecutor(
        max_workers=2,
        mp_context=mp.get_context("spawn"),
        initializer=_init_render_worker,
    ) as pool:
        futs = [
            pool.submit(
                _render_and_write_z0_worker,
                "",
                map_data,
                "",
                dim,
                tx,
                ty,
                [(tx * 16, ty * 16)],
            )
            for tx, ty in z0_coords
        ]
        results = [f.result(timeout=30) for f in futs]

        quadrant_paths: dict[tuple[int, int], str] = {}
        for tx, ty, rel_path, content_hash, created_new, size_bytes, mca_cnt, _ in results:
            assert created_new is True
            assert size_bytes > 0
            assert mca_cnt == 0
            assert len(content_hash) == 64
            raw = read_tile_bytes(map_data, rel_path)
            assert raw is not None and raw[:8] == b"\x89PNG\r\n\x1a\n"
            quadrant_paths[(tx, ty)] = rel_path

        parent_res = pool.submit(
            _render_and_write_parent_worker,
            map_data,
            dim,
            -1,
            0,
            0,
            quadrant_paths,
        ).result(timeout=30)
        assert parent_res is not None
        ptx, pty, p_rel, p_hash, p_new, p_size = parent_res
        assert (ptx, pty) == (0, 0)
        assert p_new is True
        assert p_size > 0
        assert len(p_hash) == 64
        p_raw = read_tile_bytes(map_data, p_rel)
        assert p_raw is not None and p_raw[:8] == b"\x89PNG\r\n\x1a\n"


def test_rust_renderer_bridge_pixel_parity_and_parent_pyramid(tmp_path: Path):
    """若已构建 pch-anvil-render，验证 Rust 与 Python 渲染像素 100% 一致且父金字塔正常落盘。"""
    import asyncio
    import numpy as np
    import pytest
    from app.services.worldmap.anvil_renderer import render_z0_tile_png
    from app.services.worldmap.rust_bridge import (
        find_rust_renderer_bin,
        render_parent_batch_rust,
        render_z0_batch_rust,
    )
    from app.services.worldmap.storage import read_tile_bytes

    rust_bin = find_rust_renderer_bin()
    if rust_bin is None:
        pytest.skip("pch-anvil-render binary not built in this environment")

    world_root = tmp_path / "world"
    region_dir = world_root / "region"
    blocks = [["minecraft:grass_block"] * 16 for _ in range(16)]
    heights = [[68 + (x // 4) for x in range(16)] for _ in range(16)]
    for z in range(4, 10):
        for x in range(4, 10):
            blocks[z][x] = "minecraft:sand"
            heights[z][x] = 58
    chunk_nbt = build_anvil_chunk_nbt(0, 0, blocks, heights, water_level=63)
    write_anvil_region_for_chunks(region_dir, [(0, 0, chunk_nbt, int(time.time()))])

    py_png, py_mca_cnt, _ = render_z0_tile_png(
        str(world_root), "minecraft:overworld", 0, 0, [(0, 0)]
    )
    assert py_mca_cnt == 1

    map_data = str(tmp_path / "mapdata")
    progress_hits = 0

    def _on_done() -> None:
        nonlocal progress_hits
        progress_hits += 1

    res = asyncio.run(
        render_z0_batch_rust(
            rust_bin,
            mc_world_root=str(world_root),
            map_data_root=map_data,
            dimension_key="minecraft:overworld",
            workers=2,
            tile_tasks=[(0, 0, [(0, 0)]), (1, 0, [(16, 0)])],
            on_tile_done=_on_done,
        )
    )
    assert progress_hits == 2
    assert (0, 0) in res and (1, 0) in res
    rel0, h0, created0, size0, mca_cnt0, _ = res[(0, 0)]
    assert created0 is True and size0 > 0 and mca_cnt0 == 1 and len(h0) == 64

    rs_png = read_tile_bytes(map_data, rel0)
    assert rs_png is not None
    arr_py = np.asarray(Image.open(io.BytesIO(py_png)).convert("RGBA"), dtype=np.int16)
    arr_rs = np.asarray(Image.open(io.BytesIO(rs_png)).convert("RGBA"), dtype=np.int16)
    assert int(np.max(np.abs(arr_py - arr_rs))) == 0

    rel1 = res[(1, 0)][0]
    parents = asyncio.run(
        render_parent_batch_rust(
            rust_bin,
            map_data_root=map_data,
            dimension_key="minecraft:overworld",
            parent_z=-1,
            workers=2,
            parent_jobs=[(0, 0, {(0, 0): rel0, (1, 0): rel1}, 2)],
        )
    )
    assert len(parents) == 1
    ptx, pty, p_rel, p_hash, p_new, p_size, p_chunks = parents[0]
    assert (ptx, pty) == (0, 0) and p_new is True and p_size > 0 and p_chunks == 2
    assert len(p_hash) == 64
    p_raw = read_tile_bytes(map_data, p_rel)
    assert p_raw is not None and p_raw[:8] == b"\x89PNG\r\n\x1a\n"
