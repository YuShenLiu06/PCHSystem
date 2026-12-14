//! 2D 地表扫描、水深混合、高度阴影、2×2 金字塔降采样、PNG 编码与 CAS 原子写盘。

use crate::colors::{ColorLookup, Rgb};
use crate::mca::RegionData;
use crate::nbt::parse_chunk_sections;
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Cursor;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

pub const TILE_PX: usize = 256;
const CHUNK_SIZE: usize = 16;
const NETHER_ROOF_Y: i32 = 120;

static TMP_SEQ: AtomicU64 = AtomicU64::new(0);

pub struct CasResult {
    pub rel_path: String,
    pub content_hash: String,
    pub created_new: bool,
    pub size_bytes: usize,
}

pub struct Z0RenderResult {
    pub cas: CasResult,
    pub mca_cnt: usize,
    pub latest_mca_ts: Option<i64>,
}

/// 将 `minecraft:overworld` 转为安全目录段（与 Python `storage.slugify_dimension` 完全一致）。
pub fn slugify_dimension(dimension_key: &str) -> String {
    let lower = dimension_key.trim().to_ascii_lowercase();
    let mut out = String::with_capacity(lower.len());
    let mut prev_underscore = false;
    for ch in lower.chars() {
        let mapped = match ch {
            ':' | '/' => '_',
            'a'..='z' | '0'..='9' | '_' | '.' | '-' => ch,
            _ => '_',
        };
        if mapped == '_' {
            if !prev_underscore {
                out.push('_');
                prev_underscore = true;
            }
        } else {
            out.push(mapped);
            prev_underscore = false;
        }
    }
    let trimmed = out.trim_matches(|c| c == '.' || c == '_');
    if trimmed.is_empty() || trimmed.contains("..") {
        "dimension".to_string()
    } else {
        trimmed.to_string()
    }
}

pub fn write_tile_cas(
    map_data_root: &str,
    dim_slug: &str,
    z: i32,
    tx: i32,
    ty: i32,
    png_bytes: &[u8],
) -> Result<CasResult, String> {
    let root = Path::new(map_data_root);
    let mut hasher = Sha256::new();
    hasher.update(png_bytes);
    let digest = hasher.finalize();
    let full_hash = hex_lower(&digest);
    let short_hash = &full_hash[..16];

    let rel_path = format!("tiles/{}/z{}/{}_{}/{}.png", dim_slug, z, tx, ty, short_hash);
    let final_path = root.join(&rel_path);
    if final_path.is_file() {
        return Ok(CasResult {
            rel_path,
            content_hash: full_hash,
            created_new: false,
            size_bytes: png_bytes.len(),
        });
    }

    if let Some(parent) = final_path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("mkdir failed: {}", e))?;
    }
    let tmp_dir = root.join(".tmp");
    fs::create_dir_all(&tmp_dir).map_err(|e| format!("mkdir .tmp failed: {}", e))?;
    let seq = TMP_SEQ.fetch_add(1, Ordering::Relaxed);
    let tmp_path = tmp_dir.join(format!("rs_{}_{}_{}.png", std::process::id(), seq, short_hash));
    fs::write(&tmp_path, png_bytes).map_err(|e| format!("write tmp failed: {}", e))?;
    if let Err(e) = fs::rename(&tmp_path, &final_path) {
        let _ = fs::remove_file(&tmp_path);
        // 并发写入同一内容哈希时若目标已存在则视为幂等成功
        if final_path.is_file() {
            return Ok(CasResult {
                rel_path,
                content_hash: full_hash,
                created_new: false,
                size_bytes: png_bytes.len(),
            });
        }
        return Err(format!("rename failed: {}", e));
    }

    Ok(CasResult {
        rel_path,
        content_hash: full_hash,
        created_new: true,
        size_bytes: png_bytes.len(),
    })
}

fn hex_lower(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut s = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        s.push(HEX[(b >> 4) as usize] as char);
        s.push(HEX[(b & 0x0f) as usize] as char);
    }
    s
}

#[inline]
fn blend_water(seafloor: Rgb, depth: i32) -> Rgb {
    let d = depth as f64;
    let alpha = (0.42 + d * 0.045).min(0.88);
    let inv = 1.0 - alpha;
    let darken = (1.0 - d * 0.022).max(0.68);
    let r = ((seafloor[0] as f64 * inv + 42.0 * alpha) * darken)
        .clamp(0.0, 255.0) as u8;
    let g = ((seafloor[1] as f64 * inv + 82.0 * alpha) * darken)
        .clamp(0.0, 255.0) as u8;
    let b = ((seafloor[2] as f64 * inv + 168.0 * alpha) * darken)
        .clamp(0.0, 255.0) as u8;
    [r, g, b]
}

