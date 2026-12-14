//! PCHSystem 高吞吐 Rust Anvil (.mca) 瓦片渲染 CLI。
//!
//! 协议：从 stdin 读取单个 JSON 任务对象，按 `rayon` 多线程并行渲染并直接 CAS 落盘，
//! 每完成 1 张瓦片向 stdout 实时输出 1 行 NDJSON 元数据（供 Python 端实时推进进度条）。

mod colors;
mod mca;
mod nbt;
mod plan;
mod render;

use colors::ColorLookup;
use mca::{resolve_region_dir, RegionData};
use rayon::prelude::*;
use render::{
    render_and_write_parent_tile, render_and_write_z0_tile, slugify_dimension, TileScratch,
};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::io::{self, Read, Write};
use std::sync::Mutex;

#[derive(Deserialize)]
#[serde(tag = "mode")]
enum Request {
    #[serde(rename = "z0")]
    Z0 {
        mc_world_root: String,
        map_data_root: String,
        dimension_key: String,
        #[serde(default)]
        workers: usize,
        tiles: Vec<Z0TileTask>,
    },
    #[serde(rename = "parent")]
    Parent {
        map_data_root: String,
        dimension_key: String,
        parent_z: i32,
        #[serde(default)]
        workers: usize,
        tiles: Vec<ParentTileTask>,
    },
}

#[derive(Deserialize)]
struct Z0TileTask {
    tx: i32,
    ty: i32,
    chunks: Vec<(i32, i32)>,
}

#[derive(Deserialize)]
struct ParentTileTask {
    ptx: i32,
    pty: i32,
    quadrants: Vec<(i32, i32, String)>,
}

#[derive(Serialize)]
struct Z0OutputLine {
    tx: i32,
    ty: i32,
    rel_path: String,
    content_hash: String,
    created_new: bool,
    size_bytes: usize,
    mca_cnt: usize,
    mca_ts: Option<i64>,
}

#[derive(Serialize)]
struct ParentOutputLine {
    ptx: i32,
    pty: i32,
    rel_path: String,
    content_hash: String,
    created_new: bool,
    size_bytes: usize,
}

fn worker_count(requested: usize, available: usize) -> usize {
    let limit = available.clamp(1, 64);
    if requested == 0 {
        limit
    } else {
        requested.min(limit)
    }
}

fn build_pool(workers: usize) -> Result<rayon::ThreadPool, String> {
    // Linux 下 available_parallelism 会考虑子进程继承的 CPU 亲和性和配额。
    let available = std::thread::available_parallelism().map_or(1, usize::from);
    rayon::ThreadPoolBuilder::new()
        .num_threads(worker_count(workers, available))
        .build()
        .map_err(|e| format!("无法创建渲染线程池: {e}"))
}

