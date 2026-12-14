"""从服务端只读 ``mods/*.jar`` 按需提取非原版方块 2D 顶面颜色，并持久化至 ``MAP_DATA_ROOT/block_colors.json``。

设计约束：
- 热路径零磁盘 IO：仅当 `.mca` 调色板出现既不在内置表、也不在缓存与负缓存里的新 ``block_id`` 时，
  才按命名空间（``namespace``）打开对应的 ``.jar`` 一次，批量解析这批未知方块。
- 负缓存防抖：扫完仍找不到贴图的方块写入 ``unresolved`` 集合，后续渲染直接跳过，
  仅当 ``mods/`` 目录文件列表/大小/mtime 指纹变化时才清空负缓存重扫。
- 纯同步、线程安全：由 ``anvil_renderer`` 在 ``asyncio.to_thread`` 内调用，不触碰事件循环或数据库。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import threading
import zipfile
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

import numpy as np
from PIL import Image

from app.services.worldmap.block_colors import AIR_BLOCKS, BLOCK_COLORS, RGB, WATER_BLOCKS

logger = logging.getLogger(__name__)

CACHE_FILENAME = "block_colors.json"
_MAX_MODEL_PARENT_DEPTH = 6
_TEXTURE_KEY_PRIORITY = ("up", "top", "end", "all", "side", "particle")


def _normalize_block_id(block_id: str) -> str:
    key = block_id.strip().lower()
    if "[" in key:
        key = key.split("[", 1)[0]
    return key


def _compute_mods_fingerprint(mods_dir: Path) -> str:
    if not mods_dir.is_dir():
        return ""
    hasher = hashlib.sha256()
    entries: list[tuple[str, int, int]] = []
    try:
        for item in mods_dir.iterdir():
            if not item.is_file() or item.suffix.lower() != ".jar":
                continue
            try:
                st = item.stat()
            except OSError:
                continue
            entries.append((item.name, st.st_size, st.st_mtime_ns))
    except OSError:
        return ""
    entries.sort()
    for name, size, mtime_ns in entries:
        hasher.update(f"{name}:{size}:{mtime_ns}\n".encode("utf-8"))
    return hasher.hexdigest()[:16]


def _parse_resource_location(raw: str, default_ns: str) -> tuple[str, str]:
    cleaned = raw.strip()
    if ":" in cleaned:
        ns, path = cleaned.split(":", 1)
        return ns.strip().lower(), path.strip().lstrip("/")
    return default_ns, cleaned.lstrip("/")


def _extract_model_ref_from_blockstate(data: dict[str, Any]) -> str | None:
    variants = data.get("variants")
    if isinstance(variants, dict):
        # 优先无条件默认项 ""，否则取首个可用 variant
        ordered_values = []
        if "" in variants:
            ordered_values.append(variants[""])
        for k, v in variants.items():
            if k != "":
                ordered_values.append(v)
        for val in ordered_values:
            if isinstance(val, list) and val:
                val = val[0]
            if isinstance(val, dict) and isinstance(val.get("model"), str):
                return val["model"]

    multipart = data.get("multipart")
    if isinstance(multipart, list):
        for part in multipart:
            if not isinstance(part, dict):
                continue
            apply_obj = part.get("apply")
            if isinstance(apply_obj, list) and apply_obj:
                apply_obj = apply_obj[0]
            if isinstance(apply_obj, dict) and isinstance(apply_obj.get("model"), str):
                return apply_obj["model"]
    return None


def _read_json_from_zip(zf: zipfile.ZipFile, member: str) -> dict[str, Any] | None:
    try:
        raw = zf.read(member)
    except KeyError:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8", errors="ignore"))
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _resolve_texture_ref_from_model(
    zf: zipfile.ZipFile,
    model_ns: str,
    model_path: str,
    *,
    fallback_ns: str,
) -> tuple[str, str] | None:
    merged_textures: dict[str, str] = {}
    cur_ns, cur_path = model_ns, model_path

    for _ in range(_MAX_MODEL_PARENT_DEPTH):
        member = f"assets/{cur_ns}/models/{cur_path}.json"
        model_data = _read_json_from_zip(zf, member)
        if model_data is None:
            break
        textures = model_data.get("textures")
        if isinstance(textures, dict):
            # 子模型定义覆盖父模型，因此只填充尚未定义的键
            for k, v in textures.items():
                if isinstance(k, str) and isinstance(v, str) and k not in merged_textures:
                    merged_textures[k] = v
        parent = model_data.get("parent")
        if not isinstance(parent, str) or not parent.strip():
            break
        cur_ns, cur_path = _parse_resource_location(parent, cur_ns)

    if not merged_textures:
        return None

    def _deref(val: str) -> str | None:
        seen: set[str] = set()
        cur = val.strip()
        while cur.startswith("#"):
            ref_key = cur[1:]
            if ref_key in seen or ref_key not in merged_textures:
                return None
            seen.add(ref_key)
            cur = merged_textures[ref_key].strip()
        return cur if cur else None

    for key in _TEXTURE_KEY_PRIORITY:
        if key in merged_textures:
            resolved = _deref(merged_textures[key])
            if resolved:
                return _parse_resource_location(resolved, fallback_ns)

    for val in merged_textures.values():
        resolved = _deref(val)
        if resolved:
            return _parse_resource_location(resolved, fallback_ns)
    return None


def _average_png_rgb(png_bytes: bytes) -> RGB | None:
    try:
        with Image.open(io.BytesIO(png_bytes)) as img:
            rgba = img.convert("RGBA")
            w, h = rgba.size
            if w <= 0 or h <= 0:
                return None
            # 动画长条贴图（高度为宽度的整数倍）：只取第一帧，避免混合多帧
            if h > w and h % w == 0:
                rgba = rgba.crop((0, 0, w, w))
            arr = np.asarray(rgba, dtype=np.uint8)
    except Exception:
        return None

    alpha_mask = arr[:, :, 3] > 16
    if not alpha_mask.any():
        return None
    pixels = arr[alpha_mask][:, :3].astype(np.float64)
    mean_rgb = np.rint(pixels.mean(axis=0)).astype(int)
    return (
        int(max(0, min(255, mean_rgb[0]))),
        int(max(0, min(255, mean_rgb[1]))),
        int(max(0, min(255, mean_rgb[2]))),
    )


def _extract_block_rgb_from_jar(
    zf: zipfile.ZipFile,
    ns: str,
    block_path: str,
) -> RGB | None:
    # 1. blockstates/<path>.json -> models/<model>.json -> textures/<tex>.png
    bs_member = f"assets/{ns}/blockstates/{block_path}.json"
    bs_data = _read_json_from_zip(zf, bs_member)
    tex_candidates: list[tuple[str, str]] = []
    if bs_data is not None:
        model_ref = _extract_model_ref_from_blockstate(bs_data)
        if model_ref:
            m_ns, m_path = _parse_resource_location(model_ref, ns)
            tex_ref = _resolve_texture_ref_from_model(zf, m_ns, m_path, fallback_ns=ns)
            if tex_ref is not None:
                tex_candidates.append(tex_ref)

    # 2. 兜底直接查同名模型（有些模组 blockstate 复杂但模型名与方块同名）
    if not tex_candidates:
        tex_ref = _resolve_texture_ref_from_model(zf, ns, f"block/{block_path}", fallback_ns=ns)
        if tex_ref is not None:
            tex_candidates.append(tex_ref)

    # 3. 兜底直接查常见顶面/默认贴图路径
    tex_candidates.extend(
        [
            (ns, f"block/{block_path}_top"),
            (ns, f"block/{block_path}"),
        ]
    )

    seen: set[tuple[str, str]] = set()
    for t_ns, t_path in tex_candidates:
        key = (t_ns, t_path)
        if key in seen:
            continue
        seen.add(key)
        member = f"assets/{t_ns}/textures/{t_path}.png"
        try:
            png_bytes = zf.read(member)
        except KeyError:
            continue
        rgb = _average_png_rgb(png_bytes)
        if rgb is not None:
            return rgb
    return None


class ModBlockColorResolver:
    """线程安全的模组方块色表解析与持久化缓存。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded_cache_path: str = ""
        self._mods_root: str = ""
        self._mods_dir_mtime_ns: int = -1
        self._mods_fingerprint: str = ""
        self._colors: dict[str, RGB] = {}
        self._colors_view: Mapping[str, RGB] = MappingProxyType(self._colors)
        self._unresolved: set[str] = set()
        self._ns_jar_index: dict[str, list[Path]] | None = None

    def _cache_file(self, map_data_root: str) -> Path | None:
        if not map_data_root or not map_data_root.strip():
            return None
        return Path(map_data_root).resolve() / CACHE_FILENAME

    def _ensure_loaded_locked(self, map_data_root: str, mc_mods_root: str) -> None:
        cache_path = self._cache_file(map_data_root)
        cache_key = str(cache_path) if cache_path is not None else ""
        mods_root_clean = mc_mods_root.strip() if mc_mods_root else ""

        if cache_key != self._loaded_cache_path:
            self._colors.clear()
            self._unresolved.clear()
            self._mods_fingerprint = ""
            self._mods_dir_mtime_ns = -1
            self._ns_jar_index = None
            self._loaded_cache_path = cache_key
            if cache_path is not None and cache_path.is_file():
                try:
                    data = json.loads(cache_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        raw_colors = data.get("colors", {})
                        if isinstance(raw_colors, dict):
                            for bid, rgb in raw_colors.items():
                                if (
                                    isinstance(bid, str)
                                    and isinstance(rgb, list)
                                    and len(rgb) == 3
                                    and all(isinstance(v, int) for v in rgb)
                                ):
                                    self._colors[_normalize_block_id(bid)] = (
                                        max(0, min(255, rgb[0])),
                                        max(0, min(255, rgb[1])),
                                        max(0, min(255, rgb[2])),
                                    )
                        saved_fp = data.get("mods_fingerprint", "")
                        if isinstance(saved_fp, str):
                            self._mods_fingerprint = saved_fp
                        raw_unresolved = data.get("unresolved", [])
                        if isinstance(raw_unresolved, list):
                            self._unresolved = {
                                _normalize_block_id(x)
                                for x in raw_unresolved
                                if isinstance(x, str)
                            }
                except Exception as exc:
                    logger.warning("读取外置方块色表 %s 失败: %s", cache_path, exc)

        # 热路径仅 stat 一次 mods 目录本身；仅当目录路径或 mtime_ns 变化时才遍历 JAR 重算指纹
        if not mods_root_clean:
            if self._mods_root:
                self._mods_root = ""
                self._mods_dir_mtime_ns = -1
                self._mods_fingerprint = ""
                self._unresolved.clear()
                self._ns_jar_index = None
            return

        mods_dir = Path(mods_root_clean).resolve()
        try:
            dir_mtime_ns = mods_dir.stat().st_mtime_ns if mods_dir.is_dir() else -1
        except OSError:
            dir_mtime_ns = -1

        if mods_root_clean != self._mods_root or dir_mtime_ns != self._mods_dir_mtime_ns:
            current_fp = _compute_mods_fingerprint(mods_dir) if dir_mtime_ns >= 0 else ""
            self._mods_root = mods_root_clean
            self._mods_dir_mtime_ns = dir_mtime_ns
            if current_fp != self._mods_fingerprint:
                self._mods_fingerprint = current_fp
                self._unresolved.clear()
                self._ns_jar_index = None

    def _build_ns_index_locked(self, mods_dir: Path) -> dict[str, list[Path]]:
        if self._ns_jar_index is not None:
            return self._ns_jar_index
        index: dict[str, list[Path]] = {}
        if mods_dir.is_dir():
            for jar_path in sorted(mods_dir.glob("*.jar")):
                try:
                    with zipfile.ZipFile(jar_path, "r") as zf:
                        found_ns: set[str] = set()
                        for name in zf.namelist():
                            if name.startswith("assets/"):
                                parts = name.split("/", 2)
                                if len(parts) >= 2 and parts[1]:
                                    found_ns.add(parts[1].lower())
                        for ns in found_ns:
                            index.setdefault(ns, []).append(jar_path)
                except Exception as exc:
                    logger.debug("跳过无法读取的模组 JAR %s: %s", jar_path.name, exc)
        self._ns_jar_index = index
        return index

    def _persist_locked(self, map_data_root: str) -> None:
        cache_path = self._cache_file(map_data_root)
        if cache_path is None:
            return
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "mods_fingerprint": self._mods_fingerprint,
                "colors": {k: list(v) for k, v in sorted(self._colors.items())},
                "unresolved": sorted(self._unresolved),
            }
            tmp_path = cache_path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp_path, cache_path)
        except OSError as exc:
            logger.warning("写入外置方块色表 %s 失败: %s", cache_path, exc)

    def resolve_missing(
        self,
        block_ids: Iterable[str],
        *,
        map_data_root: str = "",
        mc_mods_root: str = "",
    ) -> Mapping[str, RGB]:
        """批量解析未知方块颜色并返回当前外置色表快照。"""
        with self._lock:
            self._ensure_loaded_locked(map_data_root, mc_mods_root)

            missing_by_ns: dict[str, list[tuple[str, str]]] = {}
            for raw_id in block_ids:
                key = _normalize_block_id(raw_id)
                if (
                    not key
                    or key in AIR_BLOCKS
                    or key in WATER_BLOCKS
                    or key in BLOCK_COLORS
                    or key in self._colors
                    or key in self._unresolved
                ):
                    continue
                if ":" not in key:
                    continue
                ns, path = key.split(":", 1)
                if ns == "minecraft":
                    continue
                missing_by_ns.setdefault(ns, []).append((key, path))

            if not missing_by_ns or not mc_mods_root or not mc_mods_root.strip():
                return self._colors_view

            mods_dir = Path(mc_mods_root).resolve()
            if not mods_dir.is_dir():
                return self._colors_view

            ns_index = self._build_ns_index_locked(mods_dir)
            changed = False

            for ns, items in missing_by_ns.items():
                jar_paths = ns_index.get(ns, [])
                remaining = dict(items)
                for jar_path in jar_paths:
                    if not remaining:
                        break
                    try:
                        with zipfile.ZipFile(jar_path, "r") as zf:
                            for full_key, b_path in list(remaining.items()):
                                rgb = _extract_block_rgb_from_jar(zf, ns, b_path)
                                if rgb is not None:
                                    self._colors[full_key] = rgb
                                    del remaining[full_key]
                                    changed = True
                    except Exception as exc:
                        logger.debug("解析模组 JAR %s 贴图失败: %s", jar_path.name, exc)

                for full_key in remaining:
                    self._unresolved.add(full_key)
                    changed = True

            if changed:
                self._persist_locked(map_data_root)

            return self._colors_view

    def clear_memory_cache(self) -> int:
        """清空常驻内存的外置色表与 JAR 索引（保留磁盘缓存，下次渲染时按需重载）。"""
        with self._lock:
            count = len(self._colors) + len(self._unresolved)
            self._colors.clear()
            self._unresolved.clear()
            self._ns_jar_index = None
            self._loaded_cache_path = ""
            return count


default_resolver = ModBlockColorResolver()
