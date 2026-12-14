//! Minecraft Anvil (.mca) 区域文件读取与有界安全解压。

use flate2::read::{GzDecoder, ZlibDecoder};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

const SECTOR_BYTES: usize = 4096;
const MAX_COMPRESSED_CHUNK_BYTES: usize = 2 * 1024 * 1024;
const MAX_DECOMPRESSED_CHUNK_BYTES: usize = 8 * 1024 * 1024;

/// 定位某维度对应的 `region` 目录（与 Python `resolve_region_dir` 规则完全一致）。
pub fn resolve_region_dir(mc_world_root: &str, dimension_key: &str) -> Option<PathBuf> {
    let trimmed = mc_world_root.trim();
    if trimmed.is_empty() {
        return None;
    }
    let root = fs::canonicalize(trimmed).ok()?;
    if !root.is_dir() {
        return None;
    }

    let dim = dimension_key.trim().to_ascii_lowercase();
    let candidates: Vec<PathBuf> = match dim.as_str() {
        "minecraft:overworld" | "overworld" => vec![root.join("region")],
        "minecraft:the_nether" | "the_nether" => {
            let mut c = vec![root.join("DIM-1").join("region")];
            if let (Some(parent), Some(name)) = (root.parent(), root.file_name()) {
                c.push(
                    parent
                        .join(format!("{}_nether", name.to_string_lossy()))
                        .join("DIM-1")
                        .join("region"),
                );
            }
            c
        }
        "minecraft:the_end" | "the_end" => {
            let mut c = vec![root.join("DIM1").join("region")];
            if let (Some(parent), Some(name)) = (root.parent(), root.file_name()) {
                c.push(
                    parent
                        .join(format!("{}_the_end", name.to_string_lossy()))
                        .join("DIM1")
                        .join("region"),
                );
            }
            c
        }
        other => {
            let (ns, path) = other.split_once(':')?;
            if ns.is_empty()
                || ns == "."
                || ns == ".."
                || path.split('/').any(|p| p.is_empty() || p == "." || p == "..")
            {
                return None;
            }
            vec![root.join("dimensions").join(ns).join(path).join("region")]
        }
    };

    candidates.into_iter().find(|p| p.is_dir())
}

/// 内存中已加载的单个 `.mca` 区域文件（一次读入、复用 1024 个区块零拷贝索引）。
pub struct RegionData {
    bytes: Vec<u8>,
    file_mtime_secs: i64,
}

impl RegionData {
    pub fn load(region_dir: &Path, rx: i32, rz: i32) -> Option<Self> {
        let path = region_dir.join(format!("r.{}.{}.mca", rx, rz));
        let meta = fs::metadata(&path).ok()?;
        let file_mtime_secs = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0);
        let bytes = fs::read(&path).ok()?;
        if bytes.len() < SECTOR_BYTES * 2 {
            return None;
        }
        Some(Self {
            bytes,
            file_mtime_secs,
        })
    }

    /// 提取指定区块 `(cx, cz)` 的解压后 NBT 字节与修改时间戳（UTC 秒）。
    /// 复用调用方传入的 `out_buf` 减少堆分配。
    pub fn read_chunk_nbt(&self, cx: i32, cz: i32, out_buf: &mut Vec<u8>) -> Option<i64> {
        let lx = (cx & 31) as usize;
        let lz = (cz & 31) as usize;
        let idx = lx + (lz << 5);
        let loc_off = idx * 4;
        let sector_offset = ((self.bytes[loc_off] as usize) << 16)
            | ((self.bytes[loc_off + 1] as usize) << 8)
            | (self.bytes[loc_off + 2] as usize);
        let sector_count = self.bytes[loc_off + 3] as usize;
        if sector_offset < 2 || sector_count == 0 {
            return None;
        }

        let ts_off = SECTOR_BYTES + idx * 4;
        let ts_raw = u32::from_be_bytes([
            self.bytes[ts_off],
            self.bytes[ts_off + 1],
            self.bytes[ts_off + 2],
            self.bytes[ts_off + 3],
        ]) as i64;
        let chunk_ts = if ts_raw > 0 {
            ts_raw
        } else {
            self.file_mtime_secs
        };

        let byte_off = sector_offset * SECTOR_BYTES;
        if byte_off + 5 > self.bytes.len() {
            return None;
        }
        let length = u32::from_be_bytes([
            self.bytes[byte_off],
            self.bytes[byte_off + 1],
            self.bytes[byte_off + 2],
            self.bytes[byte_off + 3],
        ]) as usize;
        if length <= 1 || length > MAX_COMPRESSED_CHUNK_BYTES {
            return None;
        }
        let comp_type = self.bytes[byte_off + 4];
        let payload_start = byte_off + 5;
        let payload_end = payload_start.checked_add(length - 1)?;
        if payload_end > self.bytes.len() {
            return None;
        }
        let payload = &self.bytes[payload_start..payload_end];

        out_buf.clear();
        match comp_type {
            2 => {
                // zlib
                let mut dec = ZlibDecoder::new(payload);
                let mut limited = dec.by_ref().take((MAX_DECOMPRESSED_CHUNK_BYTES + 1) as u64);
                limited.read_to_end(out_buf).ok()?;
                if out_buf.len() > MAX_DECOMPRESSED_CHUNK_BYTES {
                    return None;
                }
                Some(chunk_ts)
            }
            1 => {
                // gzip
                let mut dec = GzDecoder::new(payload);
                let mut limited = dec.by_ref().take((MAX_DECOMPRESSED_CHUNK_BYTES + 1) as u64);
                limited.read_to_end(out_buf).ok()?;
                if out_buf.len() > MAX_DECOMPRESSED_CHUNK_BYTES {
                    return None;
                }
                Some(chunk_ts)
            }
            3 => {
                // uncompressed
                if payload.len() > MAX_DECOMPRESSED_CHUNK_BYTES {
                    return None;
                }
                out_buf.extend_from_slice(payload);
                Some(chunk_ts)
            }
            _ => None,
        }
    }
}