fn run(input: String) -> Result<(), String> {
    #[derive(Deserialize)]
    struct Header<'a> {
        mode: &'a str,
    }
    // 大型区块数组直接解析为强类型，避免 serde 内部标签枚举为每行暂存通用值。
    let header: Header = serde_json::from_str(&input).map_err(|e| e.to_string())?;
    if header.mode == "plan" {
        let req: plan::Request = serde_json::from_str(&input).map_err(|e| e.to_string())?;
        drop(input);
        return build_pool(req.workers)?.install(|| req.write(io::BufWriter::new(io::stdout())));
    }
    let req: Request = serde_json::from_str(&input).map_err(|e| e.to_string())?;
    let stdout_lock = Mutex::new(io::BufWriter::new(io::stdout()));

    match req {
        Request::Z0 {
            mc_world_root,
            map_data_root,
            dimension_key,
            workers,
            tiles,
        } => {
            let dim_slug = slugify_dimension(&dimension_key);
            let is_nether = dimension_key
                .trim()
                .to_ascii_lowercase()
                .ends_with("the_nether");
            let region_dir = resolve_region_dir(&mc_world_root, &dimension_key);
            let colors = ColorLookup::load(&map_data_root);

            // 1. 收集本批涉及的唯一 .mca 区域，并行读盘一次（每个 .mca 仅读一次）
            let mut unique_regions: Vec<(i32, i32)> =
                tiles.iter().map(|t| (t.tx >> 1, t.ty >> 1)).collect();
            unique_regions.sort_unstable();
            unique_regions.dedup();

            let pool = build_pool(workers)?;
            pool.install(|| {
                let regions: HashMap<(i32, i32), RegionData> = if let Some(dir) =
                    region_dir.as_deref()
                {
                    unique_regions
                        .into_par_iter()
                        .filter_map(|(rx, rz)| RegionData::load(dir, rx, rz).map(|r| ((rx, rz), r)))
                        .collect()
                } else {
                    HashMap::new()
                };

                // 2. 瓦片级并行渲染：即使少量 .mca 也能打满全部 rayon 线程，每线程复用 TileScratch 零重复分配
                tiles
                    .into_par_iter()
                    .try_for_each_init(TileScratch::new, |scratch, task| {
                        let region = regions.get(&(task.tx >> 1, task.ty >> 1));
                        let rendered = render_and_write_z0_tile(
                            region,
                            is_nether,
                            &colors,
                            &map_data_root,
                            &dim_slug,
                            task.tx,
                            task.ty,
                            &task.chunks,
                            scratch,
                        )?;
                        let line = Z0OutputLine {
                            tx: task.tx,
                            ty: task.ty,
                            rel_path: rendered.cas.rel_path,
                            content_hash: rendered.cas.content_hash,
                            created_new: rendered.cas.created_new,
                            size_bytes: rendered.cas.size_bytes,
                            mca_cnt: rendered.mca_cnt,
                            mca_ts: rendered.latest_mca_ts,
                        };
                        let encoded = serde_json::to_string(&line)
                            .map_err(|e| format!("serialize error: {}", e))?;
                        let mut out = stdout_lock.lock().unwrap();
                        writeln!(out, "{}", encoded).map_err(|e| format!("stdout write: {}", e))?;
                        out.flush().map_err(|e| format!("stdout flush: {}", e))?;
                        Ok(())
                    })
            })
        }
        Request::Parent {
            map_data_root,
            dimension_key,
            parent_z,
            workers,
            tiles,
        } => {
            let dim_slug = slugify_dimension(&dimension_key);
            let pool = build_pool(workers)?;
            pool.install(|| {
                tiles.into_par_iter().try_for_each(|task| {
                    if let Some(cas) = render_and_write_parent_tile(
                        &map_data_root,
                        &dim_slug,
                        parent_z,
                        task.ptx,
                        task.pty,
                        &task.quadrants,
                    )? {
                        let line = ParentOutputLine {
                            ptx: task.ptx,
                            pty: task.pty,
                            rel_path: cas.rel_path,
                            content_hash: cas.content_hash,
                            created_new: cas.created_new,
                            size_bytes: cas.size_bytes,
                        };
                        let encoded = serde_json::to_string(&line)
                            .map_err(|e| format!("serialize error: {}", e))?;
                        let mut out = stdout_lock.lock().unwrap();
                        writeln!(out, "{}", encoded).map_err(|e| format!("stdout write: {}", e))?;
                        out.flush().map_err(|e| format!("stdout flush: {}", e))?;
                    }
                    Ok(())
                })
            })
        }
    }
}

fn main() {
    let mut input = String::new();
    if let Err(e) = io::stdin().read_to_string(&mut input) {
        eprintln!("无法读取渲染请求: {e}");
        std::process::exit(2);
    }
    if let Err(e) = run(input) {
        eprintln!("渲染失败: {e}");
        std::process::exit(1);
    }
}

#[cfg(test)]
#[test]
fn respects_available_cores_and_pool_limit() {
    assert_eq!(worker_count(8, 3), 3);
    assert_eq!(worker_count(0, 48), 48);
    assert_eq!(worker_count(24, 48), 24);
    assert_eq!(worker_count(128, 256), 64);
    assert_eq!(worker_count(0, 0), 1);
}