#[inline]
fn read_be_u64(data_be: &[u8], long_idx: usize) -> u64 {
    let off = long_idx * 8;
    u64::from_be_bytes([
        data_be[off],
        data_be[off + 1],
        data_be[off + 2],
        data_be[off + 3],
        data_be[off + 4],
        data_be[off + 5],
        data_be[off + 6],
        data_be[off + 7],
    ])
}

/// 批量解包单层 256 个方块索引（16×16），避免逐格除法与重复读 u64。
#[inline]
fn unpack_layer_256(
    data_be: &[u8],
    ly: usize,
    bits: usize,
    padded_longs: bool,
    out: &mut [u16; 256],
) {
    let n_longs = data_be.len() / 8;
    let mask = (1u64 << bits) - 1;
    let layer_base = ly << 8;
    if padded_longs {
        let values_per_long = 64 / bits;
        let mut idx = layer_base;
        let mut col = 0usize;
        while col < 256 {
            let long_idx = idx / values_per_long;
            if long_idx >= n_longs {
                out[col..].fill(0);
                return;
            }
            let start_slot = idx % values_per_long;
            let take = (values_per_long - start_slot).min(256 - col);
            let mut word = read_be_u64(data_be, long_idx) >> (start_slot * bits);
            for _ in 0..take {
                out[col] = (word & mask) as u16;
                word >>= bits;
                col += 1;
            }
            idx += take;
        }
    } else {
        for col in 0..256 {
            let bit_start = (layer_base + col) * bits;
            let long_idx = bit_start >> 6;
            if long_idx >= n_longs {
                out[col] = 0;
                continue;
            }
            let bit_off = bit_start & 63;
            let mut word = read_be_u64(data_be, long_idx) >> bit_off;
            if bit_off + bits > 64 && long_idx + 1 < n_longs {
                word |= read_be_u64(data_be, long_idx + 1) << (64 - bit_off);
            }
            out[col] = (word & mask) as u16;
        }
    }
}

/// 线程局部复用缓冲，避免每张瓦片重复堆分配 ~400KB 内存。
pub struct TileScratch {
    pub nbt_buf: Vec<u8>,
    pub rgba: Vec<u8>,
    pub heights: Vec<i16>,
    pub lit_mask: Vec<bool>,
    pub png_buf: Vec<u8>,
}

impl TileScratch {
    pub fn new() -> Self {
        Self {
            nbt_buf: Vec::with_capacity(64 * 1024),
            rgba: vec![0u8; TILE_PX * TILE_PX * 4],
            heights: vec![-32768i16; TILE_PX * TILE_PX],
            lit_mask: vec![false; TILE_PX * TILE_PX],
            png_buf: Vec::with_capacity(24 * 1024),
        }
    }
}

