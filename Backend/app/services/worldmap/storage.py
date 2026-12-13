"""瓦片磁盘内容寻址存储（MAP_DATA_ROOT 独立卷）。

设计不变量：
- **内容寻址（CAS）**：每个瓦片落盘至 ``tiles/{dim_slug}/z{z}/{tx}_{ty}/{hash16}.png``；
  历史版本文件天然不可变，回滚直接切 DB 指针，无原地覆盖损坏风险。
- **并发安全原子写**：临时文件使用 ``uuid4().hex``（禁止只用 ``os.getpid()``，防协程撞名），
  写完后同文件系统 ``os.replace``。
- **路径穿越防护**：所有路径必须 ``resolve().is_relative_to(root)``，否则 ``ValueError``。
"""
from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from pathlib import Path

_TILES_SUBDIR = "tiles"
_TMP_SUBDIR = ".tmp"
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9_.-]+")


class MapDataNotConfigured(Exception):
    """map_data_root 未配置（空串）。API 层映射为 503。"""


def _resolve_root(map_data_root: str) -> Path:
    if not map_data_root or not map_data_root.strip():
        raise MapDataNotConfigured("map_data_root is not configured")
    return Path(map_data_root).resolve()


def _assert_within(root: Path, target: Path) -> None:
    resolved = target.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(
            f"path traversal rejected: {target} resolves outside map_data_root {root}"
        )


def slugify_dimension(dimension_key: str) -> str:
    """将 ``minecraft:overworld`` 转为安全目录段 ``minecraft_overworld``。"""
    cleaned = dimension_key.strip().lower().replace(":", "_").replace("/", "_")
    slug = _SAFE_SLUG_RE.sub("_", cleaned).strip("._")
    if not slug or ".." in slug:
        raise ValueError(f"invalid dimension_key for disk path: {dimension_key!r}")
    return slug


def write_tile_cas(
    map_data_root: str,
    dimension_key: str,
    z: int,
    tx: int,
    ty: int,
    png_bytes: bytes,
    *,
    filename_prefix: str = "",
) -> tuple[str, str, bool]:
    """内容寻址原子写瓦片 PNG（全图默认无前缀，逆向像素 Diff 用 ``d_`` 前缀）。

    返回 ``(rel_posix_path, full_sha256, created_new)``：
    - 若目标内容已存在（哈希一致），幂等复用，``created_new=False``。
    - 否则先写 ``.tmp/<uuid>.png`` 再 ``os.replace`` 原子落盘，``created_new=True``。
    """
    root = _resolve_root(map_data_root)
    dim_slug = slugify_dimension(dimension_key)
    full_hash = hashlib.sha256(png_bytes).hexdigest()
    short_hash = full_hash[:16]

    rel_path = f"{_TILES_SUBDIR}/{dim_slug}/z{z}/{tx}_{ty}/{filename_prefix}{short_hash}.png"
    final = root / rel_path
    _assert_within(root, final)

    if final.is_file():
        return rel_path, full_hash, False

    final.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = root / _TMP_SUBDIR
    tmp_dir.mkdir(parents=True, exist_ok=True)

    tmp_path = tmp_dir / f"{uuid.uuid4().hex}.png"
    try:
        tmp_path.write_bytes(png_bytes)
        os.replace(tmp_path, final)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return rel_path, full_hash, True


def read_tile_bytes(map_data_root: str, rel_path: str) -> bytes | None:
    """按 DB 索引的相对路径读取瓦片 PNG；不存在返回 None。"""
    root = _resolve_root(map_data_root)
    target = root / rel_path
    _assert_within(root, target)
    if not target.is_file():
        return None
    return target.read_bytes()


def cleanup_tile_file(map_data_root: str, rel_path: str) -> None:
    """回滚时清理本次新建的孤儿文件（吞 FileNotFoundError）。"""
    root = _resolve_root(map_data_root)
    target = root / rel_path
    _assert_within(root, target)
    try:
        target.unlink()
    except FileNotFoundError:
        return


def delete_unreferenced_tile_files(
    map_data_root: str,
    rel_paths: list[str],
    *,
    grace_seconds: int = 0,
) -> tuple[int, int]:
    """安全删除不再被 DB 引用的历史瓦片文件，返回 ``(files_deleted, bytes_freed)``。"""
    root = _resolve_root(map_data_root)
    now_ts = time.time()
    deleted = 0
    bytes_freed = 0
    for rel_path in rel_paths:
        target = root / rel_path
        try:
            _assert_within(root, target)
            st = target.stat()
        except (ValueError, OSError):
            continue
        if grace_seconds > 0 and (now_ts - st.st_mtime) < grace_seconds:
            continue
        try:
            size = int(st.st_size)
            target.unlink()
            deleted += 1
            bytes_freed += size
        except OSError:
            continue
    return deleted, bytes_freed


def cleanup_stale_tmp_files(
    map_data_root: str, *, max_age_seconds: int = 3600
) -> int:
    """清理 ``.tmp/`` 中超过 ``max_age_seconds`` 的残留临时文件，返回清理个数。"""
    root = _resolve_root(map_data_root)
    tmp_dir = root / _TMP_SUBDIR
    if not tmp_dir.is_dir():
        return 0
    now_ts = time.time()
    cleaned = 0
    for entry in tmp_dir.iterdir():
        if not entry.is_file():
            continue
        try:
            st = entry.stat()
            if max_age_seconds <= 0 or (now_ts - st.st_mtime) >= max_age_seconds:
                entry.unlink()
                cleaned += 1
        except OSError:
            continue
    return cleaned