/// 扫描单个区块 16×16 地表并直接写入 256×256 瓦片缓冲（零中间区块对象分配）。
fn render_chunk_into_tile(
    raw_nbt: &[u8],
    is_nether: bool,
    colors: &ColorLookup,
    px_x: usize,
    px_z: usize,
    rgba: &mut [u8],
    heights: &mut [i16],
    lit_mask: &mut [bool],
) -> bool {
    let Some(parsed) = parse_chunk_sections(raw_nbt, ColorLookup::is_air) else {
        return false;
    };

    let mut chunk_rgb = [[0u8; 3]; 256];
    let mut chunk_h = [-64i16; 256];
    let mut found_solid = [false; 256];
    let mut remaining_cols: usize = 256;

    if !parsed.sections.is_empty() {
        let mut water_depth = [0i32; 256];
        let mut water_top_y = [-32768i16; 256];
        let mut seen_air_under_roof = [!is_nether; 256];
        let mut prev_sec_y: Option<i32> = None;

        for sec in &parsed.sections {
            if remaining_cols == 0 {
                break;
            }
            let base_y = sec.sec_y * 16;
            if is_nether && base_y >= 128 {
                continue;
            }

            if is_nether {
                if prev_sec_y.is_none() && (base_y + 15) < NETHER_ROOF_Y {
                    seen_air_under_roof.fill(true);
                } else if let Some(py) = prev_sec_y {
                    if (py - sec.sec_y) > 1 {
                        let skipped_top_y = (py * 16) - 1;
                        if skipped_top_y < NETHER_ROOF_Y || (base_y + 16) < NETHER_ROOF_Y {
                            seen_air_under_roof.fill(true);
                        }
                    }
                }
            }
            prev_sec_y = Some(sec.sec_y);

            let pal_len = sec.palette.len();
            // 预计算当前 section 调色板属性（通常只有 1–32 项）
            let mut pal_air = Vec::with_capacity(pal_len);
            let mut pal_water = Vec::with_capacity(pal_len);
            let mut pal_rgb = Vec::with_capacity(pal_len);
            for &name in &sec.palette {
                pal_air.push(ColorLookup::is_air(name));
                pal_water.push(ColorLookup::is_water(name));
                pal_rgb.push(colors.get(name));
            }

            if pal_len == 1 {
                let top_wy = if is_nether {
                    (base_y + 15).min(NETHER_ROOF_Y - 1)
                } else {
                    base_y + 15
                };
                if pal_water[0] {
                    let layers = top_wy - base_y + 1;
                    if layers > 0 {
                        for col in 0..256 {
                            if !found_solid[col] && seen_air_under_roof[col] {
                                if water_top_y[col] == -32768 {
                                    water_top_y[col] = top_wy as i16;
                                }
                                water_depth[col] += layers;
                            }
                        }
                    }
                } else if !pal_air[0] {
                    if top_wy >= base_y {
                        let c = pal_rgb[0];
                        for col in 0..256 {
                            if !found_solid[col] && seen_air_under_roof[col] {
                                chunk_rgb[col] = c;
                                chunk_h[col] = top_wy as i16;
                                found_solid[col] = true;
                                remaining_cols -= 1;
                            }
                        }
                    }
                }
                continue;
            }

            let Some(data_be) = sec.data_be_bytes else {
                continue;
            };
            let bits = ((usize::BITS - (pal_len - 1).leading_zeros()) as usize).max(4);
            let mut layer_indices = [0u16; 256];

            for ly in (0..16).rev() {
                if remaining_cols == 0 {
                    break;
                }
                let wy = base_y + ly as i32;
                if is_nether && wy >= NETHER_ROOF_Y {
                    continue;
                }
                unpack_layer_256(data_be, ly, bits, parsed.padded_longs, &mut layer_indices);
                for col in 0..256 {
                    if found_solid[col] {
                        continue;
                    }
                    let raw_idx = layer_indices[col] as usize;
                    let pidx = if raw_idx < pal_len { raw_idx } else { 0 };
                    if is_nether && !seen_air_under_roof[col] {
                        if pal_air[pidx] {
                            seen_air_under_roof[col] = true;
                        }
                        continue;
                    }
                    if pal_air[pidx] {
                        continue;
                    }
                    if pal_water[pidx] {
                        if water_top_y[col] == -32768 {
                            water_top_y[col] = wy as i16;
                        }
                        water_depth[col] += 1;
                        continue;
                    }
                    chunk_rgb[col] = pal_rgb[pidx];
                    chunk_h[col] = wy as i16;
                    found_solid[col] = true;
                    remaining_cols -= 1;
                }
            }
        }

        // 水深着色后处理
        for col in 0..256 {
            let d = water_depth[col];
            if d > 0 {
                let floor_rgb = if found_solid[col] {
                    chunk_rgb[col]
                } else {
                    [28, 54, 118]
                };
                chunk_rgb[col] = blend_water(floor_rgb, d);
                if water_top_y[col] > -32768 {
                    chunk_h[col] = water_top_y[col];
                }
            }
        }
    }

    for lz in 0..CHUNK_SIZE {
        let dst_row = (px_z + lz) * TILE_PX + px_x;
        let src_row = lz * CHUNK_SIZE;
        for lx in 0..CHUNK_SIZE {
            let src = src_row + lx;
            let dst = dst_row + lx;
            let p = dst * 4;
            rgba[p] = chunk_rgb[src][0];
            rgba[p + 1] = chunk_rgb[src][1];
            rgba[p + 2] = chunk_rgb[src][2];
            rgba[p + 3] = 255;
            heights[dst] = chunk_h[src];
            lit_mask[dst] = true;
        }
    }
    true
}

fn paint_placeholder(
    rgba: &mut [u8],
    heights: &mut [i16],
    px_x: usize,
    px_z: usize,
    cx: i32,
    cz: i32,
) {
    let base: [u8; 3] = if ((cx + cz) & 1) == 0 {
        [48, 62, 78]
    } else {
        [42, 55, 70]
    };
    let edge: [u8; 3] = [62, 78, 96];
    for lz in 0..CHUNK_SIZE {
        let row = (px_z + lz) * TILE_PX + px_x;
        for lx in 0..CHUNK_SIZE {
            let dst = row + lx;
            let p = dst * 4;
            let c = if lz == 0 || lx == 0 { edge } else { base };
            rgba[p] = c[0];
            rgba[p + 1] = c[1];
            rgba[p + 2] = c[2];
            rgba[p + 3] = 255;
            heights[dst] = 64;
        }
    }
}

fn apply_slope_shading(rgba: &mut [u8], heights: &[i16], lit_mask: &[bool]) {
    for z in 0..TILE_PX {
        let row = z * TILE_PX;
        for x in 0..TILE_PX {
            let idx = row + x;
            let h = heights[idx];
            if !lit_mask[idx] || h <= -32768 {
                continue;
            }
            let dh_n = if z > 0 && lit_mask[idx - TILE_PX] && heights[idx - TILE_PX] > -32768 {
                (h - heights[idx - TILE_PX]) as f32
            } else {
                0.0
            };
            let dh_w = if x > 0 && lit_mask[idx - 1] && heights[idx - 1] > -32768 {
                (h - heights[idx - 1]) as f32
            } else {
                0.0
            };
            let slope = dh_n * 0.7 + dh_w * 0.3;
            let shade = (1.0 + (slope / 3.5).tanh() * 0.22).clamp(0.76, 1.20);
            let p = idx * 4;
            rgba[p] = (rgba[p] as f32 * shade).clamp(0.0, 255.0) as u8;
            rgba[p + 1] = (rgba[p + 1] as f32 * shade).clamp(0.0, 255.0) as u8;
            rgba[p + 2] = (rgba[p + 2] as f32 * shade).clamp(0.0, 255.0) as u8;
        }
    }
}

fn encode_rgba_png_into(rgba: &[u8], buf: &mut Vec<u8>) -> Result<(), String> {
    buf.clear();
    let mut encoder = png::Encoder::new(buf, TILE_PX as u32, TILE_PX as u32);
    encoder.set_color(png::ColorType::Rgba);
    encoder.set_depth(png::BitDepth::Eight);
    encoder.set_compression(png::Compression::Fast);
    encoder.set_filter(png::FilterType::Sub);
    let mut writer = encoder
        .write_header()
        .map_err(|e| format!("png header error: {}", e))?;
    writer
        .write_image_data(rgba)
        .map_err(|e| format!("png write error: {}", e))?;
    Ok(())
}

fn encode_rgba_png(rgba: &[u8]) -> Result<Vec<u8>, String> {
    let mut buf = Vec::with_capacity(16 * 1024);
    encode_rgba_png_into(rgba, &mut buf)?;
    Ok(buf)
}

/// 渲染单张 z0 瓦片并原子 CAS 写盘（复用调用方线程局部 `TileScratch` 零堆分配）。
pub fn render_and_write_z0_tile(
    region: Option<&RegionData>,
    is_nether: bool,
    colors: &ColorLookup,
    map_data_root: &str,
    dim_slug: &str,
    tx: i32,
    ty: i32,
    chunks: &[(i32, i32)],
    scratch: &mut TileScratch,
) -> Result<Z0RenderResult, String> {
    scratch.rgba.fill(0);
    scratch.heights.fill(-32768);
    scratch.lit_mask.fill(false);

    let mut mca_cnt: usize = 0;
    let mut latest_mca_ts: Option<i64> = None;

    for &(cx, cz) in chunks {
        if (cx >> 4) != tx || (cz >> 4) != ty {
            continue;
        }
        let px_x = ((cx & 15) as usize) * CHUNK_SIZE;
        let px_z = ((cz & 15) as usize) * CHUNK_SIZE;

        let mut rendered = false;
        if let Some(reg) = region {
            if let Some(ts) = reg.read_chunk_nbt(cx, cz, &mut scratch.nbt_buf) {
                if render_chunk_into_tile(
                    &scratch.nbt_buf,
                    is_nether,
                    colors,
                    px_x,
                    px_z,
                    &mut scratch.rgba,
                    &mut scratch.heights,
                    &mut scratch.lit_mask,
                ) {
                    rendered = true;
                    mca_cnt += 1;
                    latest_mca_ts = Some(match latest_mca_ts {
                        Some(prev) => prev.max(ts),
                        None => ts,
                    });
                }
            }
        }
        if !rendered {
            paint_placeholder(&mut scratch.rgba, &mut scratch.heights, px_x, px_z, cx, cz);
        }
    }

    if mca_cnt > 0 {
        apply_slope_shading(&mut scratch.rgba, &scratch.heights, &scratch.lit_mask);
    }

    encode_rgba_png_into(&scratch.rgba, &mut scratch.png_buf)?;
    let cas = write_tile_cas(map_data_root, dim_slug, 0, tx, ty, &scratch.png_buf)?;
    Ok(Z0RenderResult {
        cas,
        mca_cnt,
        latest_mca_ts,
    })
}

fn decode_rgba_256(png_bytes: &[u8]) -> Option<Vec<u8>> {
    let decoder = png::Decoder::new(Cursor::new(png_bytes));
    let mut reader = decoder.read_info().ok()?;
    let mut raw = vec![0u8; reader.output_buffer_size()];
    let info = reader.next_frame(&mut raw).ok()?;
    if info.width as usize != TILE_PX || info.height as usize != TILE_PX {
        return None;
    }
    match info.color_type {
        png::ColorType::Rgba => {
            raw.truncate(TILE_PX * TILE_PX * 4);
            Some(raw)
        }
        png::ColorType::Rgb => {
            let mut rgba = vec![255u8; TILE_PX * TILE_PX * 4];
            for i in 0..(TILE_PX * TILE_PX) {
                rgba[i * 4] = raw[i * 3];
                rgba[i * 4 + 1] = raw[i * 3 + 1];
                rgba[i * 4 + 2] = raw[i * 3 + 2];
            }
            Some(rgba)
        }
        _ => None,
    }
}

/// 读取最多 4 张子瓦片 PNG，做 2×2 BOX 降采样并 CAS 落盘。
pub fn render_and_write_parent_tile(
    map_data_root: &str,
    dim_slug: &str,
    parent_z: i32,
    ptx: i32,
    pty: i32,
    quadrant_paths: &[(i32, i32, String)],
) -> Result<Option<CasResult>, String> {
    let root = Path::new(map_data_root);
    let mut out = vec![0u8; TILE_PX * TILE_PX * 4];
    let mut any_loaded = false;

    for (dx, dy, rel_path) in quadrant_paths {
        if !(*dx == 0 || *dx == 1) || !(*dy == 0 || *dy == 1) {
            continue;
        }
        let Ok(bytes) = fs::read(root.join(rel_path)) else {
            continue;
        };
        let Some(child) = decode_rgba_256(&bytes) else {
            continue;
        };
        any_loaded = true;

        let ox = (*dx as usize) * (TILE_PX / 2);
        let oy = (*dy as usize) * (TILE_PX / 2);
        for y in 0..(TILE_PX / 2) {
            let sy0 = y * 2;
            let sy1 = sy0 + 1;
            let dst_row = (oy + y) * TILE_PX + ox;
            for x in 0..(TILE_PX / 2) {
                let sx0 = x * 2;
                let sx1 = sx0 + 1;
                let p00 = (sy0 * TILE_PX + sx0) * 4;
                let p10 = (sy0 * TILE_PX + sx1) * 4;
                let p01 = (sy1 * TILE_PX + sx0) * 4;
                let p11 = (sy1 * TILE_PX + sx1) * 4;

                let a00 = child[p00 + 3] as u32;
                let a10 = child[p10 + 3] as u32;
                let a01 = child[p01 + 3] as u32;
                let a11 = child[p11 + 3] as u32;
                let a_sum = a00 + a10 + a01 + a11;

                let d = (dst_row + x) * 4;
                if a_sum == 0 {
                    continue;
                }
                // 预乘 alpha 的 BOX 降采样（与 Pillow Image.Resampling.BOX 一致，边缘无黑边）
                let r = (child[p00] as u32 * a00
                    + child[p10] as u32 * a10
                    + child[p01] as u32 * a01
                    + child[p11] as u32 * a11
                    + a_sum / 2)
                    / a_sum;
                let g = (child[p00 + 1] as u32 * a00
                    + child[p10 + 1] as u32 * a10
                    + child[p01 + 1] as u32 * a01
                    + child[p11 + 1] as u32 * a11
                    + a_sum / 2)
                    / a_sum;
                let b = (child[p00 + 2] as u32 * a00
                    + child[p10 + 2] as u32 * a10
                    + child[p01 + 2] as u32 * a01
                    + child[p11 + 2] as u32 * a11
                    + a_sum / 2)
                    / a_sum;
                out[d] = r.min(255) as u8;
                out[d + 1] = g.min(255) as u8;
                out[d + 2] = b.min(255) as u8;
                out[d + 3] = ((a_sum + 2) / 4).min(255) as u8;
            }
        }
    }

    if !any_loaded {
        return Ok(None);
    }
    let png_bytes = encode_rgba_png(&out)?;
    let cas = write_tile_cas(map_data_root, dim_slug, parent_z, ptx, pty, &png_bytes)?;
    Ok(Some(cas))
}
